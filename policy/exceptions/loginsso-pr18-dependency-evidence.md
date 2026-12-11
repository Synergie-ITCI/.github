# LoginSSO PR #18: time-limited dependency exception

**Status:** proposed. It takes effect only when this central policy change is approved and merged. The window is the policy maximum (120 days); the exception is not needed once the PHP/Laravel upgrade (in progress) is merged into `Development`, because the upgraded lockfile must pass the audit on its own.

## Decision

Saurabh chose option B on 11 Dec 2026 ("LoginSSO PR #18 — Executive Decisions", G1): a time-limited central policy exception for the existing Laravel 9 vulnerabilities, restricted to PR #18 merging into `Development` for development and staging validation.

## Scope

| Boundary | Value |
|---|---|
| Repository | `Synergie-ITCI/LoginSSO` |
| Pull request | #18 (`feature/admin-centre` → `Development`) |
| Exact head | `d5b0a709f00eda3237aee8cafba4b8ca9acbe2c2` |
| Dependency files | `composer.lock` and `composer.json` pinned by SHA-256. The PR does not change `composer.lock`; its `composer.json` change adds only the `test` script and reformats `keywords` (no `require` change) |
| Window | 2026-12-11T00:00:00+05:30 to 2027-04-10T00:00:00+05:30 (policy maximum, 120 days) |
| Production | Excluded. Not valid for `Main`, any other PR or any production deployment |

Any other repository, PR, base branch or head, a changed dependency file, an expired window, a new advisory, a new vulnerable file, or any Trivy secret finding keeps the Dependencies gate failing. This is not a permanent or repository-wide exception.

## Why the findings exist

The findings come from LoginSSO's existing `composer.lock`, which PR #18 does not change. Production runs PHP 8.0 and Laravel 9 on a Debian 11 image, all end of life. Composer finds no Laravel 9 release free of advisories. The fixes need Laravel 10.48.29 or later (some 12 or 13), and PHP 8.1 or later.

## Residual risk

The vulnerabilities stay present in the code merged into `Development`. Development and staging environments built from it carry them. Production is unchanged: it keeps running the current release until a separate Gate D, and Gate D requires the upgrade first (G3).

## Remediation

| Item | Value |
|---|---|
| Owner | Saurabh Verma, implemented with Claude |
| Work | Upgrade PHP to a supported version (8.2 or later), Laravel to a supported version, and the Debian 11 base image; resolve the critical advisories; rerun tests, SSO regression and the rehearsal |
| Deadline | Exception expiry, 2027-04-10 at the latest. The upgrade is in progress now (LoginSSO fast-track, release manager devops-63) |
| Gate | Required before any LoginSSO production Gate D |

## Recorded Composer advisories (92)

| Package | Advisory | CVE | Severity |
|---|---|---|---|
| `guzzlehttp/guzzle` | PKSA-3rbx-zm6m-g9fw | - | medium |
| `guzzlehttp/guzzle` | PKSA-3vmw-783p-b41f | - | low |
| `guzzlehttp/guzzle` | PKSA-93qv-9n9h-6k6p | CVE-2026-55767 | medium |
| `guzzlehttp/guzzle` | PKSA-bbs6-q5q9-f3t4 | CVE-2026-67353 | medium |
| `guzzlehttp/guzzle` | PKSA-bcdd-5xc7-gwfb | CVE-2026-59883 | medium |
| `guzzlehttp/guzzle` | PKSA-cnw1-2ytm-cgr8 | CVE-2026-69245 | medium |
| `guzzlehttp/guzzle` | PKSA-fy2t-3c5f-827y | CVE-2026-67354 | medium |
| `guzzlehttp/guzzle` | PKSA-gcrk-3vtt-1r14 | CVE-2026-69246 | high |
| `guzzlehttp/guzzle` | PKSA-k22t-f949-t9g6 | CVE-2026-55568 | medium |
| `guzzlehttp/guzzle` | PKSA-pwsk-hy21-4gby | CVE-2026-67339 | medium |
| `guzzlehttp/guzzle` | PKSA-qbjw-g7cw-56zd | - | low |
| `guzzlehttp/guzzle` | PKSA-qxvb-2bpp-dnk6 | CVE-2026-67355 | medium |
| `guzzlehttp/guzzle` | PKSA-ts7w-qjfc-3p2g | - | medium |
| `guzzlehttp/guzzle` | PKSA-w3q2-571g-f8mk | - | low |
| `guzzlehttp/psr7` | PKSA-7qs6-zvnz-h66r | CVE-2026-55766 | medium |
| `guzzlehttp/psr7` | PKSA-vznr-tgp9-fd7d | CVE-2026-59882 | medium |
| `laravel/framework` | PKSA-16fm-tg19-kz9f | CVE-2026-142644 | medium |
| `laravel/framework` | PKSA-273f-gxck-7gpy | CVE-2026-142612 | high |
| `laravel/framework` | PKSA-2jm5-zg8t-gmsk | CVE-2026-142635 | medium |
| `laravel/framework` | PKSA-3hwq-8887-7jyg | - | medium |
| `laravel/framework` | PKSA-3x2y-3rbt-8qtd | CVE-2026-142638 | medium |
| `laravel/framework` | PKSA-4wqj-2k6d-zyg3 | CVE-2026-142648 | medium |
| `laravel/framework` | PKSA-4zx3-v5y3-4kd2 | CVE-2026-142641 | medium |
| `laravel/framework` | PKSA-5dj2-fd25-jhbd | - | medium |
| `laravel/framework` | PKSA-6gnv-zb3x-x4nv | CVE-2026-142624 | medium |
| `laravel/framework` | PKSA-72qz-99bg-gc1h | - | medium |
| `laravel/framework` | PKSA-7567-ypy7-f3yn | CVE-2026-142610 | high |
| `laravel/framework` | PKSA-7fhc-d1t3-wccc | CVE-2026-142649 | medium |
| `laravel/framework` | PKSA-8qx3-n5y5-vvnd | CVE-2025-27515 | medium |
| `laravel/framework` | PKSA-8xww-thk8-8pd2 | - | medium |
| `laravel/framework` | PKSA-9k58-88tz-n56v | - | medium |
| `laravel/framework` | PKSA-b41t-wbzk-9q51 | CVE-2026-114509 | critical |
| `laravel/framework` | PKSA-c3qv-pyjx-rn63 | CVE-2026-142642 | medium |
| `laravel/framework` | PKSA-ckqv-7yzv-gvdp | CVE-2026-142636 | medium |
| `laravel/framework` | PKSA-d5tc-s1qs-h781 | CVE-2026-102279 | low |
| `laravel/framework` | PKSA-gzfy-jkc7-87gz | CVE-2026-142650 | medium |
| `laravel/framework` | PKSA-h3t8-9js4-fnmt | - | medium |
| `laravel/framework` | PKSA-m5cs-t1y6-qpcs | CVE-2026-48041 | medium |
| `laravel/framework` | PKSA-mdq4-51ck-6kdq | CVE-2026-48019 | high |
| `laravel/framework` | PKSA-nbbk-znnv-3y2b | CVE-2026-142611 | medium |
| `laravel/framework` | PKSA-nrwf-drgv-dtyn | CVE-2026-142643 | medium |
| `laravel/framework` | PKSA-qvhs-ry2j-51w5 | CVE-2026-142634 | medium |
| `laravel/framework` | PKSA-sgm8-1xcp-bj7c | CVE-2026-142622 | low |
| `laravel/framework` | PKSA-sr9t-nhyt-2gqs | CVE-2026-142637 | medium |
| `laravel/framework` | PKSA-t3j2-z489-s8s7 | - | medium |
| `laravel/framework` | PKSA-ttj4-387d-f4dg | CVE-2026-142645 | medium |
| `laravel/framework` | PKSA-wc5q-4dzj-9kcd | - | medium |
| `laravel/framework` | PKSA-xdzw-wz88-g4fr | - | medium |
| `laravel/framework` | PKSA-xggw-63vc-6cjz | CVE-2026-142625 | medium |
| `laravel/framework` | PKSA-yxbx-3c9s-cjt9 | CVE-2026-128083 | low |
| `laravel/framework` | PKSA-z7tc-rpn4-1cc2 | CVE-2026-142647 | medium |
| `laravel/framework` | PKSA-zqv1-wb2k-m778 | CVE-2026-142623 | medium |
| `laravel/framework` | PKSA-zz6c-99qn-3hnd | CVE-2026-142626 | low |
| `league/commonmark` | PKSA-1q6p-sqkj-8mmj | - | high |
| `league/commonmark` | PKSA-2bmm-q557-5vc9 | - | medium |
| `league/commonmark` | PKSA-5mzr-szzf-z6cn | - | medium |
| `league/commonmark` | PKSA-9q1p-3s19-bp1q | - | high |
| `league/commonmark` | PKSA-cqd6-fg4n-nxpf | - | high |
| `league/commonmark` | PKSA-kr3s-894t-g5w2 | - | high |
| `league/commonmark` | PKSA-m1cp-gj4q-vmzp | - | low |
| `league/commonmark` | PKSA-m4t9-vsgq-8khn | - | high |
| `league/commonmark` | PKSA-mc58-w91n-f5gv | - | high |
| `league/commonmark` | PKSA-nv44-1b4d-6gjg | - | high |
| `league/commonmark` | PKSA-r8hh-2rbv-9n38 | - | medium |
| `league/commonmark` | PKSA-scnn-p8mm-jbft | CVE-2026-71478 | medium |
| `league/commonmark` | PKSA-t21r-vtr5-3mdz | CVE-2026-71488 | high |
| `league/commonmark` | PKSA-zyf5-hrxv-hrd7 | CVE-2026-86428 | high |
| `league/flysystem` | PKSA-w9tt-7782-78jx | CVE-2026-102601 | low |
| `nesbot/carbon` | PKSA-4m8w-st5d-6d84 | CVE-2026-140253 | medium |
| `nesbot/carbon` | PKSA-f7y1-63y2-26n7 | CVE-2026-141398 | medium |
| `symfony/http-foundation` | PKSA-24ph-xkrh-y79j | CVE-2026-118514 | medium |
| `symfony/http-foundation` | PKSA-365x-2zjk-pt47 | CVE-2025-64500 | high |
| `symfony/http-foundation` | PKSA-7b9s-mkdg-qfhs | CVE-2026-133748 | medium |
| `symfony/http-foundation` | PKSA-b35n-565h-rs4q | CVE-2024-50345 | low |
| `symfony/http-foundation` | PKSA-qgp8-6q73-5w6n | CVE-2026-135802 | medium |
| `symfony/http-foundation` | PKSA-xmwy-rmx5-m7h4 | CVE-2026-108082 | high |
| `symfony/http-kernel` | PKSA-3gxv-7xhq-mgmz | CVE-2026-123339 | low |
| `symfony/http-kernel` | PKSA-k1tg-4k6j-w4xf | CVE-2026-133743 | high |
| `symfony/mailer` | PKSA-28rh-rzzn-djk4 | CVE-2026-45068 | medium |
| `symfony/mime` | PKSA-2n2k-66v2-bwg3 | CVE-2026-45067 | high |
| `symfony/mime` | PKSA-wtxr-p26d-nn42 | CVE-2026-45070 | medium |
| `symfony/process` | PKSA-wws7-mr54-jsny | CVE-2024-51736 | high |
| `symfony/routing` | PKSA-2vy6-qchn-f13r | CVE-2026-133754 | medium |
| `symfony/routing` | PKSA-bf7t-jnpz-492k | CVE-2026-48784 | medium |
| `symfony/routing` | PKSA-pbtx-4qgh-mmkh | CVE-2026-133746 | medium |
| `symfony/routing` | PKSA-y8c5-1b7f-r1gj | CVE-2026-118516 | medium |
| `symfony/routing` | PKSA-yc7t-91v9-99xs | CVE-2026-45065 | medium |
| `symfony/yaml` | PKSA-b14r-zh1d-vdrc | CVE-2026-45133 | low |
| `symfony/yaml` | PKSA-ft77-7h5f-p3r6 | CVE-2026-45305 | low |
| `symfony/yaml` | PKSA-nktx-f1n1-b4yd | CVE-2026-123792 | high |
| `symfony/yaml` | PKSA-v5yj-8nmz-sk2q | CVE-2026-45304 | low |
| `symfony/yaml` | PKSA-xz3r-9gp4-4m1z | CVE-2026-109413 | high |

## Recorded Trivy findings (30)

| File | Package | Installed | Finding | Severity | Fixed in |
|---|---|---|---|---|---|
| `composer.lock` | `guzzlehttp/guzzle` | 7.11.0 | CVE-2026-69246 | HIGH | 7.15.2, 8.0.1 |
| `composer.lock` | `laravel/framework` | v9.52.21 | CVE-2025-27515 | CRITICAL | 10.48.29, 11.44.1, 12.1.1 |
| `composer.lock` | `laravel/framework` | v9.52.21 | CVE-2026-114509 | CRITICAL | 10.50.4, 11.56.1, 12.68.0, 13.27.0 |
| `composer.lock` | `laravel/framework` | v9.52.21 | CVE-2026-142610 | HIGH | 12.74.0, 13.44.1 |
| `composer.lock` | `laravel/framework` | v9.52.21 | CVE-2026-142612 | HIGH | 12.74.0, 13.38.0 |
| `composer.lock` | `laravel/framework` | v9.52.21 | GHSA-5vg9-5847-vvmq | HIGH | 13.10.0, 12.60.0 |
| `composer.lock` | `league/commonmark` | 2.8.2 | CVE-2026-71488 | HIGH | 2.9.0 |
| `composer.lock` | `league/commonmark` | 2.8.2 | GHSA-3q6v-r5mr-hxv8 | HIGH | 2.10.2 |
| `composer.lock` | `league/commonmark` | 2.8.2 | GHSA-8rr7-cvq3-gmfh | HIGH | 2.10.0 |
| `composer.lock` | `league/commonmark` | 2.8.2 | GHSA-f8fg-pg57-v4j8 | HIGH | 2.9.1 |
| `composer.lock` | `league/commonmark` | 2.8.2 | GHSA-g2gp-3wwq-f4ph | HIGH | 2.9.0 |
| `composer.lock` | `league/commonmark` | 2.8.2 | GHSA-j8pm-gj4c-rq4x | HIGH | 2.9.1 |
| `composer.lock` | `league/commonmark` | 2.8.2 | GHSA-jfm3-95jq-q3rf | HIGH | 2.9.0 |
| `composer.lock` | `league/commonmark` | 2.8.2 | GHSA-jjv6-8j6v-6j52 | HIGH | 2.9.1 |
| `composer.lock` | `league/commonmark` | 2.8.2 | GHSA-mh25-x5hq-wrqp | HIGH | 2.9.0 |
| `composer.lock` | `symfony/http-foundation` | v6.0.20 | CVE-2025-64500 | HIGH | 5.1.0, 5.3.0, 6.3.0, 7.2.0, 7.3.0, 7.3.7, 4.0.0, 5.0.0, 5.4.0, 3.0.0, 5.4.50, 6.1.0, 6.4.0, 5.2.0, 6.2.0, 6.4.29, 7.1.0 |
| `composer.lock` | `symfony/http-foundation` | v6.0.20 | CVE-2026-108082 | HIGH | 6.1.0, 6.3.0, 7.2.0, 7.3.0, 7.4.0, 7.4.19, 8.1.0, 6.2.0, 6.4.0, 6.4.46, 7.1.0, 8.1.7, 5.4.54 |
| `composer.lock` | `symfony/mailer` | v6.0.19 | CVE-2026-45068 | HIGH | 5.2.0, 5.4.0, 5.4.52, 6.4.0, 6.4.40, 7.2.0, 3.0.0, 6.1.0, 6.3.0, 7.4.0, 8.0.12, 5.1.0, 5.3.0, 4.0.0, 6.2.0, 7.3.0, 7.4.12, 7.1.0, 5.0.0 |
| `composer.lock` | `symfony/mime` | v6.0.19 | CVE-2026-45067 | HIGH | 3.0.0, 5.0.0, 5.3.0, 8.0.12, 5.4.0, 5.4.52, 6.4.0, 7.2.0, 7.3.0, 4.0.0, 6.1.0, 6.2.0, 7.1.0, 7.4.0, 5.1.0, 5.2.0, 6.3.0, 6.4.40, 7.4.12 |
| `composer.lock` | `symfony/process` | v6.0.19 | CVE-2024-51736 | CRITICAL | 5.2.0, 6.1.0, 7.1.0, 3.0.0, 5.0.0, 5.1.0, 5.4.0, 5.4.46, 6.3.0, 4.0.0, 5.3.0, 6.4.14, 6.2.0, 6.4.0, 7.1.7 |
| `vendor/mockery/mockery/docs/requirements.txt` | `certifi` | 2024.2.2 | CVE-2026-144304 | CRITICAL | 2026.10.18 |
| `vendor/mockery/mockery/docs/requirements.txt` | `setuptools` | 69.2.0 | CVE-2024-6345 | HIGH | 70.0.0 |
| `vendor/mockery/mockery/docs/requirements.txt` | `setuptools` | 69.2.0 | CVE-2025-47273 | HIGH | 78.1.1 |
| `vendor/mockery/mockery/docs/requirements.txt` | `urllib3` | 2.2.1 | CVE-2025-66418 | HIGH | 2.6.0 |
| `vendor/mockery/mockery/docs/requirements.txt` | `urllib3` | 2.2.1 | CVE-2025-66471 | HIGH | 2.6.0 |
| `vendor/mockery/mockery/docs/requirements.txt` | `urllib3` | 2.2.1 | CVE-2026-21441 | HIGH | 2.6.3 |
| `vendor/mockery/mockery/docs/requirements.txt` | `urllib3` | 2.2.1 | CVE-2026-44431 | HIGH | 2.7.0 |
| `vendor/mockery/mockery/docs/requirements.txt` | `urllib3` | 2.2.1 | CVE-2026-97687 | HIGH | 2.8.0 |
| `vendor/mockery/mockery/docs/requirements.txt` | `urllib3` | 2.2.1 | CVE-2026-97689 | HIGH | 2.8.0 |
| `vendor/mockery/mockery/docs/requirements.txt` | `wheel` | 0.43.0 | CVE-2026-24049 | HIGH | 0.46.2 |

The two `vendor/mockery/mockery/docs/requirements.txt` findings are Python packages listed for building Mockery's documentation. They are not installed or run by LoginSSO.
