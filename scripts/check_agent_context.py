#!/usr/bin/env python3
"""Read-only staleness check for a repository's AGENTS.md / CLAUDE.md (local use, no service).

Fails (exit 1) when: CLAUDE.md does not import AGENTS.md; AGENTS.md lacks the central standard reference or
the 'grants no approval' statement; a backticked repo path it names does not exist; the file exceeds MAX_LINES.
Usage: scripts/check_agent_context.py REPO_DIR
"""
import re
import sys
from pathlib import Path

MAX_LINES = 60
PATH_RE = re.compile(r"`([A-Za-z0-9_./-]+\.(?:md|json|ya?ml|py|php|xml|js|ts|sql)|[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]*)`")
# commands/branches/domains that look like paths but are not repository files
IGNORE = {"development", "staging", "main", "feature/development", "docs/**", "AGENTS.md/CLAUDE.md",
          "docs/engineering-operating-standard.md"}  # the latter lives in the central repo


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
    if not claude.exists() or "@AGENTS.md" not in claude.read_text():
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


if __name__ == "__main__":
    out = check(sys.argv[1])
    for p in out:
        print("FAIL", p)
    print("OK" if not out else f"{len(out)} problem(s)")
    sys.exit(1 if out else 0)
