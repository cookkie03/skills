# Recurring security loop (local LLM + Claude Code escalation)

A **loop** that runs unattended on each host:

```
schedule ─▶ collect_*.sh ─▶ triage.py ─▶ ok: silent
                              │
                              ├─ deterministic: drift vs baseline, log watch
                              ├─ local LLM (Ollama) reviews the summary
                              └─ flagged ─▶ alert file + notification
                                             └─ (optional) Claude Code, same chat every time
```

Deterministic checks are the backbone: drift and stale logs are flagged even when the LLM is down or wrong. The local LLM adds judgement on logs and settings that no diff catches. Claude Code is called only when something is flagged, so cost stays near zero on quiet days.

## Setup steps

### 1. Baseline

Run a full audit first (SKILL.md steps 1–6), then accept the snapshot as baseline. Without a baseline every run is flagged with `[setup]`.

### 2. Local LLM

```bash
ollama pull <model>              # the user's choice, e.g. a Qwen model; small instruct models (7–14B) are enough
export AUDIT_LLM_MODEL=<model>
```

Check it answers JSON: `python3 scripts/triage.py --snapshot <file> --escalate none --json` and look at the `llm` field. If the model is too weak (it flags routine noise or misses drift), the deterministic findings still work; try a bigger model before tuning the prompt.

### 3. Watched logs (optional)

`watch.json` makes the same loop check other projects (syncer, backups, cron jobs): stale = no write for too long, error = regex match in the last lines.

```json
[
  {"name": "syncer", "path": "~/projects/syncer/logs/*.log", "max_age_hours": 26, "error_regex": "ERROR|Traceback|CRITICAL"},
  {"name": "restic backup", "path": "/var/log/restic.log", "max_age_hours": 30, "error_regex": "Fatal|error"},
  {"name": "weekly job", "path": "~/jobs/weekly/out.log", "max_age_hours": 170}
]
```

For systemd services that log only to the journal, add a tiny wrapper to the scheduled job: `journalctl -u <unit> -S -2d > ~/.security-audit/journal-<unit>.log` before triage, and watch that file.

### 4. Escalation to Claude Code

`--escalate claude` writes the alert, sends a desktop notification, then runs Claude Code headless with the alert:

- `--claude-session <id>` (or `AUDIT_CLAUDE_SESSION`) resumes the **same** chat every time, so the history of alerts and decisions stays in one place. Get the id from the chat where the loop was configured (`/status` or the session list); without it each alert starts a new session.
- Keep the escalation read-only: `--claude-args "--allowedTools Read,Grep,Glob,Bash(cat:*),Bash(journalctl:*),Bash(lsof:*),Bash(ss:*)"`. Claude appends its brief to the alert file; fixes are applied later, interactively, after the user reads it.
- The `claude` binary must be on the scheduler's PATH (launchd and systemd do not load your shell profile): pass `--claude-bin` with the absolute path.

## Scheduling

Pick a frequency per host: daily for internet-facing servers, weekly for laptops (the Todoist idea: weekly check). Write the scripts to a stable location first, e.g. `~/.security-audit/bin/`.

### macOS: launchd (`~/Library/LaunchAgents/com.user.security-audit.plist`)

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.user.security-audit</string>
  <key>ProgramArguments</key><array>
    <string>/bin/bash</string><string>-c</string>
    <string>S=~/.security-audit; B=$S/bin; F=$S/$(scutil --get LocalHostName)/snapshot-$(date +%F).txt; mkdir -p $(dirname $F); bash $B/collect_macos.sh &gt; $F 2&gt;/dev/null; /usr/bin/python3 $B/triage.py --snapshot $F --watch $S/watch.json --escalate claude --claude-bin /opt/homebrew/bin/claude</string>
  </array>
  <key>EnvironmentVariables</key><dict>
    <key>AUDIT_LLM_MODEL</key><string>MODEL_NAME</string>
    <key>AUDIT_CLAUDE_SESSION</key><string>SESSION_ID</string>
  </dict>
  <key>StartCalendarInterval</key><dict><key>Weekday</key><integer>1</integer><key>Hour</key><integer>10</integer><key>Minute</key><integer>17</integer></dict>
  <key>StandardErrorPath</key><string>/tmp/security-audit.err</string>
</dict></plist>
```
Load: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.user.security-audit.plist`. Runs as the user (no sudo): root-only sections show as gaps, which is acceptable for a weekly drift check. Check the `claude` path with `which claude`.

### Debian: systemd user timer

`~/.config/systemd/user/security-audit.service`:
```ini
[Unit]
Description=Security audit loop

[Service]
Type=oneshot
Environment=AUDIT_LLM_MODEL=MODEL_NAME
Environment=AUDIT_CLAUDE_SESSION=SESSION_ID
ExecStart=/bin/bash -c 'S=%h/.security-audit; F=$$S/%H/snapshot-$$(date +%%F).txt; mkdir -p $$S/%H; bash $$S/bin/collect_debian.sh > $$F 2>/dev/null; python3 $$S/bin/triage.py --snapshot $$F --watch $$S/watch.json --escalate claude --claude-bin %h/.local/bin/claude'
SuccessExitStatus=1
```
`~/.config/systemd/user/security-audit.timer`:
```ini
[Unit]
Description=Weekly security audit loop

[Timer]
OnCalendar=Mon 10:17
Persistent=true

[Install]
WantedBy=timers.target
```
Enable: `systemctl --user daemon-reload && systemctl --user enable --now security-audit.timer`, and `loginctl enable-linger $USER` so it runs without an open login. For root-only sections on a server, use a system unit with `User=root` instead, and point `--state-dir` at a root-owned directory.

`$$` is how systemd passes a literal `$` to bash. `SuccessExitStatus=1` because triage exits 1 when it flags something: that is a successful run, not a failure.

## Done when

- `systemctl --user list-timers` / `launchctl print gui/$(id -u)/com.user.security-audit` shows the job scheduled.
- A manual run (`systemctl --user start security-audit` / `launchctl kickstart gui/$(id -u)/com.user.security-audit`) produces a snapshot and returns "ok".
- A planted drift (e.g. `python3 -m http.server 8999 --bind 0.0.0.0` running during a manual run) produces an alert and a notification; stop the test server afterwards.
