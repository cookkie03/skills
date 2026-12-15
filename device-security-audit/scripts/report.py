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
import json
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


def check_tools(r: Report):
    """Results of the external audit tools embedded in the snapshot."""
    ly = r.lines("lynis")
    if not ly or any("not installed" in l for l in ly):
        r.add("GAP", "lynis", "Lynis not installed or produced no report", "lynis")
    else:
        hi = next((l.split("=", 1)[1] for l in ly if l.startswith("hardening_index=")), "?")
        ver = next((l.split("=", 1)[1] for l in ly if l.startswith("lynis_version=")), "?")
        warns = [l.split("=", 1)[1].split("|")[:2] for l in ly if l.startswith("warning[]=")]
        sugg = [l for l in ly if l.startswith("suggestion[]=") and "|This release is more than" not in l]
        if warns:
            r.add("WARN", "lynis", f"{len(warns)} warning(s): " + "; ".join(f"{i} {t}" for i, t in warns[:8]), "lynis")
        r.add("INFO", "lynis", f"hardening index {hi}/100, {len(sugg)} suggestion(s) (Lynis {ver}; read the section for hardening ideas)", "lynis")
    sa = r.text("ssh_audit")
    if sa.startswith("{"):
        try:
            d = json.loads(sa)
        except ValueError:
            d = None
        if d:
            fails, warns = [], 0
            for k in ("kex", "key", "enc", "mac"):
                for alg in d.get(k, []):
                    notes = alg.get("notes", {})
                    if notes.get("fail"):
                        fails.append(alg.get("algorithm", "?"))
                    elif notes.get("warn"):
                        warns += 1
            cves = d.get("cves") or []
            if cves:
                r.add("FAIL", "ssh", f"SSH server has known CVEs: " + ", ".join(c.get("name", "?") for c in cves[:6]), "ssh_audit")
            if fails:
                r.add("WARN", "ssh", f"weak SSH algorithms offered ({len(fails)} fail, {warns} warn): " + ", ".join(fails[:10]), "ssh_audit")
            elif not cves:
                r.add("OK", "ssh-audit", f"no weak algorithms ({warns} minor warnings)", "ssh_audit")
    elif "not installed" in sa:
        r.add("GAP", "ssh-audit", "ssh-audit not installed", "ssh_audit")
    kk = r.text("knockknock")
    if kk.startswith("{"):
        try:
            d = json.loads(kk)
        except ValueError:
            d = None
        if d is not None:
            items, unsigned = [], []
            def walk(o):
                if isinstance(o, dict):
                    if "path" in o:
                        items.append(o)
                        sig = json.dumps({k: v for k, v in o.items() if "sign" in k.lower()}).lower()
                        if any(w in sig for w in ("unsigned", "not signed", "invalid", "revoked")):
                            unsigned.append(o.get("name") or Path(str(o["path"])).name)
                    for v in o.values():
                        walk(v)
                elif isinstance(o, list):
                    for v in o:
                        walk(v)
            walk(d)
            if unsigned:
                r.add("WARN", "persistence", f"{len(unsigned)} unsigned/invalid persistent item(s) (KnockKnock): " + ", ".join(sorted(set(unsigned))[:10]), "knockknock")
            r.add("INFO", "persistence", f"KnockKnock: {len(items)} persistent items", "knockknock")
    elif "not installed" in kk:
        r.add("GAP", "knockknock", "KnockKnock not installed", "knockknock")


# Lynis suggestions that deserve a WARN row (the rest stays in the INFO count).
LYNIS_PROMOTE = {"SSH-7408": ("PasswordAuthentication", "PermitRootLogin", "AllowTcpForwarding"),
                 "PKGS-7392": (), "FIRE-4590": (), "CRYP-7930": ()}


def check_lynis_promoted(r: Report):
    rows = []
    for l in r.lines("lynis"):
        if not l.startswith("suggestion[]="):
            continue
        parts = l.split("=", 1)[1].split("|")
        tid, text, detail = (parts + ["", "", ""])[:3]
        keys = LYNIS_PROMOTE.get(tid)
        if keys is None or (keys and not any(k in detail for k in keys)):
            continue
        rows.append(f"{tid} {text}{' (' + detail + ')' if detail not in ('', '-') else ''}")
    if rows:
        r.add("WARN", "hardening", "; ".join(rows[:8]), "lynis")


def check_debian(r: Report):
    check_exposure(r, "drift:listening", -1)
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
    nopw = [l for l in r.lines("drift:sudoers") if "NOPASSWD" in l and "/opt/device-security-audit/" not in l]
    if nopw:
        r.add("WARN", "users", "NOPASSWD sudo: " + "; ".join(nopw), "drift:sudoers")
    p = r.lines("drift:persistence")
    pre = [l for l in p if l.startswith("LD_PRELOAD")]
    if pre:
        r.add("FAIL", "persistence", "/etc/ld.so.preload is set (rootkit technique): " + "; ".join(pre), "drift:persistence")
    r.add("INFO", "persistence", f"{sum(l.startswith('service:') for l in p)} services, "
          f"{sum(l.startswith('timer:') for l in p)} timers, {sum(l.startswith('cron') for l in p)} cron entries enabled", "drift:persistence")
    if not re.search(r"backup_tool:", r.text("backups")):
        r.add("WARN", "backups", "no known backup tool found", "backups")


def check_macos(r: Report):
    keys = ["AutomaticCheckEnabled", "AutomaticDownload", "AutomaticallyInstallMacOSUpdates",
            "CriticalUpdateInstall", "ConfigDataInstall"]
    off = [k for k in keys if r.kv("auto_updates", k) not in ("1", "true")]
    if off:
        r.add("FAIL", "auto-updates", "off/unset: " + ", ".join(off), "auto_updates")
    else:
        r.add("OK", "auto-updates", "all macOS auto-update switches on", "auto_updates")
    integ = r.text("integrity")
    checks = [("SIP", r"System Integrity Protection status: enabled", "FAIL"),
              ("Gatekeeper", r"gatekeeper: assessments enabled", "FAIL"),
              ("FileVault", r"FileVault is On", "FAIL"),
              ("firewall", r"firewall: .*enabled|State = [12]", "FAIL"),
              ("stealth mode", r"stealth: .*(on|enabled)", "WARN")]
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
    if "com.openssh.sshd" in " ".join(shared) and "passwordauthentication no" not in r.text("ssh").lower():
        r.add("FAIL", "ssh", "Remote Login on with password auth allowed", "ssh")
    r.add("INFO", "users", "; ".join(l for l in r.lines("drift:users") if l.startswith("admin:")) or "admin group unknown", "drift:users")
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
    check_tools(r)
    check_lynis_promoted(r)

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
