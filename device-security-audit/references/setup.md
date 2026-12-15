# First run on a device

Read once, when `~/.security-audit/<host>/plan.md` does not exist. If the user is not in the chat, do the non-interactive parts (3, 4), run the normal audit, and open the brief with "Setup da completare: <what is missing>".

## 1. Root access (user, once)

The agent cannot type a password. Ask the user to run in their own terminal:

```bash
sudo bash <skill dir>/scripts/install_sudo.sh
```

It copies `collect_<os>.sh` and `update.sh` to root-owned `/opt/device-security-audit/` and adds `/etc/sudoers.d/device-security-audit`, which lets this user run **only those two files** as root without a password. Root-owned copies are what makes it safe: nobody can change what the rule runs without already being root. It refuses to install if any parent directory is writable by non-root, and validates the rule with `visudo`. Re-run after the skill's scripts change; `--remove` undoes it. Verify: `sudo -n -l /opt/device-security-audit/update.sh`.

## 1b. Audit tools (user, once)

Ask the user to install them in their own terminal; the periodic run only reads their output.

- **Debian**: `sudo apt install needrestart ssh-audit debsecan` (debsecan only on Debian, not Ubuntu).
- **macOS**: `brew install ssh-audit osv-scanner` and `brew install --cask knockknock`.
- **Both**: osv-scanner for project checks (on Debian: the release binary from github.com/google/osv-scanner into `~/.local/bin`).
- **Lynis**: nothing to install by hand. `install_sudo.sh` (step 1) puts the official release in `/opt/device-security-audit/lynis`, root-owned, and every `update.sh --apply` keeps it current. Packaged versions are skipped on purpose: Homebrew's lives in a user-writable path and distro packages lag behind.

Run step 1 after this step, or re-run it, so the Lynis copy exists. Tools that only read as the user (ssh-audit, KnockKnock, osv-scanner) never run as root.

## 2. Scope of the machine (user)

Ask once, as one list: what the machine is for, which services it must offer and to whom (only itself / LAN / tailnet / internet), which remote access the user really uses (SSH, Screen Sharing, file sharing), which admin accounts and SSH keys are theirs, and which folders hold their code projects (written as `Progetti: ~/code, ~/work` in `## Scopo`). Everything outside the answer is a candidate for removal.

## 3. Plan file

Create `~/.security-audit/<host>/plan.md`:

```markdown
# <host> · plan

## Scopo
<answers from step 2, or "da compilare con l'utente">

## Da fare

## Accettati

## Fatti
```

## 4. First baseline

Run the normal audit (SKILL.md). Its step 7 saves the first baseline. If step 2 was done, review the snapshot's drift sections with the user before accepting it, so the baseline holds only what they recognise.
