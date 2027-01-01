"""Approve and promote exact reviewed OCI archives without rebuilding them.

The candidate artifact is private to the application repository. Its exact
archive, inner image digests, build run, toolchain and QA identities are bound
in a separately prepared manifest before an owner publication comment exists.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

from application_runner import github_api
from approval_receipts import ApprovalReceipt
from candidate_images import verify_oci
from execution_artifact import _unique_object, read_manifest_artifact
from image_artifact import MAX_ARCHIVE, MAX_UNCOMPRESSED, checksum
from image_publication import (
    ACCOUNT,
    API_ONLY_ROLE,
    ADMIN_ONLY_ROLE,
    KINDS,
    REGION,
    REGISTRY,
    ROLE,
    kinds_for,
    validate_request,
)
from image_runner import AWS_CREDENTIAL_INPUTS, command, download
from issued_windows import verify_issued_windows
from qa_policy_evidence import verify_qa_policy_evidence
from rehearsal_context import verify_candidate_image_context
import csv_image_scope

REPOSITORY = "Synergie-ITCI/programme-management-platform"
# Each listed release binds one independently verified private build artifact.
# A later reviewed manifest and separate owner approval remain mandatory.
MERGE = "b42e5db02451b11f25de95c5fd0cd3bb3442ff06"
HEAD = "a4488b59f7a58e92195abb6e1196a8a1bcb9240a"
BASE = "7a3d88fc734398de6aa0f75c564e2e847057cdf7"
QA_RELEASE = "pr-qa-v1-rc460"
QA_SHA = "5ac4941de808a23218be6d18cc9949432abd3f7e"
ARTIFACT_NAME = "fieldzilla-pr915-candidate-images-" + MERGE
TREE = "aeb229653700814486dc8a65da65b23cffb091d0"
BUILDER_TAG = "pr-qa-v1-rc461"
BUILDER_SHA = "0dbf53196a490e64275fb172d97feb17e71fd2a3"
BUILDER_CALLER = "ccfa347669690944f9c4b901a69da1dc14d94886"
FIELDS = {"artifact_id", "run_id", "archive_sha256", "images"}
CANDIDATE_ARTIFACT_ID = 15352123079
CANDIDATE_RUN_ID = 46364595396
CANDIDATE_ARCHIVE_SHA256 = (
    "dafc6f09fc72352bcc8f225128d7a0b2763b4afbe5389d0d5b55ace6d6313cba"
)
CANDIDATE_IMAGES = {
    "api": {
        "image_digest": "sha256:19f6f28148bb59feef7f1c13dc1a36bf7d8c82dfba0dab6a3653ad282cb0764c",
        "archive_sha256": "4c0362892b7ca695dede30dd608ad58c80d3d61470d29a18b5d91c700997fadc",
    },
    "admin-web": {
        "image_digest": "sha256:307b922e9b804a17b32c28ca1ff3e0119321deb07f0f092049a3d36ea706efe9",
        "archive_sha256": "33d1af711cb5d9fd142c87626bd4f3aaa8057c49e962bd374aa7b03a2cbbdf0b",
    },
}

RELEASES = {
    915: {
        "head": HEAD, "base": BASE, "merge": MERGE, "tree": TREE,
        "qa_release": QA_RELEASE, "qa_sha": QA_SHA,
        "artifact_name": ARTIFACT_NAME, "builder_tag": BUILDER_TAG,
        "builder_sha": BUILDER_SHA, "builder_caller": BUILDER_CALLER,
        "candidate": {
            "artifact_id": CANDIDATE_ARTIFACT_ID, "run_id": CANDIDATE_RUN_ID,
            "archive_sha256": CANDIDATE_ARCHIVE_SHA256, "images": CANDIDATE_IMAGES,
        },
    },
    923: {
        "head": "c02a430e18a7f1caaf9e8ace7d8a9a7e991b30e8",
        "base": "05284504c9d14d8d909c66b6677b77828ef484aa",
        "merge": "8f1b1d0db144bdaa46d0175934cc22cf390bba7e",
        "tree": "9b6257484dc8d06f0f86a95192224233b7e8a271",
        "qa_release": "pr-qa-v1-rc465",
        "qa_sha": "dc332932a55536d5e22c5a37ff9c21ce8662b82f",
        "artifact_name": "fieldzilla-pr923-candidate-images-8f1b1d0db144bdaa46d0175934cc22cf390bba7e",
        "builder_tag": "pr-qa-v1-rc466",
        "builder_sha": "47bf961885cc55e97d18e066e5f744715c6e6362",
        "builder_caller": "fef70e336f3a79b4537fae120a0ff6442f6eb548",
        "candidate": {
            "artifact_id": 15389033570, "run_id": 46438766594,
            "archive_sha256": "89b2a25e3477753d09b7816dcffb708faf6e27389fa047e753d2c1720b5d48b5",
            "images": {
                "api": {
                    "image_digest": "sha256:935b34afba6bc6deb438cdf22259ae51b892fce22647ac81708cd8a665297541",
                    "archive_sha256": "78eeafa5ed373b11419f391f65bf068b250332350883211419394d6c2cf99694",
                },
                "admin-web": {
                    "image_digest": "sha256:ce3934bba57218eba6d14c1ea09a69cb0f036880c6314d83131c2c46d0f844b2",
                    "archive_sha256": "85d96fae10c8828498e1bc7f7cb7a59573ec4871301e9218ee29b93277d2d291",
                },
            },
        },
    },
    929: {
        "head": "62524b28e24605f68f63a6c4a6d51886f98bf179",
        "base": "8438a407d843fa614d647bb0278bbc4d32fa1c83",
        "merge": "b9250ebec78cba1e547a871c181a32ea4fc7b9d6",
        "tree": "e4568b7bb85a2c085d74e4a96a144f6aae679ac6",
        "qa_release": "pr-qa-v1-rc469",
        "qa_sha": "0ed244f0ea555ea8b65f42d54eb9860dc7f121ba",
        "artifact_name": "fieldzilla-pr929-candidate-images-b9250ebec78cba1e547a871c181a32ea4fc7b9d6",
        "builder_tag": "pr-qa-v1-rc470",
        "builder_sha": "27b3ed10fa63a69e94c01bb2633f7f042b3fc74e",
        "builder_caller": "c911d75384965279ecf4e1f307345cd5ef38a960",
        "candidate": {
            "artifact_id": 15427639702,
            "run_id": 46521618138,
            "archive_sha256": "0eb0b37ab2d731466e887798e8db107c0c880eb04a15592d47f55729bdc1d289",
            "images": {
                "api": {
                    "image_digest": "sha256:8ab366e4983e319958b947fcdc4a1786bd92c841fa7948a69acb2a92d5ef0b77",
                    "archive_sha256": "3a342e3fee13cef2e5bd9891f2c37b517fe1ff424393c0a3c8f7087e481e8304",
                },
                "admin-web": {
                    "image_digest": "sha256:db2d6d5a7a2550822d577f6b96f4e951ccb6ef30045dbd65c4119082265ba61f",
                    "archive_sha256": "347a6358d186d50cca396cf171bb651e6934439954395ccda34be902fe56c926",
                },
            },
        },
    },
    938: {
        "head": "3f59300c6168e4251e44c2657738fb0c4c94d3b6",
        "base": "5780d538c7d7644a7a596b6caece4711c7cab695",
        "merge": "64146d2a964541e0a5cafd9e0074e1d09b0bd43f",
        "tree": "c54d65826e83e1f35c8ace13b6b2f07ea09b099e",
        "qa_release": "pr-qa-v1-rc473",
        "qa_sha": "7a75dac6174d74068559630fd9f6c8f8c5adcf4b",
        "artifact_name": "fieldzilla-pr938-candidate-images-64146d2a964541e0a5cafd9e0074e1d09b0bd43f",
        "builder_tag": "pr-qa-v1-rc474",
        "builder_sha": "3f9757994d263037a1139a46f8500b809f1d53c3",
        "builder_caller": "fab4e7d1e31707a37b0bb068b83ddaff0c3c177f",
        "candidate": {
            "artifact_id": 15467619267,
            "run_id": 46608799007,
            "archive_sha256": "6cfc170aafb7fa9b9d92f6760f59a9a7621a20ddc4d53fb3eab0f6dbc8b5dd9e",
            "images": {
                "api": {
                    "image_digest": "sha256:6eb04079a7e9e2828642c5dfb8251798eeb7022a0aa4bc66ba23e8e90c9c72f0",
                    "archive_sha256": "91c8f74b28de655bb61aad9172da14211db02b9938a624b858599932b0b0f250",
                },
                "admin-web": {
                    "image_digest": "sha256:61dd759eb6138360fd3277da81f0f6b9ca67bb24c901f12f7d8a81b053b7c824",
                    "archive_sha256": "dfe4469d52f1494fef0da8a02ec7bfcd38e6249c35c19de5d5048a54726a8f93",
                },
            },
        },
    },
    957: {
        "head": "4762aa41fba978516817e5161f1f099c340be544",
        "base": "31b23702172e7eb27682d8c577cb685a426a7a02",
        "merge": "c5104868b5b72e5eaa012e5cac38fd1719d7079f",
        "tree": "c6b652082a8669c96477482633a51fb82c009588",
        "qa_release": "pr-qa-v1-rc479",
        "qa_sha": "415895084b3073518ea46a6f1a4a301c9765c41c",
        "artifact_name": "fieldzilla-pr957-candidate-images-c5104868b5b72e5eaa012e5cac38fd1719d7079f",
        "builder_tag": "pr-qa-v1-rc480",
        "builder_sha": "942a8d2247d76d8df672f2ce083b8062c794daf8",
        "builder_caller": "d80c212402b278ff1499e907441f8ff46ddfb296",
        "candidate": {
            "artifact_id": 15534855437,
            "run_id": 46729083559,
            "archive_sha256": "e39aee5dea4dcfe152f8a3121bf0d77a5ecb3562be6ff6f0ef15db8b349870d7",
            "images": {
                "api": {
                    "image_digest": "sha256:d6982af53ca3862070a8c4bb1c4a29e57ddc1009ec69e0f4759c12e9b8a6edfc",
                    "archive_sha256": "edfd89d1f134934782ee0e78e8409d71203210b94e603cb106b11b64f5d741f2",
                },
                "admin-web": {
                    "image_digest": "sha256:a4936e5f2fbb22ad772f76b6b1642a224b346f092ed26d68f47f62f92313bef4",
                    "archive_sha256": "14a2e09cb73b66e16e7e16d2a91e9b1d3af4b06574f5b154567b96e9de78733f",
                },
            },
        },
    },
    966: {
        "head": "44afd49d05d150b3dcd6808dd24724f0642b7392",
        "base": "e217853031a90ae876736477be5abe5447e0b140",
        "merge": "03acee5f1f8f548f401a99d61f3d733d80edcda1",
        "tree": "f2c71b0ecdd7bc26e7feb1b22eb74d105a146c7c",
        "qa_release": "pr-qa-v1-rc485",
        "qa_sha": "79391122b5dce032ca7ffee15e0ae0800e15b86c",
        "artifact_name": "fieldzilla-pr966-candidate-images-03acee5f1f8f548f401a99d61f3d733d80edcda1",
        "builder_tag": "pr-qa-v1-rc486",
        "builder_sha": "cda0682c76a89e76625ab9d2ec4b97e1eb120c9d",
        "builder_caller": "1d89d23afc4de3d523c61f1fa47ab456346fabda",
        "candidate": {
            "artifact_id": 15582192175,
            "run_id": 46834583186,
            "archive_sha256": "17ea3e1f8bc675cebe6bc883addfdad44fd037c7e8433424802c99012e791a66",
            "images": {
                "api": {
                    "image_digest": "sha256:298f0d3f6ad254a53c1881b01722662c634c1091928da71518ddfe0ce1452153",
                    "archive_sha256": "1fd81ba42bd2abf3b8316aed3ae9362dfb4f82b3957b3d21f34ed9c3556cb9d8",
                },
                "admin-web": {
                    "image_digest": "sha256:cacf4dd4ad32cfe4f2b33449b26482cf8453ee305838776eae6304269c179584",
                    "archive_sha256": "da5e7ab883c09f2bd90e7e27c394af6e7bfb339d40fd9edb19ba7e12687605d5",
                },
            },
        },
    },
    983: {
        "head": "a374e017873ee0ba2a230a6fea6577cbbc61df49",
        "base": "caa81ac95920cec36fb9022d4d1418f458f15fea",
        "merge": "ac8444afe57952477ec3f19a6e7161e358c8be6d",
        "tree": "1036ed0f79158a5fce14788b9a566d4627960117",
        "qa_release": "pr-qa-v1-rc489",
        "qa_sha": "ade6d1dc69fa8a424a285e6964fa61fdeffb6a60",
        "artifact_name": "fieldzilla-pr983-candidate-images-ac8444afe57952477ec3f19a6e7161e358c8be6d",
        "builder_tag": "pr-qa-v1-rc490",
        "builder_sha": "bddc5d5198ac6daf7dbe829a873dbd7f71febad4",
        "builder_caller": "b746f4c7bc9b583d79d384763cf6fccf64e599ba",
        "candidate": {
            "artifact_id": 15599947843,
            "run_id": 46874023898,
            "archive_sha256": "5d3ca53099f819e33a3bdfee6ee55e0711be035c2e36437ec9710145fc2a1733",
            "images": {
                "api": {
                    "image_digest": "sha256:820a2fffe4d1a59e77e22c7e01a5cee6bc547c9d94dba38387e9df0952e2dc04",
                    "archive_sha256": "1522ea76d4ce085953ba1d3ba4dff3a1cb70b346c41cfb6a9d721a5882d9b694",
                },
                "admin-web": {
                    "image_digest": "sha256:5dc9405deb80df1f5ce48cc2573020da5efa50838f975eababc6e9b8a3c51ded",
                    "archive_sha256": "f3c501389a42beb728bcbad19fb3db6255dec7b0f82d80e204c2212b97503fdf",
                },
            },
        },
    },
    988: {
        "head": "a3f0e75aa6bded702a8f8b3bbdd5c7b764d7218f",
        "base": "da393efb0c28cd43384c5369a503394670cdd401",
        "merge": "0c9fca69552487169863e0044e762302cbdd6a45",
        "tree": "cd25cec955c548f2db4ac2b5a6d537e51833a163",
        "qa_release": "pr-qa-v1-rc493",
        "qa_sha": "f7387fe9020328268323261f04b6a51eda33cec6",
        "artifact_name": "fieldzilla-pr988-candidate-images-0c9fca69552487169863e0044e762302cbdd6a45",
        "builder_tag": "pr-qa-v1-rc494",
        "builder_sha": "7fef6d02c135331cced0861604c7b50ef69364a5",
        "builder_caller": "67f5ef5f4cd5a900a7d6590a386e7f4a33c9646c",
        "candidate": {
            "artifact_id": 15618905507,
            "run_id": 46901273047,
            "archive_sha256": "12a707ad86de3b7c1ef91ead01fe840fe19d1a80d2b1e011b16829182a6267cf",
            "images": {
                "api": {
                    "image_digest": "sha256:a66c3ddb7fb841c49aaf6ed77aca70f66695e0cb788426916c98bb59ecb26929",
                    "archive_sha256": "97a3687d6f2d592860c1107e65c93b98e077bdbe5e0dd263821e732102e93c95",
                },
                "admin-web": {
                    "image_digest": "sha256:18700b09cb42837e2cfb8358e41200d19ec390205e989094bc9dcf1bfe8e9a0a",
                    "archive_sha256": "3cbce0388210949e629764bc13f3c9af3b2247d7ab7d759b579f7e9a52db7234",
                },
            },
        },
    },
    974: {
        "head": "d87e6471d98bbcb5c72d5981dfdc516d01d54d57",
        "base": "67c0a83b81b5c01043212ea0787fddac0ec9d7d2",
        "merge": "118203cc1d9ddf3c9c306c8fc28a82545555aefd",
        "tree": "02e23558cc9da9e6e88f06f3a20671cef09ec407",
        "qa_release": "pr-qa-v1-rc497",
        "qa_sha": "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
        "artifact_name": "fieldzilla-pr974-candidate-images-118203cc1d9ddf3c9c306c8fc28a82545555aefd",
        "builder_tag": "pr-qa-v1-rc498",
        "builder_sha": "b4889ba8d0f6f496e273219bdd9ef75f53ec30e6",
        "builder_caller": "800bce6201513063f0320670746b513385cf6839",
        "candidate": {
            "artifact_id": 15650232898,
            "run_id": 46962038983,
            "archive_sha256": "1cac2bb176397d9677cf06554a46a95f1a23d493c1fc83c3cbbf2fedeb931c68",
            "images": {
                "api": {
                    "image_digest": "sha256:d2c07da32d2376523a5bc099836f5fdc13876973060f2532a20debae148f771f",
                    "archive_sha256": "287b0afd8953f040355fd6e940eb480c0202659e5a83927ae1344bf5a8a2e284",
                },
                "admin-web": {
                    "image_digest": "sha256:b608b8b00b8c77b652c7899f22ab5ee11a2647ea14b0267a3110f640e941dedc",
                    "archive_sha256": "6d1442a75224a795749ec4c9b5a200885c326ba8545c1fe4f61bc37798d8b6f8",
                },
            },
        },
    },
    1007: {
        "head": "3a4d4c18947bd5a866719bfd39cfbf1c7c73447d",
        "base": "7a789447796d3c1e026d7535a0f7742f2f8e4f55",
        "merge": "3733b0568812462683b8131903a9495b7b8e6eb8",
        "tree": "845bb83aa202c1033300d0c11b05d70bb3ce6bf5",
        "qa_release": "pr-qa-v1-rc497",
        "qa_sha": "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
        "artifact_name": "fieldzilla-pr1007-candidate-images-3733b0568812462683b8131903a9495b7b8e6eb8",
        "builder_tag": "pr-qa-v1-rc502",
        "builder_sha": "a2cad0d7c2dc50c01ed85adb39b8cbead9913832",
        "builder_caller": "fc0b539c597925e4eaadbe276ad6f3adb92d6050",
        "kinds": ("api",),
        "candidate": {
            "artifact_id": 15704796663,
            "run_id": 47076970487,
            "archive_sha256": "8a3d9f28094390b077fa278f1498abd831a1de537520d4b37eb877cb4a94e0d8",
            "images": {
                "api": {
                    "image_digest": "sha256:763fac2322dbc47924c69d3bd1fe7f63c629d5b84f4445fd78671c431b4d0f82",
                    "archive_sha256": "7eea3c2b13d9b3abf761fa2afcf41fa1813958510d6aa8df5f31b5ca931a155e",
                },
            },
        },
    },
    1023: {
        "head": "d74bd2d55e3e66923b7759a77dac476550aea52f",
        "base": "68c54e032df1d04030a677291756ca3c6cfbe4e0",
        "merge": "8b28ff26cba8e54ca61e156004621b46bb7c1156",
        "tree": "cb2262c96c4f7595420dfdd56d6cb6bc2223a76f",
        "qa_release": "pr-qa-v1-rc497",
        "qa_sha": "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
        "artifact_name": "fieldzilla-pr1023-candidate-images-8b28ff26cba8e54ca61e156004621b46bb7c1156",
        "builder_tag": "pr-qa-v1-rc507",
        "builder_sha": "e3ab38c0bb9bf675b1954388f7b095acbd901a45",
        "builder_caller": "eb50ad956d2cce0c70f60b4513c21b625ca9c768",
        "candidate": {
            "artifact_id": 15750357501,
            "run_id": 47149335509,
            "archive_sha256": "686381ee2f8f747ab534632d84f224b2c86c697bf52641cbbb5dd5b4c370a343",
            "images": {
                "api": {
                    "image_digest": "sha256:b445b7b4e2edde56ba72044b8b66653878f45938e68bce770467abc4fe1151a8",
                    "archive_sha256": "f8da45b3fee4afe8dfdecbea011373439fd96db562c097f98fe2925a48948be1",
                },
                "admin-web": {
                    "image_digest": "sha256:485946f3e74971614d5552e01adefa689d28366e28150700ae3e0b7e0f230b83",
                    "archive_sha256": "a69d86f90be84b3ef6577d4d22ed849f408edf481ea3af136893ef512f5d4a05",
                },
            },
        },
    },
    1026: {
        "head": "df3da189ef486f315b301c135ad5bdd122db3e34",
        "base": "735a5f4165fd3baca8e7aa7cbe407175cecc0351",
        "merge": "0eeb6ecac6294f82f32f6ff6494dc12586994fac",
        "tree": "8ba6063af499f1d058bad1231b8626a23ff22a64",
        "qa_release": "pr-qa-v1-rc497",
        "qa_sha": "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
        "artifact_name": "fieldzilla-pr1026-candidate-images-0eeb6ecac6294f82f32f6ff6494dc12586994fac",
        "builder_tag": "pr-qa-v1-rc511",
        "builder_sha": "aace36eaa13d21f422dc30763591a334375dace9",
        "builder_caller": "3bf1393b78cd2570640c35a6db4d374a5c066430",
        "candidate": {
            "artifact_id": 15760854876,
            "run_id": 47175222835,
            "archive_sha256": "14d8d4c7ce637a1db4822f12c2602955504540cf9551146a0f07e956fc896aaf",
            "images": {
                "api": {
                    "image_digest": "sha256:1aeea248555f78a651c74a87fefc842fb5f2264145510789f8bc831c0cf63a56",
                    "archive_sha256": "a67aad1a85a8478485de5db54cfce606a7d64ccb3897d0b7082b1183e0903ce4",
                },
                "admin-web": {
                    "image_digest": "sha256:c17d62e5785a82b445b5ca2f40306dad40b9e2fa9936c9e783b4f4fd18ec97b4",
                    "archive_sha256": "0a7d27c43fada73a53cc093acb6570c3d33e512e1addd5de7911943d7215ba41",
                },
            },
        },
    },
    1039: {
        "head": "10c4563dfd72b8e0448409f19ddd28935d1db95d",
        "base": "86741be9c9f7b6ab11e91f62188803357dede72e",
        "merge": "6201770cb73295c19c06e1ec7b590eb73f6a0acc",
        "tree": "cf35a3844f390991e994fdf677bb60ad898b08b6",
        "qa_release": "pr-qa-v1-rc497",
        "qa_sha": "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
        "kinds": ("admin-web",),
        "artifact_name": "fieldzilla-pr1039-candidate-images-6201770cb73295c19c06e1ec7b590eb73f6a0acc",
        "builder_tag": "pr-qa-v1-rc519",
        "builder_sha": "b6159f94e60657c5a4da18ed969215a7dd3c1799",
        "builder_caller": "ba58f8a7c499c927f145d2a08a4d1af5c10d3f9b",
        "candidate": {
            "artifact_id": 15813794515,
            "run_id": 47278431076,
            "archive_sha256": "661d61afd195f4354ac938ae0b82dc2bb9608bb0b5514baa70cd142c4942dc09",
            "images": {
                "admin-web": {
                    "image_digest": "sha256:ffc2e61a5f7fec740fdd4d6c14455b023d83645e37292e88dbba186f56b8a38f",
                    "archive_sha256": "872bfe4580c1d27f5e6472aada8a158f3db38744ed5493bf3666a90c2a8372da",
                },
            },
        },
    },
    1051: {
        "head": "e930f84ef0078053e25fd00f510446259b3ab05d",
        "base": "ce7bc228d36127cdf3f9a1e53d39e598a6652d42",
        "merge": "02752949250793224bb60d4d56342be91e5b1fee",
        "tree": "b0b0564cee5740e3e58b85e2843ecc47557ec58b",
        "qa_release": "pr-qa-v1-rc497",
        "qa_sha": "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
        "artifact_name": "fieldzilla-pr1051-candidate-images-02752949250793224bb60d4d56342be91e5b1fee",
        "builder_tag": "pr-qa-v1-rc527",
        "builder_sha": "22a571223ee33f8c386bc808576a5e7ca6e63604",
        "builder_caller": "c80b97525eaa7f86f34698b091fb4a2ae3955c20",
        "candidate": {
            "artifact_id": 15827186762,
            "run_id": 47304704570,
            "archive_sha256": "6858f25b36d5e8bec4d8d133dabbbfa61418e0e941d139a84ef23c7779550d20",
            "images": {
                "api": {
                    "image_digest": "sha256:ea80403f45fa88190e6010f903c763ccea550ee99c30a2cb100fbb3fc85f7d55",
                    "archive_sha256": "ec4bd26e4eb0b43924fbb55036f1fc410e47fafe774018f2ffa715f451496f6a",
                },
                "admin-web": {
                    "image_digest": "sha256:376af7f34aa027a419ed20dd21efea9225fdcb031bfe009ab73527bf5c0dd89d",
                    "archive_sha256": "8250e3f32146960c232a90e4ef6d8ab96d35d96cb49651ebab5213fb7005b8a9",
                },
            },
        },
    },
    1059: {
        "head": "28a2f7ee53fb5cb9cd61581509ecbcb1a009331f",
        "base": "df352f70353d44d495b29437683775390b9fcfab",
        "merge": "7e9312cf32d395d48be4b1def39535d3b2e9a1a3",
        "tree": "8104815da59b0b2834f411a7077454a1efdd6138",
        "qa_release": "pr-qa-v1-rc497",
        "qa_sha": "b564ec38e5e6407625f49f0e7dd4dc000f91d0b8",
        "artifact_name": "fieldzilla-pr1059-candidate-images-7e9312cf32d395d48be4b1def39535d3b2e9a1a3",
        "builder_tag": "pr-qa-v1-rc535",
        "builder_sha": "f2f7a59b09b82644bae61d34b5cc38a63c5d5e6d",
        "builder_caller": "5bf760ac0180ccfca44d136065d6b5aa39b52991",
        "kinds": ("api",),
        "candidate": {
            "artifact_id": 15848440795,
            "run_id": 47346714867,
            "archive_sha256": "728edb4ed4ba4dac0da109fcb83a1ca40e3984373cb953b04e2044dbba3143ab",
            "images": {
                "api": {
                    "image_digest": "sha256:9ec882cf6366dee1e4800b6baec9a1285725b5c58b114d5c53c28a25d33db310",
                    "archive_sha256": "48fbfb839f69a8705ed06bd848e694d9123af91039aff36cb450d2e2496f8014",
                },
            },
        },
    },
}


def release_for(manifest):
    if manifest.get("promotion_pr") == csv_image_scope.CSV_PR:
        return csv_image_scope.release()  # refuses until every artifact identity is bound
    release = RELEASES.get(manifest.get("promotion_pr"))
    if release is None:
        raise ValueError("Publication is outside the exact reviewed releases")
    return release


def validate_manifest(manifest):
    if not isinstance(manifest, dict) or set(manifest) != {
        "operation",
        "scope",
        "application",
        "caller_sha",
        "base_sha",
        "central_tag",
        "central_sha",
        "promotion_pr",
        "expires_at",
        "review_authorizations",
        "qa_evidence",
        "recipes",
        "existing_images",
        "candidate_images",
    }:
        raise ValueError("Publication request must bind the candidate artifact")
    base = {key: value for key, value in manifest.items() if key != "candidate_images"}
    validate_request(base)
    release = release_for(manifest)
    kinds = kinds_for(manifest)
    candidate = manifest["candidate_images"]
    if (
        manifest["application"]["source_sha"] != release["head"]
        or manifest["base_sha"] != release["base"]
        or manifest["qa_evidence"]["policy_release"] != release["qa_release"]
        or manifest["qa_evidence"]["policy_sha"] != release["qa_sha"]
        or not isinstance(candidate, dict)
        or set(candidate) != FIELDS
        or any(
            type(candidate[key]) is not int or candidate[key] < 1
            for key in ("artifact_id", "run_id")
        )
        or not re.fullmatch(r"[0-9a-f]{64}", str(candidate["archive_sha256"]))
        or not isinstance(candidate["images"], dict)
        or set(candidate["images"]) != set(kinds)
        or candidate != release["candidate"]
        or tuple(release.get("kinds", KINDS)) != kinds
    ):
        raise ValueError("Candidate release identity or artifact binding differs")
    for kind in kinds:
        row = candidate["images"][kind]
        if (
            not isinstance(row, dict)
            or set(row) != {"image_digest", "archive_sha256"}
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", str(row["image_digest"]))
            or not re.fullmatch(r"[0-9a-f]{64}", str(row["archive_sha256"]))
        ):
            raise ValueError("Both exact OCI image and archive digests are required")
    return candidate


def verify_release(manifest, environment, central_sha):
    checks = verify_candidate_image_context(
        manifest=manifest,
        environment=environment,
        api=github_api,
        central_checkout_sha=central_sha,
    )
    policies = verify_qa_policy_evidence(manifest, checks=checks, api=github_api)
    verify_issued_windows(manifest, api=github_api, activated_policies=policies)
    pr = github_api(f"repos/{REPOSITORY}/pulls/{manifest['promotion_pr']}")
    if pr.get("merge_commit_sha") != release_for(manifest)["merge"]:
        raise ValueError("Approved merge identity differs")


def artifact_metadata(candidate, caller_sha, release=None):
    release = release or RELEASES[915]
    artifact = github_api(
        f"repos/{REPOSITORY}/actions/artifacts/{candidate['artifact_id']}"
    )
    origin = artifact.get("workflow_run", {})
    if (
        artifact.get("id") != candidate["artifact_id"]
        or artifact.get("name") != release["artifact_name"]
        or artifact.get("expired") is not False
        or artifact.get("digest") != "sha256:" + candidate["archive_sha256"]
        or type(artifact.get("size_in_bytes")) is not int
        or not 0 < artifact["size_in_bytes"] <= MAX_ARCHIVE
        or origin.get("id") != candidate["run_id"]
        or origin.get("head_sha") != caller_sha
        or origin.get("head_branch") != "main"
        or origin.get("repository_id") != 1315697868
        or origin.get("head_repository_id") != 1315697868
    ):
        raise ValueError("Candidate artifact origin, digest or expiry differs")
    run = github_api(f"repos/{REPOSITORY}/actions/runs/{candidate['run_id']}")
    if (
        run.get("id") != candidate["run_id"]
        or run.get("head_sha") != caller_sha
        or run.get("event") != "workflow_dispatch"
        or run.get("run_attempt") != 1
        or run.get("status") != "completed"
        or run.get("conclusion") != "success"
        or run.get("path") != ".github/workflows/fieldzilla-production-hosting.yml"
    ):
        raise ValueError(
            "Candidate artifact is not from the governed successful main build"
        )
    return artifact


def extract_candidate(candidate, destination: Path, caller_sha: str, release=None):
    """Rehash the GitHub zip, every inner OCI archive, and image descriptors."""
    release = release or RELEASES[915]
    artifact_metadata(candidate, caller_sha, release)
    destination.mkdir(mode=0o700)
    archive_path = destination / "candidate.zip"
    download(
        f"repos/{REPOSITORY}/actions/artifacts/{candidate['artifact_id']}/zip",
        archive_path,
        MAX_ARCHIVE,
    )
    if checksum(archive_path) != candidate["archive_sha256"]:
        raise ValueError("Private candidate zip bytes differ")
    kinds = tuple(release.get("kinds", KINDS))
    with zipfile.ZipFile(archive_path) as zipped:
        files = zipped.infolist()
        expected = {kind + ".oci.tar" for kind in kinds} | {"images.json"}
        if (
            len(files) != len(expected)
            or {item.filename for item in files} != expected
            or sum(item.file_size for item in files) > MAX_UNCOMPRESSED
            or zipped.getinfo("images.json").file_size > 64 * 1024
            or any(item.is_dir() or item.flag_bits & 1 for item in files)
        ):
            raise ValueError("Candidate artifact packaging differs")
        metadata = json.loads(
            zipped.read("images.json"), object_pairs_hook=_unique_object
        )
        if (
            not isinstance(metadata, dict)
            or metadata.get("merge_sha") != release["merge"]
            or metadata.get("reviewed_head_sha") != release["head"]
            or metadata.get("tree_sha") != release["tree"]
            or metadata.get("caller_sha") != caller_sha
            or metadata.get("build_run_id") != candidate["run_id"]
            or metadata.get("build_attempt") != 1
            or metadata.get("platform") != "linux/arm64"
            or not isinstance(metadata.get("toolchain"), dict)
            or not isinstance(metadata.get("images"), dict)
            or set(metadata["images"]) != set(kinds)
        ):
            raise ValueError("Candidate provenance manifest differs")
        for kind in kinds:
            row = metadata["images"][kind]
            expected_row = candidate["images"][kind]
            if (
                row.get("image_digest") != expected_row["image_digest"]
                or row.get("archive_sha256") != expected_row["archive_sha256"]
                or row.get("archive_bytes")
                != zipped.getinfo(kind + ".oci.tar").file_size
            ):
                raise ValueError(
                    "Candidate manifest differs from approved image digests"
                )
            path = destination / (kind + ".oci.tar")
            with zipped.open(kind + ".oci.tar") as source, path.open("xb") as target:
                os.chmod(path, 0o600)
                for block in iter(lambda: source.read(1024 * 1024), b""):
                    target.write(block)
            if checksum(path) != expected_row["archive_sha256"]:
                raise ValueError("Exact candidate OCI archive differs")
            if verify_oci(path, release["merge"])["image_digest"] != expected_row["image_digest"]:
                raise ValueError("Exact OCI descriptor differs")
    return metadata


def verify_builder(metadata, manifest):
    """A later publisher release must retain the exact original build identity."""
    release = release_for(manifest)
    if (
        metadata.get("central_tag") != release["builder_tag"]
        or metadata.get("central_sha") != release["builder_sha"]
        or metadata.get("caller_sha") != release["builder_caller"]
        or metadata.get("qa_evidence") != manifest["qa_evidence"]
        or metadata.get("recipes") != manifest["recipes"]
    ):
        raise ValueError("Candidate build provenance differs from approved request")


def ecr_image_digest(kind, merge=MERGE):
    """Read exact tag identity using the publisher's existing read permission."""
    reply = json.loads(
        command(
            [
                "aws", "ecr", "batch-get-image", "--region", REGION,
                "--repository-name", "synergie/fieldzilla/production/" + kind,
                "--image-ids", "imageTag=" + merge, "--output", "json",
            ]
        )
    )
    images, failures = reply.get("images"), reply.get("failures")
    if (
        images == []
        and len(failures or []) == 1
        and failures[0].get("failureCode") == "ImageNotFound"
    ):
        return None
    if failures or not isinstance(images, list) or len(images) != 1:
        raise ValueError("ECR image tag readback is ambiguous")
    image_id = images[0].get("imageId", {})
    digest = image_id.get("imageDigest")
    if image_id.get("imageTag") != merge or not re.fullmatch(r"sha256:[0-9a-f]{64}", str(digest)):
        raise ValueError("ECR image tag identity differs")
    return digest


def verify_existing_images(manifest, candidate):
    release = release_for(manifest)
    existing = {}
    for kind in kinds_for(manifest):
        expected = manifest["existing_images"][kind]
        approved = candidate["images"][kind]["image_digest"]
        actual = ecr_image_digest(kind, release["merge"])
        if expected is not None and expected != approved:
            raise ValueError("Recovery digest differs from approved candidate")
        if actual != expected:
            raise ValueError("Existing immutable image differs from recovery manifest")
        existing[kind] = actual
    return existing


def prepare(raw, manifest, environment, central_sha, output: Path):
    if any(environment.get(key) for key in AWS_CREDENTIAL_INPUTS):
        raise ValueError("Publication metadata preparation may not receive AWS")
    candidate = validate_manifest(manifest)
    release = release_for(manifest)
    verify_release(manifest, environment, central_sha)
    metadata = extract_candidate(
        candidate, output.parent / "checked-candidate", release["builder_caller"], release
    )
    verify_builder(metadata, manifest)
    with output.open("xb") as handle:
        os.chmod(output, 0o600)
        handle.write(raw)
    print("Exact candidate publication manifest prepared without AWS or approval")


def approved_receipt(raw, manifest, environment, comment_id):
    return ApprovalReceipt(
        api=github_api,
        raw_manifest=raw,
        operation="prepare",
        promotion_pr=manifest["promotion_pr"],
        comment_id=comment_id,
        expires_at=manifest["expires_at"],
        caller_sha=manifest["caller_sha"],
        run_id=environment["GITHUB_RUN_ID"],
        run_attempt=environment["GITHUB_RUN_ATTEMPT"],
    )


def validate_approved(
    raw, manifest, environment, central_sha, output: Path, comment_id: int
):
    if any(environment.get(key) for key in AWS_CREDENTIAL_INPUTS):
        raise ValueError("Candidate loading must precede AWS credentials")
    candidate = validate_manifest(manifest)
    release = release_for(manifest)
    verify_release(manifest, environment, central_sha)
    receipt = approved_receipt(raw, manifest, environment, comment_id)
    receipt.verify()
    metadata = extract_candidate(
        candidate, output / "checked-candidate", release["builder_caller"], release
    )
    verify_builder(metadata, manifest)
    with (output / "validated.json").open("x") as handle:
        os.chmod(output / "validated.json", 0o600)
        json.dump(
            {"request_sha256": hashlib.sha256(raw).hexdigest(), "metadata": metadata},
            handle,
        )
    print("Exact approved OCI candidates validated without AWS; not published")


def publish(raw, manifest, environment, central_sha, output: Path, comment_id: int):
    candidate = validate_manifest(manifest)
    release = release_for(manifest)
    verify_release(manifest, environment, central_sha)
    receipt = approved_receipt(raw, manifest, environment, comment_id)
    receipt.verify()
    validated = json.loads((output / "validated.json").read_text())
    metadata = validated.get("metadata", {})
    if (
        validated.get("request_sha256") != hashlib.sha256(raw).hexdigest()
        or metadata.get("recipes") != manifest["recipes"]
        or metadata.get("build_run_id") != candidate["run_id"]
    ):
        raise ValueError("Previously validated candidate differs")
    verify_builder(metadata, manifest)
    for kind in kinds_for(manifest):
        path = output / "checked-candidate" / (kind + ".oci.tar")
        if (
            checksum(path) != candidate["images"][kind]["archive_sha256"]
            or verify_oci(path, release["merge"])["image_digest"]
            != candidate["images"][kind]["image_digest"]
        ):
            raise ValueError("Loaded OCI artifact changed before publication")
    identity = json.loads(
        command(["aws", "sts", "get-caller-identity", "--output", "json"])
    )
    required_role = (
        API_ONLY_ROLE if manifest["promotion_pr"] == 1007 else
        ADMIN_ONLY_ROLE if manifest["promotion_pr"] == 1005 else ROLE
    )
    if identity.get("Account") != ACCOUNT or not re.fullmatch(
        rf"arn:aws:sts::{ACCOUNT}:assumed-role/{required_role}/[A-Za-z0-9+=,.@_-]+",
        identity.get("Arn", ""),
    ):
        raise ValueError("Named image-only publisher role is required")
    for kind in kinds_for(manifest):
        repository = "synergie/fieldzilla/production/" + kind
        reply = json.loads(
            command(
                [
                    "aws",
                    "ecr",
                    "describe-repositories",
                    "--region",
                    REGION,
                    "--repository-names",
                    repository,
                    "--output",
                    "json",
                ]
            )
        )
        rows = reply.get("repositories", [])
        if (
            len(rows) != 1
            or rows[0].get("imageTagMutability") != "IMMUTABLE"
            or rows[0].get("repositoryUri") != REGISTRY + "/" + kind
        ):
            raise ValueError("Named immutable ECR repository differs")
    existing = verify_existing_images(manifest, candidate)
    # The exact approval is consumed immediately before the first registry write.
    receipt.verify()
    receipt.consume()
    password = command(["aws", "ecr", "get-login-password", "--region", REGION])
    auth = output / "auth.json"
    auth_bytes = json.dumps(
        {
            "auths": {
                REGISTRY.split("/", 1)[0]: {
                    "auth": base64.b64encode(b"AWS:" + password.strip()).decode(),
                }
            },
        }
    ).encode()
    descriptor = os.open(auth, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(auth_bytes)
    published = {}
    try:
        for kind in kinds_for(manifest):
            receipt.verify()
            expected = candidate["images"][kind]["image_digest"]
            if existing[kind] is None:
                digestfile = output / (kind + ".digest")
                command(
                    [
                        "skopeo", "copy", "--all", "--preserve-digests",
                        "--dest-authfile", str(auth), "--digestfile", str(digestfile),
                        "oci-archive:"
                        + str(output / "checked-candidate" / (kind + ".oci.tar")),
                        "docker://" + REGISTRY + "/" + kind + ":" + release["merge"],
                    ],
                    timeout=900,
                )
                if digestfile.read_text().strip() != expected:
                    raise ValueError("Published digest differs from exact approved OCI artifact")
            if ecr_image_digest(kind, release["merge"]) != expected:
                raise ValueError("ECR readback differs from approved image digest")
            published[kind] = expected
        output.joinpath("registry-receipt.json").write_text(
            json.dumps(
                {
                    "status": "EXACT_CANDIDATE_IMAGES_PUBLISHED_NOT_DEPLOYED",
                    "merge_sha": release["merge"],
                    "candidate_artifact": candidate,
                    "digests": published,
                    "approval_receipt_id": receipt.receipt_id,
                },
                sort_keys=True,
            )
        )
    finally:
        auth.unlink(missing_ok=True)


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "validate", "publish"))
    parser.add_argument("--central-sha", required=True)
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--approval-comment-id", type=int)
    parser.add_argument("--artifact-id", type=int)
    parser.add_argument("--artifact-run-id", type=int)
    args = parser.parse_args()
    environment = dict(os.environ)
    raw = environment.get("EXECUTION_MANIFEST", "").encode()
    if len(raw) > 64 * 1024 or hashlib.sha256(raw).hexdigest() != args.manifest_sha256:
        raise ValueError("Exact publication manifest bytes differ")
    manifest = json.loads(raw, object_pairs_hook=_unique_object)
    central = Path(__file__).resolve().parents[2]
    if (
        command(["git", "rev-parse", "HEAD"], cwd=central).decode().strip()
        != args.central_sha
    ):
        raise ValueError("Executing immutable central source differs")
    if args.mode == "prepare":
        prepare(raw, manifest, environment, args.central_sha, args.output)
    else:
        if (
            not args.approval_comment_id
            or not args.artifact_id
            or not args.artifact_run_id
        ):
            raise ValueError(
                "Separate exact owner approval and prepared manifest artifact are required"
            )
        metadata = github_api(
            f"repos/{REPOSITORY}/actions/artifacts/{args.artifact_id}"
        )
        stored_raw, stored = read_manifest_artifact(
            metadata=metadata,
            archive=github_api(
                f"repos/{REPOSITORY}/actions/artifacts/{args.artifact_id}/zip"
            ),
            artifact_id=args.artifact_id,
            run_id=args.artifact_run_id,
            caller_sha=environment["GITHUB_SHA"],
            manifest_sha256=args.manifest_sha256,
        )
        if stored_raw != raw or stored != manifest:
            raise ValueError("Prepared publication manifest differs from exact request")
        if args.mode == "validate":
            args.output.mkdir(mode=0o700)
            validate_approved(
                raw,
                manifest,
                environment,
                args.central_sha,
                args.output,
                args.approval_comment_id,
            )
        else:
            publish(
                raw,
                manifest,
                environment,
                args.central_sha,
                args.output,
                args.approval_comment_id,
            )


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        ValueError,
        RuntimeError,
        KeyError,
        TypeError,
        subprocess.TimeoutExpired,
    ) as error:
        print("Candidate publication blocked: " + str(error), file=sys.stderr)
        raise SystemExit(1) from error
