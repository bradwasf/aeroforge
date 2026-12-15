# `aeroforge-worker`: remote compute worker

The worker has no resource limits, no job queue and no service/UI integration; see
"Limitations". The protocol may still change.

## What it does

A worker takes a **content-addressed job spec**, the analysis graph's description of one
node execution, and runs that node with its own installed copy of AeroForge. It returns a
**content-addressed result with provenance**. The client checks the result, and the
engine then stores it in the project's result store like a local result.

```
engine ── spec (key, key document, upstream outputs) ──► worker
       ◄── result (outputs, warnings, validity, accuracy, provenance) + MAC ──
```

## Transport and security model

The worker reads one JSON message per line on **stdin** and answers on **stdout**. It
**opens no network socket**, so it can never listen publicly:

* locally it is a child process: `python -m aeroforge.worker serve-stdio`;
* on another machine it runs through SSH: `ssh -T user@host aeroforge-worker serve-stdio`.
  SSH authenticates the machine and the user and encrypts the channel. Port forwarding is
  not needed.

On top of the transport, the service's token scheme is used, with no custom cryptography:

* **Session authentication.** The worker's token is 256 random bits (`secrets`, as the API
  token). It lives in an owner-only file, created by `aeroforge-worker init-token`: mode
  0600 with `O_EXCL|O_NOFOLLOW` on POSIX; on Windows an owner-only access control list
  (DACL), set as the file is created, with no reparse point followed. The client presents it in `hello`, and the worker compares
  it with `hmac.compare_digest`. A wrong or missing token gets `unauthorized`, and the worker
  then exits with status 2. No other operation is served before a successful `hello`.
* **Result integrity.** Each result carries `mac = HMAC-SHA256(token, result_id)`. The client
  recomputes `result_id` (the SHA-256 of the result's exact JSON) and checks the MAC. It also
  checks that the result names this spec and this cache key. Only then is the result used.
  An intermediary that edits a result is detected.

The token file must be readable only by its owner. To use a remote worker, copy its token
file to the client machine over SSH (for example `scp`), keep it private, and pass its path.
The client refuses a file that others can access:

* **POSIX:** any group or other mode bit (`mode & 0o077`); keep the file at mode 0600.
* **Windows:** an access-allowed entry of the file's DACL that gives an account other than
  you, the file's owner, `SYSTEM` (S-1-5-18), `Administrators` (S-1-5-32-544) or
  `OWNER RIGHTS` (S-1-3-4) the right to read, write, run it or change its permissions or
  owner (read through the open file with `GetSecurityInfo`; a file without a DACL is
  refused). Entries that only pass on to child objects do not count, and a deny entry does
  not excuse an allow entry. A file copied into `%LOCALAPPDATA%` or another folder of your
  profile inherits a DACL that passes; one in a folder that `Users` or `Everyone` can read
  does not. `init-token` creates the file with a DACL that names only you, and a folder it
  creates for it gets the same, inherited by its files
  (`aeroforge.portable.winacl`).

`init-token` creates a missing directory for the file owner-only (0700 on POSIX); directories
above it that it creates get your umask, as `mkdir -p` gives them. It leaves the mode of a
`--token-file` directory that already exists alone. It refuses one that another user could
replace the token file in. On POSIX this excludes directories writable by others without
the sticky bit and directories owned by anyone except you or root. AeroForge keeps its own
default directory `<state dir>/worker` at 0700 on POSIX. On Windows, the chosen directory
must belong to you, SYSTEM or Administrators. Other accounts may read or traverse it but
must have no grant to add entries, delete children or the directory, or change its owner or
permissions. The check runs before removing any previous token file.

## What the worker checks before it runs anything

| Check | Error code |
|---|---|
| `hello` with the right token came first | `unauthorized` |
| `spec_id` = SHA-256 of the spec's exact JSON | `spec_digest_mismatch` |
| `key` = the graph cache key of `key_doc`; same key schema as this AeroForge | `key_mismatch`, `key_schema_mismatch` |
| the node type is installed here, at the same version and implementation digest as in the key | `unknown_node_type`, `implementation_mismatch` |
| the solver it would use has the identity in the key | `solver_mismatch` |
| upstream roles and keys are the key's `needs`; upstream outputs validate as the upstream node types' outputs | `invalid_spec` |

Before any of these checks, a line that is not a single JSON object gets `bad_message`, and
the worker then exits with status 2. So does a line that holds a non-finite number (`NaN`,
`Infinity`, or a literal that overflows, such as `1e999`). A token that is not ASCII gets
`unauthorized`. A spec that cannot be written back as exact JSON (a lone surrogate in a
string) gets `invalid_spec`. Any other error while a message is handled is answered with
`internal_error`, and the worker exits with status 2. It never ends with a traceback.

The worker never imports code named by the client. Node types come only from its own plugin
registry (installed plugins, or `--plugins MODULE:ATTR` given by whoever starts the worker).
Code the key does not describe is never run under that key.

## Results and provenance

A result holds:

* `status`, with `outputs` (or `error`);
* `warnings`, `validity` and `accuracy`;
* `provenance`:
  * the provenance class and fidelity;
  * node type, version and implementation digest;
  * solver identity and seed;
  * start time and wall time;
  * the worker's AeroForge, Python and platform versions. The host name is not sent.

Results are stored write-once under `<store>/results/<id[:2]>/<id>.json`. `get` re-checks the
content id before serving a stored result. A node that fails yields a (content-addressed)
failure result, never a partial one.

Checkpoints (`ctx.checkpoint`, see `docs/modules/execution.md`) are kept in the worker's
store, keyed by the cache key. Submitting the same key again after a failure resumes from
the last one.

## Using it from the engine

```python
from aeroforge.graph import Engine, NodeSpec
from aeroforge.worker.client import WorkerClient, read_token_file

client = WorkerClient(["ssh", "-T", "me@bigbox", "aeroforge-worker", "serve-stdio"],
                      read_token_file("~/.config/aeroforge/bigbox-token"), timeout_s=3600)
engine = Engine(graph, store, remote=client)   # nodes with NodeSpec(..., remote=True) run there
```

The engine builds the spec from the node's cache key and its upstream outputs, then
validates the returned outputs against the node's `produces` model. Its record notes
`computed by a remote worker: result <id>`. Cancelling the run kills the worker process; for
SSH it kills the local `ssh` client, which closes the channel.

## Limitations

* No resource limits on the worker side: per-node limits are not applied to remote nodes
  (the record says so).
* There is one worker process per job, and no queue, scheduling across workers or
  reconnection. A remote node keeps running after the SSH channel closes until it finishes
  or the remote OS ends it, depending on the remote sshd's handling of a closed session.
* It is not exposed through the service, HTTP API, MCP tools or UI yet.
* Uncacheable nodes cannot run remotely: their key has no implementation digest to verify.
