#!/usr/bin/env bash
# Update everything that can be updated safely and unattended; report the rest.
# macOS and Debian/Ubuntu. Deterministic: same input, same actions.
#
#   update.sh --check   report what is outdated, install nothing (default; refreshes package metadata)
#   update.sh --apply   install the stable updates, report what still needs a human
#   update.sh --tools   only install/refresh the root-owned audit tools (Lynis), used by install_sudo.sh
#
# Needs root for OS packages (run via sudo, see install_sudo.sh). User-level
# package managers (Homebrew, mas, pipx) always run as the invoking user.
# Output: one line per item, "STATUS AREA message", STATUS in
#   DONE (updated) | TODO (needs a human: restart, major upgrade, held back)
#   FAIL (tried and failed) | INFO (context) | SKIP (tool not present / no root)
# Full command output goes to the log named on the last line.
set -u
export LC_ALL=C

MODE=check
case "${1:-}" in
  ""|--check) MODE=check ;;
  --apply) MODE=apply ;;
  --tools) MODE=tools ;;
  *) echo "usage: $0 [--check|--apply|--tools]" >&2; exit 2 ;;
esac

OS=$(uname -s)
ROOT=no; [ "$(id -u)" = "0" ] && ROOT=yes
REAL_USER=${SUDO_USER:-$(id -un)}
REAL_HOME=$(eval echo "~$REAL_USER")
# Security: as root, only run root-owned system binaries. Anything in user-writable
# places (Homebrew, ~/.local, ~/.cargo, /usr/local on macOS) runs only via as_user,
# otherwise whoever can write there could get root through the sudo rule.
SYS_PATH="/usr/sbin:/usr/bin:/sbin:/bin"
[ "$OS" = Linux ] && SYS_PATH="/usr/local/sbin:/usr/local/bin:$SYS_PATH"   # root-owned on Debian
USER_PATH="/opt/homebrew/bin:/usr/local/bin:$REAL_HOME/.local/bin:$REAL_HOME/.cargo/bin:/usr/sbin:/usr/bin:/sbin:/bin"
if [ "$ROOT" = yes ]; then export PATH="$SYS_PATH"; else export PATH="$USER_PATH"; fi
HOST=$(hostname -s 2>/dev/null || hostname)
LOGDIR="$REAL_HOME/.security-audit/$HOST"
mkdir -p "$LOGDIR"
LOG="$LOGDIR/update-$(date +%F).log"
: > "$LOG"
[ "$ROOT" = yes ] && [ "$REAL_USER" != root ] && chown -R "$REAL_USER" "$REAL_HOME/.security-audit" 2>/dev/null

say() { printf '%-4s %-10s %s\n' "$1" "$2" "$3"; }
have() { command -v "$1" >/dev/null 2>&1; }                          # system tool
uhave() { as_user bash -c "command -v $1" >/dev/null 2>&1; }          # user tool
logrun() { echo "\$ $*" >> "$LOG"; "$@" >> "$LOG" 2>&1; }
as_user() {
  if [ "$ROOT" = yes ] && [ "$REAL_USER" != root ]; then
    sudo -u "$REAL_USER" -H env PATH="$USER_PATH" HOME="$REAL_HOME" "$@"
  else
    env PATH="$USER_PATH" "$@"
  fi
}
join() { tr '\n' ' ' | sed 's/ *$//; s/  */ /g'; }

echo "UPDATE $HOST $(date -u +%FT%TZ) mode=$MODE root=$ROOT"

# ---------------------------------------------------------------- root-owned audit tools
# Lynis runs as root inside the collector, so it must be a root-owned copy: the official
# release from GitHub, unpacked to /opt/device-security-audit/lynis (Homebrew's and old
# distro packages are user-writable or outdated). Only when the sudo setup exists.
TOOLS=/opt/device-security-audit
lynis_refresh() {
  [ "$ROOT" = yes ] && [ -d "$TOOLS" ] || return 0
  tag=$(git ls-remote --tags --refs https://github.com/CISOfy/lynis.git 2>/dev/null | awk -F/ '{print $3}' | grep -E '^[0-9]+(\.[0-9]+)+$' | sort -V | tail -n 1)
  [ -z "$tag" ] && tag=$(curl -fsS --max-time 15 https://api.github.com/repos/CISOfy/lynis/releases/latest 2>/dev/null | sed -n 's/.*"tag_name": *"\([^"]*\)".*/\1/p' | head -n 1)
  [ -z "$tag" ] && { say FAIL lynis "cannot read the latest Lynis release from GitHub"; return 0; }
  cur=$(cat "$TOOLS/lynis/.version" 2>/dev/null)
  if [ "$cur" = "$tag" ]; then say INFO lynis "Lynis $tag (latest)"; return 0; fi
  if [ "$MODE" = check ]; then say TODO lynis "Lynis ${cur:-not installed}, latest $tag"; return 0; fi
  tmp=$(mktemp -d)
  # Official tag via git (no API limits), tarball as fallback.
  if git clone -q --depth 1 --branch "$tag" https://github.com/CISOfy/lynis.git "$tmp/lynis-$tag" 2>/dev/null; then
    rm -rf "$tmp/lynis-$tag/.git"
  else
    curl -fsSL --max-time 120 "https://github.com/CISOfy/lynis/archive/refs/tags/$tag.tar.gz" -o "$tmp/l.tgz" \
      && tar -xzf "$tmp/l.tgz" -C "$tmp"
  fi
  if [ -x "$tmp/lynis-$tag/lynis" ]; then
    rm -rf "$TOOLS/lynis.new" && cp -R "$tmp/lynis-$tag" "$TOOLS/lynis.new" \
      && chown -R root:0 "$TOOLS/lynis.new" && chmod -R go-w "$TOOLS/lynis.new" \
      && echo "$tag" > "$TOOLS/lynis.new/.version" && rm -rf "$TOOLS/lynis" && mv "$TOOLS/lynis.new" "$TOOLS/lynis" \
      && say DONE lynis "Lynis $tag installed in $TOOLS/lynis" || say FAIL lynis "could not install Lynis $tag"
  else
    say FAIL lynis "download of Lynis $tag failed"
  fi
  rm -rf "$tmp"
}

# ---------------------------------------------------------------- Debian
debian() {
  export DEBIAN_FRONTEND=noninteractive
  if have apt-get; then
    if [ "$ROOT" = yes ]; then
      logrun apt-get update -q || say FAIL apt "apt-get update failed (see log)"
    else
      say INFO apt "no root: package lists not refreshed, counts may be stale"
    fi
    before=$(apt list --upgradable 2>/dev/null | awk -F/ 'NR>1 {print $1}' | sort)
    if [ -z "$before" ]; then
      say INFO apt "all packages up to date"
    elif [ "$MODE" = apply ] && [ "$ROOT" = yes ]; then
      # --with-new-pkgs: also installs new dependencies (new kernels) but never removes packages.
      logrun apt-get -y -q \
        -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold \
        --with-new-pkgs upgrade || say FAIL apt "apt-get upgrade failed (see log)"
      after=$(apt list --upgradable 2>/dev/null | awk -F/ 'NR>1 {print $1}' | sort)
      done_=$(comm -23 <(echo "$before") <(echo "$after"))
      [ -n "$done_" ] && say DONE apt "$(echo "$done_" | grep -c .) upgraded: $(echo "$done_" | head -n 30 | join)"
      [ -n "$after" ] && say TODO apt "held back, need 'apt full-upgrade' review: $(echo "$after" | join)"
      logrun apt-get -y -q autoremove --purge || true
    else
      sec=$(apt list --upgradable 2>/dev/null | grep -c -- '-security')
      say TODO apt "$(echo "$before" | grep -c .) upgradable ($sec security): $(echo "$before" | head -n 30 | join)"
    fi
  fi

  if have snap; then
    if [ "$MODE" = apply ] && [ "$ROOT" = yes ]; then
      logrun snap refresh && say DONE snap "refreshed" || say FAIL snap "snap refresh failed"
    else
      n=$(snap refresh --list 2>/dev/null | awk 'NR>1' | wc -l); say INFO snap "$n snap(s) with updates (snap also auto-refreshes)"
    fi
  else say SKIP snap "not installed"; fi

  if have flatpak; then
    if [ "$MODE" = apply ]; then
      if [ "$ROOT" = yes ]; then logrun flatpak update -y --noninteractive --system || say FAIL flatpak "system update failed"; fi
      logrun as_user flatpak update -y --noninteractive --user || true
      say DONE flatpak "system and user apps updated"
    else
      say INFO flatpak "$(flatpak remote-ls --updates 2>/dev/null | wc -l) update(s) available"
    fi
  else say SKIP flatpak "not installed"; fi

  if have fwupdmgr; then
    fw=$(fwupdmgr get-updates --no-unreported-check --no-metadata-check 2>/dev/null | grep -E '^\S.*:$|New version' | head -n 10 | join)
    [ -n "$fw" ] && say TODO firmware "firmware updates available (need reboot, apply by hand: fwupdmgr update): $fw" || say INFO firmware "no firmware updates reported"
  fi

  # Services still running old libraries after the upgrade (list only, never restarts).
  if have needrestart; then
    nr=$(needrestart -b -r l 2>/dev/null)
    svcs=$(echo "$nr" | awk -F': ' '/^NEEDRESTART-SVC/ {print $2}' | join)
    ksta=$(echo "$nr" | awk -F': ' '/^NEEDRESTART-KSTA/ {print $2}')
    [ -n "$svcs" ] && say TODO restart "services running old libraries, restart them: $svcs"
    [ -n "$ksta" ] && [ "$ksta" -gt 1 ] && say TODO reboot "needrestart: a newer kernel is installed (status $ksta)"
  else
    say SKIP needrestart "not installed (apt install needrestart)"
  fi
  # Debian only: known CVEs whose fix is published but not installed here.
  if [ "$(. /etc/os-release; echo "$ID")" = debian ]; then
    if have debsecan; then
      cves=$(debsecan --suite "$(. /etc/os-release; echo "$VERSION_CODENAME")" --only-fixed --format packages 2>/dev/null | join)
      [ -n "$cves" ] && say TODO cve "packages with a published security fix not installed: $cves" || say INFO cve "no fixed CVE pending (debsecan)"
    else
      say SKIP debsecan "not installed (apt install debsecan)"
    fi
  fi

  if [ -f /var/run/reboot-required ]; then
    say TODO reboot "reboot required by: $(sort -u /var/run/reboot-required.pkgs 2>/dev/null | join)"
  fi
  newest=$(ls -1 /boot/vmlinuz-* 2>/dev/null | sed 's|/boot/vmlinuz-||' | sort -V | tail -n 1)
  [ -n "$newest" ] && [ "$newest" != "$(uname -r)" ] && say TODO reboot "running kernel $(uname -r), installed $newest"

  if have docker; then
    n=$(docker ps -q 2>/dev/null | wc -l)
    [ "$n" -gt 0 ] && say TODO docker "$n running container(s): image updates not checked, update per stack with 'docker compose pull && docker compose up -d'"
  fi
}

# ---------------------------------------------------------------- macOS
macos() {
  if [ "$ROOT" = yes ]; then
    list=$(softwareupdate -l 2>&1); echo "$list" >> "$LOG"
    # Each update: "* Label: X" followed by a details line that may contain "Action: restart".
    echo "$list" | awk '
      /^\* Label: / { if (lbl!="") print lbl "\t" det; lbl=substr($0, 10); det=""; next }
      lbl!="" { det=det $0 }
      END { if (lbl!="") print lbl "\t" det }' > "$LOGDIR/.su.tsv"
    if [ ! -s "$LOGDIR/.su.tsv" ]; then
      say INFO macos "no macOS / Apple updates"
    fi
    while IFS="$(printf '\t')" read -r label det; do
      [ -z "$label" ] && continue
      if echo "$det" | grep -q 'Action: restart'; then
        if [ "$MODE" = apply ]; then
          logrun softwareupdate -d "$label" && say TODO macos "$label: downloaded, restart to install (System Settings > General > Software Update)" \
            || say FAIL macos "$label: download failed"
        else
          say TODO macos "$label: needs restart"
        fi
      elif [ "$MODE" = apply ]; then
        logrun softwareupdate -i "$label" && say DONE macos "$label" || say FAIL macos "$label: install failed"
      else
        say TODO macos "$label: installable without restart"
      fi
    done < "$LOGDIR/.su.tsv"
    rm -f "$LOGDIR/.su.tsv"
  else
    say SKIP macos "no root: macOS updates not checked (set up install_sudo.sh)"
  fi

  if uhave brew; then
    logrun as_user brew update --quiet || say FAIL brew "brew update failed"
    out=$(as_user brew outdated --quiet 2>/dev/null)
    if [ -z "$out" ]; then
      say INFO brew "formulae and casks up to date"
    elif [ "$MODE" = apply ]; then
      logrun as_user env HOMEBREW_NO_INSTALL_CLEANUP=0 brew upgrade
      left=$(as_user brew outdated --quiet 2>/dev/null)
      done_=$(comm -23 <(echo "$out" | sort) <(echo "$left" | sort))
      [ -n "$done_" ] && say DONE brew "$(echo "$done_" | grep -c .) upgraded: $(echo "$done_" | join)"
      [ -n "$left" ] && say FAIL brew "not upgraded (often casks needing a password): $(echo "$left" | join)"
      logrun as_user brew cleanup --prune=30 || true
    else
      say TODO brew "$(echo "$out" | grep -c .) outdated: $(echo "$out" | join)"
    fi
    greedy=$(as_user brew outdated --cask --greedy-auto-updates --quiet 2>/dev/null)
    [ -n "$greedy" ] && say INFO brew-apps "self-updating casks behind (they update on launch): $(echo "$greedy" | join)"
  else
    say SKIP brew "not installed"
  fi

  if uhave mas; then
    out=$(as_user mas outdated 2>/dev/null)
    if [ -z "$out" ]; then say INFO appstore "App Store apps up to date"
    elif [ "$MODE" = apply ]; then
      logrun as_user mas upgrade && say DONE appstore "$(echo "$out" | sed -E 's/^[0-9]+ +//; s/ +\(.*//' | join)" \
        || say FAIL appstore "mas upgrade failed (signed in to the App Store?)"
    else say TODO appstore "$(echo "$out" | wc -l | tr -d ' ') outdated"; fi
  else
    say SKIP appstore "mas not installed (brew install mas), relying on App Store auto-update"
  fi

  # Apps that neither Homebrew nor the App Store manage: their own updater is the only path.
  casks=""
  uhave brew && casks=$(as_user brew info --cask --installed --json=v2 2>/dev/null \
    | /usr/bin/python3 -c 'import json,sys
for c in json.load(sys.stdin)["casks"]:
    for a in c.get("artifacts", []):
        if isinstance(a, dict) and "app" in a:
            for x in a["app"]:
                print(x if isinstance(x, str) else x.get("target", ""))' 2>/dev/null)
  unmanaged=""; selfup=""
  for app in /Applications/*.app; do
    name=$(basename "$app")
    [ -d "$app/Contents/_MASReceipt" ] && continue
    printf '%s\n' "$casks" | grep -qxF "$name" && continue
    bid=$(defaults read "$app/Contents/Info" CFBundleIdentifier 2>/dev/null)
    case "$bid" in com.apple.*) continue ;; esac
    if [ -d "$app/Contents/Frameworks/Sparkle.framework" ] || [ -d "$app/Contents/Frameworks/Squirrel.framework" ]; then
      selfup="$selfup ${name%.app},"
    else
      unmanaged="$unmanaged ${name%.app},"
    fi
  done
  [ -n "$selfup" ] && say INFO apps "self-updating (Sparkle/Squirrel), not checked:${selfup%,}"
  [ -n "$unmanaged" ] && say TODO apps "no updater known, check by hand or move to Homebrew:${unmanaged%,}"
}

# ---------------------------------------------------------------- both
common() {
  if uhave pipx; then
    if [ "$MODE" = apply ]; then
      logrun as_user pipx upgrade-all && say DONE pipx "all pipx apps upgraded" || say FAIL pipx "pipx upgrade-all failed"
    else say INFO pipx "$(as_user pipx list --short 2>/dev/null | wc -l | tr -d ' ') pipx app(s), checked on --apply"; fi
  fi
}

# ---------------------------------------------------------------- language runtimes
# Each runtime is moved to its manager's stable channel: no versions or dates in
# this script. Older versions stay installed, so existing projects and venvs keep
# working. Runtimes from apt/brew are covered above; the OS's own Python is never touched.
runtimes() {
  has() { as_user bash -c "command -v $1" >/dev/null 2>&1; }
  ver() { as_user bash -c "$1" 2>/dev/null | head -n 1; }
  if [ "$MODE" = check ]; then
    for t in rustup mise uv pyenv; do has "$t" && say INFO "$t" "present: moved to latest stable on --apply"; done
    [ -s "$REAL_HOME/.nvm/nvm.sh" ] && say INFO nvm "present: default Node moved to latest LTS on --apply"
  else
    if has rustup; then
      logrun as_user rustup update stable && say DONE rust "stable toolchain: $(ver 'rustc --version')" || say FAIL rust "rustup update failed"
    fi
    if has mise; then
      # Follows the pins in the user's mise config: pin "lts" / "latest" to always track stable.
      logrun as_user mise upgrade --yes && say DONE mise "tools upgraded per their pins" || say FAIL mise "mise upgrade failed"
    fi
    if has uv; then
      logrun as_user uv self update || true      # harmless failure when uv came from brew/pipx
      logrun as_user uv python install && say DONE uv "latest stable Python installed (uv python list)" || say FAIL uv "uv python install failed"
      logrun as_user uv python upgrade || true   # patch upgrades of installed minors, newer uv only
      logrun as_user uv tool upgrade --all && say DONE uv "uv tools upgraded" || say FAIL uv "uv tool upgrade failed"
    fi
    if has pyenv; then
      latest=$(ver 'pyenv latest -k 3')
      if [ -n "$latest" ]; then
        logrun as_user pyenv install -s "$latest" && logrun as_user pyenv global "$latest" \
          && say DONE pyenv "global Python $latest (older versions kept)" || say FAIL pyenv "pyenv install $latest failed (build deps?)"
      fi
    fi
    if [ -s "$REAL_HOME/.nvm/nvm.sh" ]; then
      logrun as_user bash -c '. "$HOME/.nvm/nvm.sh" && nvm install --lts --reinstall-packages-from=default --latest-npm && nvm alias default "lts/*"' \
        && say DONE nvm "default Node: $(ver '. "$HOME/.nvm/nvm.sh" >/dev/null; nvm version default') (LTS)" || say FAIL nvm "nvm install --lts failed"
    fi
  fi
  # Global npm packages: run as whoever owns the global prefix (user for nvm/brew, root for apt Node).
  if has npm; then
    prefix=$(ver 'npm prefix -g')
    out=$(as_user npm outdated -g --parseable 2>/dev/null | awk -F: '{print $4}' | sed 's/@[^@]*$//' | join)
    if [ -z "$out" ]; then
      say INFO npm "global packages up to date"
    elif [ "$MODE" = apply ]; then
      # One package at a time, so a single conflict does not block the rest.
      if [ "$(ls -ldn "$prefix/lib" 2>/dev/null | awk '{print $3}')" = "$(id -u "$REAL_USER")" ]; then runner=as_user
      elif [ "$ROOT" = yes ]; then runner=""
      else runner=skip; fi
      if [ "$runner" = skip ]; then
        say TODO npm "global prefix $prefix needs root: $out"
      else
        ok=""; ko=""
        for pkg in $out; do
          if logrun $runner npm install -g "$pkg@latest"; then ok="$ok $pkg"; else ko="$ko $pkg"; fi
        done
        [ -n "$ok" ] && say DONE npm "updated:$ok"
        [ -n "$ko" ] && say FAIL npm "not updated (see log):$ko"
      fi
    else
      say TODO npm "global packages outdated: $out"
    fi
  fi
  for t in node python3 git; do
    v=$(ver "command -v $t >/dev/null && $t --version 2>&1")
    [ -n "$v" ] && say INFO "$t" "$v ($(ver "command -v $t"))"
  done
}

# ---------------------------------------------------------------- end of life
# Inventory every installed OS / runtime version (not just the default) and check it
# against endoflife.date, fetched at run time: no dates or versions in this script.
# Report only: removing an old runtime can break a project, the user decides.
eol() {
  inv=$(mktemp)
  # OS
  if [ "$OS" = Darwin ]; then
    echo "os macos $(sw_vers -productVersion) system" >> "$inv"
  elif [ -r /etc/os-release ]; then
    . /etc/os-release
    case "$ID" in debian|ubuntu) echo "os $ID $VERSION_ID system" >> "$inv" ;; esac
  fi
  # Node / Python / Go from every place they can live
  as_user bash -c 'command -v node >/dev/null && echo "node nodejs $(node -v) PATH"' >> "$inv" 2>/dev/null
  as_user bash -c 'command -v python3 >/dev/null && echo "python python $(python3 -c "import platform;print(platform.python_version())") PATH"' >> "$inv" 2>/dev/null
  as_user bash -c 'command -v go >/dev/null && echo "go go $(go env GOVERSION) PATH"' >> "$inv" 2>/dev/null
  ls -1 "$REAL_HOME/.nvm/versions/node" 2>/dev/null | sed 's/^/node nodejs /; s/$/ nvm/' >> "$inv"
  as_user bash -c 'command -v pyenv >/dev/null && pyenv versions --bare' 2>/dev/null | grep -E '^[0-9]+\.[0-9]+' | sed 's/^/python python /; s/$/ pyenv/' >> "$inv"
  as_user bash -c 'command -v uv >/dev/null && uv python list --only-installed' 2>/dev/null | grep -oE '^cpython-[0-9]+\.[0-9]+\.[0-9]+' | sed 's/^cpython-/python python /; s/$/ uv/' >> "$inv"
  as_user bash -c 'command -v mise >/dev/null && mise ls --installed' 2>/dev/null | awk '$1=="node"||$1=="python"||$1=="go" {p=$1; if(p=="node")p="nodejs"; print $1, p, $2, "mise"}' >> "$inv"
  as_user bash -c 'command -v brew >/dev/null && brew list --formula --versions' 2>/dev/null | grep -E '^(node|python|go)(@[0-9.]+)? ' \
    | awk '{n=$1; sub(/@.*/,"",n); p=n; if(n=="node")p="nodejs"; print n, p, $NF, "brew"}' >> "$inv"
  python3 - "$inv" "${EOL_API:-https://endoflife.date/api}" <<'PY' | while IFS="$(printf '\t')" read -r st area msg; do say "$st" "$area" "$msg"; done
import datetime, json, sys, urllib.request
inv, api = sys.argv[1], sys.argv[2].rstrip("/")
today, cache, seen, unknown = datetime.date.today(), {}, set(), []
def cycles(product):
    if product not in cache:
        try:
            with urllib.request.urlopen(f"{api}/{product}.json", timeout=10) as r:
                cache[product] = json.load(r)
        except Exception:
            cache[product] = None
    return cache[product]
for line in open(inv):
    parts = line.split()
    if len(parts) != 4:
        continue
    area, product, version, source = parts
    version = version.lstrip("v").replace("go", "")
    nums = version.split(".")
    key = (product, ".".join(nums[:2]), source)
    if key in seen:
        continue
    seen.add(key)
    data = cycles(product)
    if data is None:
        unknown.append(f"{area} {version} ({source})")
        continue
    # Match the most specific cycle: "3.12", then "22" / "15" / "12".
    cyc = next((c for c in data if str(c["cycle"]) == ".".join(nums[:2])), None) \
        or next((c for c in data if str(c["cycle"]) == nums[0]), None)
    if cyc is None:
        continue
    eol = cyc.get("eol")
    if eol is True or (isinstance(eol, str) and datetime.date.fromisoformat(eol) <= today):
        since = f" since {eol}" if isinstance(eol, str) else ""
        latest = data[0].get("latest", data[0]["cycle"])
        print(f"TODO\t{area}\t{version} ({source}) is end-of-life{since}, no more security fixes (current: {latest})")
    elif isinstance(eol, str) and (datetime.date.fromisoformat(eol) - today).days < 90:
        print(f"INFO\t{area}\t{version} ({source}) reaches end-of-life on {eol}")
if unknown:
    print("INFO\teol\tendoflife.date not reachable, support status unknown for: " + ", ".join(unknown))
PY
  rm -f "$inv"
}

if [ "$MODE" = tools ]; then lynis_refresh; echo "LOG $LOG"; exit 0; fi
case "$OS" in
  Darwin) macos ;;
  Linux) debian ;;
  *) echo "unsupported OS: $OS" >&2; exit 2 ;;
esac
lynis_refresh
common
runtimes
eol
[ "$ROOT" = yes ] && [ "$REAL_USER" != root ] && chown "$REAL_USER" "$LOG" 2>/dev/null
echo "LOG $LOG"
