# Restoring from a Bushel backup

## What you need
- The backup destination: a NAS, a drive, or a synced cloud folder.
- The **secrets passphrase**. Without it the encrypted bundle (SSH and GPG keys, cloud credentials, `.env` files) can't be opened by anyone.
- Bushel, from the one-line bootstrap in the [README](../README.md#-getting-started-end-users), or from a copy of this repository: `./scripts/bootstrap.sh`.

Before erasing the old Mac, `bushel backup run`, `bushel backup verify` and `bushel doctor` must all succeed. `verify` lists files edited since the backup separately; they are not a problem. It doesn't open the secrets bundle; `doctor` does, with the passphrase in this Mac's Keychain. Check that the one in your password manager is the same.

## Steps on the new Mac
1. Install Bushel (enter your Mac login password when Homebrew asks), open a new Terminal window, then run `bushel setup`.
2. Sign in to the App Store, so App Store apps can install.
3. See what is there: `bushel restore list --from smb://<host>/<share>/<folder>`. `--from` also takes a folder path or a configured destination name. If macOS asks to allow access to a network volume, choose **Allow**.
4. Preview: add `--dry-run` to `bushel restore --from <source>`. Nothing is changed.
5. Restore: `bushel restore --from <source>`, and enter the passphrase when asked.
6. Work through the printed checklist. If something is marked ⚠️ or ⏭ at the top, such as secrets that were not restored, do that first. The checklist names up to three scripts, which the restore offers to run at the end (see [Scripts for the rest](#scripts-for-the-rest)) and lists the apps to reinstall by hand. If a GPG key came back, it also gives the commands that are left before GitHub shows your signed commits as Verified (`bushel doctor` checks the same).
7. Only when the restore is complete, run `bushel backup setup`. A backup made earlier would mirror a half-restored Mac; files missing from it would move to `changed/` and be deleted after the retention period.

The GUI (**💾 Backup & Restore**) and the TUI (screen **[7]**) offer the same restore.

## A few files only

```sh
bushel restore --from nas --category workspaces --path workspaces/app/.env --dry-run
bushel restore --from nas --category workspaces --path workspaces/app/.env              # back in place
bushel restore --from nas --category workspaces --path workspaces/app --to ~/Desktop/Restored
```

Repeat `--path` for several. In the GUI: **Restore → Restore single files**. Encrypted secrets are restored as a whole; files of the Photos library and the inventory only go to a folder (`--to`).

## Order and behavior
Order: `secrets`, `inventory` (software, macOS settings), `dotfiles`, `app_configs`, `shell_history`, `workspaces`, `user_data`, `home`.

- A file that already matches is skipped, so after an interruption just run the same command again.
- A file that differs is kept as `<name>.bushel-pre-restore`, with the date and time added if that name is taken (unless you pass `--overwrite`).
- File permissions are restored. Backups made by older versions didn't record them, so only shell history and secrets come back private.
- Folder permissions are not recorded, except for private folders such as `.ssh`.
- Empty folders are recreated, including those inside `.git`.
- A replaced database's leftover `-wal`, `-shm` and `-journal` files are set aside with it, so they are not applied to the restored copy. Quit apps and stop database servers before restoring.
- Photos libraries are placed beside any existing one as `<name> (Bushel restore).photoslibrary`, never merged. Open it by holding Option while starting Photos. Music and TV libraries are restored in place.
- Bushel's own settings (`backup.toml`, `backup-excludes`) are restored with the inventory. If backups are already configured on this Mac, they are saved as `backup.toml.from-backup` instead. The schedule is never turned on.
- macOS settings are set right away: Dock, Finder, appearance, keyboard, trackpad, screenshots, menu bar, screen saver delay and Terminal profiles. Only settings Bushel knows are touched, and the values this Mac had are kept in `macos-settings-before-*.plist` in Bushel's state folder. Quit and reopen Terminal, and log out once, to see all of them. Backups made before 1.3.0 don't contain them.
- `settings.yml` (update channel, auto-pull, rerun, cleanup and update choices) comes back too: values this Mac doesn't set yet are added; a value it already has, such as the channel bootstrap chose, is kept and listed in the checklist.

## Scripts for the rest
The restore looks up each manually installed app that this Mac doesn't have in Homebrew's app list, and writes up to three scripts to Bushel's state folder (normally `~/.local/state/bushel`). A dry run shows what would go into them and writes nothing.

- `restore-software.sh` installs Brewfile casks that need your Mac password (their macOS installer runs with `sudo`) or didn't install, the apps Homebrew has, plus Node (nvm) and SDKMAN versions. One failure doesn't stop the rest, failures are listed at the end, and you can run it again. Homebrew installs the current version of an app, not the old Mac's.
- `restore-macos-settings.sh` sets screen and sleep timeouts (asks for your password) and the default browser and mail app (macOS asks you to confirm). For a backup without Terminal profiles it also sets Terminal's font to MesloLGS NF if you use Powerlevel10k.
- `restore-background-jobs.sh` loads the restored LaunchAgents and the crontab. It shows what each one runs and asks first. If this Mac already has a crontab, a copy is kept.

Read them before running; delete the line of anything you don't want. Apps without a clear match are listed as **Reinstall by hand**, with a suggestion if there is one. The whole app list is downloaded and searched on this Mac, so your app names are not sent anywhere. Without internet, all of them are listed by hand; run the restore again when online.

## Options
| Option | Effect |
|---|---|
| `--category ID` | Restore only this category (repeatable) |
| `--machine ID` | Choose a machine when the destination holds several |
| `--no-install` | Don't reinstall software |
| `--no-secrets` | Skip the encrypted bundle (restore it later with `--category secrets`) |
| `--passphrase-stdin` | Read the passphrase from standard input |
| `--overwrite` | Don't keep `*.bushel-pre-restore` copies |

## One file, or an older version
The backup is plain files, so you can copy them by hand:
- Latest: `<destination>/<machine>/current/<category>/<path from your home folder>`
- Replaced or deleted: `<destination>/<machine>/changed/<date-time>/…`, kept for `keep_changed_days` (30 by default).

## The secrets bundle by hand
`<destination>/<machine>/secrets/*.dmg` is a standard encrypted disk image. Open it in Finder with the passphrase; files are under `home/`.

## Not automatic
- Apps that Homebrew and the App Store don't provide: the restore lists them.
- Sign-ins and licenses. Mullvad: log in with your account number, and set its connection options again; they are only readable by the system. OpenVPN: profiles come back with the secrets, but passwords and certificates kept in the Keychain don't.
- macOS settings outside the list above, such as wallpaper, Touch ID, privacy permissions, notifications and the lock screen's password delay.
- Manually installed apps that Homebrew has, Node (nvm) and SDKMAN versions, your crontab and loading LaunchAgents: run the scripts above.
- Dependencies in workspaces (`node_modules`, `.venv` and so on): reinstall them.
- Photos whose originals are only in iCloud: they come from iCloud, not from this backup.
