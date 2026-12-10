# Recovery and rollback

Updates never delete user data. Before any data migration the app makes a backup, verifies the
migration, and restores the backup if a step fails (`docs/design/desktop-updater.md` §3.7).

## Where the data is

| | macOS | Windows | Linux |
|---|---|---|---|
| app data (settings, home, backups, logs) | `~/Library/Application Support/org.aeroforge.desktop/` | `%APPDATA%\org.aeroforge.desktop\` | `~/.local/share/org.aeroforge.desktop/` |
| app (per-user install) | `/Applications/AeroForge.app` or wherever it was dragged | `%LOCALAPPDATA%\AeroForge\` | the AppImage file, or `/usr/bin` for `.deb`/`.rpm` |

Inside the app data directory: `desktop-settings.json`, `home/` (projects; `datastore.json` holds
its `data_version`), `backups/desktop-settings/` and `backups/home/`, `logs/`.
**Uninstalling removes only the app** (Windows: the uninstaller's "delete application data" box is
unchecked by default; leave it unchecked).

## Go back to the previous app version

1. Download the previous version's installer from GitHub Releases and check it against that
   release's `SHA256SUMS`.
2. Install it: macOS — replace `AeroForge.app`; Windows — uninstall, then run the older
   `-setup.exe` (an installer does not downgrade in place); Linux — use the older AppImage or
   package.
3. Start it. If the newer version had migrated your data, the older version **does not touch it**:
   it detects the newer format (downgrade guard) and
   - desktop settings: starts with defaults in memory, read-only, and offers the backup;
   - projects (home): does not start the service and says so.
4. Restore the pre-migration backup (next section), then restart.

Work done in the newer version after the migration is not in the backup. Keep a copy of the newer
data (copy the whole app data directory) before restoring if you may want to return to it.

## Restore pre-migration data

**In the app**: Updates window → "Data backups" → choose the backup (named
`<UTC time>-<from>-to-<to>-<app version>`) → Restore → restart AeroForge.

**From the command line** (works with any AeroForge Python, including the bundled runtime; quit
the app first so its service is not running):

```
# macOS example; the runtime is inside the app
PY=/Applications/AeroForge.app/Contents/Resources/runtime/bin/python3
DATA=~/Library/Application\ Support/org.aeroforge.desktop
"$PY" -I -m aeroforge.project.datastore backups --backups "$DATA/backups/home"
"$PY" -I -m aeroforge.project.datastore restore --home "$DATA/home" \
      --backups "$DATA/backups/home" --backup <name>
"$PY" -I -m aeroforge.project.datastore status --home "$DATA/home"
```

Windows: `%LOCALAPPDATA%\AeroForge\runtime\python.exe` and `%APPDATA%\org.aeroforge.desktop\`.
Desktop settings backups are plain copies: copy `backups/desktop-settings/<name>/desktop-settings.json`
over `desktop-settings.json`.

Each backup holds a `manifest.json` with the SHA-256 of every file; `restore` verifies them.
Revisions and results under `home/projects/*/revisions` and `*/results` are immutable and
content-addressed, so they are never part of a migration and never need restoring.

## A failed migration

Nothing to do: the app restores the backup itself, verifies it byte for byte, starts with the
previous data and shows the error. Report the error (and the log in `logs/`) as an issue.
