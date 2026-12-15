#!/usr/bin/env python3
"""Warn about local projects: vulnerable dependencies and end-of-life runtime pins.

    projects.py ~/code ~/work [--max-depth 5]

Warnings only: never installs, builds or runs project code. Run as the user.
Vulnerabilities: osv-scanner if installed (all ecosystems), otherwise npm audit
(package-lock.json) and pip-audit (requirements*.txt) when present.
Runtime pins: .nvmrc, .node-version, .python-version, .tool-versions, mise.toml,
checked against endoflife.date at run time.
Output: "WARN|INFO|GAP  <project>  <message>", one line each. Python 3.8+, stdlib only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

LOCKFILES = {"package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock",
             "poetry.lock", "uv.lock", "Pipfile.lock", "pdm.lock", "Cargo.lock", "go.mod",
             "Gemfile.lock", "composer.lock", "pubspec.lock", "mix.lock"}
REQS = re.compile(r"^requirements.*\.txt$")
PINS = (".nvmrc", ".node-version", ".python-version", ".tool-versions", "mise.toml", ".mise.toml")
SKIP_DIRS = {"node_modules", ".git", ".venv", "venv", "env", "dist", "build", "target", "vendor",
             ".next", ".cache", "__pycache__", ".tox", "site-packages", "Library", ".Trash"}


def find_projects(roots, max_depth):
    projects = {}
    for root in roots:
        root = Path(root).expanduser()
        if not root.is_dir():
            print(f"GAP  {root}  folder not found")
            continue
        base = len(root.parts)
        for dirpath, dirnames, filenames in os.walk(root):
            depth = len(Path(dirpath).parts) - base
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")] if depth < max_depth else []
            hits = [f for f in filenames if f in LOCKFILES or REQS.match(f) or f in PINS]
            if hits:
                projects[Path(dirpath)] = hits
    return projects


def run(cmd, cwd=None, timeout=300):
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return r.stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def osv(roots):
    """{project_dir: [(package, max_severity)]} from one osv-scanner pass per root."""
    found = {}
    for root in roots:
        out = run(["osv-scanner", "scan", "source", "-r", "--format", "json", str(Path(root).expanduser())], timeout=900)
        try:
            data = json.loads(out)
        except ValueError:
            continue
        for res in data.get("results", []):
            proj = Path(res["source"]["path"]).parent
            for pkg in res.get("packages", []):
                sev = max((float(g.get("max_severity") or 0) for g in pkg.get("groups", [])), default=0)
                found.setdefault(proj, []).append((pkg["package"]["name"], sev))
    return found


def npm_audit(proj):
    out = run(["npm", "audit", "--json", "--package-lock-only", "--omit=dev"], cwd=proj)
    try:
        vulns = json.loads(out).get("vulnerabilities", {})
    except ValueError:
        return None
    order = {"critical": 9.5, "high": 8.0, "moderate": 5.0, "low": 2.0, "info": 0}
    return [(name, order.get(v.get("severity"), 0)) for name, v in vulns.items()]


def pip_audit(req):
    out = run(["pip-audit", "--format", "json", "--progress-spinner", "off", "-r", str(req)])
    try:
        deps = json.loads(out).get("dependencies", [])
    except ValueError:
        return None
    return [(d["name"], 7.0) for d in deps if d.get("vulns")]


def label(sev):
    return "critical" if sev >= 9 else "high" if sev >= 7 else "medium" if sev >= 4 else "low"


def pins(proj, files):
    out = []
    for f in files:
        text = (proj / f).read_text(errors="replace")
        if f in (".nvmrc", ".node-version"):
            out.append(("nodejs", text.strip().lstrip("v"), f))
        elif f == ".python-version":
            out += [("python", l.strip(), f) for l in text.splitlines()[:1] if l.strip()]
        else:  # .tool-versions / mise.toml
            for tool, product in (("node", "nodejs"), ("nodejs", "nodejs"), ("python", "python")):
                m = re.search(rf'^\s*{tool}\s*(?:=\s*)?["\']?([0-9][0-9.]*)', text, re.M)
                if m:
                    out.append((product, m.group(1), f))
    return out


_cache = {}


def eol_of(product, version):
    if product not in _cache:
        try:
            with urllib.request.urlopen(f"https://endoflife.date/api/{product}.json", timeout=10) as r:
                _cache[product] = json.load(r)
        except Exception:
            _cache[product] = None
    data = _cache[product]
    if data is None or not re.match(r"^\d", version):
        return None
    nums = version.split(".")
    cyc = next((c for c in data if str(c["cycle"]) == ".".join(nums[:2])), None) \
        or next((c for c in data if str(c["cycle"]) == nums[0]), None)
    if not cyc:
        return None
    e = cyc.get("eol")
    if e is True or (isinstance(e, str) and dt.date.fromisoformat(e) <= dt.date.today()):
        return e if isinstance(e, str) else "yes"
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("roots", nargs="+")
    ap.add_argument("--max-depth", type=int, default=5)
    a = ap.parse_args(argv)
    projects = find_projects(a.roots, a.max_depth)
    home = str(Path.home())
    short = lambda p: str(p).replace(home, "~", 1)
    use_osv = shutil.which("osv-scanner") is not None
    vulns = osv(a.roots) if use_osv else {}
    unchecked, unpinned, n_warn = [], [], 0
    for proj, files in sorted(projects.items()):
        found = None
        if use_osv:
            found = vulns.get(proj, [])
        else:
            parts, covered = [], set()
            if ("package-lock.json" in files or "npm-shrinkwrap.json" in files) and shutil.which("npm"):
                parts.append(npm_audit(proj))
                covered |= {"package-lock.json", "npm-shrinkwrap.json"}
            if shutil.which("pip-audit"):
                parts += [pip_audit(proj / f) for f in files if REQS.match(f)]
                covered |= {f for f in files if REQS.match(f)}
            checkable = [p for p in parts if p is not None]
            if checkable:
                found = [x for p in checkable for x in p]
            missed = [f for f in files if (f in LOCKFILES or REQS.match(f)) and f not in covered]
            if missed:
                unchecked.append(f"{short(proj)} ({', '.join(missed)})")
        if found:
            top = max(s for _, s in found)
            names = sorted({n for n, _ in found})
            print(f"WARN {short(proj)}  {len(names)} vulnerable dependencies (worst: {label(top)}): {', '.join(names[:8])}")
            n_warn += 1
        for product, version, f in pins(proj, files):
            e = eol_of(product, version)
            if _cache.get(product) is None:
                unpinned.append(f"{short(proj)}/{f}")
            elif e:
                print(f"WARN {short(proj)}  {f} pins {product} {version}, end-of-life{'' if e == 'yes' else ' since ' + e}")
                n_warn += 1
    if unchecked:
        print(f"GAP  {len(unchecked)} project(s) not checked for vulnerabilities (install osv-scanner): {', '.join(unchecked[:10])}")
    if unpinned:
        print(f"GAP  runtime pins not checked (endoflife.date not reachable): {', '.join(unpinned[:10])}")
    print(f"PROJECTS {len(projects)} found, {n_warn} warning(s), scanner: {'osv-scanner' if use_osv else 'npm audit / pip-audit'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
