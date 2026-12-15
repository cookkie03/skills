#!/usr/bin/env bash
# One-time setup that lets the agent run the collector and the updater as root
# without a password, and nothing else.
#
#   sudo bash scripts/install_sudo.sh            # install or refresh after a skill update
#   sudo bash scripts/install_sudo.sh --remove   # undo
#
# Why copies: a NOPASSWD rule is only safe if the user (or an agent acting as
# the user) cannot edit what it runs. The scripts are copied to a root-owned
# directory and the sudoers rule names exactly those two files.
set -euo pipefail

DEST=/opt/device-security-audit
RULE=/etc/sudoers.d/device-security-audit

[ "$(id -u)" = "0" ] || { echo "run with sudo: sudo bash $0" >&2; exit 1; }
U=${SUDO_USER:-}
[ -n "$U" ] && [ "$U" != root ] || { echo "run it via sudo from your own user account" >&2; exit 1; }

if [ "${1:-}" = "--remove" ]; then
  rm -f "$RULE"; rm -rf "$DEST"
  echo "removed $RULE and $DEST"; exit 0
fi

SRC=$(cd "$(dirname "$0")" && pwd)
case "$(uname -s)" in
  Darwin) COLLECT=collect_macos.sh ;;
  Linux) COLLECT=collect_debian.sh ;;
  *) echo "unsupported OS" >&2; exit 1 ;;
esac

# Every directory on the path must be root-owned and not writable by others,
# otherwise the user could swap the directory and the rule would run their code.
install -d -o root -g 0 -m 755 "$DEST"
d=$DEST
while [ "$d" != "/" ]; do
  owner=$(ls -ldn "$d" | awk '{print $3}')
  if [ "$owner" != "0" ] || [ -n "$(find "$d" -maxdepth 0 \( -perm -g+w -o -perm -o+w \) 2>/dev/null)" ]; then
    echo "refusing: $d is not root-owned or is group/world writable" >&2; exit 1
  fi
  d=$(dirname "$d")
done

install -o root -g 0 -m 755 "$SRC/$COLLECT" "$DEST/collect.sh"
install -o root -g 0 -m 755 "$SRC/update.sh" "$DEST/update.sh"

tmp=$(mktemp)
printf '# device-security-audit: read-only collector and updater, see %s\n%s ALL=(root) NOPASSWD: %s/collect.sh, %s/update.sh\n' \
  "$DEST" "$U" "$DEST" "$DEST" > "$tmp"
if visudo -cf "$tmp" >/dev/null; then
  install -o root -g 0 -m 440 "$tmp" "$RULE"
  rm -f "$tmp"
else
  rm -f "$tmp"; echo "sudoers rule failed validation, nothing installed" >&2; exit 1
fi

# Root-owned Lynis (official release), refreshed later by every update.sh --apply.
SUDO_USER=$U "$DEST/update.sh" --tools | grep -v '^LOG ' || true

echo "installed: $DEST/collect.sh, $DEST/update.sh; rule: $RULE (user $U)"
echo "test: sudo -n $DEST/update.sh --check"
