#!/usr/bin/env python3
"""Turn a collector snapshot into a compact, rule-checked posture summary.

The agent reads THIS output (about 30 lines) instead of the raw snapshot
(hundreds of lines). Raw sections are opened only for FAIL / WARN / GAP rows:

    report.py snapshot.txt                    # summary (+ drift if a baseline exists)
    report.py snapshot.txt --section ssh      # print one raw section
    report.py snapshot.txt --accept-baseline  # store as approved baseline

Statuses: FAIL = fix it, WARN = look at it, GAP = could not check,
INFO = context for the agent, OK = checked and fine.
Python 3.8+, standard library only. Never modifies the system.
"""
from __future__ import annotations

import argparse
import datetime as dt
import ipaddress
import os
import re
import shutil
import sys
from pathlib import Path

STATE = Path(os.environ.get("AUDIT_STATE_DIR", "~/.security-audit")).expanduser()
ORDER = {"FAIL": 0, "WARN": 1, "GAP": 2, "INFO": 3, "OK": 4}
TAILNET4 = ipaddress.ip_network("100.64.0.0/10")
TAILNET6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")


def parse(text: str) -> dict[str, list[str]]:
    out, cur = {}, None
    for line in text.splitlines():
        m = re.match(r"^=== (.+?) ===$", line)
        if m:
            cur = m.group(1)
            out.setdefault(cur, [])
        elif cur and line.strip():
            out[cur].append(line.rstrip())
    out.pop("end", None)
    return out


class Report:
    def __init__(self, s: dict[str, list[str]]):
        self.s, self.rows = s, []

    def add(self, status, area, msg, section=""):
        self.rows.append((status, area, msg, section))

    def lines(self, name):
        return self.s.get(name, [])

    def text(self, name):
        return "\n".join(self.lines(name))

    def kv(self, name, key):
        for l in self.lines(name):
            if l.startswith(key + ":") or l.startswith(key + " ="):
                return re.split(r"\s*[:=]\s*", l, maxsplit=1)[1].strip()
        return None

    def gap(self, name):
        return any("(skipped: needs root" in l or "(gap:" in l for l in self.lines(name))


def addr_scope(addr: str) -> str:
    """Classify a listen address 'host:port' -> loopback / tailnet / all / lan."""
    host = addr.rsplit(":", 1)[0].strip("[]").split("%")[0]
    if host in ("*", "0.0.0.0", "::", ""):
        return "all"
    if host == "localhost":
        return "loopback"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "lan"
    if ip.is_loopback:
        return "loopback"
    if ip in TAILNET4 or ip in TAILNET6:
        return "tailnet"
    return "lan"


def ip_is_known(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.is_private or a.is_loopback or a in TAILNET4 or a in TAILNET6


def check_exposure(r: Report, sect="drift:listening", port_field=-1):
    if r.gap(sect) or sect not in r.s:
        r.add("GAP", "exposure", "listening sockets not collected", sect)
        return
    wide, tail = [], []
    for l in r.lines(sect):
        parts = l.split()
        addr = parts[port_field]
        sc = addr_scope(addr)
        label = f"{parts[0]} {' '.join(parts[1:-1])} {addr}".replace("  ", " ")
        if sc in ("all", "lan"):
            wide.append(label)
        elif sc == "tailnet":
            tail.append(label)
    if wide:
        r.add("WARN", "exposure", f"{len(wide)} listener(s) on all/LAN interfaces: " + "; ".join(sorted(set(wide))[:12]), sect)
    else:
        r.add("OK", "exposure", "nothing listens beyond loopback/tailnet", sect)
    if tail:
        r.add("INFO", "exposure", "tailnet-only: " + "; ".join(sorted(set(tail))[:8]), sect)


def check_common(r: Report):
    d = r.text("docker")
    if "not installed" not in d and d:
        pub = [l for l in r.lines("docker") if re.search(r"(0\.0\.0\.0|\[?::\]?):\d+->", l)]
        if pub:
            r.add("FAIL", "docker", f"{len(pub)} container(s) publish on all interfaces (bypasses host firewall): "
                  + "; ".join(l.split("\t")[0] + " " + l.split("\t")[-1] for l in pub)[:400], "docker")
        else:
            r.add("OK", "docker", "no container port published on all interfaces", "docker")
    t = r.text("tailscale")
    if t and "not installed" not in t:
        if re.search(r"Funnel on", t):
            r.add("WARN", "tailscale", "Funnel ON: something is public on the internet", "tailscale")
        else:
            r.add("OK", "tailscale", "no funnel", "tailscale")
    # SSH logins
    acc = {}
    for l in r.lines("auth_log"):
        m = re.search(r"Accepted (\S+) for (\S+) from (\S+)", l)
        if m:
            acc.setdefault((m.group(2), m.group(3), m.group(1)), 0)
            acc[(m.group(2), m.group(3), m.group(1))] += 1
    unknown = [k for k in acc if not ip_is_known(k[1])]
    if unknown:
        r.add("FAIL", "logins", "accepted SSH from public IP(s), confirm with user: "
              + "; ".join(f"{u}@{ip} ({how})" for u, ip, how in unknown), "auth_log")
    if acc:
        r.add("INFO", "logins", "accepted SSH: " + "; ".join(f"{u}@{ip} x{n}" for (u, ip, _), n in acc.items())[:300], "auth_log")
    m = re.search(r"failed ssh attempts last 7d: (\d+)", r.text("auth_log"))
    if m and int(m.group(1)) > 50:
        r.add("WARN", "logins", f"{m.group(1)} failed SSH attempts in 7d: SSH is reachable by scanners", "auth_log")
    if r.gap("auth_log"):
        r.add("GAP", "logins", "auth logs need root", "auth_log")
    xp = [l for l in r.lines("auth_log") if re.search(r"remediat|malware", l, re.I)]
    if xp:
        r.add("WARN", "malware", f"{len(xp)} XProtect detection/remediation line(s) in 7d", "auth_log")
    je = r.lines("journal_errors")
    if je:
        r.add("INFO", "errors", "top journal errors 7d: " + " | ".join(l.strip()[:80] for l in je[:3]), "journal_errors")
    if r.lines("drift:authorized_keys"):
        r.add("INFO", "keys", f"{len(r.lines('drift:authorized_keys'))} authorized SSH key(s): user must recognise each", "drift:authorized_keys")


def check_debian(r: Report):
    sec = r.kv("updates", "security_upgradable_count")
    allc = r.kv("updates", "upgradable_count")
    if sec is None:
        r.add("GAP", "patches", "apt data missing", "updates")
    elif int(sec) > 0:
        r.add("FAIL", "patches", f"{sec} security updates pending ({allc} total)", "updates")
    elif allc and int(allc) > 0:
        r.add("WARN", "patches", f"{allc} non-security updates pending", "updates")
    else:
        r.add("OK", "patches", "no pending updates", "updates")
    last = r.kv("updates", "last_apt_update")
    if last:
        try:
            age = dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(last.split()[0].replace("Z", "+00:00"))
            if age.days >= 2:
                r.add("WARN", "patches", f"apt lists {age.days}d old: counts above unreliable, run `sudo apt update`", "updates")
        except ValueError:
            pass
    if r.kv("updates", "reboot_required") and r.kv("updates", "reboot_required").startswith("yes"):
        r.add("WARN", "patches", "reboot required: " + r.kv("updates", "reboot_required"), "updates")
    run, new = r.kv("updates", "running_kernel"), r.kv("updates", "newest_installed_kernel")
    if run and new and run != new:
        r.add("WARN", "patches", f"running kernel {run} older than installed {new}: reboot to apply", "updates")
    au = r.text("auto_updates")
    if "NOT installed" in au:
        r.add("FAIL", "auto-updates", "unattended-upgrades not installed", "auto_updates")
    elif re.search(r'Unattended-Upgrade\s+"1"', au):
        r.add("OK", "auto-updates", "unattended-upgrades enabled", "auto_updates")
    else:
        r.add("FAIL", "auto-updates", "unattended-upgrades installed but not enabled in 20auto-upgrades", "auto_updates")
    check_exposure(r, "drift:listening", -1)
    fw = r.text("firewall")
    if r.gap("firewall"):
        r.add("GAP", "firewall", "rules need root", "firewall")
    elif "Status: active" in fw:
        r.add("OK", "firewall", "ufw active" + (" (default deny incoming)" if "deny (incoming)" in fw else ""), "firewall")
    elif re.search(r"hook input.*policy drop", fw):
        r.add("OK", "firewall", "nftables input policy drop", "firewall")
    else:
        r.add("FAIL", "firewall", "no active default-deny firewall found", "firewall")
    if "fail2ban: active" in fw:
        r.add("INFO", "firewall", "fail2ban active", "firewall")
    ssh = r.text("ssh")
    if "not installed" in ssh:
        r.add("OK", "ssh", "sshd not installed", "ssh")
    else:
        low = ssh.lower()
        if re.search(r"permitrootlogin yes", low):
            r.add("FAIL", "ssh", "PermitRootLogin yes", "ssh")
        if re.search(r"passwordauthentication yes", low):
            r.add("FAIL", "ssh", "password login enabled", "ssh")
        elif "passwordauthentication" not in low:
            r.add("WARN", "ssh", "PasswordAuthentication not set explicitly (default yes)", "ssh")
        if "effective config needs root" in ssh:
            r.add("GAP", "ssh", "effective sshd config needs root, only explicit lines checked", "ssh")
        if not re.search(r"permitrootlogin yes|passwordauthentication yes", low) and "passwordauthentication no" in low:
            r.add("OK", "ssh", "key-only login, no root password login", "ssh")
    users = r.lines("drift:users")
    roots = [l for l in users if "uid=0 " in l + " " and not l.startswith("user: root ")]
    if roots:
        r.add("FAIL", "users", "extra UID 0 account(s): " + "; ".join(roots), "drift:users")
    empty = [l for l in users if l.startswith("EMPTY PASSWORD")]
    if empty:
        r.add("FAIL", "users", "; ".join(empty), "drift:users")
    humans = [l.split()[1] for l in users if l.startswith("user:") and not re.search(r"nologin|/false$", l)]
    groups = [l for l in users if l.startswith("group ") and l.split(":", 1)[1].strip()]
    r.add("INFO", "users", f"login users: {', '.join(humans)} | " + " | ".join(groups), "drift:users")
    # The skill's own rule (only its two root-owned scripts) is expected, not a finding.
    nopw = [l for l in r.lines("drift:sudoers") if "NOPASSWD" in l and "/opt/device-security-audit/" not in l]
    if nopw:
        r.add("WARN", "users", "NOPASSWD sudo: " + "; ".join(nopw), "drift:sudoers")
    pre = [l for l in r.lines("drift:persistence") if l.startswith("LD_PRELOAD")]
    if pre:
        r.add("FAIL", "persistence", "/etc/ld.so.preload is set (rootkit technique): " + "; ".join(pre), "drift:persistence")
    p = r.lines("drift:persistence")
    r.add("INFO", "persistence", f"{sum(l.startswith('service:') for l in p)} services, "
          f"{sum(l.startswith('timer:') for l in p)} timers, {sum(l.startswith('cron') for l in p)} cron entries enabled; "
          "unknown ones need a look", "drift:persistence")
    if r.lines("failed_services"):
        r.add("WARN", "services", "failed units: " + "; ".join(l.split()[0] for l in r.lines("failed_services")), "failed_services")
    integ = r.text("integrity")
    if "no LUKS/crypt device" in integ:
        r.add("WARN", "integrity", "no disk encryption (LUKS)", "integrity")
    if re.search(r"SecureBoot disabled", integ):
        r.add("INFO", "integrity", "Secure Boot disabled", "integrity")
    if re.search(r"kernel.randomize_va_space = [01]\b", integ):
        r.add("WARN", "integrity", "ASLR not fully enabled", "integrity")
    if "debsums_changed: /" in integ:
        r.add("WARN", "integrity", "package files modified (debsums)", "integrity")
    if not re.search(r"backup_tool:", r.text("backups")):
        r.add("WARN", "backups", "no known backup tool found", "backups")
    else:
        r.add("INFO", "backups", r.text("backups").replace("\n", "; ")[:200], "backups")


def check_macos(r: Report):
    keys = ["AutomaticCheckEnabled", "AutomaticDownload", "AutomaticallyInstallMacOSUpdates",
            "CriticalUpdateInstall", "ConfigDataInstall"]
    off = [k for k in keys if r.kv("updates", k) not in ("1", "true")]
    if off:
        r.add("FAIL", "auto-updates", "off/unset: " + ", ".join(off), "updates")
    else:
        r.add("OK", "auto-updates", "all macOS auto-update switches on", "updates")
    if r.kv("updates", "AppStore AutoUpdate") not in ("1", "true"):
        r.add("WARN", "auto-updates", "App Store auto-update off/unset", "updates")
    up = r.text("updates")
    if "softwareupdate -l skipped" in up:
        r.add("GAP", "patches", "pending macOS updates not checked (rerun with AUDIT_SLOW=1)", "updates")
    else:
        labels = re.findall(r"\* Label: (.+)", up)
        r.add("FAIL" if labels else "OK", "patches", ("pending: " + "; ".join(labels)) if labels else "macOS up to date", "updates")
    brew = [l for l in r.lines("updates") if re.match(r"^\S+ \(.+\) [<!]=? ", l)]
    if brew:
        r.add("WARN", "patches", f"{len(brew)} Homebrew packages outdated", "updates")
    integ = r.text("integrity")
    checks = [
        ("SIP", r"System Integrity Protection status: enabled", "FAIL"),
        ("Gatekeeper", r"gatekeeper: assessments enabled", "FAIL"),
        ("FileVault", r"FileVault is On", "FAIL"),
        ("firewall", r"firewall: .*enabled|State = [12]", "FAIL"),
        ("stealth mode", r"stealth: .*(on|enabled)", "WARN"),
    ]
    ok = []
    for name, rx, sev in checks:
        if re.search(rx, integ):
            ok.append(name)
        else:
            r.add(sev, "integrity", f"{name} off", "integrity")
    if ok:
        r.add("OK", "integrity", " ".join(ok) + " on", "integrity")
    if r.kv("integrity", "guest_account") in ("1", "true"):
        r.add("WARN", "integrity", "guest account enabled", "integrity")
    al = r.kv("integrity", "autologin_user")
    if al and al != "none":
        r.add("FAIL", "integrity", f"auto-login as {al}", "integrity")
    shared = [l.split(": ", 1)[1] for l in r.lines("sharing") if l.startswith("loaded: ")]
    if shared:
        r.add("WARN", "sharing", "sharing services loaded: " + ", ".join(shared), "sharing")
    else:
        r.add("OK", "sharing", "no remote login / screen / file sharing loaded", "sharing")
    check_exposure(r, "drift:listening", -1)
    ssh = r.text("ssh").lower()
    if "com.openssh.sshd" in " ".join(shared) and "passwordauthentication no" not in ssh:
        r.add("FAIL", "ssh", "Remote Login on with password auth allowed", "ssh")
    users = r.lines("drift:users")
    r.add("INFO", "users", "; ".join(l for l in users if l.startswith("admin:")) or "admin group unknown", "drift:users")
    p = r.lines("drift:persistence")
    third = [Path(l).name for l in p if "/Library/Launch" in l and not Path(l).name.startswith("com.apple.")]
    r.add("INFO", "persistence", f"{len(third)} third-party launch items: " + ", ".join(third[:15]), "drift:persistence")
    rej = r.lines("unsigned_apps")
    if rej:
        r.add("WARN", "apps", f"{len(rej)} app(s) rejected by Gatekeeper: " + ", ".join(Path(l.split(': ', 1)[-1]).stem for l in rej[:10]), "unsigned_apps")
    tm = r.kv("backups", "time_machine_latest")
    if not tm or "none" in tm:
        r.add("WARN", "backups", "no Time Machine backup found", "backups")
    else:
        r.add("OK", "backups", f"latest Time Machine: {Path(tm).name}", "backups")


def drift(cur, base):
    out = []
    for name in sorted({n for n in cur if n.startswith("drift:")} | {n for n in base if n.startswith("drift:")}):
        c, b = set(cur.get(name, [])), set(base.get(name, []))
        out += [f"+ {name[6:]}: {l}" for l in sorted(c - b)] + [f"- {name[6:]}: {l}" for l in sorted(b - c)]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("snapshot", type=Path)
    ap.add_argument("--section", help="print one raw section and exit")
    ap.add_argument("--accept-baseline", action="store_true", help="save snapshot as the approved baseline")
    ap.add_argument("--state-dir", type=Path, default=STATE)
    ap.add_argument("--all", action="store_true", help="also print OK rows one by one")
    a = ap.parse_args(argv)

    text = a.snapshot.read_text(errors="replace")
    s = parse(text)
    if a.section:
        print("\n".join(s.get(a.section, [f"(no section {a.section!r}; have: {', '.join(s)})"])))
        return 0
    r = Report(s)
    host = r.kv("meta", "host") or "unknown"
    base = a.state_dir.expanduser() / host / "baseline.txt"
    if a.accept_baseline:
        base.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(a.snapshot, base)
        print(f"baseline saved: {base}")
        return 0

    collector = r.kv("meta", "collector") or ""
    if "macos" in collector:
        check_macos(r)
        os_name = " ".join(l.split(":", 1)[1].strip() for l in r.lines("meta") if l.startswith(("ProductName", "ProductVersion")))
    else:
        check_debian(r)
        os_name = (re.search(r'PRETTY_NAME="(.+)"', r.text("meta")) or [None, "linux"])[1]
    check_common(r)

    print(f"HOST {host} | {os_name} | {r.kv('meta', 'collected_utc')} | root: {r.kv('meta', 'root_access')}")
    rows = sorted(r.rows, key=lambda x: ORDER[x[0]])
    for st, area, msg, sect in rows:
        if st != "OK" or a.all:
            print(f"{st:<4} {area:<12} {msg}" + (f"  [{sect}]" if sect and st != "INFO" else ""))
    oks = [f"{area}: {msg}" for st, area, msg, _ in rows if st == "OK"]
    if oks and not a.all:
        print("OK   " + " | ".join(oks))
    # Attack surface: deterministic count of ways in, tracked per day to show the trend.
    surf = {
        "listeners": len({l.split()[-1] for l in r.lines("drift:listening") if addr_scope(l.split()[-1]) in ("all", "lan")}) if not r.gap("drift:listening") else 0,
        "docker": sum(1 for l in r.lines("docker") if re.search(r"(0\.0\.0\.0|\[?::\]?):\d+->", l)),
        "sharing": sum(1 for l in r.lines("sharing") if l.startswith("loaded: ")),
        "funnel": 1 if "Funnel on" in r.text("tailscale") else 0,
        "ssh_keys": len(r.lines("drift:authorized_keys")),
        "admins": len(re.findall(r"\S+", (r.kv("drift:users", "admin") or "") + " " + (r.kv("drift:users", "group sudo") or ""))),
        "nopasswd": sum(1 for l in r.lines("drift:sudoers") if "NOPASSWD" in l and "/opt/device-security-audit/" not in l),
    }
    total = sum(surf.values())
    hist = a.state_dir.expanduser() / host / "surface.tsv"
    today = (r.kv("meta", "collected_utc") or dt.date.today().isoformat())[:10]
    prev = None
    if hist.exists():
        rows = [l.split("\t") for l in hist.read_text().splitlines() if "\t" in l]
        older = [x for x in rows if x[0] < today]
        prev = int(older[-1][1]) if older else None
        rows = [x for x in rows if x[0] != today]
    else:
        rows = []
    hist.parent.mkdir(parents=True, exist_ok=True)
    hist.write_text("".join(f"{d}\t{n}\n" for d, n in rows + [[today, str(total)]]))
    delta = "" if prev is None else f" ({total - prev:+d} vs previous run)"
    print(f"SURFACE {total}{delta}: " + ", ".join(f"{k} {v}" for k, v in surf.items() if v))
    if base.exists():
        d = drift(s, parse(base.read_text(errors="replace")))
        print("DRIFT vs baseline: " + ("none" if not d else f"{len(d)} change(s)"))
        for l in d[:40]:
            print("  " + l)
    else:
        print("DRIFT: no baseline yet (save one after the audit with --accept-baseline)")
    empty = [n for n in s if not s[n] and n not in ("failed_services",)]
    if empty:
        print("EMPTY sections (check by hand if relevant): " + ", ".join(empty))
    return 0


if __name__ == "__main__":
    sys.exit(main())
