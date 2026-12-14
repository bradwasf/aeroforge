# Security policy

AeroForge is a local-first engineering tool. The API server binds to 127.0.0.1 only; do not
expose it to a network. Every request is checked against a Host allow-list (DNS rebinding) and an
Origin allow-list (CSRF), and bodies must be JSON and at most 10 MiB by default. Every request
requires a per-start bearer token except these, which carry no project data:
- `GET /api/health` and `GET /openapi.json`;
- `POST /api/auth/exchange`, which trades a one-time launch code for the token and requires a UI
  `Origin`;
- with a served UI (`--ui-dir`, or by default the built `web/dist` of a source checkout), `GET`
  of the static UI files outside `/api`.

All of them are still Host-checked. FastAPI's Swagger UI and ReDoc pages (`/docs`, `/redoc`,
`/docs/oauth2-redirect`) are disabled, because they load unpinned scripts from a CDN. The token is
written owner-only to the per-user state directory and never printed, logged or put in a URL. The
web IDE obtains it by exchanging a single-use, five-minute launch code (from the link that
`aeroforge-server` prints to a terminal, or writes to an owner-only file when its output is not a
terminal, or that `aeroforge ui` opens) in a same-origin `POST`. It then keeps the token in
`sessionStorage` (one origin, one tab) and sends it only as a header. AI agents never receive it.
The UI origins are exact loopback origins (`--ui-origin`, no wildcards). A server that serves its
own UI accepts only its own origin as a UI origin unless `--ui-origin` adds others; the dev
defaults on port 47611 apply only in dev mode. `aeroforge ui` opens the origin the running server
recorded and refuses when there is none, rather than guessing one. The served UI and report
files carry a strict Content-Security-Policy.

The served UI receives the launch code, so on POSIX the server refuses a UI that another OS user
could change. The whole default `web/dist` tree (no symlinks inside), `web/` and the checkout root
must belong to the user and must not be group- or world-writable; the ancestors above must belong
to the user or root and must not be writable by others unless sticky (as `/tmp`). An explicit
`--ui-dir` (an installed app bundle or package) must be **no more writable than the server's own
code**. The server computes who can modify its code: the owner, the group if it is
group-writable, and everyone if it is world-writable, of the `aeroforge` package directory, the
directory containing it, and every ancestor (a sticky ancestor protects against the group and
everyone). Every directory and file in the UI tree, and every ancestor of it, may be writable
only by those principals, the user running the server, or root. Anyone who can already rewrite the
server's code gains nothing by rewriting its UI. This admits `/Applications` (`root:admin` 0775)
when the code is installed there too, a bundle drag-installed by another user, and root-owned
Linux packages. Anything writable by someone who cannot modify the code is refused. The default
`web/dist` stays user-owned only. No served tree may contain symlinks: the default tree is walked at
start-up, and a request that passes through a symlink gets 404. A refused default UI falls back
to dev mode with the reason printed; a refused `--ui-dir` stops the start. The server pins the
directory it checked (resolved path and inode) and checks every file again before serving it: a
replaced directory gets 503, a file another user could write 403. "Writable" includes access
control lists (RW9): on macOS every extended ACL entry that allows write, append, delete,
add_file, add_subdirectory, delete_child, writeattr, writeextattr, writesecurity or chown names a
writer (read with the libc ACL API; deny entries only remove rights), and on Linux every named
user or group whose POSIX access ACL entry allows write after the mask does. On Linux a
directory of the served tree is also judged by its default ACL, which decides the permissions of
files created in it later (a rebuild): the new file's group if the mask (or the owning-group
entry) allows write, everyone if "other" does, and named users and groups. So a tree is refused at
start-up, rather than its rebuilt files getting 403. ACL writers get no sticky exemption, and an
ACL that cannot be read (any `getxattr` error but "no ACL" and "not supported") refuses the entry.

At shutdown the server waits at most 10 s for open requests, then the process exits. Analysis,
experiment and report jobs are not requests, so this limit does not apply to them, but they run on
threads inside that process and die with it: an in-flight job is abandoned and after a restart
it is unknown (`404`; jobs live in memory). Results of the nodes that had already finished are
stored (the engine stores each node's result as it finishes, and a re-run reuses them); results
of nodes that had not finished are not. Files a job was writing are replaced atomically, so none
is left truncated, and a report is built in a hidden directory and swapped in whole, so a
report killed mid-write leaves the previous version (or none). The project's event log repairs
a stop between appending an event and updating its head when the project is next opened (only
under the cross-process project lock, and only that exact state or a torn last line), and any
log that still fails its integrity check is reported at start-up and in project summaries
(`log_integrity`). Text from project files is printed with control characters escaped. The server removes only the
state files it wrote that are still its own, so a newer server on the same port keeps its token,
origin and launch-link files. Details: `docs/api.md` ("Authentication") and
`docs/modules/web.md` ("Token bootstrap").

Known limits:
- Any process running as the same OS user can read the token file, and the start-up link while it
  is live (the terminal, or the owner-only `launch-url-<port>` file).
- Browser extensions with access to the UI origin can read the page and its storage.
- The server never writes a live launch code to a log or pipe, because a log may be readable by
  other users. A terminal session that is itself recorded holds the code for five minutes.
- Dev mode (a separate UI server, such as `npm run dev` on port 47611): the launch link points at
  a port the API does not hold. Whatever process holds the UI port when the link is opened,
  another OS user's included, receives the launch code and can trade it for the token (a port
  squatter). Vite's `--strictPort` makes it exit if the port is taken; open the link only when
  it started. Vite's dev server also relaxes the page's CSP for hot reload and has its own
  security surface.
- For everyday use, serve the built UI from the API's own origin: the server does this by
  default when `web/dist` is built, or with `aeroforge-server --ui-dir web/dist`.
- Served UI: the per-request check and the file's `open` are separate system calls. Only a
  process that can write a directory in the checked chain could swap a file between them, and the
  check has just shown that only the user, root and (for `--ui-dir`) whoever can already modify
  the server's code can (outside the threat model). Group membership is not resolved: a
  group-writable code directory trusts every member of that group (on macOS, `/Applications`
  trusts the `admin` group for code and UI alike). On Windows the owner and mode checks do not apply (ACLs are not
  inspected); only the inode pin does.
- **Settings and AI agents.** Only a verified human session can change a setting: the API's
  own session, or the CLI run by a person. Agent tools have no settings tool, every settings write
  calls the same human-only check (refused inside an AI-agent process, whose children inherit
  `AEROFORGE_AGENT_CONTEXT`, so an agent that runs `aeroforge settings set` is refused too), and
  the MCP server's `--tier`, `--allow-run` and `--import-root` flags may only narrow the policy
  set in Settings, never widen it. Every file an agent imports is judged on the open file
  descriptor (the operating system reports which file is open; macOS, Linux and Windows)
  against the folders approved in Settings, and its bytes are read from that descriptor, so a
  folder or link an agent swaps while the import runs cannot make it return an outside file;
  where the system cannot report a descriptor's path, agents' path imports are refused.
  Approved folders may not be nested, and an approved folder's parent folders must not be
  writable by agents (an agent that can write the parent can replace the folder itself; keep
  approved folders below folders only you write). Raising an AI agent
  limit needs an explicit confirmation and is appended to `<home>/settings-audit.jsonl`.
  **Residual risk:** this is not a boundary against code that runs as the same OS user. Such a
  process can read the API token (above) and call `PUT /api/settings` with the confirmation flag
  set, or edit the settings file directly; the confirmation prevents accidents and the audit log
  records changes made through AeroForge, but neither stops a same-user process. The same holds
  for an MCP client's configuration (for example a project's `.mcp.json`): tighten-only covers
  the three flags above, but an agent that can edit that configuration can also change
  `--home`, the environment (`AEROFORGE_HOME`) or the command itself, and so run any program as
  you, which AeroForge cannot prevent. Keep MCP client configuration out of folders agents can
  write (prefer the client's per-user configuration to a project file in an agent's working
  folder), and run AI agents under a separate OS user for real separation.
- The custom AI endpoint's API key, if one is saved in Settings, is kept in an owner-only file
  (0600, in a 0700 directory) under the per-user state directory, never in the project home or
  its backups, never returned by the API and never logged. It is sent only to the scheme, host
  and port it was entered for: changing the endpoint's address disables it until the key is
  entered again. Like the token, any process running as the same OS user can read the file.
- Shutdown cleanup compares each state file with what the server wrote (inode, mtime, content)
  and then unlinks it. A same-user server that replaces the file in the microseconds between the
  last comparison and the unlink would lose it; the state directory is 0700, so no other user
  can.

## Supported versions

AeroForge is pre-1.0 (version 0.1.0; nothing has been released yet). Security fixes are made on
the `main` branch and ship in the next release. There are no maintained release branches and no
backports: once releases exist, only the latest 0.x release is supported, and users of an older
one should update. Before 1.0, a security fix may change behaviour or interfaces where that is
what the fix needs.

| Version | Supported |
|---|---|
| `main` | yes |
| latest 0.x release (none yet) | yes |
| older 0.x releases | no |

## Reporting a vulnerability

Report vulnerabilities privately through GitHub private vulnerability reporting: on
<https://github.com/bradwasf/aeroforge>, open the **Security** tab and choose **Report a
vulnerability** (direct link: <https://github.com/bradwasf/aeroforge/security/advisories/new>).
The report is visible only to you and the maintainers, and the fix and advisory are coordinated
in that private report. Please do not open a public issue, pull request or discussion for a
vulnerability, and do not send reports by e-mail: the project publishes no e-mail address for
them.

Include the affected version or commit, the platform, the steps to reproduce and what an attacker
gains. You will get an acknowledgement in the report; a confirmed issue is fixed on `main` and
announced in a GitHub security advisory and the release notes of the release that ships the fix.

Dependency advisories are checked by the local gate `scripts/check.sh` (cargo-deny for both Cargo
workspaces, pip-audit). Dependabot (`.github/dependabot.yml`) opens grouped version-update pull
requests once a month for the GitHub Actions, Cargo (both workspaces), Python (`uv.lock`) and npm
(`web/`, `desktop/`) dependencies. Minor and patch updates are grouped apart from major updates,
with one pull request per group and per directory. Like any pull request, they are merged only
after the local gate passes.

Scope note: AeroForge is for engineering analysis, design, simulation and education. Civil and
military airframes may be analysed as aircraft. Weapon guidance, targeting, interception, fire
control, engagement and weapons-effects functionality are excluded without exception (see the
Scope section of README.md).
