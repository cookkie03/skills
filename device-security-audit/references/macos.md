# macOS checks

For each area: what the snapshot section shows, what **good** looks like, and the fix. Fixes go into the brief and the plan; they are applied only in an interactive session (interactive.md).

## Patch state and automatic updates (`updates`)

Good: all five `com.apple.SoftwareUpdate` keys = 1, `AppStore AutoUpdate` = 1, no pending updates in `softwareupdate -l` (run the collector with `AUDIT_SLOW=1`), `brew outdated` short.

Fixes:
```bash
sudo defaults write /Library/Preferences/com.apple.SoftwareUpdate AutomaticCheckEnabled -bool true
sudo defaults write /Library/Preferences/com.apple.SoftwareUpdate AutomaticDownload -bool true
sudo defaults write /Library/Preferences/com.apple.SoftwareUpdate AutomaticallyInstallMacOSUpdates -bool true
sudo defaults write /Library/Preferences/com.apple.SoftwareUpdate CriticalUpdateInstall -bool true   # Rapid Security Responses / XProtect
sudo defaults write /Library/Preferences/com.apple.SoftwareUpdate ConfigDataInstall -bool true
sudo defaults write /Library/Preferences/com.apple.commerce AutoUpdate -bool true
sudo softwareupdate -ia --verbose          # install pending now (may need restart: ask first)
```
Homebrew: `brew upgrade` now; for unattended updates, the `homebrew/autoupdate` tap (`brew autoupdate start 43200 --upgrade --cleanup`) or a LaunchAgent calling `brew upgrade`. Apps outside the App Store and Homebrew (e.g. downloaded DMGs) need their own updater enabled: list them from `/Applications` and check each one.

Gotcha: a pending update that needs a restart is not applied until the restart. Check uptime: weeks of uptime with a pending macOS update means unpatched.

## Integrity (`integrity`)

Good: SIP `enabled`, Gatekeeper `assessments enabled`, FileVault `On`, firewall `enabled` (state 1 or 2), stealth mode on for laptops used on public Wi-Fi, guest account off, no auto-login, screen lock immediate or within a few seconds.

Fixes:
```bash
sudo /usr/libexec/ApplicationFirewall/socketfilterfw --setglobalstate on
sudo /usr/libexec/ApplicationFirewall/socketfilterfw --setstealthmode on
sudo fdesetup enable                        # interactive: shows the recovery key, which the user must store safely
sudo defaults write /Library/Preferences/com.apple.loginwindow GuestEnabled -bool false
sudo defaults delete /Library/Preferences/com.apple.loginwindow autoLoginUser
sudo spctl --global-enable                  # Gatekeeper (macOS 15+: re-enable from System Settings if refused)
```
SIP can only be re-enabled from Recovery (`csrutil enable`). If it is disabled and the user did not do it on purpose, treat it as a possible compromise indicator.

## Exposure (`sharing`, `drift:listening`, `docker`, `tailscale`)

Good: no Remote Login, Screen Sharing, File Sharing or Remote Management unless the user uses them; listeners bound to `127.0.0.1` / `[::1]` or the Tailscale address only; no funnel.

- Remote Login: `sudo systemsetup -setremotelogin off` (or restrict to specific users in System Settings > General > Sharing).
- Screen Sharing / File Sharing / Remote Management / AirPlay Receiver: System Settings > General > Sharing.
- A dev server on `*:3000` is reachable from the whole café Wi-Fi: bind it to `127.0.0.1` in its config.

See [exposure.md](exposure.md) for testing from outside.

## Authentication (`drift:users`, `drift:authorized_keys`, `ssh`)

Good: one admin account, daily work in a standard account if the user accepts the friction (Medium finding, not High), no unknown users with UID ≥ 500, every authorized key recognised by the user, `PasswordAuthentication no` if Remote Login is on.

Fix SSH in `/etc/ssh/sshd_config.d/100-hardening.conf`:
```
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
```
then `sudo launchctl kickstart -k system/com.openssh.sshd`, keeping the current session open and testing a new login first.

## Persistence (`drift:persistence`, `persistence_btm`)

Read every LaunchAgent/LaunchDaemon plist the user does not recognise: `plutil -p <file>` shows `ProgramArguments`. Check the binary's signature with `codesign -dv --verbose=2 <binary>` and `spctl -a -vv <binary>`. Red flags: binaries in `/tmp`, `~/Library/Application Support/<random>`, `/Users/Shared`; unsigned binaries; `RunAtLoad` + `KeepAlive` pointing to scripts; configuration profiles the user did not install (`profiles list`).

Removal: `launchctl bootout gui/$(id -u) <plist>` (agents) or `sudo launchctl bootout system <plist>` (daemons), then move the plist to a quarantine folder instead of deleting it, so it stays as evidence.

## Intrusion indicators (`auth_log`, `unsigned_apps`)

- `Accepted` SSH logins from IPs the user does not recognise: Critical, ask the user immediately.
- `sudo` commands at odd hours or by unexpected users.
- Apps rejected by Gatekeeper: usually old or ad-hoc-signed tools the user installed; confirm with the user, then update or remove.
- For deeper checks, suggest Objective-See tools (KnockKnock for persistence, LuLu as outbound firewall, BlockBlock) and ask before installing.

## Backups (`backups`)

Good: Time Machine (or another tool) with a latest backup under 7 days and an encrypted destination. A backup never tested by a restore is a hypothesis: suggest restoring one file.
