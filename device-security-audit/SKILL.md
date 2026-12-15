---
name: device-security-audit
description: Defensive security audit and hardening of the user's own machines (macOS laptops, Debian/Ubuntu servers, Raspberry Pi, homelab boxes). Use when the user asks to audit, harden, patch or check the security of their devices, asks "am I exposed?" or "was I hacked?", wants to look for intrusions in logs, reduce attack surface, turn on automatic updates, or see their hosts the way an attacker would.
metadata:
  version: 0.2.0
  last_updated: 2026-12-15
---

# Device Security Audit

Audit the user's **own** devices like a careful sysadmin: a script collects, a script pre-checks, you judge only what it flags, every finding has evidence, nothing changes until the user approves, and a **baseline** is left behind so the next audit shows **drift**.

## Where it runs

- **On the device being audited**, in a local agent with a shell (Claude Code in the terminal or desktop app on the Mac; Claude Code on the Debian box, or over SSH from the Mac). A cloud session audits only its own container: tell the user to run the skill on the device instead.
- **Remote hosts**: from the machine you run on, pipe the collector over SSH: `ssh host 'bash -s' < scripts/collect_debian.sh > snapshot.txt`.
- **Permissions**: the collectors and `report.py` are read-only. Without root some sections come back as `GAP` (firewall rules, effective sshd config, auth logs, system persistence). For full coverage ask the user to run the collector themselves in their own terminal with `sudo` (the agent cannot type their password): `sudo bash <skill>/scripts/collect_debian.sh > ~/.security-audit/<host>/snapshot-<date>.txt`, then continue from that file. Remediation commands need sudo too: propose them, and let the user run them or approve each one.

## Leading words

- **Baseline**: the last approved snapshot of a host, in `~/.security-audit/<host>/baseline.txt`.
- **Drift**: what changed since the baseline in users, SSH keys, sudoers, listening ports and persistence. Presumed suspicious until the user explains it.
- **Exposure**: every way a host can be reached: listening sockets, Docker published ports, Tailscale serve/funnel, router port forwards, sharing services.
- **Brief**: the one report the user reads (format below). Never raw command output.

## Workflow

### 1. Collect

```bash
H=$(hostname -s); D=~/.security-audit/$H; mkdir -p $D
bash scripts/collect_macos.sh  > $D/snapshot-$(date +%F).txt 2>/dev/null   # macOS  (AUDIT_SLOW=1 also checks pending macOS updates)
bash scripts/collect_debian.sh > $D/snapshot-$(date +%F).txt 2>/dev/null   # Debian / Ubuntu / Raspberry Pi OS
```

Done when: every in-scope host has a snapshot file.

### 2. Pre-check (token budget)

```bash
python3 scripts/report.py $D/snapshot-<date>.txt
```

It prints one line per check (`FAIL` / `WARN` / `GAP` / `INFO`, then all `OK` on one line), the drift vs baseline and the `EMPTY` sections. **Read this, not the raw snapshot.** Open raw data only where the summary points: `report.py <snapshot> --section <name>` (the section name is in brackets at the end of each row).

Then go beyond the script by hand, only where it is blind:
- every `GAP` and `EMPTY` section: say why it is empty or check another way;
- `INFO` lists the script cannot judge: unknown persistence items, authorized keys, login users, accepted logins: ask the user about anything they might not recognise;
- anything in the snapshot that looks odd to you even if no rule fired.

Each platform reference has the what-good-looks-like and the fix for every row: [references/macos.md](references/macos.md), [references/debian.md](references/debian.md).

Done when: every `FAIL` / `WARN` / `GAP` row and every drift line is either confirmed with evidence, explained, or marked as needing the user's input.

### 3. Outside view

Check how each host answers from another machine of the user's: on the LAN, on the tailnet and from the internet. Then run the configuration self-tests (`lynis`, `ssh-audit`). Steps in [references/exposure.md](references/exposure.md). Ask before installing any tool. Skip with a `GAP` line if no second machine is available.

Done when: for every host you know which ports answer from each vantage point and whether that matches what the user intends.

### 4. Brief (single checkpoint)

One brief, in the user's language, as short as the facts allow. Schematic, but each row says *why it matters* in a few words, so the user can decide without opening anything else:

```markdown
# Audit <host(s)> · <date> · 🔴/🟠/🟢
**Esito**: <1 line: overall posture> · **Compromissione**: nessun indizio | sospetta: <why>

| # | Sev | Problema | Prova | Perché conta | Fix |
|---|-----|----------|-------|--------------|-----|
| 1 | 🔴 | Postgres pubblicato su 0.0.0.0 | `0.0.0.0:5432->5432` | Docker scavalca ufw: DB raggiungibile da tutta la LAN | `127.0.0.1:5432:5432` nel compose |

**OK**: <area ✓, area ✓, ...> (one line)
**Non verificato**: <GAP: reason> (one line)
**Da te**: <questions only the user can answer: unknown keys/IPs/launch items>

Quali fix applico? (es. "1,3" / "tutti" / "nessuno")
```

Severity: 🔴 = signs of compromise, or a weakness reachable from outside the host (internet or LAN) / missing security patches; 🟠 = hardening gap that needs local access or a second failure; 🟡 = hygiene. At most 10 rows: group the rest as one 🟡 row.

If there are signs of active compromise, lead with that, advise disconnecting the host from the network (keeping it powered on to preserve evidence) and copying the logs before changing anything.

### 5. Remediate

Apply only what the user approved, one change at a time: command, run, re-check with the same `report.py` row or section, rollback note. Changes that can lock the user out (sshd, firewall default-deny) need a second open session or console access first: confirm before running.

Done when: a fresh snapshot + `report.py` shows each approved row fixed.

### 6. Baseline

```bash
bash scripts/collect_<os>.sh > $D/snapshot-$(date +%F)-after.txt && python3 scripts/report.py $D/snapshot-$(date +%F)-after.txt --accept-baseline
```

Save the brief to `~/.security-audit/reports/<date>-<host>.md`.

### 7. Learn from feedback

After the brief, the user's reactions are training data for this skill. When they say a row was wrong, noisy, missing or unclear, or that the brief format should change:

1. Decide where the fix belongs: a rule in `scripts/report.py` (false positive/negative, new check), a collector section (missing data), the brief template above (format), or a reference file (wrong advice).
2. Make the change in this skill's own files (`<skill dir>`: the folder this SKILL.md lives in), re-run `report.py` on the same snapshot to show the effect, and add one line to [CHANGELOG.md](CHANGELOG.md): date, feedback, change.
3. Show the user the diff and ask before committing it; if the skill lives in a git repo, commit with a message that quotes the feedback.

Host-specific decisions ("port 8096 is Jellyfin, intended") are not skill changes: write them to `~/.security-audit/<host>/accepted.md` and read that file at the start of every audit of that host.

## Scripts

| Script | Purpose |
|--------|---------|
| `scripts/collect_macos.sh` | Read-only raw snapshot of a Mac, sections `=== name ===` |
| `scripts/collect_debian.sh` | Same for Debian/Ubuntu/Raspberry Pi OS |
| `scripts/report.py` | Rule-checks a snapshot into the compact summary, drift vs baseline, `--section`, `--accept-baseline`. Stdlib only |

Sections named `drift:*` are diffed against the baseline: keep only stable lines there (no PIDs, timestamps, counters).
