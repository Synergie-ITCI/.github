#!/usr/bin/env python3
"""Read-only staleness check for a repository's AGENTS.md / CLAUDE.md (local use, no service).

Fails (exit 1) when: CLAUDE.md does not import AGENTS.md; AGENTS.md lacks the central standard reference or
the 'grants no approval' statement; a backticked repo path it names does not exist; the file exceeds MAX_LINES.
Usage: scripts/check_agent_context.py REPO_DIR
       scripts/check_agent_context.py --org ORG   (read-only coverage and drift report via gh)
"""
import base64
import json
import re
import subprocess
import sys
from pathlib import Path

MAX_LINES = 60
CODEX_LIMIT = 32 * 1024  # Codex truncates combined AGENTS.md beyond this by default
BEGIN, END = "<!-- BEGIN synergie-standard (managed) -->", "<!-- END synergie-standard -->"
CANONICAL = Path(__file__).resolve().parents[1] / "examples" / "agents-standard-block.md"
PATH_RE = re.compile(r"`([A-Za-z0-9_./-]+\.(?:md|json|ya?ml|py|php|xml|js|ts|sql)|[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]*)`")
# commands/branches/domains that look like paths but are not repository files
IGNORE = {"development", "staging", "main", "feature/development", "docs/**", "AGENTS.md/CLAUDE.md",
          "docs/engineering-operating-standard.md"}  # the latter lives in the central repo


def block_state(text):
    """missing, stale (differs from the canonical block) or current."""
    if BEGIN not in text or END not in text:
        return "missing"
    found = BEGIN + text.split(BEGIN, 1)[1].split(END, 1)[0] + END
    return "current" if found == CANONICAL.read_text().strip() else "stale"


def imports_agents(text):
    """True when CLAUDE.md really imports AGENTS.md; a mention inside a code span or block does not."""
    prose = re.sub(r"```.*?```|`[^`\n]*`", "", text, flags=re.S)
    return re.search(r"(?<!\S)@(?:\./)?AGENTS\.md(?![\w/-])", prose) is not None


def check(repo):
    root = Path(repo)
    problems = []
    agents, claude = root / "AGENTS.md", root / "CLAUDE.md"
    if not agents.exists():
        return ["AGENTS.md missing"]
    text = agents.read_text()
    flat = " ".join(text.split())
    lines = text.count("\n") + 1
    if lines > MAX_LINES:
        problems.append(f"AGENTS.md has {lines} lines (> {MAX_LINES}); keep it concise")
    if "engineering-operating-standard.md" not in flat:
        problems.append("AGENTS.md does not reference the central operating standard")
    if "grants no approval" not in flat:
        problems.append("AGENTS.md lacks the 'grants no approval' statement")
    state = block_state(text)
    if state != "current":
        problems.append(f"managed standard block is {state}")
    if not claude.exists() or not imports_agents(claude.read_text()):
        problems.append("CLAUDE.md missing or does not import @AGENTS.md")
    for m in sorted(set(PATH_RE.findall(text))):
        if m in IGNORE or m.startswith(("npm ", "php ", "python", "composer", "git ")) or "*" in m:
            continue
        if m.startswith("Synergie-ITCI/") or m.endswith(".github") or "://" in m:
            continue
        if not any((root / m).exists() for m in (m, m.rstrip("/"))):
            # allow paths relative to a documented subdirectory (e.g. road_safety_explorer_app/)
            if not list(root.glob(f"**/{m}")):
                problems.append(f"referenced path not found: {m}")
    return problems


def gh_api(path, paginate=False):
    cmd = ["gh", "api", path] + (["--paginate", "--slurp"] if paginate else [])
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        if "HTTP 404" in proc.stderr:
            return None
        raise RuntimeError(f"cannot read {path}: {proc.stderr.strip()[:200]}")
    data = json.loads(proc.stdout)
    return [item for page in data for item in page] if paginate else data


def file_text(org, name, path, ref):
    data = gh_api(f"repos/{org}/{name}/contents/{path}?ref={ref}")
    return None if data is None else base64.b64decode(data["content"]).decode("utf-8", "replace")


def branch_state(org, name, ref):
    """Static file state on one branch, per agent. It does not show that any session loaded the files."""
    agents = file_text(org, name, "AGENTS.md", ref)
    claude = file_text(org, name, "CLAUDE.md", ref)
    override = file_text(org, name, "AGENTS.override.md", ref)

    codex = []
    if override is not None and override.strip():  # Codex reads this instead of AGENTS.md
        codex.append("override")
    if agents is None:
        codex.append("agents-missing")
    else:
        if block_state(agents) != "current":
            codex.append(f"block-{block_state(agents)}")
        if len(agents.encode()) > CODEX_LIMIT:
            codex.append("over-limit")

    claude_state = []
    if claude is None:
        claude_state.append("claude-md-missing")
    elif not imports_agents(claude):  # CLAUDE.md is present, so it stands in place of AGENTS.md
        claude_state.append("no-import")
    if agents is None:
        claude_state.append("agents-missing")
    elif block_state(agents) != "current":
        claude_state.append(f"block-{block_state(agents)}")

    return {"codex": "+".join(codex) or "current", "claude": "+".join(claude_state) or "current"}


def coverage(org):
    """Print one line per repository: Codex and Claude file state on the default and integration branches."""
    repos = gh_api(f"orgs/{org}/repos?per_page=100&type=all", paginate=True)
    uncovered = {"codex": 0, "claude": 0}
    either = 0
    for repo in sorted(repos, key=lambda r: r["name"].lower()):
        if repo["archived"]:
            continue
        name, default = repo["name"], repo["default_branch"]
        branches = {b["name"] for b in gh_api(f"repos/{org}/{name}/branches?per_page=100", paginate=True)}
        refs = [b for b in dict.fromkeys([default, "development", "staging"]) if b in branches]
        states = {ref: branch_state(org, name, ref) for ref in refs}
        gaps = [agent for agent in uncovered if states.get(default, {}).get(agent) != "current"]
        for agent in gaps:
            uncovered[agent] += 1
        either += bool(gaps)
        print(name, " ".join(f"{ref}=codex:{s['codex']},claude:{s['claude']}" for ref, s in states.items()) or "empty")
    print(f"default branch not current: {either} (codex {uncovered['codex']}, claude {uncovered['claude']})")
    print("static files only: hosted fetch, loaded revision, precedence and running sessions are not checked")
    return 1 if either else 0


if __name__ == "__main__":
    if sys.argv[1] == "--org":
        sys.exit(coverage(sys.argv[2]))
    out = check(sys.argv[1])
    for p in out:
        print("FAIL", p)
    print("OK" if not out else f"{len(out)} problem(s)")
    sys.exit(1 if out else 0)
