# Shared local release helper

`tools/relctl.py` is the maintained source for the advisory helper used by
Codex and Claude on Saurabh's Mac. It reads GitHub and writes only its own local
ledger and approval-text files. Central policy, GitHub checks, signed production
authorization and the executing workflow remain authoritative.

The existing agent instructions point to `~/synergie-release/README.md`. Keep
that local folder and its `state/` directory. To update the helper from a reviewed
central checkout, compare the installed file first, then copy only the script:

```bash
cmp -s tools/relctl.py ~/synergie-release/relctl.py || \
  diff -u ~/synergie-release/relctl.py tools/relctl.py
cp tools/relctl.py ~/synergie-release/relctl.py
python3 -m unittest discover -s tests -p test_relctl.py -q
python3 ~/synergie-release/relctl.py --help
```

Do not copy `state/`, local receipts, credentials or private configuration into
this repository. Do not execute the source file from the central checkout: its
local state paths are relative to its file location. The copy does not approve,
merge or deploy anything. Normal central framework releases do not update the
installed local file; each local update remains an explicit reviewed copy.
