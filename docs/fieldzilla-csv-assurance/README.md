# FieldZilla CSV migration evidence: retained local PostgreSQL proof

This is **local PostgreSQL evidence, not an R2 rehearsal** and not production
authorization. The exact source and runtime manifests were supplied from the
FZ-03 Mac evidence directory and copied byte for byte into this review. Their
SHA-256 values are `7ccac7de31528ca025db3ac554a37f14280463df44cc2f94ec5d3c2b9b00b9c5`
and `30c07f3d8d459f88e0634eeae3e6c81a0eb0fd0ecc0d68fac6ceaa105f43b428`.
The 29 source entries match the retained `r2-v44-linux-ci-proof-20270101`
directory; the 17 runtime entries match the retained focused-run directory.

The focused run `20270101T164115Z-63200-a81d86` used PostgreSQL 16.16,
asyncpg 0.32.0, Alembic 1.20.0 and SQLAlchemy 2.1.4. Its runtime manifest
binds migration 0114 to SHA-256
`2f9c1e0812c65700f206661638a9c3518acb3eecf86394cfb0af64e99d72df51`.
The recorded short-block result has 10 lock attempts and 9 NOWAIT refusals,
then applies the migration. Across the measured window, 48 reads and 24
inserts had no errors, timeouts or outliers; maximum latency was 23.168 ms.
The synthetic smoke checks accepted the new dataset, refused a wrong actor and
update/delete attempts, and cleaned up. The run reported cleanup success.
Earlier failed and inconclusive runs remain retained; this focused result does
not erase them.

The executed Mac `contention_proof.py` differs from the Linux source manifest
in PostgreSQL binary path, locale and local socket path. The database and
wrapper outputs are measured in the runtime evidence. A reviewer must inspect
that adaptation and the retained original files; these aggregate statements
alone do not certify equivalence.

The FZ-03 handoff reports an independent narrow source/evidence PASS (reviewer
message 131, 2027-01-01 18:08 UTC). That message's authoritative review record
has not been independently retrieved in this checkout. The central policy row
remains empty. R2 stays mandatory until an exact, independently approved
equivalent-evidence row closes the remaining image continuity, staging,
recovery, tenant-isolation and audit risks. A local PostgreSQL PASS by itself
cannot set any of those checks to true.
