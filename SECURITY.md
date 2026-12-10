# Security policy

AeroForge is a local-first engineering tool. The API server binds to 127.0.0.1 only and has no
authentication; do not expose it to a network.

Report vulnerabilities privately via GitHub Security Advisories on this repository rather than in
public issues. Dependency advisories are checked by the local gate `scripts/check.sh` (cargo-deny, pip-audit) and GitHub Dependabot alerts.

Scope note: AeroForge is restricted to civilian and academic aerospace engineering.
