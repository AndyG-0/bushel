# Changelog

## 1.3.2 - 2026-12-28
- Backup connects to the NAS again when the share has dropped or stopped working, with the password macOS keeps in the Keychain. A share that is still mounted but no longer answers, for example after sleep, is unmounted and mounted again. Scheduled runs wait and try again for about a minute after the Mac wakes up. Before, backup stopped with "not reachable on port 445" or "is not writable" until you mounted the share yourself.
- When Bushel's own check can't reach the NAS, backup still asks macOS to connect, because macOS can keep a scheduled job off the local network even when the NAS is there. If both fail, the message gives both reasons, and `bushel doctor` points to the Local Network setting.

## 1.3.1 - 2026-12-24
- A restored GPG key now comes with what is left to do before GitHub shows signed commits as Verified. Restore puts the commands in its checklist and `bushel doctor` reports them as a warning: tell git which key to sign with and to sign commits and tags, add the commit address to the key when it isn't on it, give gpg a passphrase prompt that works outside a terminal (for a key with a passphrase), and add the key to GitHub, or add it again when GitHub's copy doesn't list the address. Before, the key came back and nothing said it wasn't used. Nothing is changed for you; `git config --global commit.gpgsign false` turns the check off, and SSH signing is left alone.

## 1.3.0 - 2026-12-24
- macOS settings are backed up with the inventory and restored: Dock, Finder, appearance, keyboard, trackpad, screenshots, screen saver delay, and Terminal profiles with their font. The values this Mac had are kept in Bushel's state folder. Screen and sleep timeouts and the default browser and mail app go into a new script, because macOS wants your password or approval for them. **Run a backup with this version first: older backups don't contain any of this.**
- VPN profiles (OpenVPN Connect, Tunnelblick, Viscosity) are backed up in the encrypted bundle, and the Mullvad app's preferences with the app settings.
- Casks with a macOS installer, such as Mullvad VPN and OpenVPN Connect, are no longer lost when Homebrew can't ask for your password. They, and any other cask that didn't install, go into the software script. `bushel setup` names the optional casks that didn't install.
- At a terminal, restore offers to run its scripts when it is done.
- Secrets are restored first. A wrong passphrase, such as a different one in this Mac's Keychain, is asked for again. Skipped or unopened secrets are reported at the top instead of with a ✅, and the SSH files that came back are listed.
- SSH keys and other secrets that are links, for example into a dotfiles folder, are now in the encrypted bundle. They used to be left out without a word.
- Restoring an older backup with a Powerlevel10k prompt offers to set Terminal's font to MesloLGS NF. The font files are backed up too.

## 1.2.1 - 2026-12-23
- Backup finds a NAS share that is already mounted under another name, such as its Bonjour name when the destination uses its IP address. It used to stop with "could not find its mount point".
- A share that was already mounted is never unmounted after a backup, and Time Machine's own mount of a share is not used.

## 1.2.0 - 2026-12-23
- Restore looks up manually installed apps in Homebrew and writes a script that installs the ones it has, plus Node (nvm) and SDKMAN versions. The rest are listed to reinstall by hand.
- Restore writes a separate script for LaunchAgents and the crontab, which shows each one and asks first. Both replace the long list of commands; a dry run shows what they would contain.

## 1.1.2 - 2026-12-23
- The one-line install asks for your password when Homebrew needs it. It used to fail on a Mac without Homebrew.
- The one-line install adds `~/.local/bin` (and Homebrew) to PATH in your shell profile, so `bushel` is found in new Terminal windows, and prints the line to run for the current one.
- It stops with an explanation when Homebrew can't be installed, and an interrupted download no longer runs half a script.
- `bushel setup` on a new Mac creates Bushel's `~/.zshrc`. Oh My Zsh's own one was left in place, which doesn't load `~/.zshrc.d`.

## 1.1.1 - 2026-12-23
- `settings.yml` (update channel, auto-pull, rerun setup, cleanup and update choices) is now backed up with the inventory and restored: values the new Mac doesn't set yet are added, and ones it already has are kept and listed. In 1.1.0 these settings were in no backup.

## 1.1.0 - 2026-11-29
- Secret files (`.env`, keys, ...) inside git-ignored folders are now captured in the encrypted bundle.
- Setup wizard, CLI, TUI and GUI explain what honoring `.gitignore` leaves out of a backup.
- Your settings now live in `~/.config/bushel/settings.yml` instead of the release's `group_vars/all.yml`, so updates no longer stop on a modified file. Existing edits are moved there (a copy is kept); update addresses go back to the release's own.
- `bushel channel sync` reports an update that could not be applied, and exits 1, instead of claiming success.
- Restore: every replaced file gets its own safety copy; the original stays in place if a copy fails; empty folders come back; rustup, cargo, Go tools and VS Code Insiders extensions are reinstalled; Node (nvm) and SDKMAN versions are listed.
- Backup: a failed inventory command is reported and keeps the previous list; npm, cargo and similar tools are found when launchd runs the job; a secret that can't be packed is an error; permissions recorded for unreadable folders are kept.
- Verify: separates files edited since the last backup from missing ones, includes the inventory, ignores `.DS_Store`, shows progress and reads network shares in parallel.
- New `home` category: backs up everything in home that isn't downloadable again, and reports large items nobody decided about instead of skipping them silently. `bushel backup home` manages it. Off for existing configurations.
- SQLite databases in use are copied as a consistent snapshot; `[hooks] pre_backup` runs commands such as a database dump first.
- Bruno, CopyQ, Claude desktop and Maven settings are backed up.
- New `bushel doctor`: tests whether a restore would work.
- Notifications when a scheduled backup fails, is incomplete or overdue. The hourly check no longer logs "Nothing due."
- Cleanup exits non-zero when a step fails.
- Restore single files: `bushel restore --category C --path P [--to FOLDER]`, and a file browser in the GUI.
- TUI: key hints wrap and stay visible at 80 columns, `?` lists every key, text is clipped by display width, and each screen has its own tip.
- GUI: backup settings are in sub-tabs with one save bar; readiness, coverage and home-folder cards; narrow windows get a menu; keyboard focus and reduced motion are supported.
- GUI: requests from other websites are refused. Before this, any website open in a browser could send commands to a running GUI.
- Cleanup keeps Podman and Docker volumes. It used to delete unused ones, which are in no backup.
- `bushel status` in a checkout shows the installed Bushel's backup history, labelled.

## 1.0.0 - 2026-11-28
First public release.
- macOS setup, maintenance, cleanup and updates from one CLI, TUI and GUI.
- Targeted backup and restore: NAS, folder, iCloud Drive or OneDrive; encrypted secrets; daily schedule with catch-up; setup wizard.
- Backups stay incremental on SMB servers that reset the modified time on rename.
- File permissions and Bushel's own backup settings are restored.
- Bootstrap installs a newer Python when only Apple's is present.
