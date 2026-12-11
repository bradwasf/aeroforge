# Security policy

AeroForge is a local-first engineering tool. The API server binds to 127.0.0.1 only; do not
expose it to a network. Every request is checked against a Host allow-list (DNS rebinding) and an
Origin allow-list (CSRF), bodies must be JSON and at most 10 MiB by default, and every endpoint
except `/api/health` and the OpenAPI document requires a per-start bearer token. The token is
written owner-only to the per-user state directory and handed to the web IDE in a one-time launch
URL fragment; AI agents never receive it. Details: `docs/api.md` ("Authentication").

Report vulnerabilities privately via GitHub Security Advisories on this repository rather than in
public issues. Dependency advisories are checked by the local gate `scripts/check.sh` (cargo-deny, pip-audit) and GitHub Dependabot alerts.

Scope note: AeroForge is restricted to civilian and academic aerospace engineering.
