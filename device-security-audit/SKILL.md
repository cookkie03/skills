---
name: device-security-audit
description: Defensive security audit, hardening and full software update of the machine the agent is running on (macOS or Debian/Ubuntu/Raspberry Pi OS). Use when the user asks to audit, harden, patch or update their device, asks "am I exposed?" or "was I hacked?", wants to look for intrusions in logs, reduce attack surface, update OS, apps and language runtimes, or see their machine the way an attacker would. Also the task of a scheduled weekly security run.
metadata:
  version: 0.3.1
  last_updated: 2026-12-15
---

# Device Security Audit

Audit **this** machine (the one you are running on) like a careful sysadmin: update everything that updates safely, collect with a script, pre-check with a script, judge only what it flags, prove every finding, change nothing else without the user, and keep a **baseline** so the next run shows **drift**. Install the skill on each device that should be audited.

## Modes

- **Autonomous** (a scheduled run, or the prompt says so): no questions. Apply stable updates (step 1), audit, write the brief, stop. Other fixes are only proposed in the brief.
- **Interactive** (the user is in the chat): same steps, then apply the fixes the user picks from the brief (step 6) and the outside view (step 4) if a second machine is available.

## Root access

Full coverage needs root (OS updates, firewall rules, effective sshd config, auth logs). The agent cannot type a password, so the user runs once, in their own terminal:

```bash
sudo bash <skill dir>/scripts/install_sudo.sh
```

It copies `collect_<os>.sh` and `update.sh` to root-owned `/opt/device-security-audit/` and adds a sudoers rule that lets this user run **only those two files** as root without a password. Root-owned copies are what makes the rule safe: nobody can edit what it runs without already being root. Re-run it after the skill's scripts change; `--remove` undoes it.

Pick the privileged copies when the rule is installed, the skill's own scripts otherwise (root-only sections then show as `GAP`):

```bash
S=<skill dir>/scripts; P=/opt/device-security-audit
OSC=$([ "$(uname -s)" = Darwin ] && echo macos || echo debian)
if sudo -n -l $P/update.sh >/dev/null 2>&1; then
  UPDATE="sudo -n $P/update.sh"; COLLECT="sudo -n $P/collect.sh"
else
  UPDATE="bash $S/update.sh";    COLLECT="bash $S/collect_$OSC.sh"
fi
```

If the privileged copies are in use and `cmp -s $S/update.sh $P/update.sh` fails, the installed copies are stale: add a brief row asking the user to re-run `install_sudo.sh`.

## Leading words

- **Baseline**: the last approved snapshot, `~/.security-audit/<host>/baseline.txt`.
- **Drift**: what changed since the baseline in users, SSH keys, sudoers, listening ports and persistence. Presumed suspicious until the user explains it.
- **Exposure**: every way the machine can be reached: listening sockets, Docker published ports, Tailscale serve/funnel, router port forwards, sharing services.
- **Brief**: the one report the user reads (format in step 5). Never raw command output.

## Workflow

### 1. Update

```bash
$UPDATE --apply      # without root only user-level managers (brew, mas, pipx, uv, ...) are updated
```

`update.sh` is deterministic and moves everything to its **stable channel**, with no versions or dates written in it:
- **Updated automatically**: OS packages (apt; macOS updates that need no restart), Homebrew formulae and casks, App Store apps (`mas`), snap, flatpak, pipx, uv tools and Python, rustup stable, mise tools per their pins, nvm default Node to latest LTS, pyenv global Python to latest stable, npm global packages.
- **Only reported**: anything that needs a restart (macOS updates get downloaded so the restart installs them, kernel), apt packages held back, firmware, Docker images, apps with no known updater, and every installed OS / Node / Python / Go version that is **end-of-life** (all copies: nvm, pyenv, uv, mise, brew, PATH), checked live against endoflife.date.

Older runtime versions stay installed, so existing projects keep working. The OS's own Python is never touched.

Output is one line per item: `DONE` / `TODO` / `FAIL` / `INFO` / `SKIP`. Carry every `DONE` (as one line) and every `TODO` / `FAIL` into the brief. In interactive mode use `--check` first if the user wants to see the list before installing.

Done when: the updater ran and you have its summary.

### 2. Collect

```bash
D=~/.security-audit/$(hostname -s); mkdir -p $D; F=$D/snapshot-$(date +%F).txt
$COLLECT > $F 2>/dev/null
```

Logs cover the last 7 days (SSH, sudo, local login failures, screen sharing, XProtect on macOS, journal errors and firewall blocks on Debian).

Done when: the snapshot file exists and is non-empty.

### 3. Pre-check (token budget)

```bash
python3 $S/report.py $F
```

It prints one line per check (`FAIL` / `WARN` / `GAP` / `INFO`, then all `OK` on one line), the drift vs baseline and the `EMPTY` sections. **Read this, not the raw snapshot.** Open raw data only where the summary points: `report.py $F --section <name>` (the section name is in brackets at the end of each row). Read `~/.security-audit/<host>/accepted.md` if it exists: those are known, user-approved exceptions.

Then go beyond the script by hand, only where it is blind:
- every `GAP` and `EMPTY` section: say why, or check another way;
- `INFO` lists the script cannot judge (persistence items, authorized keys, login users, accepted logins): flag what looks unfamiliar for the user to confirm;
- anything in the snapshot that looks odd to you even if no rule fired.

The platform references have what-good-looks-like and the fix for every row: [references/macos.md](references/macos.md), [references/debian.md](references/debian.md).

Done when: every `FAIL` / `WARN` / `GAP` row and every drift line is confirmed with evidence, explained, or put to the user.

### 4. Outside view (interactive only)

With a second machine of the user's: scan this one from the LAN, the tailnet and the internet, and run `lynis` / `ssh-audit` ([references/exposure.md](references/exposure.md)). Ask before installing tools. In autonomous mode skip it and list it under "Non verificato".

### 5. Brief

Write it in the user's language, as short as the facts allow: schematic, but each row says *why it matters* in a few words so the user can decide without opening anything else. Save it to `~/.security-audit/reports/<date>-<host>.md` and print it.

```markdown
# Audit <host> · <date> · 🔴/🟠/🟢
**Esito**: <1 line: overall posture> · **Compromissione**: nessun indizio | sospetta: <why>
**Aggiornamenti**: <n> installati (<areas>) · da fare: <TODO items, or "nessuno">

| # | Sev | Problema | Prova | Perché conta | Fix |
|---|-----|----------|-------|--------------|-----|
| 1 | 🔴 | Postgres pubblicato su 0.0.0.0 | `0.0.0.0:5432->5432` | Docker scavalca ufw: DB raggiungibile da tutta la LAN | `127.0.0.1:5432:5432` nel compose |

**OK**: <area ✓, area ✓, ...>
**Non verificato**: <GAP: reason>
**Da te**: <only what the user can answer: unknown keys / IPs / launch items, restarts to do>
```

No findings → the brief is the header, the OK line and nothing else. Severity: 🔴 = signs of compromise, a weakness reachable from outside the machine, or missing security updates; 🟠 = hardening gap that needs local access or a second failure; 🟡 = hygiene. At most 10 rows, group the rest into one 🟡 row.

If there are signs of active compromise, lead with that: advise disconnecting from the network (keep it powered on to preserve evidence) and copying the logs before changing anything.

### 6. Fix (interactive only)

Apply only the rows the user picks, one at a time: command, run, re-check with the same `report.py` row, rollback note. Changes that can lock the user out (sshd, firewall default-deny) need a second open session or console access first.

### 7. Baseline

- No baseline yet: save the current snapshot as the first one (`report.py $F --accept-baseline`) and say so in the brief.
- Drift found: keep the old baseline (the drift keeps showing every run) until the user confirms it is theirs; then take a fresh snapshot and `--accept-baseline`.

### 8. Learn from feedback

The user's reactions to a brief are training data for this skill. When they say a row was wrong, noisy, missing or unclear, or the format should change:

1. Decide where the fix belongs: a rule in `scripts/report.py`, a collector section, `scripts/update.sh`, the brief template above, or a reference file.
2. Change the skill's own files (the folder holding this SKILL.md), re-run `report.py` on the same snapshot to show the effect, add one line to [CHANGELOG.md](CHANGELOG.md).
3. Show the diff and ask before committing; if the scripts changed, remind the user to re-run `install_sudo.sh`.

Exceptions that hold for this machine only ("8096 is Jellyfin, intended") go to `~/.security-audit/<host>/accepted.md`, not into the skill.

## Scripts

| Script | Purpose | Root |
|--------|---------|------|
| `scripts/update.sh` | `--check` / `--apply` all stable updates, report the rest | for OS packages |
| `scripts/collect_macos.sh`, `collect_debian.sh` | Read-only raw snapshot, sections `=== name ===` | for full coverage |
| `scripts/report.py` | Rule-checked summary, drift, `--section`, `--accept-baseline` | no |
| `scripts/install_sudo.sh` | One-time passwordless sudo for the two scripts above only | run with sudo |

Sections named `drift:*` are diffed against the baseline: keep only stable lines there (no PIDs, timestamps, counters).
