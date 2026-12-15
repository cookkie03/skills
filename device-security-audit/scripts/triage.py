#!/usr/bin/env python3
"""Triage a security snapshot: drift vs baseline, log watch, local-LLM review, escalation.

Designed to run unattended from launchd/systemd (see references/loop.md):

    collect_*.sh > snapshot.txt
    triage.py --snapshot snapshot.txt --watch watch.json --escalate claude

Exit code: 0 = nothing to report, 1 = something needs a human, 2 = usage/IO error.
Python 3.8+, standard library only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_STATE = Path(os.environ.get("AUDIT_STATE_DIR", "~/.security-audit")).expanduser()
DEFAULT_MODEL = os.environ.get("AUDIT_LLM_MODEL", "qwen4")
DEFAULT_OLLAMA = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")

# Sections whose content goes to the LLM besides drift (kept short on purpose).
LLM_SECTIONS = ("meta", "updates", "auto_updates", "auth_log", "failed_services",
                "integrity", "docker", "tailscale", "ssh", "firewall", "sharing")
MAX_SECTION_CHARS = 2500

LLM_PROMPT = """You are a cautious security monitor for a personal homelab.
Below is a snapshot summary of host {host}: drift against an approved baseline,
log-watch results, and selected sections of a read-only security collector.

Decide whether a human should look at this host now. Flag as "suspicious" any of:
logins accepted from unexpected sources, bursts of failed logins that succeeded later,
new users/keys/persistence entries (drift), services newly exposed on 0.0.0.0 or via
Tailscale funnel, disabled firewall/FileVault/SIP/Gatekeeper, pending security updates
older than a week, failed security services, stale or erroring watched logs.
Routine noise (a few failed SSH logins from the internet, normal updates) is "ok".

Answer ONLY with JSON: {{"verdict": "ok" | "suspicious", "severity": "low" | "medium" | "high" | "critical", "reasons": ["short reason with the evidence line", ...]}}

--- SNAPSHOT SUMMARY ---
{summary}
"""


def parse_sections(text: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current = None
    for line in text.splitlines():
        m = re.match(r"^=== (.+?) ===$", line)
        if m:
            current = m.group(1)
            sections.setdefault(current, [])
        elif current is not None and line.strip():
            sections[current].append(line.rstrip())
    sections.pop("end", None)
    return sections


def host_of(sections: dict[str, list[str]]) -> str:
    for line in sections.get("meta", []):
        if line.startswith("host:"):
            return line.split(":", 1)[1].strip() or "unknown"
    return "unknown"


def drift(current: dict, baseline: dict) -> dict[str, dict[str, list[str]]]:
    out = {}
    names = {n for n in current if n.startswith("drift:")} | {n for n in baseline if n.startswith("drift:")}
    for name in sorted(names):
        cur, base = set(current.get(name, [])), set(baseline.get(name, []))
        added, removed = sorted(cur - base), sorted(base - cur)
        if added or removed:
            out[name] = {"added": added, "removed": removed}
    return out


def check_watch(watch_file: Path, now: dt.datetime) -> list[str]:
    """watch.json: [{"name", "path" (glob ok), "max_age_hours", "error_regex", "tail_lines"}]."""
    problems = []
    entries = json.loads(watch_file.read_text())
    for e in entries:
        name = e.get("name", e["path"])
        paths = [Path(p) for p in glob.glob(os.path.expanduser(e["path"]))]
        if not paths:
            problems.append(f"[watch] {name}: no file matches {e['path']}")
            continue
        newest = max(paths, key=lambda p: p.stat().st_mtime)
        age_h = (now.timestamp() - newest.stat().st_mtime) / 3600
        if "max_age_hours" in e and age_h > e["max_age_hours"]:
            problems.append(f"[watch] {name}: stale, last write {age_h:.0f}h ago (> {e['max_age_hours']}h) in {newest}")
        if e.get("error_regex"):
            rx = re.compile(e["error_regex"])
            try:
                lines = newest.read_text(errors="replace").splitlines()[-int(e.get("tail_lines", 200)):]
            except OSError as exc:
                problems.append(f"[watch] {name}: cannot read {newest}: {exc}")
                continue
            hits = [l for l in lines if rx.search(l)]
            if hits:
                problems.append(f"[watch] {name}: {len(hits)} error lines in last {len(lines)}, latest: {hits[-1][:200]}")
    return problems


def build_summary(sections, drift_report, watch_problems) -> str:
    parts = []
    if drift_report:
        parts.append("## DRIFT vs baseline")
        for name, d in drift_report.items():
            parts += [f"{name} +{l}" for l in d["added"]] + [f"{name} -{l}" for l in d["removed"]]
    else:
        parts.append("## DRIFT vs baseline: none")
    parts.append("## LOG WATCH")
    parts += watch_problems or ["all watched logs fresh and clean"]
    for name in LLM_SECTIONS:
        if name in sections:
            body = "\n".join(sections[name])[:MAX_SECTION_CHARS]
            parts.append(f"## {name}\n{body}")
    return "\n".join(parts)


def ask_llm(summary: str, host: str, model: str, base_url: str, timeout: int) -> dict | None:
    payload = {
        "model": model,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0},
        "messages": [{"role": "user", "content": LLM_PROMPT.format(host=host, summary=summary)}],
    }
    req = urllib.request.Request(base_url.rstrip("/") + "/api/chat", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content = json.loads(resp.read())["message"]["content"]
        verdict = json.loads(content)
        if verdict.get("verdict") not in ("ok", "suspicious"):
            raise ValueError(f"unexpected verdict {verdict!r}")
        return verdict
    except (urllib.error.URLError, OSError, KeyError, ValueError, json.JSONDecodeError) as exc:
        print(f"warning: local LLM unavailable or gave bad output ({exc}); using deterministic checks only",
              file=sys.stderr)
        return None


def notify(title: str, message: str) -> None:
    if sys.platform == "darwin" and shutil.which("osascript"):
        msg = message.replace('"', "'")[:200]
        subprocess.run(["osascript", "-e", f'display notification "{msg}" with title "{title}"'], check=False)
    elif shutil.which("notify-send"):
        subprocess.run(["notify-send", title, message[:200]], check=False)


def escalate_claude(alert_path: Path, host: str, session: str | None, claude_bin: str, extra: str, timeout: int) -> str:
    prompt = (f"Security loop alert for host {host}. Read {alert_path} and the snapshot it names. "
              "Use the device-security-audit skill: investigate read-only, verify each reason with evidence, "
              "and append a brief (verdict, findings with evidence, proposed fixes) to the alert file. "
              "Do not change system configuration: the user approves fixes later.")
    cmd = [claude_bin]
    if session:
        cmd += ["--resume", session]
    cmd += shlex.split(extra) + ["-p", prompt]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return res.stdout.strip() or res.stderr.strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"claude escalation failed: {exc}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--snapshot", required=True, type=Path, help="collector output file")
    ap.add_argument("--state-dir", type=Path, default=DEFAULT_STATE, help="default: ~/.security-audit (env AUDIT_STATE_DIR)")
    ap.add_argument("--watch", type=Path, help="watch.json with log files to check for staleness/errors")
    ap.add_argument("--accept-baseline", action="store_true", help="store this snapshot as the approved baseline and exit")
    ap.add_argument("--no-llm", action="store_true", help="skip the local LLM, deterministic checks only")
    ap.add_argument("--model", default=DEFAULT_MODEL, help="Ollama model (env AUDIT_LLM_MODEL, default %(default)s)")
    ap.add_argument("--ollama-url", default=DEFAULT_OLLAMA, help="env OLLAMA_HOST, default %(default)s")
    ap.add_argument("--llm-timeout", type=int, default=300)
    ap.add_argument("--escalate", choices=["none", "notify", "claude"], default="notify",
                    help="what to do when something is flagged (claude = notify + run Claude Code headless)")
    ap.add_argument("--claude-session", default=os.environ.get("AUDIT_CLAUDE_SESSION"),
                    help="session id to resume so every alert lands in the same Claude Code chat (env AUDIT_CLAUDE_SESSION)")
    ap.add_argument("--claude-bin", default=os.environ.get("AUDIT_CLAUDE_BIN", "claude"))
    ap.add_argument("--claude-args", default=os.environ.get("AUDIT_CLAUDE_ARGS", ""),
                    help="extra CLI args for claude, e.g. '--allowedTools Read,Grep,Glob' (env AUDIT_CLAUDE_ARGS)")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    args = ap.parse_args(argv)

    try:
        text = args.snapshot.read_text(errors="replace")
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    sections = parse_sections(text)
    host = host_of(sections)
    host_dir = args.state_dir.expanduser() / host
    host_dir.mkdir(parents=True, exist_ok=True)
    baseline_path = host_dir / "baseline.txt"

    if args.accept_baseline:
        shutil.copyfile(args.snapshot, baseline_path)
        print(f"baseline for {host} saved to {baseline_path}")
        return 0

    now = dt.datetime.now(dt.timezone.utc)
    findings: list[str] = []
    if baseline_path.exists():
        drift_report = drift(sections, parse_sections(baseline_path.read_text(errors="replace")))
        for name, d in drift_report.items():
            findings += [f"[drift] {name} added: {l}" for l in d["added"]]
            findings += [f"[drift] {name} removed: {l}" for l in d["removed"]]
    else:
        drift_report = {}
        findings.append(f"[setup] no baseline for {host}: review this snapshot, then run with --accept-baseline")

    watch_problems = check_watch(args.watch, now) if args.watch else []
    findings += watch_problems

    llm = None
    if not args.no_llm:
        llm = ask_llm(build_summary(sections, drift_report, watch_problems), host, args.model,
                      args.ollama_url, args.llm_timeout)
        if llm and llm["verdict"] == "suspicious":
            findings += [f"[llm:{llm.get('severity', '?')}] {r}" for r in llm.get("reasons", [])]

    result = {"host": host, "time_utc": now.isoformat(timespec="seconds"), "snapshot": str(args.snapshot.resolve()),
              "flagged": bool(findings), "findings": findings, "llm": llm}

    if findings:
        alerts = host_dir / "alerts"
        alerts.mkdir(exist_ok=True)
        alert_path = alerts / f"{now:%Y%m%dT%H%M%SZ}.md"
        n = 1
        while alert_path.exists():
            n += 1
            alert_path = alerts / f"{now:%Y%m%dT%H%M%SZ}-{n}.md"
        alert_path.write_text(
            f"# Security alert: {host} ({result['time_utc']})\n\nSnapshot: `{result['snapshot']}`\n\n"
            + "\n".join(f"- {f}" for f in findings) + "\n")
        result["alert"] = str(alert_path)
        if args.escalate in ("notify", "claude"):
            notify(f"Security check: {host}", f"{len(findings)} finding(s). {findings[0]}")
        if args.escalate == "claude":
            reply = escalate_claude(alert_path, host, args.claude_session, args.claude_bin, args.claude_args,
                                    args.llm_timeout * 2)
            with alert_path.open("a") as fh:
                fh.write("\n## Claude Code escalation output\n\n" + reply + "\n")

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"{host}: {'FLAGGED' if findings else 'ok'}")
        for f in findings:
            print(f"  - {f}")
        if "alert" in result:
            print(f"alert: {result['alert']}")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
