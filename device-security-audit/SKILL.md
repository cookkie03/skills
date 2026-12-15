---
name: device-security-audit
description: Periodic security audit and stable updates of this machine (macOS or Debian/Ubuntu), with a short brief.
disable-model-invocation: true
metadata:
  version: 0.6.0
  last_updated: 2026-12-15
---

# Device Security Audit

Periodic run on **this** machine: update what updates safely, collect with a script, pre-check with a script, judge only what it flags, write a short brief, keep the host's plan current. No questions, no fixes besides updates.

- No `~/.security-audit/<host>/plan.md` yet → first run: read [references/setup.md](references/setup.md) first.
- The user is in the chat and wants to fix findings, reduce attack surface, accept drift, or gives feedback on a brief → read [references/interactive.md](references/interactive.md).

## Leading words

- **Baseline**: last approved snapshot, `~/.security-audit/<host>/baseline.txt`.
- **Drift**: changes since the baseline in users, SSH keys, sudoers, listening ports, persistence. Suspicious until the user explains it.
- **Plan**: `~/.security-audit/<host>/plan.md`, the host's only state file: `## Scopo` (what the machine must do and expose), `## Da fare` (`- [ ] item · sev · since <date>`), `## Accettati` (`- item · reason · date`), `## Fatti` (`- item · date`).
- **Brief**: the one report the user reads.

## Run

### 0. Paths

```bash
S=<skill dir>/scripts; P=/opt/device-security-audit; H=$(hostname -s); D=~/.security-audit/$H
OSC=$([ "$(uname -s)" = Darwin ] && echo macos || echo debian); F=$D/snapshot-$(date +%F).txt; mkdir -p $D
if sudo -n -l $P/update.sh >/dev/null 2>&1; then UPDATE="sudo -n $P/update.sh"; COLLECT="sudo -n $P/collect.sh"
else UPDATE="bash $S/update.sh"; COLLECT="bash $S/collect_$OSC.sh"; fi
```

Without the sudo rule root-only parts come back as `SKIP`/`GAP`: list them under "Non verificato". With it, `cmp -s $S/update.sh $P/update.sh` failing means stale copies: add a 🟡 row "rilancia `install_sudo.sh`".

### 1. Update

`$UPDATE --apply`. Prints one line per item: `DONE` (installed), `TODO` (needs a human: restart, held back, firmware, Docker images, apps without updater, end-of-life versions), `FAIL`, `INFO`, `SKIP`. Everything goes to its stable channel; older runtimes stay installed.

### 2. Collect

`$COLLECT > $F 2>/dev/null` (read-only, 1–2 min): runs Lynis, ssh-audit and, on macOS, KnockKnock, and adds what they do not cover: drift sections, exposure (Docker, Tailscale), 7-day logins, backups.

### 3. Pre-check

`python3 $S/report.py $F` → one line per check (`FAIL` / `WARN` / `GAP` / `INFO`, then all `OK` on one line), `SURFACE` count with trend, drift vs baseline, `EMPTY` sections. Read this, not the raw snapshot; open raw data only for a flagged row: `report.py $F --section <name>`.

Projects: if `## Scopo` has a `Progetti:` line, run `python3 $S/projects.py <those folders>` (as the user, never with sudo): vulnerable dependencies and end-of-life runtime pins per project, warnings only. Its `WARN` / `GAP` lines go into the brief's **Progetti** line, not the table.

### 4. Judge

For each `FAIL` / `WARN` / `GAP` row and drift line: skip it if `## Accettati` in the plan covers it; otherwise confirm it with evidence. Fixes: rows from Lynis carry their own advice (test ID); everything else is in [references/macos.md](references/macos.md) or [references/debian.md](references/debian.md). Look by hand only where the script is blind: `GAP` / `EMPTY` sections, `INFO` lists (unfamiliar persistence items, keys, users, login IPs), anything odd in what you opened.

Done when: every flagged row and drift line is confirmed, accepted, or put to the user.

### 5. Plan

Update the plan: add new findings to `## Da fare` (keep existing items, highest severity first), move items that no longer show up to `## Fatti` with today's date. Edit only these two sections.

### 6. Brief

In the user's language, saved to `~/.security-audit/reports/<date>-<host>.md` and printed:

```markdown
# Audit <host> · <date> · 🔴/🟠/🟢
**Esito**: <1 line> · **Compromissione**: nessun indizio | sospetta: <why>
**Aggiornamenti**: <n> installati (<areas>) · da fare: <TODO items or "nessuno">
**Superficie**: <SURFACE n (Δ)> · **Prossimo passo**: <top item of Da fare>
**Progetti**: <n warning: project → issue, ...> | nessun avviso

| # | Sev | Problema | Prova | Perché conta | Fix |
|---|-----|----------|-------|--------------|-----|

**OK**: <area ✓, ...>
**Non verificato**: <GAP: reason>
**Da te**: <only what the user can answer or do: unknown keys/IPs/items, restarts>
```

Rows: new or worsened findings only, max 10 (the rest is in the plan). No findings → header, OK line, nothing else. 🔴 = compromise signs, weakness reachable from outside the machine, missing security updates; 🟠 = hardening gap needing local access or a second failure; 🟡 = hygiene. Signs of active compromise go first, with: disconnect from the network, keep it powered on, copy the logs.

### 7. Baseline

No baseline → `report.py $F --accept-baseline` and say "prima baseline" in the brief. Drift present → keep the old baseline; it is accepted only in an interactive session.

## Scripts

`update.sh` (`--check` / `--apply`), `collect_macos.sh` / `collect_debian.sh` (read-only snapshot, sections `=== name ===`; `drift:*` sections hold only stable lines), `report.py` (summary, `--section`, `--accept-baseline`), `projects.py` (project dependencies and runtime pins, warnings only), `install_sudo.sh` (setup only).
