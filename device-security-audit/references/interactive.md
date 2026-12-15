# Interactive sessions

Read when the user is in the chat and wants to act on a brief. Each section is one kind of session.

## Fix findings

The user picks rows from a brief ("1,3", "tutti"). For each, one at a time: state the command, run it, re-check with the same `report.py` row, note how to roll it back, then move the item from `## Da fare` to `## Fatti` in the plan. Changes that can lock the user out (sshd config, firewall default-deny, disabling password login) need a second open session or console access first: confirm before running. Most fixes need root: give the user the exact `sudo` command to run, or run it if they approve and the agent's shell has sudo.

## Reduce attack surface

Goal: a smaller machine, a few steps at a time. Each session:

1. Read the plan. If `## Scopo` is empty, fill it first (setup.md step 2).
2. Pick 1–3 items from `## Da fare` with the best ratio of risk removed to impact on daily use. Also propose things the audit does not flag but `## Scopo` makes unnecessary: services, sharing, listeners, login items, apps, admin rights, SSH keys, Docker published ports, sudo rules nobody uses.
3. For each: two lines (what it is, what removing it costs the user), then one usage question ("usi Condivisione schermo?").
4. Apply the chosen ones as in "Fix findings". Declined ones go to `## Accettati` with the reason, so periodic runs stop reporting them.
5. Take a fresh snapshot and accept it as baseline (below); the next brief's `SURFACE` line shows the drop.

For how the machine looks from outside (scans from another device, lynis, ssh-audit), use [exposure.md](exposure.md).

## Accept drift

When the user confirms drift lines are theirs: take a fresh snapshot with `$COLLECT` and run `report.py <snapshot> --accept-baseline`. Never accept drift the user has not looked at.

## Feedback on a brief

The user's reactions to a brief are how this skill improves. When a row was wrong, noisy, missing or unclear, or the format should change:

1. Decide where it belongs: a rule in `scripts/report.py`, a collector section, `scripts/update.sh`, the brief template in SKILL.md, or a reference file. A decision about one machine only ("8096 is Jellyfin, intended") goes to the plan's `## Accettati`, not into the skill.
2. Change the skill's files (the folder holding SKILL.md), re-run `report.py` on the same snapshot to show the effect, add one line to `CHANGELOG.md` (date · feedback · change).
3. Show the diff, ask before committing; if scripts changed, remind the user to re-run `install_sudo.sh`.

Keep SKILL.md for the periodic run only: anything a periodic run does not need goes in a reference file with a one-line pointer.
