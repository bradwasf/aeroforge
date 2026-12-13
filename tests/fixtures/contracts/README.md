# Contract schema snapshots

`airfoil_definition-1.snapshot.schema.json` is a byte-for-byte copy of
`docs/contracts/schemas/airfoil_definition-1.schema.json` from `origin/feat/airfoil-families`
(last changed in commit 86dd43b; sha256 64ea5d3b…a625 at that commit; its top-level
`description` text was later aligned with the live schema), taken on 2026-12-10 so that the
airfoil importer (T22-06) can be tested against the contract before that branch merges.
`tests/test_airfoil_import.py` validates against this snapshot and, once the live schema
exists in `docs/contracts/schemas/`, against the live file as well. Delete the snapshot
after the merge.
