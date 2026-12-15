"""Keep the RoadSense SSM command fixed to the reviewed remote script."""

import base64
import hashlib
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "iam/roadsense-production-remote-v2.sh"
DOCUMENT = ROOT / "iam/roadsense-production-command-v2.json"
EXPECTED_SHA = "a7f33ee09fb8df02fbce96ec5244f7d5ebc88cb8550ef882157f0d3e5d579b71"


class RoadSenseRestrictedSsmDocumentTests(unittest.TestCase):
    def test_v3_session_gateway_document_is_exact(self):
        proposed_script = (ROOT / "iam/roadsense-production-remote-v3.sh").read_bytes()
        proposed_sha = hashlib.sha256(proposed_script).hexdigest()
        self.assertEqual(proposed_sha, "e2defbadd032e539c81ae24939eaef70a9f792cbf542fe08e815240af9a86031")
        document = json.loads((ROOT / "iam/roadsense-production-command-v3.json").read_text())
        self.assertEqual(set(document["parameters"]), {"ReleaseJsonBase64"})
        (command,) = document["mainSteps"][0]["inputs"]["runCommand"]
        encoded = re.search(r"printf '%s' '([A-Za-z0-9+/=]+)' \| base64 -d", command)
        self.assertIsNotNone(encoded)
        self.assertEqual(base64.b64decode(encoded.group(1), validate=True), proposed_script)
        self.assertIn(proposed_sha, command)
        self.assertIn(b"test \"$status\" = '302'", proposed_script)
        self.assertIn(b"test \"$status\" = '401'", proposed_script)
        self.assertIn(b"! grep -qi '^www-authenticate:'", proposed_script)
        active = (ROOT / ".github/workflows/roadsense-controlled-release.yml").read_text()
        self.assertIn("--document-name RoadSense-GateD-Production-Command-v3", active)
        self.assertNotIn("--document-name RoadSense-GateD-Production-Command-v2", active)

    def test_v3_version2_waits_for_caddy_without_relaxing_auth(self):
        script = (ROOT / "iam/roadsense-production-remote-v4.sh").read_bytes()
        script_sha = hashlib.sha256(script).hexdigest()
        self.assertEqual(script_sha, "0e59297e65db453ed5dbce6830c80de3755442419d9bf641c306c59934c68140")
        document = json.loads((ROOT / "iam/roadsense-production-command-v3-version2.json").read_text())
        self.assertEqual(set(document["parameters"]), {"ReleaseJsonBase64"})
        (command,) = document["mainSteps"][0]["inputs"]["runCommand"]
        encoded = re.search(r"printf '%s' '([A-Za-z0-9+/=]+)' \| base64 -d", command)
        self.assertIsNotNone(encoded)
        self.assertEqual(base64.b64decode(encoded.group(1), validate=True), script)
        self.assertIn(script_sha, command)
        self.assertIn(b"edge_deadline=$((SECONDS + 45))", script)
        self.assertIn(b"test \"$edge_ready\" = '1'", script)
        self.assertIn(b"[[ \"$status\" == '302' ]]", script)
        self.assertIn(b"[[ \"$status\" == '401' ]]", script)
        self.assertIn(b"! grep -qi '^www-authenticate:'", script)
        self.assertIn(b"on_exit", script)

    def test_v3_version3_mounts_only_durable_parliamentary_state(self):
        script = (ROOT / "iam/roadsense-production-remote-v5.sh").read_bytes()
        script_sha = hashlib.sha256(script).hexdigest()
        self.assertEqual(script_sha, "a531bdf241b5d5b1bcc5940431f04ed35c5f919a4c875bceda29c042c2b6fdc2")
        document = json.loads((ROOT / "iam/roadsense-production-command-v3-version3.json").read_text())
        self.assertEqual(set(document["parameters"]), {"ReleaseJsonBase64"})
        (command,) = document["mainSteps"][0]["inputs"]["runCommand"]
        encoded = re.search(r"printf '%s' '([A-Za-z0-9+/=]+)' \| base64 -d", command)
        self.assertIsNotNone(encoded)
        self.assertEqual(base64.b64decode(encoded.group(1), validate=True), script)
        self.assertIn(script_sha, command)
        self.assertIn(b"parliamentary_dir='/var/lib/roadsense/parliamentary'", script)
        self.assertIn(b'ROADSENSE_PARLIAMENTARY_ROOT=$parliamentary_dir', script)
        self.assertIn(b'ROADSENSE_PARLIAMENTARY_DB=$parliamentary_dir/publication/current.sqlite', script)
        self.assertIn(b'--mount "type=bind,src=$parliamentary_dir,dst=$parliamentary_dir"', script)
        self.assertIn(b"test \"$(stat -c '%u:%g:%a' \"$parliamentary_dir\")\" = '10001:10001:700'", script)
        self.assertIn(b'from identity.parliamentary_jobs import configured_root', script)
        self.assertIn(b"edge_deadline=$((SECONDS + 45))", script)
        self.assertIn(b"test \"$edge_ready\" = '1'", script)
        self.assertNotIn(b'--network host', script)

    def test_v3_version4_binds_only_reviewed_morth_2025_candidate(self):
        script = (ROOT / "iam/roadsense-production-remote-v6.sh").read_bytes()
        expected_sha = "8243d2a2308b43d61a256269b5a4de92430c0e790d1d9662198da96dbe6c23b1"
        self.assertEqual(hashlib.sha256(script).hexdigest(), expected_sha)
        document = json.loads((ROOT / "iam/roadsense-production-command-v3-version4.json").read_text())
        self.assertEqual(set(document["parameters"]), {"ReleaseJsonBase64"})
        (command,) = document["mainSteps"][0]["inputs"]["runCommand"]
        encoded = re.search(r"printf '%s' '([A-Za-z0-9+/=]+)' \| base64 -d", command)
        self.assertIsNotNone(encoded)
        self.assertEqual(base64.b64decode(encoded.group(1), validate=True), script)
        self.assertIn(expected_sha, command)
        self.assertIn(b"8e9e74fa6c8a1008056c94234e519fb9c24b979eb13d8475080b0d67bc1f2fc6", script)
        self.assertIn(b"IS5o9Ioe.bEcL2je1imaiuswUlw9h2.E", script)
        self.assertIn(b"45222", script)
        self.assertIn(b"29163", script)
        self.assertIn(b"87", script)
        self.assertIn(b"edge_deadline=$((SECONDS + 45))", script)
        self.assertIn(b"on_exit", script)
        self.assertNotIn(b'--network host', script)

    def test_v3_version5_decodes_exactly_one_approved_script_under_pipefail(self):
        script = (ROOT / "iam/roadsense-production-remote-v6.sh").read_bytes()
        expected_sha = "8243d2a2308b43d61a256269b5a4de92430c0e790d1d9662198da96dbe6c23b1"
        self.assertEqual(hashlib.sha256(script).hexdigest(), expected_sha)
        document = json.loads((ROOT / "iam/roadsense-production-command-v3-version5.json").read_text())
        prior = json.loads((ROOT / "iam/roadsense-production-command-v3-version4.json").read_text())
        self.assertEqual(document["parameters"], prior["parameters"])
        (command,) = document["mainSteps"][0]["inputs"]["runCommand"]
        (prior_command,) = prior["mainSteps"][0]["inputs"]["runCommand"]
        lines = command.splitlines()
        prior_lines = prior_command.splitlines()
        self.assertEqual(lines[:6], prior_lines[:6])
        self.assertEqual(lines[7:], prior_lines[7:])
        encoded = base64.b64encode(script).decode("ascii")
        self.assertEqual(lines[6], f"printf '%s' '{encoded}' | base64 -d > \"$script\"")
        self.assertEqual(command.count("printf '%s'"), 1)
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "decoded.sh"
            result = subprocess.run(
                ["bash", "-o", "pipefail", "-c", lines[6]],
                env={"script": str(target)}, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(target.read_bytes(), script)

    def test_fixed_script_and_bounded_parameter(self):
        document = json.loads(DOCUMENT.read_text())
        source = SCRIPT.read_bytes()
        self.assertEqual(hashlib.sha256(source).hexdigest(), EXPECTED_SHA)
        self.assertEqual(document["schemaVersion"], "2.2")
        self.assertEqual(set(document["parameters"]), {"ReleaseJsonBase64"})
        parameter = document["parameters"]["ReleaseJsonBase64"]
        self.assertEqual(parameter["interpolationType"], "ENV_VAR")
        self.assertEqual(parameter["allowedPattern"], "^[A-Za-z0-9+/=]+$")
        self.assertEqual((parameter["minChars"], parameter["maxChars"]), (100, 8192))
        self.assertIsNone(re.fullmatch(parameter["allowedPattern"], "$(touch /tmp/unsafe)"))
        self.assertIsNone(re.fullmatch(parameter["allowedPattern"], "echo unsafe;"))
        self.assertIsNotNone(re.fullmatch(parameter["allowedPattern"], base64.b64encode(b"x" * 100).decode()))

        self.assertEqual(len(document["mainSteps"]), 1)
        step = document["mainSteps"][0]
        self.assertEqual(step["action"], "aws:runShellScript")
        self.assertEqual(step["precondition"], {"StringEquals": ["platformType", "Linux"]})
        (command,) = step["inputs"]["runCommand"]
        encoded = re.search(r"printf '%s' '([A-Za-z0-9+/=]+)' \| base64 -d", command)
        self.assertIsNotNone(encoded)
        self.assertEqual(base64.b64decode(encoded.group(1), validate=True), source)
        self.assertIn(f"'{EXPECTED_SHA}'", command)
        self.assertIn('RELEASE_JSON_B64="$SSM_ReleaseJsonBase64" bash "$script"', command)
        self.assertIn('[[ -n "${AWS_SHARED_CREDENTIALS_FILE:-}" && -r "$AWS_SHARED_CREDENTIALS_FILE" ]]', command)
        self.assertIn('AWS_SHARED_CREDENTIALS_FILE="$AWS_SHARED_CREDENTIALS_FILE" AWS_CONFIG_FILE=/dev/null', command)
        self.assertIn('AWS_EC2_METADATA_DISABLED=true HOME="$clean_home"', command)
        self.assertNotIn('AWS_SHARED_CREDENTIALS_FILE=/dev/null', command)
        self.assertIn('-u AWS_ACCESS_KEY_ID -u AWS_SECRET_ACCESS_KEY -u AWS_SESSION_TOKEN', command)
        self.assertIn(
            'arn:aws:sts::918870682888:assumed-role/SynergieSSMHybridManagedInstanceCore/mi-0dade13fd68d1b435',
            command,
        )
        self.assertLess(command.index('aws sts get-caller-identity'), command.index('RELEASE_JSON_B64='))
        self.assertIn('aws sts get-caller-identity --query Arn --output text)" = ' + '\\' + '\n', command)
        self.assertNotIn("{{", command)

    def test_prior_document_remains_unchanged(self):
        prior = (ROOT / "iam/roadsense-production-remote-v1.sh").read_bytes()
        self.assertEqual(hashlib.sha256(prior).hexdigest(),
                         "16993d841889abc9a4b09c7677e91f21679eee0f65267e901c11aab56adac201")
        document = json.loads((ROOT / "iam/roadsense-production-command-v1.json").read_text())
        command = document["mainSteps"][0]["inputs"]["runCommand"][0]
        encoded = re.search(r"printf '%s' '([A-Za-z0-9+/=]+)' \| base64 -d", command)
        self.assertEqual(base64.b64decode(encoded.group(1), validate=True), prior)

        v2 = (ROOT / "iam/roadsense-production-remote-v2.sh").read_bytes()
        self.assertEqual(hashlib.sha256(v2).hexdigest(), EXPECTED_SHA)
        v2_document = json.loads((ROOT / "iam/roadsense-production-command-v2.json").read_text())
        v2_command = v2_document["mainSteps"][0]["inputs"]["runCommand"][0]
        v2_encoded = re.search(r"printf '%s' '([A-Za-z0-9+/=]+)' \| base64 -d", v2_command)
        self.assertEqual(base64.b64decode(v2_encoded.group(1), validate=True), v2)

    def test_workflow_and_policy_use_only_fixed_document(self):
        workflow = (ROOT / ".github/workflows/roadsense-controlled-release.yml").read_text()
        policy = json.loads((ROOT / "iam/roadsense-deploy-policy.json").read_text())
        trust = json.loads((ROOT / "iam/roadsense-deploy-trust.json").read_text())
        self.assertIn("'8243d2a2308b43d61a256269b5a4de92430c0e790d1d9662198da96dbe6c23b1'", workflow)
        self.assertIn("--document-version 5", workflow)
        self.assertIn("--document-name RoadSense-GateD-Production-Command-v3", workflow)
        self.assertNotIn("AWS-RunShellScript", workflow)
        self.assertNotIn("AWS-RunShellScript", json.dumps(policy))
        send = next(item for item in policy["Statement"] if item["Sid"] == "SendCommandOnlyToRoadSenseManagedNode")
        self.assertEqual(set(send["Resource"]), {
            "arn:aws:ssm:ap-south-1:918870682888:document/RoadSense-GateD-Production-Command-v3",
            "arn:aws:ssm:ap-south-1:918870682888:managed-instance/mi-0dade13fd68d1b435",
        })
        claims = trust["Statement"][0]["Condition"]["StringEquals"]
        self.assertEqual(
            claims["token.actions.githubusercontent.com:job_workflow_ref"],
            "Synergie-ITCI/.github/.github/workflows/roadsense-controlled-release.yml@refs/tags/roadsense-gate-d-v16",
        )
        self.assertEqual(
            claims["token.actions.githubusercontent.com:sub"],
            "repo:Synergie-ITCI@209829096/roadsense-production-dashboard@1426678649:ref:refs/heads/main",
        )

    def test_pilot_host_secret_grant_is_exact_node_and_resources(self):
        policy = json.loads((ROOT / "iam/roadsense-pilot-host-secret-policy.json").read_text())
        (statement,) = policy["Statement"]
        self.assertEqual(statement["Effect"], "Allow")
        self.assertEqual(set(statement["Action"]), {"secretsmanager:GetSecretValue", "ssm:GetParameter"})
        self.assertEqual(set(statement["Resource"]), {
            "arn:aws:secretsmanager:ap-south-1:918870682888:secret:/synergie/roadsense/evaluation/openai-api-key-GfBGoT",
            "arn:aws:ssm:ap-south-1:918870682888:parameter/synergie/roadsense/pilot/admin-token",
        })
        self.assertEqual(statement["Condition"]["StringEquals"]["aws:userid"],
                         "AROA5L4HV5UECXEPEC3FY:mi-0dade13fd68d1b435")

    def test_identity_probe_is_separate_and_has_no_deploy_permissions(self):
        workflow = (ROOT / ".github/workflows/roadsense-controlled-release.yml").read_text()
        self.assertIn("&& !inputs.identity-probe", workflow)
        probe = workflow.split("\n  identity-probe:\n", 1)[1].split("\n  deploy:\n", 1)[0]
        self.assertIn("&& inputs.identity-probe", probe)
        self.assertIn("id-token: write", probe)
        self.assertIn("aws-actions/configure-aws-credentials@v4", probe)
        self.assertIn('"Effect":"Deny","Action":"*","Resource":"*"', probe)
        self.assertIn("aws sts get-caller-identity", probe)
        self.assertIn("grep -Eq 'AccessDenied|UnauthorizedOperation'", probe)
        self.assertNotIn("send-command", probe)
        self.assertNotIn("AWS-RunShellScript", probe)
        self.assertNotIn("approval-run-id:", probe)
        deploy = workflow.split("\n  deploy:\n", 1)[1]
        self.assertIn("needs: authorize", deploy)
        self.assertIn("if: needs.authorize.outputs.approved == 'true'", deploy)
        permissions = deploy.split("\n    permissions:\n", 1)[1].split("\n    steps:\n", 1)[0]
        self.assertIn("      deployments: read\n", permissions)
        self.assertNotIn("      deployments: write\n", permissions)

    def test_hybrid_bucket_grant_and_probe_are_read_only_and_node_bound(self):
        grant = json.loads((ROOT / "iam/roadsense-hybrid-image-read-statement.json").read_text())
        self.assertEqual(grant["Action"], "s3:GetObjectVersion")
        self.assertEqual(
            grant["Principal"]["AWS"],
            "arn:aws:iam::918870682888:role/SynergieSSMHybridManagedInstanceCore",
        )
        self.assertEqual(
            grant["Condition"]["StringEquals"]["aws:userid"],
            "AROA5L4HV5UECXEPEC3FY:mi-0dade13fd68d1b435",
        )
        self.assertEqual(
            grant["Resource"],
            "arn:aws:s3:::synergie-production-app-backups-918870682888-ap-south-1/"
            "applications/roadsense/images/*/roadsense-image.tar",
        )
        probe = json.loads((ROOT / "iam/roadsense-artifact-probe-v1.json").read_text())
        self.assertEqual(set(probe["parameters"]), {"ArchiveSha256", "ImageVersion"})
        self.assertEqual(probe["mainSteps"][0]["action"], "aws:runShellScript")
        (command,) = probe["mainSteps"][0]["inputs"]["runCommand"]
        self.assertIn("ROAD_SENSE_PROBE_UNRELATED_READ=DENIED", command)
        self.assertIn('test "$version" = "$SSM_ImageVersion"', command)
        self.assertNotIn("docker ", command)
        self.assertNotIn("put-object", command)
        self.assertNotIn("{{", command)

    def test_wrong_hybrid_identity_stops_before_release_script(self):
        document = json.loads(DOCUMENT.read_text())
        (command,) = document["mainSteps"][0]["inputs"]["runCommand"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            credentials = root / "credentials"
            credentials.write_text("[default]\naws_access_key_id=placeholder\naws_secret_access_key=placeholder\n")
            fake_aws = root / "aws"
            fake_aws.write_text("#!/bin/sh\nprintf '%s\\n' 'arn:aws:sts::918870682888:assumed-role/OtherRole/other-node'\n")
            fake_aws.chmod(0o700)
            fake_docker = root / "docker"
            fake_docker.write_text("#!/bin/sh\ntouch '" + str(root / "docker-ran") + "'\n")
            fake_docker.chmod(0o700)
            env = os.environ.copy()
            env.update({
                "PATH": f"{root}:{env['PATH']}",
                "AWS_SHARED_CREDENTIALS_FILE": str(credentials),
                "SSM_ReleaseJsonBase64": base64.b64encode(b"{}" ).decode(),
            })
            result = subprocess.run(["bash", "-c", command], env=env, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((root / "docker-ran").exists())

    def test_correct_hybrid_identity_invokes_only_the_fixed_remote_script(self):
        document = json.loads(DOCUMENT.read_text())
        (command,) = document["mainSteps"][0]["inputs"]["runCommand"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            credentials = root / "credentials"
            credentials.write_text("")
            fake_aws = root / "aws"
            fake_aws.write_text(
                "#!/bin/sh\n"
                "test \"$1 $2\" = 'sts get-caller-identity' || exit 2\n"
                "printf '%s\\n' 'arn:aws:sts::918870682888:assumed-role/"
                "SynergieSSMHybridManagedInstanceCore/mi-0dade13fd68d1b435'\n"
            )
            fake_aws.chmod(0o700)
            fake_bash = root / "bash"
            fake_bash.write_text(
                "#!/bin/sh\n"
                "sha256sum \"$1\" | cut -d' ' -f1 > \"$MOCK_REMOTE_SHA_FILE\"\n"
                "printf '%s' \"$RELEASE_JSON_B64\" > \"$MOCK_RELEASE_FILE\"\n"
            )
            fake_bash.chmod(0o700)
            release = base64.b64encode(b'{"release_id":"isolated","padding":"' + b"x" * 100 + b'"}').decode()
            env = os.environ.copy()
            env.update({
                "PATH": f"{root}:{env['PATH']}",
                "AWS_SHARED_CREDENTIALS_FILE": str(credentials),
                "SSM_ReleaseJsonBase64": release,
                "MOCK_REMOTE_SHA_FILE": str(root / "remote-sha"),
                "MOCK_RELEASE_FILE": str(root / "release"),
            })
            result = subprocess.run(["/bin/bash", "-c", command], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((root / "remote-sha").read_text().strip(), EXPECTED_SHA)
            self.assertEqual((root / "release").read_text(), release)


if __name__ == "__main__":
    unittest.main()
