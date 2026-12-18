#!/bin/bash
# Session Deck deploy: copies the code committed on `main` into the live, root-owned folder and restarts the decks.
# Installed root-owned at /usr/local/libexec/session-deck-deploy by setup-deploy.sh; a sudoers rule lets the owner
# (and Claude, working as the owner) run exactly that file, with no arguments, without a password. It never changes
# accounts, services or Tailscale: that stays with install-multiuser.sh, whose code step runs this from the repo.
# Also deploys claude-statusline-kit's rotate/ (rclaude, committed on the kit's `main`) as $LIVE/rotate, so the
# other accounts' decks can run Claude Rotate without a copy of their own: DECK_ENGINES=rotate=$LIVE/rotate/rclaude.
# A restart that doesn't leave every deck running puts the previous code back and exits 1.
case $0 in */*) SELF=${0%/*};; *) SELF=.;; esac; SELF=$(cd "$SELF" && pwd)  # builtins only, before the cd below: $0 may be relative
set -euo pipefail
cd /  # it runs as root: nothing may come from the folder it was started in (python -m puts that first on sys.path)
PATH=/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin; export PATH  # nor from the caller's PATH
SRC="@SRC@" KIT="@KIT@" OWNER="@OWNER@" LIVE=/usr/local/libexec/session-deck  # setup-deploy.sh fills in the repos and their owner
SCRATCH= KEEP= DRY= LC=launchctl WAIT=3
case $SRC in @*)  # run straight from the repo (the installed copy reads none of these): the kit is the folder next to it, or DECK_KIT.
  # DECK_LIVE deploys into another folder: as whoever runs it, and without restarting anything unless DECK_LAUNCHCTL names a stand-in
  # launchctl (both for testing this script). DECK_NO_RESTART=1 deploys without restarting (the installer restarts the decks itself),
  # DECK_DRY_RUN=1 only checks the code and says what would change.
  SRC=$SELF KIT=${DECK_KIT:-$(dirname "$SELF")/claude-statusline-kit} OWNER=${SUDO_USER:-$(id -un)} KEEP=${DECK_NO_RESTART:-} DRY=${DECK_DRY_RUN:-}
  if [ -n "${DECK_LIVE:-}" ]; then LIVE=$DECK_LIVE SCRATCH=1 LC=${DECK_LAUNCHCTL:-} WAIT=${DECK_WAIT:-3}; [ -n "$LC" ] || KEEP=1; fi
  for p in "$LIVE" "$KIT"; do case $p in /*) ;; *) echo "DECK_LIVE and DECK_KIT must be absolute paths"; exit 1;; esac; done;;
esac
FILES="server.py router.py index.html sw.js manifest.webmanifest vendor icons bin"
KIT_FILES="rotate/rclaude rotate/claude_rotate"
[ -n "$SCRATCH$DRY" ] || [ "$(id -u)" = 0 ] || { echo "run with sudo"; exit 1; }
[ $# = 0 ] || { echo "takes no arguments"; exit 1; }
owner() { if [ "$(id -u)" = 0 ]; then sudo -u "$OWNER" "$@"; else "$@"; fi; }  # git and python run as the owner (their repos, their Homebrew)

stage=$(mktemp -d /tmp/session-deck-deploy.XXXXXX); trap 'rm -rf "$stage"' EXIT; chmod 755 "$stage"  # the owner reads it to compile
owner git -C "$KIT" rev-parse -q --verify main:rotate/rclaude >/dev/null 2>&1 || { echo "no claude-statusline-kit with rotate/rclaude on main at $KIT"; exit 1; }
# only what is committed on main is deployed
owner git -C "$SRC" archive --format=tar main -- $FILES | tar -x -C "$stage"
owner git -C "$KIT" archive --format=tar main -- $KIT_FILES | tar -x -C "$stage"
rev=$(owner git -C "$SRC" rev-parse --short main) kit=$(owner git -C "$KIT" rev-parse --short main)
for f in $FILES $KIT_FILES; do [ -e "$stage/$f" ] || { echo "missing $f on main"; exit 1; }; done
[ -z "$(find "$stage" -type l)" ] || { echo "refusing: symlinks in the committed code"; exit 1; }
# compiled in memory, as the owner: their Homebrew python never runs as root, and writes no __pycache__ into the stage
owner /opt/homebrew/bin/python3 -I -c 'import sys
for f in sys.argv[1:]: compile(open(f, "rb").read(), f, "exec")' "$stage/server.py" "$stage/router.py" "$stage/bin/deck" "$stage/rotate/rclaude" "$stage"/rotate/claude_rotate/*.py
bash -n "$stage/bin/claude-openrouter"
find "$stage" -name __pycache__ -prune -exec rm -rf {} +

if diff -rq -x REVISION "$stage" "$LIVE" >/dev/null 2>&1; then echo "live already matches main ($rev, kit $kit)"; exit 0; fi
[ -z "$DRY" ] || { [ -e "$LIVE" ] && echo "would update $LIVE to main@$rev (kit main@$kit): $(diff -rq -x REVISION "$stage" "$LIVE" 2>/dev/null | wc -l | tr -d ' ') file(s) differ" || echo "would install main@$rev (kit main@$kit) in $LIVE"; exit 0; }
[ "$(id -u)" != 0 ] || chown -R root:wheel "$stage"
chmod -R u=rwX,go=rX "$stage"  # read-only for everyone else; X keeps the executables (bin/*, rotate/rclaude) executable
echo "$rev" > "$stage/REVISION"; echo "$kit" > "$stage/rotate/REVISION"; chmod 644 "$stage/REVISION" "$stage/rotate/REVISION"
mkdir -p "$(dirname "$LIVE")"; rm -rf "$LIVE.new" "$LIVE.old"; cp -R "$stage" "$LIVE.new"
[ ! -e "$LIVE" ] || mv "$LIVE" "$LIVE.old"; mv "$LIVE.new" "$LIVE"  # the old code stays until the decks are seen running on the new
[ -z "$KEEP" ] || { rm -rf "$LIVE.old"; echo "deployed main@$rev (kit main@$kit) to $LIVE; nothing restarted"; exit 0; }

jobs=$($LC print system 2>/dev/null | grep -o 'local\.session-deck[A-Za-z0-9._-]*' | sort -u | sed 's|^|system/|' || true)
uid=$(id -u "$OWNER"); ! $LC print "gui/$uid/local.session-deck" >/dev/null 2>&1 || jobs="$jobs gui/$uid/local.session-deck"
restart() { for j in $jobs; do $LC kickstart -k "$j" >/dev/null 2>&1 || true; done; sleep "$WAIT"; }  # then each must be running
restart; bad=$(for j in $jobs; do $LC print "$j" 2>/dev/null | grep -q 'state = running' || echo "$j"; done)
if [ -n "$bad" ]; then
  echo "not running on main@$rev:" $bad
  [ -e "$LIVE.old" ] || { echo "no previous code to go back to"; exit 1; }
  rm -rf "$LIVE"; mv "$LIVE.old" "$LIVE"; restart; echo "put the previous code ($(cat "$LIVE/REVISION" 2>/dev/null || echo unknown)) back and restarted"; exit 1
fi
rm -rf "$LIVE.old"; for j in $jobs; do echo "restarted $j"; done
echo "deployed main@$rev (kit main@$kit)"
