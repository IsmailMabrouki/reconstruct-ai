# Security policy

Reconstruct AI may inspect source trees, snapshots, manifests, and recovery artifacts. Treat all such material as potentially sensitive.

## Reporting a vulnerability

Please do not publish exploit details, secrets, or private project data in a public issue. Report suspected vulnerabilities privately through GitHub's **Report a vulnerability** flow for this repository when available. If that option is unavailable, contact the repository owner through their GitHub profile and request a private reporting channel.

Include the affected version/commit, impact, minimal reproduction using synthetic data, and any suggested mitigation. Do not attach real credentials, private keys, customer data, or proprietary source code.

## Security boundaries

- Snapshot filtering is heuristic and cannot guarantee secret detection.
- Users must review snapshots before sharing or uploading them.
- Restore operations must reject unsafe paths and symlink source/destination files.
- Applying a restore must remain explicit and preserve an existing destination backup.
- The agent workflow must not execute destructive commands or touch production systems without approval.

This project is early-stage and has not undergone a formal security audit. Do not treat it as a certified backup, forensic, or disaster-recovery product.
