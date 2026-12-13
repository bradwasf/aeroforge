# Settings

**Goal:** no user ever has to edit a file. Every setting a user may want to change is in
Settings, split into **Basic** (what most users touch) and **Advanced**. The same settings, with
the same checks, are available to scripts (`GET/PUT /api/settings`) and on the command line
(`aeroforge settings get|set|reset`).

This document describes the backend: the registry, the authority model, storage and
migration. The web Settings screen renders from the registry
([modules/web.md](../modules/web.md#settings)).

## 1. One registry

`aeroforge.service.settings_schema` lists every setting once, as a `SettingField`:

| Attribute | Meaning |
|---|---|
| `key` | the address used everywhere, e.g. `agent.max_cases_per_run` |
| `section`, `level` | screen grouping, and `basic` or `advanced` placement |
| `label`, `help` | plain language; no file names |
| `type` | `int`, `float`, `bool`, `enum`, `string`, `path`, `path_list`, `string_list`, `project_list`, `duration` (seconds), `bytes`, `secret`, `unit_map` |
| `unit` | SI unit of the stored value (`s`, `B`); the screen converts for display |
| bounds, `default` | **read from the pydantic model** that loads the section, never repeated |
| `nullable`, `null_label` | whether "empty" is allowed, and what it means ("No limit", "Automatic") |
| `apply` | `live`, `next_chat`, `mcp_reconnect` or `restart` |
| `restart_required`, `human_only` | every field is human-only; none needs a restart today |
| `guard` | `human`, or `agent_limit` for fields that bound what AI agents may do |

`GET /api/settings` sends the registry with the values, so the screen, the CLI and scripts need
no list of their own. A test checks that every key is unique, maps to a storage location, has
the model's defaults and bounds, and has help text without file names.

### What is where

**Basic**
- *Appearance*: theme, display units.
- *Assistant*: AI provider (or Automatic), the default mode of new chats, and per provider:
  use it, model, effort.
- *Performance*: analyses that may run at the same time.

**Advanced**
- *Run limits*: the memory budget of one run (64 MiB to 4 EiB, or no limit), and time, CPU time and memory per analysis node.
  With a budget, every node runs in its own process with a hard cap of budget ÷ the analyses that
  may run at the same time; overriding a run's limits never lifts it. The budget must be at
  least `max_workers` bytes, the engine's rule; the 64 MiB floor already implies it for every
  allowed worker count, so a later worker-count change (the setting or `--workers`) never leaves
  a budget the engine refuses, and the model checks the rule itself as well.
- *AI agent limits*: experiment cases, optimisation evaluations and analysis nodes per run;
  runs in progress at once; study definitions per project; folders agents may import from.
- *Assistant chat limits*: tool calls, active time, runs and longest wait per chat.
- *External AI clients (MCP)*: permission level, analyses they may run, projects they may see,
  longest wait.
- *Assistant providers*: program location of each agent CLI.
- *Custom endpoint*: server URL, model, API key, timeout, temperature, and, for managed
  installations, a process variable to read the key from instead.
- *Imports*: largest upload, largest mesh (triangles, vertices), CAD read timeout.
- *Components*: whether the component manager checks its sources for newer versions, whether
  the official source is used (its address shown read-only), and other https sources. Below
  them, read-only: the component store and the external tools registered. Installing, updating
  and removing components stays in *Updates & Data*; About lists the solvers this service can
  use.

**Not settings, and why.** The data folder (`--home`) chooses *which* settings apply, so it
cannot live inside them. Likewise the component store's location (`--root`, or the packaging
variable the desktop and tests set) chooses which component settings apply; it is shown in
About. The trust root override of the component manager exists for tests and local builds only.
Registering an external tool runs it once to check its version and is confirmed on a terminal,
so it stays an action (`aeroforge components register-external`), listed read-only in Settings. The listening address is always loopback (a security invariant). The
port, UI origins, state directory and supervision flags are launch parameters of the process
that serves the page. The desktop app chooses its port by itself (47610 when it is free, else a
free loopback port) and About shows the port in use, so nobody ever edits a port; a fixed-port
preference is not offered, because nothing that the user runs needs to know the port in advance. The desktop app's update channel and automatic checks stay in its own
*Updates & Data* window, which the web page cannot reach by design. Settings of the pre-run
resource estimate are not listed.

### Import ceilings

The import limits have fixed ceilings, the same on every machine (they do not depend on the
hardware AeroForge detects):

| Setting | Default | Range | Why the ceiling |
|---|---|---|---|
| Largest upload | 64 MiB | 1 MiB – 1 GiB | the largest file any importer reads |
| Largest mesh (triangles) | 1.5 M | 1 000 – 8 M | one import may use at most half of the minimum supported machine's 8 GB; measured end-to-end cost 289–486 B per triangle (geometry validation report), documented as 0.3–0.5 KB, so 4 GB / 0.5 KB = 8 M |
| Largest mesh (vertices) | 20 M | 1 000 – 24 M | three per triangle at the triangle ceiling (a triangle soup) |
| CAD read timeout | 600 s | 10 s – 1 h | no single file read should outlast an analysis node's default ceiling |

The derivation, with its sources, is in `aeroforge.service.settings`.

`aeroforge import` reads the same limits from the home's Settings (`import_limits` builds them
for the service and the command); its `--max-triangles`, `--max-vertices` and `--cad-timeout`
flags may only lower them, and a larger value is refused with a pointer to Settings.

## 2. Authority

**Only a person can change a setting.** Every write goes through
`AeroForgeService.apply_settings(..., by=HumanSession)`, which calls the same human-only check
as approvals: an agent principal is refused, and so is any call made inside an AI-agent context.

What an agent might try, and why it fails:

| Route | Why it cannot change a setting |
|---|---|
| An agent tool (MCP or the built-in assistant) | the agent gateway has no settings tool; a test calls every tool at the most permissive tier and checks that the settings file, the secret store and the component sources are byte-identical afterwards |
| `aeroforge-mcp` itself | the process enters AI-agent context before it opens the service, so no human session can be created in it |
| The CLI, run by an agent | agent CLIs run with `AEROFORGE_AGENT_CONTEXT=1`, inherited by their children: `aeroforge settings set` cannot create a human session there and exits with `permission_denied` |
| The assistant's own settings route | `Assistant.update_settings` and the consent routes require a human session themselves, not only through the HTTP route |
| The `aeroforge-mcp` flags in the MCP client's configuration (for example `--tier agent` written into a project's `.mcp.json`) | `--tier`, `--allow-run` and `--import-root` are **tighten-only**: the tier is the lower of the flag and Settings; only allow-list patterns that are also in Settings and only import folders inside a folder approved in Settings are kept, as resolved directories (never the link). Each ignored value is reported on stderr. This covers those flags only; see *Residual risk* for the rest of that configuration |
| Import folders | every file an agent imports is judged on its open descriptor (the operating system reports which file is open) against the project folder and the folders approved in Settings, and read from that descriptor, so a narrower `--import-root` or a link swapped in at any time never returns an outside file; without a descriptor path, agents' path imports are refused. Approved folders may not be nested, and their parent folders must not be writable by agents (see *Residual risk*). The import guard refuses the AeroForge home (where the settings file lives) and the state directories (the one the service uses and the one the environment names: token, saved key), even when an approved folder contains them, and every link to those files; imports only read |

**Raising an AI agent limit needs a confirmation.** A change that loosens an `agent_limit`
field (a larger number, `null` for "no limit", a higher permission level, a pattern or folder
that was not allowed, more projects, agent mode for new chats) is refused with
`confirmation_required` unless the request says `confirm_loosen` (the CLI's `--yes`, or a
question on a terminal). The refusal lists each change and its consequence. Lowering never needs
a confirmation. Every change to such a field is appended to `<home>/settings-audit.jsonl`
(time, who, old and new values, whether it loosened, whether it was confirmed).

**Residual risk.** None of this is a boundary against a program running as the same OS user: it
can read the API token and call the API with the confirmation flag, or write the settings file
directly. The confirmation stops accidents and the audit log records what went through
AeroForge. The MCP client's configuration is in the same position: an agent that can edit it
can change `--home`, the environment (`AEROFORGE_HOME`) or the command itself, and so run any
program as the user, which no check inside AeroForge can prevent. Likewise, an agent that can
write the parent of an approved import folder can replace that folder with a link, so approved
folders must sit below folders only the user writes. Users should keep MCP client
configuration out of folders agents can write (the client's per-user configuration rather than
a project file in an agent's working folder) and run agents under a separate OS user for real
separation (SECURITY.md).

**Fail closed for agents, fail soft for people.** A section that cannot be read never stops the
app: its defaults are used and `GET /api/settings` reports it in `errors` with its effect.
Settings shows it with the offending fields and offers two repairs: keep the valid fields
(`repair`: only the keys that do not validate are dropped) or reset the section. Either one
lets agents run again under the section's limits, so, as for any write over an invalid
section, every AI agent limit in it needs the same confirmation as raising it. Either keeps the old bytes as an `invalid-*` copy.
Whatever acts for an agent refuses while a section it depends on is invalid, because the
defaults could be looser than what the user wrote:

| Section | While it cannot be read |
|---|---|
| `execution` | agent runs are refused (`settings_invalid`); people's runs use the defaults |
| `agent` | no assistant chat starts (`invalid_config`); `aeroforge-mcp` refuses to start |
| `imports` | agent imports are refused; people's imports use the defaults |
| `assistant` | the assistant uses its defaults and the panel says why |
| `ui` | default display preferences |

### Component settings

They belong to the component store, not to a home: `aeroforge.service.component_settings` reads
and writes the same document the component manager and `aeroforge components sources` use
(`updates` on or off, the list of sources with their ids), under the store's lock. Ids are kept
for addresses that already have one; a new address gets `source-<hash>`; keys Settings does not
manage are kept. A change is checked without the lock first (an invalid one never creates the
store), then again under the lock, held until the write. An unreadable document is reported in
`errors` (section `components`) with Keep the valid fields and Reset; before it is replaced, its
bytes are kept as a copy.

| Found | Where it was changed | Where it lives now |
|---|---|---|
| Component update checks on/off | `aeroforge components sources updates on\|off` (the store's sources document) | Settings → Advanced → Components → *Check for component updates* (`components.update_checks`) |
| The official source | `aeroforge components sources add-official` / `remove` | *Use the official source* (`components.official_source`); its address is shown read-only |
| Other sources (index URLs) | `aeroforge components sources add ID URL` / `remove` | *Other sources* (`components.sources`), https only, validated |
| Update check interval | none exists (checks run when a person updates) | — |
| External tools (user-built AVL, XFOIL, …) | `aeroforge components register-external ID PATH` | still that action (it runs the program and asks on a terminal); listed read-only under *External tools* |
| Component store location | `AEROFORGE_COMPONENTS_DIR` / `--root` | a launch parameter (packaging and tests); shown in About and in Components |
| Trust root override | `--trust-root` | tests and local builds only, never a setting |
| Solver tools folder | `AEROFORGE_TOOLS_DIR` (set by the desktop app) | a launch parameter; shown in About |

## 3. Storage

Settings stay in `<home>/config.json`, one JSON object of sections (`execution`, `agent`,
`assistant`, `imports`, `ui`), written with `indent=2, sort_keys=True`.

`aeroforge.service.config_file.ConfigFile` is the only reader and writer:

- **One lock for every writer**: an in-process lock per file and a cross-process lock on
  `<home>/.config.lock`. The server, the CLI and a second window never overwrite each other.
- **Per-key compare-and-swap**: a write re-reads the file under the lock, applies only the keys
  that changed (every other section and key is kept, unknown ones included), checks the
  `expected` values the client sent, and writes once, atomically (temporary file, `fsync`,
  rename). Edits to different keys never conflict; a stale one is refused with
  `settings_conflict` and nothing is written.
- **Stamp-checked reads**: readers re-parse only when the file's modification time, size or
  inode changes, so the service picks up a change made by the CLI, or by hand, without a
  restart.
- **Nothing is lost**: before a write replaces a file that is not valid JSON, or a section that
  does not validate, the old bytes are kept as `config.json.invalid-<UTC time>`.
- **Overrides are not settings**: `aeroforge-server --workers N` applies to that process only.
  It is reported under `overrides` and never written to the file.

**Secrets** never enter `config.json`: the home is the user's portable data and is copied by
backups. The custom endpoint's API key is kept in `<state dir>/secrets/<home id>/
assistant-custom.json`, owner-only (0600 in a 0700 directory; on Windows the per-user
`%LOCALAPPDATA%` ACL), together with the origin (`scheme://host:port`) it was entered for. It is
write-only: the API reports only whether a key is saved, for which origin, and whether that
origin matches the current server URL. It is used only for that origin, so changing the URL to
another server never sends the key there. A key saved for the current origin wins over
`api_key_env`. On the command line the key is read only without echo or from standard input
(`aeroforge settings set assistant.custom.api_key -`), never as an argument, which would stay in
the shell history and the process list; `--state-dir` saves it in the state directory of a
server that uses its own (the desktop app's, shown as `context.state_dir` in
`GET /api/settings`).

## 4. Migration

- **Existing files keep working.** Sections and keys are unchanged. Unknown top-level sections
  are kept. An unknown key in a known section is an error shown in Settings, never silently
  dropped.
- **Files stay minimal**: a write stores only the keys that were set; defaults stay omitted.
- **Old assistant settings** (the single-endpoint shape) are still migrated on read, and the
  new shape is written the next time an assistant setting is saved.
- **New sections** `imports` and `ui`: absent means the previous fixed values.
- **The desktop app** passes the custom endpoint's `api_key_env` variable to the service from
  its current place in the settings (`assistant.custom.api_key_env`), still accepting the old
  place. With a key saved in Settings, nothing has to be passed at all.
- **Behaviour change, `aeroforge-mcp`**: the `--tier`, `--allow-run` and `--import-root` flags
  used to replace the policy; they now only narrow it. A client that relied on `--tier execute`
  above a `propose` setting must have its level raised once in Settings.

## 5. Concurrency, by example

1. Windows A and B load the same values.
2. B saves *Time limit per analysis node*; its `expected` matches, so the write succeeds and
   `settings.updated {fields: ["execution.node_timeout_s"]}` is published.
3. A saves *Memory per analysis node*: a different key, so it succeeds too, and both changes
   are in the file.
4. Had A also sent its stale value of the time limit in `expected`, A's whole batch would be
   refused with `settings_conflict` for that key only, and A shows the new value.
