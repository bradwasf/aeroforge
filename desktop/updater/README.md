# desktop/updater

`pubkey.txt` in this directory is the **production updater public key** (minisign/Tauri format,
the content of the `.pub` file from `tauri signer generate`). It is committed by the maintainer
only (`docs/release/key-management.md`). It is deliberately **absent** until then, so every
release build fails with a clear message instead of shipping without a usable key.

`desktop/src-tauri/build.rs` reads it for release builds and refuses a missing, empty,
placeholder, malformed, wrong-algorithm, test-marked or published example key. Test builds
(`--features throwaway-test-key`) never read this file: they take a throwaway key from
`AEROFORGE_TEST_UPDATER_PUBKEY` (`desktop/scripts/testkeys.py`).

Nothing else belongs here. Never put a private key in this repository.
