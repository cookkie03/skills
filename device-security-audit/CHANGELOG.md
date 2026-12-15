# Changelog

One line per change: date · feedback or reason · what changed. Feedback-driven changes come from SKILL.md step 7.

- 2026-12-15 · v0.3.1 · user feedback: also report old versions that are no longer supported · `update.sh` inventories OS and every installed Node/Python/Go (nvm, pyenv, uv, mise, brew, PATH) and reports end-of-life ones from endoflife.date at run time.
- 2026-12-15 · v0.3.0 · user feedback: one skill per device, runs autonomously (weekly), needs sudo, must update everything to stable versions without hard-coded versions, 7-day logs · added `scripts/update.sh` (OS, apps, App Store, brew, snap, flatpak, pipx, uv, rustup, mise, nvm LTS, pyenv, npm globals; restarts/held-back/firmware only reported) and `scripts/install_sudo.sh` (NOPASSWD only for root-owned copies of collector and updater); autonomous vs interactive modes; logs widened to 7 days with more sources; remote SSH auditing removed; aggressive tests moved to issue #14.
- 2026-12-15 · v0.2.0 · user feedback: drop local LLM loop (Ollama/Qwen) and log watching, keep the skill to the audit only; save tokens with a script-made summary; leaner brief; explain usage and permissions · removed `triage.py` and `references/loop.md`, added `scripts/report.py`, "Where it runs", new brief template, step 7 (self-update from feedback).
- 2026-12-15 · v0.1.0 · first version from the Todoist task "loop claude code: fai security auditing".
