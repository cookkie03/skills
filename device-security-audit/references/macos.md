# macOS: judging rows and fixes

Fixes go into the brief and the plan; they are applied only in an interactive session ([interactive.md](interactive.md)).

## Rows from tools

- **Lynis** (`lynis`, `hardening`): quote the suggestion text and `https://cisofy.com/lynis/controls/<ID>/` for reason and fix. On macOS Lynis covers less than on Linux; the custom rows below fill the gap.
- **ssh-audit** (`ssh`): only matters with Remote Login on; remove weak algorithms in `/etc/ssh/sshd_config.d/100-hardening.conf`.
- **KnockKnock** (`persistence`): for an unsigned or unknown item, `plutil -p <plist>` shows what it runs; `codesign -dv --verbose=2 <binary>` who signed it. Removal: `launchctl bootout gui/$(id -u) <plist>` (agent) or `sudo launchctl bootout system <plist>` (daemon), then move the plist to a quarantine folder rather than deleting it.
- **update.sh TODO**: restart-required updates are already downloaded: restart from System Settings > General > Software Update. Apps without updater: update by hand or move to Homebrew (`brew install --cask <app>`).

## Automatic updates (`auto_updates`)

All five `com.apple.SoftwareUpdate` keys and `AppStore AutoUpdate` = 1, so security responses land between weekly runs:
```bash
for k in AutomaticCheckEnabled AutomaticDownload AutomaticallyInstallMacOSUpdates CriticalUpdateInstall ConfigDataInstall; do
  sudo defaults write /Library/Preferences/com.apple.SoftwareUpdate $k -bool true; done
sudo defaults write /Library/Preferences/com.apple.commerce AutoUpdate -bool true
```

## Integrity (`integrity`)

Good: SIP enabled, Gatekeeper on, FileVault on, firewall on, stealth on for laptops on public Wi-Fi, no guest account, no auto-login.
```bash
sudo /usr/libexec/ApplicationFirewall/socketfilterfw --setglobalstate on
sudo /usr/libexec/ApplicationFirewall/socketfilterfw --setstealthmode on
sudo fdesetup enable                 # interactive: the user must store the recovery key
sudo defaults write /Library/Preferences/com.apple.loginwindow GuestEnabled -bool false
sudo defaults delete /Library/Preferences/com.apple.loginwindow autoLoginUser
```
SIP is re-enabled only from Recovery (`csrutil enable`); disabled without the user knowing = possible compromise.

## Exposure (`sharing`, `drift:listening`, `docker`, `tailscale`)

Remote Login, Screen Sharing, File Sharing, Remote Management, AirPlay Receiver: off unless `## Scopo` needs them (System Settings > General > Sharing; `sudo systemsetup -setremotelogin off`). A dev server on `*:3000` is reachable from the whole Wi-Fi: bind it to `127.0.0.1`. With Remote Login on, `PasswordAuthentication no` in `/etc/ssh/sshd_config.d/100-hardening.conf`, then `sudo launchctl kickstart -k system/com.openssh.sshd` with a second session open.

## Logins (`auth_log`)

`Accepted` SSH from unknown IPs: 🔴, ask now. Also: sudo at odd hours, authentication failures in bursts, screen sharing connections the user did not make, XProtect detections or remediations.

## Backups (`backups`)

Time Machine (or another tool) with a backup under 7 days, encrypted destination, and a restore tested at least once.
