# Synergie shared engineering skills — Stage 1

These are Synergie-authored adaptations, not installed upstream plugins. The source references are pinned for review; no upstream code, installer, hooks, telemetry, or update process runs at skill invocation.

| Skill | Upstream idea and pinned source |
|---|---|
| `synergie-handoff` | Matt Pocock, `handoff`, [`26fa27ad68141638ee4bc87a99b37dbca79a13da`](https://github.com/mattpocock/skills/blob/26fa27ad68141638ee4bc87a99b37dbca79a13da/skills/productivity/handoff/SKILL.md) |
| `synergie-blast-radius` | pstack, `blast-radius`, [`69cc6836c79e0fe9ec02748f638d76b2caf0f554`](https://github.com/cursor/plugins/blob/69cc6836c79e0fe9ec02748f638d76b2caf0f554/pstack/skills/blast-radius/SKILL.md) |
| `synergie-correct-recurring-mistakes` | pstack, `correct`, [`69cc6836c79e0fe9ec02748f638d76b2caf0f554`](https://github.com/cursor/plugins/blob/69cc6836c79e0fe9ec02748f638d76b2caf0f554/pstack/skills/correct/SKILL.md) |

Each skill is a plain `SKILL.md` loaded on demand from this directory. Local Claude Code and Codex skill entries should point to the same reviewed directory at one exact commit. Repository and central governance remain authoritative. Remove those local entries to stop discovery; revert the repository commit to remove the shared content.
