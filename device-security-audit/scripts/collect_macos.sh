#!/usr/bin/env bash
# Read-only security snapshot of a macOS host.
# Output: plain text, one "=== name ===" header per section, on stdout.
# Sections prefixed "drift:" are compared against the baseline by report.py,
# so they only contain stable lines (no PIDs, counters or timestamps).
# Set AUDIT_SUDO=1 to use passwordless sudo (run `sudo -v` first) for root-only sections.
# Pass --slow (or AUDIT_SLOW=1) to also run `softwareupdate -l` (contacts Apple, can take a minute).
# This script never changes system state.
set -u
export LC_ALL=C

[ "${1:-}" = "--slow" ] && AUDIT_SLOW=1
section() { printf '\n=== %s ===\n' "$1"; }
have() { command -v "$1" >/dev/null 2>&1; }

SUDO=""
if [ "${AUDIT_SUDO:-0}" = "1" ] && sudo -n true 2>/dev/null; then
  SUDO="sudo -n"
fi
[ "$(id -u)" = "0" ] && SUDO=""
as_root() { if [ -n "$SUDO" ] || [ "$(id -u)" = "0" ]; then $SUDO "$@"; else echo "(skipped: needs root, rerun with AUDIT_SUDO=1)"; fi; }

# When run with sudo, still inspect the invoking user's home.
USER_HOME=$(eval echo "~${SUDO_USER:-$(id -un)}")
# Homebrew and mas refuse to run as root: run them as the invoking user.
# Security: as root, run only root-owned system binaries; Homebrew, Docker and Tailscale
# live in user-writable places and run only as the invoking user.
USER_PATH="/opt/homebrew/bin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
if [ "$(id -u)" = "0" ]; then export PATH="/usr/sbin:/usr/bin:/sbin:/bin:/usr/libexec"; fi
as_user() {
  if [ "$(id -u)" = "0" ]; then
    [ -n "${SUDO_USER:-}" ] && sudo -u "$SUDO_USER" -H env PATH="$USER_PATH" "$@"
  else env PATH="$USER_PATH" "$@"; fi
}
uhave() { as_user /bin/bash -c "command -v $1" >/dev/null 2>&1; }
BREW=""; for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do [ -x "$b" ] && BREW=$b && break; done
FW=/usr/libexec/ApplicationFirewall/socketfilterfw
TS=tailscale
uhave tailscale || TS=/Applications/Tailscale.app/Contents/MacOS/Tailscale

section meta
echo "host: $(scutil --get LocalHostName 2>/dev/null || hostname -s)"
echo "collected_utc: $(date -u +%FT%TZ)"
echo "collector: collect_macos.sh"
echo "root_access: $([ -n "$SUDO" ] || [ "$(id -u)" = "0" ] && echo yes || echo no)"
sw_vers 2>/dev/null
echo "arch: $(uname -m)"
uptime

section updates
for k in AutomaticCheckEnabled AutomaticDownload AutomaticallyInstallMacOSUpdates CriticalUpdateInstall ConfigDataInstall; do
  printf '%s = %s\n' "$k" "$(defaults read /Library/Preferences/com.apple.SoftwareUpdate "$k" 2>/dev/null || echo unset)"
done
printf 'AppStore AutoUpdate = %s\n' "$(defaults read /Library/Preferences/com.apple.commerce AutoUpdate 2>/dev/null || echo unset)"
if [ "${AUDIT_SLOW:-0}" = "1" ]; then
  softwareupdate -l 2>&1 | head -n 30
else
  echo "(softwareupdate -l skipped; set AUDIT_SLOW=1)"
fi
if [ -n "$BREW" ]; then
  echo "--- brew outdated"
  as_user "$BREW" outdated --verbose 2>/dev/null | head -n 60
fi
uhave mas && { echo "--- mas outdated"; as_user mas outdated 2>/dev/null | head -n 30; }
have xprotect && xprotect version 2>/dev/null | head -n 3

section integrity
csrutil status 2>&1
echo "gatekeeper: $(spctl --status 2>&1)"
echo "filevault: $(fdesetup status 2>&1 | head -n 1)"
echo "firewall: $($FW --getglobalstate 2>&1)"
echo "stealth: $($FW --getstealthmode 2>&1)"
echo "block_all: $($FW --getblockall 2>&1)"
echo "allow_signed: $($FW --getallowsigned 2>&1 | tr '\n' ' ')"
echo "lockdown_mode: $(defaults read .GlobalPreferences LDMGlobalEnabled 2>/dev/null || echo off)"
echo "screen_lock_delay: $(sysadminctl -screenLock status 2>&1 | tail -n 1)"
echo "guest_account: $(defaults read /Library/Preferences/com.apple.loginwindow GuestEnabled 2>/dev/null || echo unset)"
echo "autologin_user: $(defaults read /Library/Preferences/com.apple.loginwindow autoLoginUser 2>/dev/null || echo none)"

section sharing
# Remote Login, Screen Sharing, File Sharing, Remote Management, AirPlay receiver
launchctl print-disabled system 2>/dev/null | grep -Ei 'ssh|screensharing|smbd|ARDAgent|AppleFileServer' | head -n 10
launchctl list 2>/dev/null | awk '{print $3}' | grep -Ei 'com\.openssh\.sshd|screensharing|smbd|ARDAgent|AirPlayXPCHelper' | sort -u | sed 's/^/loaded: /'
as_root systemsetup -getremotelogin 2>/dev/null
as_root sharing -l 2>/dev/null | grep -E '^name|shared' | head -n 20

section drift:listening
# command + address only: stable across restarts.
lsof -nP -iTCP -sTCP:LISTEN 2>/dev/null | awk 'NR>1 {print "tcp", $1, $9}' | sort -u
lsof -nP -iUDP 2>/dev/null | awk 'NR>1 && $9 !~ /->/ {print "udp", $1, $9}' | grep -Ev ':\*$' | sort -u

section listening_all_users
as_root lsof -nP -iTCP -sTCP:LISTEN 2>/dev/null | awk 'NR>1 {print $1, $3, $9}' | sort -u

section docker
if uhave docker; then
  as_user docker ps --format '{{.Names}}\t{{.Image}}\t{{.Ports}}' 2>&1 | head -n 40
else
  echo "docker: not installed"
fi

section tailscale
if uhave "$TS" || [ -x "$TS" ]; then
  as_user "$TS" status 2>&1 | head -n 20
  echo "--- serve"; as_user "$TS" serve status 2>&1 | head -n 10
  echo "--- funnel"; as_user "$TS" funnel status 2>&1 | head -n 10
else
  echo "tailscale: not installed"
fi

section ssh
if [ -e /etc/ssh/sshd_config ]; then
  grep -hEi '^\s*(Port|ListenAddress|PermitRootLogin|PasswordAuthentication|KbdInteractiveAuthentication|PubkeyAuthentication|PermitEmptyPasswords|AllowUsers|AllowGroups)\b' /etc/ssh/sshd_config /etc/ssh/sshd_config.d/*.conf 2>/dev/null || echo "(no explicit sshd settings: macOS defaults)"
fi

section drift:users
dscl . list /Users UniqueID 2>/dev/null | awk '$2>=500 || $2==0 {print "user:", $1, "uid="$2}'
echo "admin: $(dscl . read /Groups/admin GroupMembership 2>/dev/null | cut -d: -f2)"
echo "ssh_access_group: $(dscl . read /Groups/com.apple.access_ssh GroupMembership 2>/dev/null | cut -d: -f2)"

section drift:authorized_keys
for f in "$USER_HOME/.ssh/authorized_keys" /var/root/.ssh/authorized_keys; do
  [ -r "$f" ] && ssh-keygen -lf "$f" 2>/dev/null | awk -v f="$f" '{print f, $1, $2, $NF}'
done

section drift:persistence
for d in "$USER_HOME/Library/LaunchAgents" /Library/LaunchAgents /Library/LaunchDaemons; do
  ls -1 "$d" 2>/dev/null | sed "s|^|$d/|"
done
crontab -l ${SUDO_USER:+-u "$SUDO_USER"} 2>/dev/null | grep -Ev '^\s*(#|$)' | sed 's/^/user-crontab: /'
ls -1 /Library/StartupItems 2>/dev/null | sed 's/^/StartupItem: /'
osascript -e 'tell application "System Events" to get the name of every login item' 2>/dev/null | tr ',' '\n' | sed 's/^ */login-item: /'
as_root profiles list 2>/dev/null | grep -i 'profileIdentifier' | sed 's/^.*profileIdentifier: */profile: /'

section persistence_btm
# Background Task Management database (all login/background items incl. third-party), root only.
as_root sfltool dumpbtm 2>/dev/null | grep -E 'Name:|Developer Name:|Disposition:' | head -n 80

section auth_log
# 7-day window. Unified log queries are slow-ish (tens of seconds) but this is a weekly run.
log show --last 7d --style compact --predicate '(process == "sshd") && (eventMessage CONTAINS "Accepted" OR eventMessage CONTAINS "Failed" OR eventMessage CONTAINS "Invalid")' 2>/dev/null | tail -n 100
echo "--- failed ssh attempts last 7d: $(log show --last 7d --style compact --predicate 'process == "sshd" AND (eventMessage CONTAINS "Failed" OR eventMessage CONTAINS "Invalid")' 2>/dev/null | grep -c 'sshd')"
echo "--- sudo last 7d"
log show --last 7d --style compact --predicate 'process == "sudo"' 2>/dev/null | grep -E 'COMMAND|incorrect|NOT in sudoers' | tail -n 60
echo "--- authentication failures last 7d (login window, screen unlock, admin prompts)"
log show --last 7d --style compact --predicate '(process == "authd" OR process == "loginwindow" OR process == "opendirectoryd") AND eventMessage CONTAINS[c] "fail"' 2>/dev/null | tail -n 40
echo "--- screen sharing / remote management last 7d"
log show --last 7d --style compact --predicate 'process == "screensharingd" OR process == "ARDAgent"' 2>/dev/null | grep -Ei 'authenticat|connect' | tail -n 30
echo "--- XProtect / malware remediation last 7d"
log show --last 7d --style compact --predicate 'subsystem BEGINSWITH "com.apple.XProtect" OR process BEGINSWITH "XProtect"' 2>/dev/null | grep -Ei 'detect|remediat|malware|blocked' | tail -n 30
echo "--- user/group changes last 7d"
log show --last 7d --style compact --predicate 'process == "dscl" OR process == "sysadminctl" OR (process == "opendirectoryd" AND eventMessage CONTAINS[c] "created")' 2>/dev/null | tail -n 20
echo "--- last logins"
last -30 2>/dev/null

section unsigned_apps
# Apps in /Applications that fail Gatekeeper assessment (slow-ish: capped at 60 apps).
ls -1d /Applications/*.app 2>/dev/null | head -n 60 | while read -r app; do
  spctl --assess --type execute "$app" >/dev/null 2>&1 || echo "rejected: $app"
done

section backups
tmutil destinationinfo 2>/dev/null | grep -E 'Name|Kind' | head -n 6
echo "time_machine_latest: $(tmutil latestbackup 2>/dev/null || echo none/unknown)"

echo
echo "=== end ==="
