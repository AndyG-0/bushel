# Security Policy

## Reporting a vulnerability
Please don't open a public issue. Use **Security → Report a vulnerability** on this repository to report it privately.
Include the version or commit, what happens, and how to reproduce it. Never include real credentials, backups or passphrases.

## Supported versions
The latest release on the `stable` channel, and `main`.

## Good to know
- Secrets are stored only in an AES-256 encrypted disk image. Everything else in a backup is plain files, so restrict access to the destination.
- The GUI listens on this Mac only. Don't expose it to a network.
- `scripts/check_sensitive.py` runs before each commit and in CI to keep secrets and personal details out of the repository.
