#!/usr/bin/env bash
# Read-only security snapshot of a Debian / Ubuntu / Raspberry Pi OS host.
# Output: plain text, one "=== name ===" header per section, on stdout.
# Sections prefixed "drift:" are compared against the baseline by report.py,
# so they only contain stable lines (no PIDs, counters or timestamps).
# Set AUDIT_SUDO=1 to use passwordless sudo for root-only sections.
# This script never changes system state.
set -u
export LC_ALL=C

section() { printf '\n=== %s ===\n' "$1"; }
have() { command -v "$1" >/dev/null 2>&1; }

SUDO=""
if [ "${AUDIT_SUDO:-0}" = "1" ] && sudo -n true 2>/dev/null; then
  SUDO="sudo -n"
fi
[ "$(id -u)" = "0" ] && SUDO=""
as_root() { if [ -n "$SUDO" ] || [ "$(id -u)" = "0" ]; then $SUDO "$@"; else echo "(skipped: needs root, rerun with AUDIT_SUDO=1)"; fi; }

section meta
echo "host: $(hostname -s 2>/dev/null || hostname)"
echo "collected_utc: $(date -u +%FT%TZ)"
echo "collector: collect_debian.sh"
echo "root_access: $([ -n "$SUDO" ] || [ "$(id -u)" = "0" ] && echo yes || echo no)"
grep -E '^(PRETTY_NAME|VERSION_CODENAME)=' /etc/os-release 2>/dev/null
echo "kernel: $(uname -r) $(uname -m)"
uptime 2>/dev/null

section updates
if have apt-get; then
  for f in /var/lib/apt/periodic/update-success-stamp /var/cache/apt/pkgcache.bin; do
    [ -e "$f" ] && echo "last_apt_update: $(date -u -r "$f" +%FT%TZ) ($f)" && break
  done
  up=$(apt list --upgradable 2>/dev/null | grep -v '^Listing')
  echo "upgradable_count: $(printf '%s\n' "$up" | grep -c . )"
  echo "security_upgradable_count: $(printf '%s\n' "$up" | grep -ci -- '-security')"
  printf '%s\n' "$up" | head -n 40
fi
[ -f /var/run/reboot-required ] && echo "reboot_required: yes ($(tr '\n' ' ' < /var/run/reboot-required.pkgs 2>/dev/null))" || echo "reboot_required: no"
echo "running_kernel: $(uname -r)"
echo "newest_installed_kernel: $(ls -1 /boot/vmlinuz-* 2>/dev/null | sed 's|/boot/vmlinuz-||' | sort -V | tail -n 1)"

section auto_updates
dpkg -s unattended-upgrades >/dev/null 2>&1 && echo "unattended-upgrades: installed" || echo "unattended-upgrades: NOT installed"
cat /etc/apt/apt.conf.d/20auto-upgrades 2>/dev/null
grep -hE '^\s*"\$\{distro_id\}|Origins-Pattern|origin=' /etc/apt/apt.conf.d/50unattended-upgrades 2>/dev/null | grep -v '^\s*//' | head -n 10
have systemctl && systemctl is-enabled apt-daily-upgrade.timer 2>/dev/null | sed 's/^/apt-daily-upgrade.timer: /'
tail -n 5 /var/log/unattended-upgrades/unattended-upgrades.log 2>/dev/null
have flatpak && echo "flatpak_apps: $(flatpak list --app 2>/dev/null | wc -l)"
have snap && snap refresh --time 2>/dev/null | head -n 4

section drift:listening
# proto + local address only: stable across reboots.
if have ss; then
  ss -tulnH 2>/dev/null | awk '{print $1, $5}' | sort -u
elif have netstat; then
  netstat -tuln 2>/dev/null | awk 'NR>2 {print $1, $4}' | sort -u
else
  echo "(gap: neither ss nor netstat installed)"
fi

section listening_processes
if have ss; then as_root ss -tulpnH 2>/dev/null | awk '{print $1, $5, $7}' | sort -u; fi

section firewall
if have ufw; then as_root ufw status verbose 2>&1 | head -n 40; fi
if have nft; then as_root nft list ruleset 2>&1 | head -n 80; fi
if have iptables && ! have nft; then as_root iptables -S 2>&1 | head -n 60; fi
have systemctl && systemctl is-active fail2ban 2>/dev/null | sed 's/^/fail2ban: /'
have fail2ban-client && as_root fail2ban-client status 2>&1 | head -n 5

section docker
if have docker; then
  docker ps --format '{{.Names}}\t{{.Image}}\t{{.Ports}}' 2>&1 | head -n 40
  echo "note: ports published on 0.0.0.0 bypass ufw (Docker writes its own iptables rules)"
else
  echo "docker: not installed"
fi

section tailscale
if have tailscale; then
  tailscale status 2>&1 | head -n 20
  echo "--- serve"; tailscale serve status 2>&1 | head -n 10
  echo "--- funnel"; tailscale funnel status 2>&1 | head -n 10
else
  echo "tailscale: not installed"
fi

section ssh
if [ -e /etc/ssh/sshd_config ]; then
  have systemctl && systemctl is-active ssh sshd 2>/dev/null | head -n 1 | sed 's/^/sshd_active: /'
  if [ -n "$SUDO" ] || [ "$(id -u)" = "0" ]; then
    $SUDO sshd -T 2>/dev/null | grep -Ei '^(port|listenaddress|permitrootlogin|passwordauthentication|kbdinteractiveauthentication|pubkeyauthentication|permitemptypasswords|x11forwarding|allowusers|allowgroups|maxauthtries) '
  else
    echo "(effective config needs root; showing explicit settings)"
    grep -hEi '^\s*(Port|ListenAddress|PermitRootLogin|PasswordAuthentication|KbdInteractiveAuthentication|PubkeyAuthentication|PermitEmptyPasswords|X11Forwarding|AllowUsers|AllowGroups|MaxAuthTries)\b' /etc/ssh/sshd_config /etc/ssh/sshd_config.d/*.conf 2>/dev/null
  fi
else
  echo "sshd: not installed"
fi

section drift:users
awk -F: '($3==0 || $3>=1000) && $3!=65534 {print "user:", $1, "uid="$3, "shell="$7}' /etc/passwd
for g in sudo adm docker wheel; do
  getent group "$g" >/dev/null 2>&1 && echo "group $g: $(getent group "$g" | cut -d: -f4)"
done
as_root awk -F: '($2=="" ) {print "EMPTY PASSWORD:", $1}' /etc/shadow 2>/dev/null

section drift:sudoers
as_root grep -rhEv '^\s*(#|$|Defaults)' /etc/sudoers /etc/sudoers.d 2>/dev/null

section drift:authorized_keys
for home in /root /home/*; do
  f="$home/.ssh/authorized_keys"
  if [ -r "$f" ]; then
    ssh-keygen -lf "$f" 2>/dev/null | awk -v f="$f" '{print f, $1, $2, $NF}'
  elif [ -e "$f" ]; then
    echo "$f (not readable without root)"
  fi
done

section drift:persistence
if have systemctl; then
  systemctl list-unit-files --type=service --state=enabled --no-legend 2>/dev/null | awk '{print "service:", $1}'
  systemctl list-unit-files --type=timer --state=enabled --no-legend 2>/dev/null | awk '{print "timer:", $1}'
  systemctl --user list-unit-files --state=enabled --no-legend 2>/dev/null | awk '{print "user-unit:", $1}'
fi
find /etc/cron.d /etc/cron.hourly /etc/cron.daily /etc/cron.weekly /etc/cron.monthly -type f 2>/dev/null | sort | sed 's/^/cron: /'
crontab -l ${SUDO_USER:+-u "$SUDO_USER"} 2>/dev/null | grep -Ev '^\s*(#|$)' | sed 's/^/user-crontab: /'
ls -1 /var/spool/cron/crontabs 2>/dev/null | sed 's/^/crontab-owner: /'
grep -hv '^\s*#' /etc/ld.so.preload 2>/dev/null | sed 's/^/LD_PRELOAD: /'

section failed_services
have systemctl && systemctl --failed --no-legend 2>/dev/null

section auth_log
if have journalctl; then
  as_root journalctl -S -7d --no-pager -o short-iso _COMM=sshd 2>/dev/null \
    | grep -E 'Accepted|Failed password|Invalid user|authentication failure' | tail -n 100
  echo "--- failed ssh attempts last 7d: $(as_root journalctl -S -7d --no-pager _COMM=sshd 2>/dev/null | grep -cE 'Failed password|Invalid user')"
  echo "--- sudo last 7d"
  as_root journalctl -S -7d --no-pager -o short-iso _COMM=sudo 2>/dev/null | grep -E 'COMMAND|incorrect password|NOT in sudoers' | tail -n 60
  echo "--- local login failures last 7d (console, su, screen unlock)"
  as_root journalctl -S -7d --no-pager -o short-iso 2>/dev/null | grep -E 'pam_unix\((login|su|su-l|gdm-password|lightdm):auth\): authentication failure|FAILED (LOGIN|SU)' | tail -n 30
  echo "--- firewall blocks last 7d: $(as_root journalctl -k -S -7d --no-pager 2>/dev/null | grep -c 'UFW BLOCK')"
  echo "--- user/group changes last 30d"
  as_root journalctl -S -30d --no-pager -o short-iso 2>/dev/null | grep -E 'useradd|usermod|groupadd|new user|new group|passwd\[' | tail -n 20
elif [ -r /var/log/auth.log ]; then
  grep -E 'Accepted|Failed password|Invalid user|sudo:' /var/log/auth.log | tail -n 60
fi
echo "--- last logins"
last -n 30 -a 2>/dev/null | head -n 31

section journal_errors
# Top error messages of the last 7 days, grouped: failing services and hardware show up here.
if have journalctl; then
  as_root journalctl -p err -S -7d --no-pager -o cat 2>/dev/null | sed -E 's/[0-9]+/N/g' | sort | uniq -c | sort -rn | head -n 25
fi

section integrity
have mokutil && mokutil --sb-state 2>&1 | head -n 1
lsblk -o NAME,TYPE,FSTYPE,MOUNTPOINT 2>/dev/null | grep -Ei 'crypt|luks' || echo "disk_encryption: no LUKS/crypt device found"
have aa-status && as_root aa-status 2>/dev/null | head -n 3
have getenforce && getenforce
for k in kernel.randomize_va_space net.ipv4.ip_forward net.ipv4.conf.all.accept_redirects net.ipv4.conf.all.rp_filter kernel.unprivileged_bpf_disabled fs.protected_symlinks; do
  printf '%s = %s\n' "$k" "$(sysctl -n "$k" 2>/dev/null || echo n/a)"
done
have debsums && echo "debsums_changed: $(as_root debsums -c 2>/dev/null | head -n 20)"

section backups
ls -ld /var/backups 2>/dev/null
for t in restic borg rsnapshot timeshift duplicity; do have "$t" && echo "backup_tool: $t"; done
have systemctl && systemctl list-timers --all --no-legend 2>/dev/null | grep -Ei 'backup|restic|borg|rsnapshot|syncer' | head -n 10

echo
echo "=== end ==="
