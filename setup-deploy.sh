#!/bin/bash
# One-off, run with sudo: installs deploy.sh as a root-owned /usr/local/libexec/session-deck-deploy and a sudoers rule
# letting the owner run exactly that file, with no arguments, without a password. Undo: sudo ./setup-deploy.sh --remove
# The deploy also copies claude-statusline-kit's rotate/ (rclaude) from the kit repo next to this one, or: --kit <folder>
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
BIN=/usr/local/libexec/session-deck-deploy RULE=/etc/sudoers.d/session-deck-deploy OWNER=${SUDO_USER:?run with sudo from the owner account}
if [ "${1:-}" = --remove ]; then rm -f "$BIN" "$RULE"; echo "removed"; exit 0; fi
here=$(cd "$(dirname "$0")" && pwd) kit="$(dirname "$here")/claude-statusline-kit"
[ "${1:-}" != --kit ] || kit=${2:?--kit needs a folder}
kit=$(cd "$kit" 2>/dev/null && pwd) && sudo -u "$OWNER" git -C "$kit" rev-parse -q --verify main:rotate/rclaude >/dev/null \
  || { echo "no claude-statusline-kit with rotate/rclaude on main at ${kit:-that folder}: pass --kit <folder>"; exit 1; }
mkdir -p /usr/local/libexec
tmp=$(mktemp); sed -e "s|@SRC@|$here|" -e "s|@KIT@|$kit|" -e "s|@OWNER@|$OWNER|" "$here/deploy.sh" > "$tmp"
install -o root -g wheel -m 755 "$tmp" "$BIN"; rm -f "$tmp"
tmp=$(mktemp); echo "$OWNER ALL=(root) NOPASSWD: $BIN \"\"" > "$tmp"
visudo -cf "$tmp" >/dev/null || { rm -f "$tmp"; echo "visudo refused the rule; $BIN is installed but has no sudoers rule"; exit 1; }
install -o root -g wheel -m 440 "$tmp" "$RULE"; rm -f "$tmp"
echo "installed $BIN and $RULE; deploy with: sudo -n $BIN"
