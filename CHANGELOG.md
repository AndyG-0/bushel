# Changelog

## Unreleased
- Secret files (`.env`, keys, ...) inside git-ignored folders are now captured in the encrypted bundle.
- Setup wizard, CLI, TUI and GUI explain what honoring `.gitignore` leaves out of a backup.

## 1.0.0 - 2026-11-28
First public release.
- macOS setup, maintenance, cleanup and updates from one CLI, TUI and GUI.
- Targeted backup and restore: NAS, folder, iCloud Drive or OneDrive; encrypted secrets; daily schedule with catch-up; setup wizard.
- Backups stay incremental on SMB servers that reset the modified time on rename.
- File permissions and Bushel's own backup settings are restored.
- Bootstrap installs a newer Python when only Apple's is present.
