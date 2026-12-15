# Debian / Ubuntu / Raspberry Pi OS checks

For each area: what the snapshot section shows, what **good** looks like, and the fix. Fixes are proposals for the brief. Run them only after the checkpoint.

## Patch state (`updates`)

The collector does not run `apt update` (read-only), so `upgradable_count` is only as fresh as `last_apt_update`. If that is older than a day, run `sudo apt update` first (harmless, but ask in step 4 or note the gap).

Good: no security upgrades pending, `reboot_required: no`, running kernel = newest installed kernel.

Fix: `sudo apt update && sudo apt full-upgrade`, then reboot if required (ask: it is a server). Running kernel older than installed = patched on disk but not in memory.

## Automatic updates (`auto_updates`)

Good: `unattended-upgrades` installed, `20auto-upgrades` with both values `"1"`, security origin enabled, recent log lines without errors.

Fix:
```bash
sudo apt install unattended-upgrades apt-listchanges
sudo dpkg-reconfigure -plow unattended-upgrades       # writes 20auto-upgrades
```
Optional in `/etc/apt/apt.conf.d/52unattended-upgrades-local`:
```
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "04:30";
Unattended-Upgrade::Remove-Unused-Kernel-Packages "true";
```
Automatic reboot is the user's call: propose it, explain the trade-off (patched kernel vs downtime). Also: Docker images do not update with apt. Propose `docker compose pull && docker compose up -d` on a schedule, or a tool like Watchtower/diun only for non-critical containers. Snap refreshes on its own; Flatpak needs `flatpak update -y` on a timer.

## Exposure (`drift:listening`, `listening_processes`, `firewall`, `docker`, `tailscale`)

Good: only SSH (and whatever the user intends to serve) listens on non-loopback addresses; firewall default-deny incoming; Docker ports bound to `127.0.0.1` or the Tailscale IP; no unintended `tailscale funnel`.

Docker gotcha: `ports: "5432:5432"` publishes on `0.0.0.0` and Docker's iptables rules run **before** ufw, so ufw says "deny" while the port is open. Fix in compose: `"127.0.0.1:5432:5432"` (or the tailnet IP), or remove `ports:` and use an internal network.

ufw baseline (open a second SSH session before enabling):
```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow in on tailscale0            # tailnet only
sudo ufw allow from 192.168.1.0/24 to any port 22 proto tcp   # LAN SSH, adjust subnet
sudo ufw enable
```
Unused services: `sudo systemctl disable --now <unit>`, and `apt purge` if not needed at all. See [exposure.md](exposure.md) for testing from another machine.

## SSH (`ssh`)

Good: `permitrootlogin no` (or `prohibit-password`), `passwordauthentication no`, `kbdinteractiveauthentication no`, `maxauthtries` ≤ 4, optionally `listenaddress` = Tailscale IP. fail2ban or sshguard active if SSH is reachable from the internet.

Fix in `/etc/ssh/sshd_config.d/99-hardening.conf`, then `sudo sshd -t && sudo systemctl reload ssh`, with a second session open and a test login before closing the first. Never reload sshd with a config that `sshd -t` rejects.

## Users, sudo, keys (`drift:users`, `drift:sudoers`, `drift:authorized_keys`)

Good: every UID 0 / ≥ 1000 account known to the user, no extra UID 0 besides root, no `EMPTY PASSWORD`, `NOPASSWD` only where the user wants it, every key fingerprint recognised. Members of `docker` are effectively root: count them as sudoers.

## Persistence (`drift:persistence`)

For any unit, timer or cron entry the user does not recognise: `systemctl cat <unit>`, check `ExecStart` path, `dpkg -S <binary>` (owned by a package?), and `debsums -c` for modified package files. Red flags: binaries in `/tmp`, `/dev/shm`, `/var/tmp`, hidden dot-dirs; anything in `/etc/ld.so.preload`; crontabs for system users; units created recently (`ls -lt /etc/systemd/system`).

## Intrusion indicators (`auth_log`, `failed_services`)

- `Accepted publickey|password for X from <IP>`: every source IP should be the user's LAN, tailnet (100.64.0.0/10) or known. Unknown = Critical, ask now.
- Thousands of `Failed password` from the internet = SSH exposed publicly: an exposure finding, not an intrusion by itself.
- `useradd`/`usermod` the user did not perform; sudo by unexpected accounts.
- Failed security services (fail2ban, unattended-upgrades, backup timers) are findings too.
- Deeper scan on request: `rkhunter --check --sk`, `chkrootkit`, `lynis audit system` (ask before installing; they produce false positives, so verify each hit).

## Integrity (`integrity`)

Good: Secure Boot enabled where the hardware supports it, LUKS on laptops and on servers holding personal data, AppArmor loaded and enforcing, `kernel.randomize_va_space = 2`, `rp_filter` 1 or 2, `accept_redirects = 0`, `ip_forward = 0` unless the host routes (Docker and Tailscale exit nodes need it: not a finding then). Raspberry Pi has no Secure Boot and usually no LUKS: list as accepted risk, not as a finding.

## Backups (`backups`)

Good: a backup tool with a timer, last run recent and successful, an off-site or offline copy. Ask when the last restore test was.
