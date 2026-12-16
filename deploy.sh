#!/bin/bash
# Session Deck deploy: copies the code committed on `main` into the live, root-owned folder and restarts the decks.
# Installed root-owned at /usr/local/libexec/session-deck-deploy by setup-deploy.sh; a sudoers rule lets the owner
# (and Claude, working as the owner) run exactly that file, with no arguments, without a password. It never changes
# accounts, services or Tailscale: that stays with install-multiuser.sh.
# Also deploys claude-statusline-kit's rclaude (its rotate/ folder, committed on the kit's `main`) as $LIVE/rotate, so the
# other accounts' decks can run Claude Rotate without a copy of their own: DECK_ENGINES=rotate=$LIVE/rotate/rclaude.
case $0 in */*) SELF=${0%/*};; *) SELF=.;; esac; SELF=$(cd "$SELF" && pwd)  # builtins only, before the cd below: $0 may be relative
set -euo pipefail
cd /  # it runs as root: nothing may come from the folder it was started in (python -m puts that first on sys.path)
PATH=/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin; export PATH  # nor from the caller's PATH
SRC="@SRC@" KIT="@KIT@" OWNER="@OWNER@" LIVE=/usr/local/libexec/session-deck  # setup-deploy.sh fills in the repos and their owner
TEST=
case $SRC in @*)  # run straight from the repo: the kit is the folder next to it; DECK_LIVE deploys into a scratch folder instead,
  # as whoever runs it, without restarting anything (for testing this script)
  SRC=$SELF KIT=${DECK_KIT:-$(dirname "$SELF")/claude-statusline-kit}
  if [ -n "${DECK_LIVE:-}" ]; then LIVE=$DECK_LIVE TEST=1 OWNER=$(id -un); else OWNER=${SUDO_USER:?run with sudo}; fi
  for p in "$LIVE" "$KIT"; do case $p in /*) ;; *) echo "DECK_LIVE and DECK_KIT must be absolute paths"; exit 1;; esac; done;;
esac
FILES="server.py router.py index.html sw.js manifest.webmanifest vendor icons bin"
KIT_FILES="rotate/rclaude rotate/claude_rotate"
[ -n "$TEST" ] || [ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
[ $# = 0 ] || { echo "takes no arguments"; exit 1; }
owner() { if [ "$(id -u)" = 0 ]; then sudo -u "$OWNER" "$@"; else "$@"; fi; }  # git runs as the owner (they're their repos)

stage=$(mktemp -d /tmp/session-deck-deploy.XXXXXX); trap 'rm -rf "$stage"' EXIT
# only what is committed on main is deployed
owner git -C "$SRC" archive --format=tar main -- $FILES | tar -x -C "$stage"
owner git -C "$KIT" archive --format=tar main -- $KIT_FILES | tar -x -C "$stage"
rev=$(owner git -C "$SRC" rev-parse --short main) kit=$(owner git -C "$KIT" rev-parse --short main)
for f in $FILES $KIT_FILES; do [ -e "$stage/$f" ] || { echo "missing $f on main"; exit 1; }; done
[ -z "$(find "$stage" -type l)" ] || { echo "refusing: symlinks in the committed code"; exit 1; }
/opt/homebrew/bin/python3 -I -m py_compile "$stage/server.py" "$stage/router.py" "$stage/bin/deck" "$stage/rotate/rclaude" "$stage"/rotate/claude_rotate/*.py
bash -n "$stage/bin/claude-openrouter"
find "$stage" -name __pycache__ -prune -exec rm -rf {} +

if diff -rq -x REVISION "$stage" "$LIVE" >/dev/null 2>&1; then echo "live already matches main ($rev, kit $kit)"; exit 0; fi
[ -n "$TEST" ] || chown -R root:wheel "$stage"
chmod -R u=rwX,go=rX "$stage"  # read-only for everyone else; X keeps the executables (bin/*, rotate/rclaude) executable
rm -rf "$LIVE.new" "$LIVE.old"; cp -R "$stage" "$LIVE.new"
[ ! -e "$LIVE" ] || mv "$LIVE" "$LIVE.old"; mv "$LIVE.new" "$LIVE"; rm -rf "$LIVE.old"
echo "$rev" > "$LIVE/REVISION"; echo "$kit" > "$LIVE/rotate/REVISION"; chmod 644 "$LIVE/REVISION" "$LIVE/rotate/REVISION"
[ -z "$TEST" ] || { echo "deployed main@$rev (kit main@$kit) to $LIVE; nothing restarted"; exit 0; }

for j in $(launchctl print system 2>/dev/null | grep -o 'local\.session-deck[A-Za-z0-9.-]*' | sort -u); do
  launchctl kickstart -k "system/$j" && echo "restarted $j"
done
uid=$(id -u "$OWNER"); launchctl kickstart -k "gui/$uid/local.session-deck" 2>/dev/null && echo "restarted $OWNER's deck"
echo "deployed main@$rev (kit main@$kit)"
