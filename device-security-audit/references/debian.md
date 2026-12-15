# Debian / Ubuntu: judging rows and fixes

Fixes go into the brief and the plan; they are applied only in an interactive session ([interactive.md](interactive.md)).

## Rows from tools

- **Lynis** (`lynis`, `hardening`): each row has a test ID. The suggestion text plus `https://cisofy.com/lynis/controls/<ID>/` give the reason and the fix; quote both instead of writing your own.
- **ssh-audit** (`ssh`): weak algorithms are removed with `KexAlgorithms`, `Ciphers`, `MACs`, `HostKeyAlgorithms` lines in `/etc/ssh/sshd_config.d/99-hardening.conf` (the section holds the JSON with each algorithm's notes).
- **update.sh TODO**: `restart` → `sudo systemctl restart <units>`; `reboot` / held-back apt / `cve` (debsecan) → `sudo apt full-upgrade` after reading what it removes, then reboot.

## Exposure (`drift:listening`, `docker`, `tailscale`)

Good: only what `## Scopo` names listens beyond loopback; Docker ports bound to `127.0.0.1` or the tailnet IP; no funnel the user did not ask for.

Docker gotcha: `ports: "5432:5432"` publishes on `0.0.0.0` and Docker's iptables rules run before ufw, so ufw says "deny" while the port is open. Fix in compose: `"127.0.0.1:5432:5432"`, or drop `ports:` and use an internal network.

Unused service: `sudo systemctl disable --now <unit>`, `apt purge` if not needed at all.

## SSH and firewall changes

Anything touching sshd or a default-deny firewall: open a second session first, `sudo sshd -t` before `sudo systemctl reload ssh`, test a new login before closing the old one.

## Users, sudo, keys, persistence (`drift:*`)

Every UID 0 / ≥ 1000 account, sudo member and key fingerprint must be one the user recognises. Members of `docker` are effectively root. For an unknown unit, timer or cron entry: `systemctl cat <unit>`, `dpkg -S <binary>` (owned by a package?). Red flags: binaries in `/tmp`, `/dev/shm`, `/var/tmp`, hidden dot-dirs, anything in `/etc/ld.so.preload`, crontabs of system users.

## Logins (`auth_log`, `journal_errors`)

- `Accepted ... from <IP>` outside LAN / tailnet (100.64.0.0/10) / known places: 🔴, ask now.
- Thousands of failed passwords from the internet: SSH is exposed (exposure finding), not an intrusion by itself; key-only login plus fail2ban or tailnet-only SSH.
- `useradd` / `usermod` / sudo by accounts the user did not expect.
- Repeating journal errors: a failing service or disk; name it in the brief.

## Backups (`backups`)

Good: a backup tool with a timer, last run recent and successful, an off-site or offline copy. Ask when a restore was last tested.
