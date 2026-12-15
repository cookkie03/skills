---
name: device-security-audit
description: Defensive security audit and hardening of the user's own machines (macOS laptops, Debian/Ubuntu servers, Raspberry Pi, homelab boxes). Use when the user asks to audit, harden, patch or check the security of their devices, asks "am I exposed?", "was I hacked?", wants to look for intrusions in logs, reduce attack surface, turn on automatic updates, simulate attacks against their own hosts, or set up a recurring security check loop with a local LLM (Ollama/Qwen) that escalates to Claude Code.
metadata:
  version: 0.1.0
  last_updated: 2026-12-15
---

# Device Security Audit

Audit the user's **own** devices like a careful sysadmin doing a yearly checkup: read first, prove every finding with evidence, change nothing until the user approves, and leave behind a **baseline** so the next run can spot **drift**.

Scope is the machines the user owns or administers. Every scan, probe and simulated attack targets those hosts only, from those hosts only.

## Leading words

- **Baseline**: the last approved snapshot of a host (listening ports, users, SSH keys, persistence). Lives in `~/.security-audit/<host>/baseline.txt`.
- **Drift**: anything in a new snapshot that is not in the baseline. Drift is presumed suspicious until the user explains it.
- **Exposure**: every way a host can be reached: listening sockets, Docker published ports, Tailscale serve/funnel, router port forwards, sharing services.
- **Brief**: the one decision-ready report shown at the checkpoint (format below). The user reads the brief, not raw command output.
- **Checkpoint**: the single moment the user approves remediations. Push it right: collect and analyse everything first, then ask once.

## Workflow

### 1. Inventory

Establish which machines are in scope and where you are running. For the local host run `uname -s` and read `/etc/os-release` or `sw_vers`. For other machines, ask how to reach them (SSH over Tailscale is typical) and run the collector there with `ssh host 'bash -s' < scripts/collect_debian.sh`.

Done when: you have a table of hosts with OS, version, role (laptop / server / container host) and how you reach each one.

### 2. Collect

Run the read-only collector for each host and save its output:

```bash
mkdir -p ~/.security-audit/$(hostname -s)
bash scripts/collect_macos.sh  > ~/.security-audit/$(hostname -s)/snapshot-$(date +%F).txt   # macOS
bash scripts/collect_debian.sh > ~/.security-audit/$(hostname -s)/snapshot-$(date +%F).txt   # Debian/Ubuntu
```

Set `AUDIT_SUDO=1` when the user has passwordless sudo or has just run `sudo -v`: several sections (firewall rules, sshd effective config, failed logins) are only complete as root. The collectors never modify the system.

If a baseline exists, compare against it with `python3 scripts/triage.py --snapshot <file> --no-llm --escalate none`: its drift report is the starting point of the analysis.

Done when: every in-scope host has a snapshot file, and you know which sections came back empty or permission-denied (those are gaps to state in the brief, never silent passes).

### 3. Analyse

Read the platform reference for the host before judging it: [references/macos.md](references/macos.md) or [references/debian.md](references/debian.md). Each one lists the checks, what "good" looks like and the fix command for every area:

1. Patch state and automatic updates (OS, packages, Homebrew, firmware, containers)
2. Exposure (see [references/exposure.md](references/exposure.md))
3. Authentication: SSH config, keys, admin/sudo members, password login
4. Persistence: launch agents/daemons, systemd units, cron, login items, profiles
5. Intrusion indicators in logs: accepted logins from unknown IPs, bursts of failures, new users, sudo by unexpected accounts, failed services
6. Platform integrity: disk encryption, SIP/Gatekeeper or Secure Boot/AppArmor, firewall
7. Backups: a recent, restorable backup is the real defence against ransomware

Each finding needs evidence: the exact line from the snapshot or a command output. A finding without evidence is a hypothesis: label it that way or go and verify it.

Done when: every area above has, for every host, either a finding with evidence or an explicit "checked, OK" with the line that proves it.

### 4. Self-test (simulated attack)

Look at each host the way an attacker on the network would, using [references/exposure.md](references/exposure.md): scan it from a *different* machine of the user's (LAN and tailnet), run `lynis audit system` and `ssh-audit` where installed, and check what is reachable from the public internet. Ask before installing any tool. Stop at discovery and configuration checks: brute-forcing, exploitation and denial of service are outside this skill even on the user's own hosts.

Done when: for every host you can say which ports answer on the LAN, on the tailnet and publicly, and whether that matches what the user intends.

### 5. Brief (checkpoint)

Present one brief using the template below, in the user's language. Rank findings by risk = likelihood × impact, and lead with the few that matter. Then ask the user which remediations to apply.

```markdown
# Security audit: <hosts> (<date>)

## Verdict
<one or two sentences: overall posture, any sign of compromise yes/no and how confident>

## Findings
| # | Sev | Host | Finding | Evidence | Fix | Risk of fix |
|---|-----|------|---------|----------|-----|-------------|
| 1 | High | debian-box | Docker publishes 5432 on 0.0.0.0, ufw does not filter it | `0.0.0.0:5432->5432/tcp` | bind to 127.0.0.1 in compose | restart of db container |

## Checked and OK
<area: one-line proof, per host>

## Gaps
<what could not be checked and why (no sudo, host offline, tool missing)>

## Proposed loop
<what the recurring check should watch on these hosts, see step 7>
```

Severity: **Critical** = signs of active compromise or a service exposed to the internet with known exploitable weakness; **High** = remotely reachable weakness or missing security updates; **Medium** = hardening gap that needs local access or a second failure; **Low** = hygiene.

If you find signs of active compromise, say so first, recommend disconnecting the host from the network (not powering it off, which destroys evidence), and help the user preserve logs before anything else.

### 6. Remediate

Apply only what the user approved, one change at a time: state the command, run it, verify with the same check that produced the finding, and note how to roll it back. Changes that can lock the user out (SSH config, firewall default-deny, disabling password login) need a second session open or console access first; confirm that before running them.

Done when: each approved finding is re-checked and shows the fixed state, and the brief is updated with what changed.

### 7. Baseline and loop

After remediation, take a fresh snapshot and accept it as the new baseline:

```bash
python3 scripts/triage.py --snapshot <new snapshot> --accept-baseline
```

If the user wants recurring monitoring (a local LLM checking periodically and escalating to Claude Code), follow [references/loop.md](references/loop.md). It also covers watching other projects' logs for staleness and errors.

Save the final brief to `~/.security-audit/reports/<date>.md` so the next audit can compare.

## Scripts

| Script | What it does |
|--------|--------------|
| `scripts/collect_macos.sh` | Read-only snapshot of a macOS host, sectioned `=== name ===` |
| `scripts/collect_debian.sh` | Same for Debian/Ubuntu/Raspberry Pi OS |
| `scripts/triage.py` | Drift vs baseline, log watch, optional local-LLM triage, escalation (notify / Claude Code). Stdlib only. `--help` for flags |

Sections named `drift:*` in the snapshot are the ones compared against the baseline; keep that prefix if you add checks.
