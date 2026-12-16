# Merge, catch-up, usage and overseer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Merge and Done for worktree chats, a catch-up card with a "your move" subtitle, all plans' usage on the Sessions overview, and the Siri chat as an overseer driven through a `deck` CLI.

**Architecture:** Everything server-side goes into `server.py` next to the code it extends (git helpers by `changes()`, the watcher hooks in `watch_once()`, routes in `H.do_GET/do_POST`). Everything client-side goes into `index.html` next to `crowL`, `drawHub`, `showInfo`, `lifeButtons` and `rowMenu`. The CLI is a new standalone script `bin/deck`.

**Tech Stack:** Python 3 (Homebrew, standard library plus the existing `cryptography`), vanilla JS in one HTML file, `unittest`, git, tmux, `claude -p`.

**Spec:** `docs/superpowers/specs/2026-12-16-merge-catchup-overseer-design.md`

## Global Constraints

- Keep the house style. Server code stays in `server.py` and client code in `index.html`. No new dependencies, no framework, no build step. Code is dense and lean, with a comment only where the why isn't obvious.
- UI copy is British English, with no em dashes.
- Local chats only (no `host`/`remote`). Remote chats must behave exactly as before.
- Merge never pushes, never makes a merge commit (`--ff-only` only), and never touches a main checkout with uncommitted changes.
- Done never deletes a worktree or branch that has unmerged commits or uncommitted changes (`git worktree remove` without `--force`, `git branch -d` not `-D`).
- Catch-up command: `claude -p --model haiku --no-session-persistence --tools "" --setting-sources ""`, run with cwd `Path(tempfile.gettempdir(), "deck-catchup")`. `--bare` must not be used (it skips the keychain, so subscription sign-in fails). `DECK_CATCHUP=0` turns it off.
- Catch-up field limits: `asked` ≤ 140, `where` ≤ 140, `move` ≤ 80 characters (cut with "…").
- Tests: before running them, clear the inherited `DECK_*` variables (a deck chat inherits the live deck's socket). Use `env $(env | grep -o '^DECK_[A-Z_]*' | sed 's/^/-u /') /opt/homebrew/bin/python3 -m unittest tests/<file>.py -v`.
- Commit after each task with the attribution line `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Don't push: pushes are batched.

## Review Focus

1. **A chat in a worktree of a repo whose main checkout is on a feature branch.** Merge must say "The main checkout is on <x>, not <base>" and change nothing. Test in Task 1.
2. **A merge request whose chat ends its turn with work still uncommitted, or still behind.** The deck must notify "Merge needs you: …" once and forget the request, not loop. Test in Task 2.
3. **Done on a worktree chat whose branch isn't merged.** The chat ends and is archived, but the worktree and branch stay, and the reply says so. Test in Task 1.
4. **A catch-up reply that isn't JSON, or `claude` missing or timing out.** No card, no crash, and no retry storm: it waits for the next transcript change. Test in Task 3.
5. **`deck` run when the deck isn't running or the token is wrong.** It must print one plain line ("Session Deck isn't answering on 127.0.0.1:8787") and exit 1, not dump a traceback. Test in Task 6.

---

### Task 1: Worktree detection, merge and done on the server

**Files:**
- Modify: `server.py`. Add helpers after `change_diff()` (around line 1353). Add `wt` to each local chat dict at the end of `_live_sessions()`. Add the routes `/api/merge` and `/api/done` in `do_POST` beside `/api/end`.
- Test: `tests/test_merge.py` (new). Its module header copies `tests/test_aiva_proxy.py`'s env setup (temp `DECK_*` and `CLAUDE_CONFIG_DIR`, `DECK_DRYRUN=1`, a throwaway tmux socket).

**Interfaces:**
- Produces:
  - `gitw(cwd: str, *a, timeout=60) -> tuple[int, str]`: git that may write. It returns code and stdout+stderr text, uses no `--no-optional-locks`, and has a 60 s timeout.
  - `worktree_of(cwd: str) -> dict | None`: `{"path", "name", "root", "branch", "base"}` when `cwd` is inside `<root>/.claude/worktrees/<name>` and `git rev-parse --git-common-dir` ≠ `--git-dir`. Otherwise None. `root` = the main checkout (the parent of the common dir). It's cached per cwd for 60 s, because `_live_sessions` calls it every 2 s.
  - `base_branch(root: str) -> str`: `git symbolic-ref --short refs/remotes/origin/HEAD` without `origin/`, else `main` if it exists, else `master`.
  - `merge_state(w: dict) -> dict`: `{"state": "blocked"|"nothing"|"needs-chat"|"ready", "ahead": int, "behind": int, "dirty": bool, "why": str}`.
  - `merge(pane: str) -> dict`: if ready, `git -C root merge --ff-only <branch>` and `{"merged": n, "base": base}`. If needs-chat, it delivers `MERGE_PROMPT.format(base=base)` to the pane, sets `MERGES[pane] = {"at": time.time(), "base": base}` and returns `{"asked": True, "why": ...}`. If blocked or nothing, it returns `{"error": why}`.
  - `done(pane: str) -> dict`: `{"ended": True, "archived": sid|None, "removed": bool, "kept": why|None}`, or `{"error": "It's still working. Stop it first, or wait."}`.
  - `MERGES: dict[pane, dict]` (used by Task 2).
  - Live chat dicts gain `"wt": {"name", "branch", "base"} | None`.

- [ ] **Step 1: Write the failing tests** in `tests/test_merge.py`. A helper `repo()` makes a temp repo with one commit on `main` and a linked worktree at `<repo>/.claude/worktrees/feat` on branch `worktree-feat`. Tests:
  - `test_worktree_of`: `worktree_of(<wt path>/sub)` gives `name == "feat"`, `branch == "worktree-feat"`, `base == "main"`, and `root` = the repo. For the repo itself and for a non-git folder it gives None.
  - `test_state_nothing`: a fresh worktree is `state == "nothing"`.
  - `test_state_ready_and_merge`: commit in the worktree, so it's `ready` with `ahead == 1`. Call `merge()` with `server.chats` patched to return `[{"pane": "t.1", "cwd": wt, "wt": ...}]`. Then main's HEAD equals the worktree's HEAD and the result is `{"merged": 1, "base": "main"}`.
  - `test_needs_chat_when_behind`: commit on main after the worktree commit, so it's `needs-chat` with `behind == 1`. `merge()` with `server.deliver` patched to record calls returns `asked`. The recorded text contains "rebase onto main", and `"t.1" in server.MERGES`.
  - `test_needs_chat_when_dirty`: an untracked file in the worktree gives `needs-chat` and `dirty`.
  - `test_blocked_dirty_main`: a modified tracked file in the main checkout gives `blocked`, and `why` contains "uncommitted changes".
  - `test_blocked_other_branch`: `git switch -c other` in the main checkout gives `blocked`, and `why == "The main checkout is on other, not main."`.
  - `test_done_keeps_unmerged`: with an unmerged commit in the worktree, `done()` (with `server.tm` and `server.prefs_change` patched to record) archives the session, and the worktree folder and branch still exist. `kept` says "isn't merged".
  - `test_done_removes_merged`: after `merge()`, `done()` gives `removed == True`, the folder is gone, and `git branch --list worktree-feat` is empty.
  - `test_done_refuses_working`: a chat dict with `"working": True` gives the "still working" error.

- [ ] **Step 2: Run the tests and check they fail.** Run `tests/test_merge.py`. Expected: errors such as `AttributeError: module 'server' has no attribute 'worktree_of'`.

- [ ] **Step 3: Implement** the interfaces above in `server.py`.
  - `merge_state` order: `blocked` first (main checkout's `status --porcelain -uno` not empty gives "The main checkout has uncommitted changes: another session may be mid-edit."; main checkout not on base gives the other-branch text). Then the counts from `git rev-list --left-right --count <base>...<branch>`. `dirty` = worktree `status --porcelain` not empty. `ahead == 0 and not dirty` gives `nothing` ("Nothing to merge: no commits ahead of <base>."). `dirty or behind` gives `needs-chat`. Otherwise `ready`.
  - Exact copy: `MERGE_PROMPT = "Get this worktree ready to merge into {base}: commit everything worth keeping, rebase onto {base} and resolve any conflicts, then run the checks this repo expects for the change. Reply with one line saying whether it's ready. Don't merge or push yourself: the deck fast-forwards {base} when you're done."`
  - `done()`: the chat is found via `chats()` and must be local. Close it with `tm(pane, "kill-pane", "-t", "{P}")`, not `/exit` (Claude Code asks about the worktree on exit). Archive with `prefs_change({"archive": sid})`. Remove only if `merge_state` says `ahead == 0` and not dirty: `gitw(root, "worktree", "remove", path)` then `gitw(root, "branch", "-d", branch)`. Pop `MERGES[pane]`.
  - Routes: `POST /api/merge {pane}` → `merge()`, which returns 200 or 409 `{"error"}`. `POST /api/done {pane}` → `done()`, 200 or 409. Both reset `_live[0] = _rch[0] = 0`.

- [ ] **Step 4: Run the tests and check they pass.** Expected: `OK`. Also run `tests/test_hardening.py`, which should still be OK.

- [ ] **Step 5: Commit.** `git add server.py tests/test_merge.py && git commit -m "Deck: Merge into main and Done for worktree chats (server)"`

### Task 2: Merge and Done in the UI, and the watcher finishing a merge

**Files:**
- Modify: `server.py` `watch_once()`, in the branch where a turn ends (`elif w["busy"] and not busy and a != "needs"`).
- Modify: `index.html`: `lifeButtons()` (Chat info), `rowMenu()` (row menu) and `crowL()` (worktree tag).
- Test: `tests/test_merge.py` (add to it).

**Interfaces:**
- Consumes: `merge_state`, `merge`, `MERGES`, `done`, and the live dicts' `wt` (Task 1).
- Produces: `finish_merge(pane: str) -> dict` (the push message it sent, for tests).

- [ ] **Step 1: Write the failing tests.**
  - `test_finish_merge_ready`: put `MERGES["t.1"]` on a ready worktree, patch `push_all` to record, and call `finish_merge("t.1")`. The branch is fast-forwarded, the recorded body is `"Merged 1 commit into main"` (plural "commits" for more than one), and `MERGES` is empty.
  - `test_finish_merge_still_dirty`: on a dirty worktree, the body starts `"Merge needs you: "` and `MERGES` is empty (one notice, no loop).
- [ ] **Step 2: Run the tests and check they fail** (`finish_merge` is not defined).
- [ ] **Step 3: Implement `finish_merge`.** In `watch_once`'s turn-ended branch, when `p in MERGES`, start it in a daemon thread. The push title is the chat's title and the pane is the chat's pane, as the existing `send()` does.
- [ ] **Step 4: UI.**
  - In `lifeButtons(d)`, when `cur.wt` is set, add a `Merge into <base>` button above End chat. Tapping it POSTs `/api/merge`. The toast shows "Merged N commits into main", or "Asked the chat to rebase and commit. You'll get a notification when it's merged.", or the error.
  - Every live local chat gets a `Done` button: `twice()`-armed "Tap again to finish and archive", which POSTs `/api/done`. The toast shows "Done: archived and worktree removed", or "Done: archived. Worktree kept: <kept>". Then `home()` if it was open.
  - Add the same two buttons to `rowMenu()` for a live local chat (`lp`).
  - `crowL`: when `s.wt` is set, add `esc(s.wt.name)` to `meta` after the place.
- [ ] **Step 5: Run the tests and check they pass.** Then check by hand: run the server with `DECK_PORT=8799 DECK_TS_PORT=0` and a scratch `DECK_SECRETS`, start a `--worktree` chat in a scratch repo, make a commit, and tap Merge. Main moves. Tap Done and the worktree is gone.
- [ ] **Step 6: Commit.** `"Deck: Merge and Done buttons; a merge sent back to the chat finishes when its turn ends"`

### Task 3: Catch-up generation on the server

**Files:**
- Modify: `server.py`. Add a catch-up block after `last_reply()`. Hook it into `watch_once()` at turn end and at the "needs" transition. Add a `move` field in the `/api/sessions` live list. Add the route `GET /api/catchup/<sid>`.
- Test: `tests/test_catchup.py` (new, same env header).

**Interfaces:**
- Produces:
  - `CATCHUP_DIR = HOME / "Library/Caches/session-deck/catchup"`.
  - `CATCHUP_CMD: list[str] | None`: the command from Global Constraints. None when `DECK_CATCHUP == "0"` or `engine_exe("claude")` is missing. Tests set it to a fake script.
  - `catchup_input(f: Path) -> str`: "First request:\n…\n\nLatest request:\n…\n\nLatest reply:\n…", each part from `messages(f, 200)` (user text items that aren't queued, and the last assistant text). Cut to 6,000 characters in all, cutting the reply's start first.
  - `make_catchup(sid: str) -> dict | None`: skips if the cache's `size` equals the transcript's size. Otherwise it runs `CATCHUP_CMD` with the prompt on stdin (timeout 90 s), takes the first `{…}` JSON object in stdout, checks it has the three string keys, clips them to the limits, and writes `{"asked", "where", "move", "size", "at"}`. Bad output or a timeout writes `{"size": size, "at": now, "failed": True}`, so it isn't retried until the transcript changes. Runs one at a time behind `_catch_lock`.
  - `catchup(sid: str) -> dict | None`: the cached dict without `failed` ones. `stale = cached size != current size`.
  - Live dicts in `/api/sessions` gain `"move": str | None`. The client gets `GET /api/catchup/<sid>` → `catchup()` or `{}`.
- Exact prompt (prefix to `catchup_input`): `"Summarise where this coding chat is up to for its owner, who is coming back to it. Reply with only a JSON object with three short plain-English fields: \"asked\" (what they asked for, at most 140 characters), \"where\" (what has been done and what state it is in, at most 140 characters), \"move\" (what the owner needs to do next, at most 80 characters, e.g. \"Review and merge\", \"Answer the question about the schema\", \"Nothing: still running tests\"). No markdown.\n\n"`

- [ ] **Step 1: Write the failing tests**, using a fake transcript made with three JSONL lines in the format `messages()` reads (copy one real user line and one assistant line shape from `tests/test_remote.py`'s fixtures) and `CATCHUP_CMD = ["/bin/sh", "-c", "<script>"]`:
  - `test_makes_and_caches`: a fake that prints `{"asked":"A","where":"B","move":"C"}`. `make_catchup` writes the file, and `catchup(sid)["move"] == "C"`. A second call doesn't run the command (the fake appends to a counter file, which shows 1 line).
  - `test_clips`: a 300-character `move` comes back as 80 characters ending in "…".
  - `test_bad_output_not_retried`: a fake prints `nope`. `catchup()` is None and a second `make_catchup` doesn't run it. After appending a line to the transcript, it runs again.
  - `test_timeout`: a fake that sleeps, with the timeout patched to 1 s, returns None with no exception.
  - `test_input_cut`: a 20,000-character reply makes `catchup_input` ≤ 6,000 characters and keeps the first request whole.
  - `test_disabled`: `CATCHUP_CMD = None` makes `make_catchup` return None.
- [ ] **Step 2: Run the tests and check they fail.**
- [ ] **Step 3: Implement.** The watcher starts `make_catchup` in a daemon thread for local Claude chats (not `engine == "codex"`, not remote) when a turn ends or a question appears. Check `CATCHUP_CMD` by hand once: `echo 'Say {"asked":"x","where":"y","move":"z"}' | (cd "$(mktemp -d)" && claude -p --model haiku --no-session-persistence --tools "" --setting-sources "")`. It should print JSON with no sign-in error. If `--setting-sources ""` is refused, use `--setting-sources project` and note it in the commit.
- [ ] **Step 4: Run the tests and check they pass.**
- [ ] **Step 5: Commit.** `"Deck: a catch-up (you asked, where it is, your move) written on Haiku when a turn ends"`

### Task 4: Catch-up card and "your move" line in the UI

**Files:**
- Modify: `index.html`: `crowL()` (the second line), `drawHub()` entries, the chat view (a card above the composer, next to `waitingUI`), and CSS for `.catch`.

**Interfaces:**
- Consumes: `s.move` in `/api/sessions`, `GET /api/catchup/<sid>` (Task 3).

- [ ] **Step 1: List row.** In `crowL`, when `s.move` is set and the chat isn't working, the `<small>` becomes `state · move` (the move in `<span class=move>`). The project and age move into the button's `title`. Otherwise it's unchanged. In `drawHub` entries, add `<span class=move>${esc(s.move)}</span>` under the `<small>`, unless the question line is showing.
- [ ] **Step 2: Card.** When `open_()` opens a live chat whose `rank(s) >= 1`, fetch `/api/catchup/<sid>`. If it has `move`, show a dismissable card above the composer:

  ```
  You asked   <asked>
  Where it is <where>
  Your move   <move>          [×]
  ```

  It hides on ×, on sending, or on switching chats. It's never shown for a stale catch-up while the chat is working.
- [ ] **Step 3: Check it in the browser.** Run `tests/interface.spec.cjs` with a fixture chat that has `move: 'Review and merge'`. Add a test `catch-up line shows in the list`: expect the row's text to contain `Review and merge`. Run `npx playwright test tests/interface.spec.cjs`; all should pass.
- [ ] **Step 4: Commit.** `"Deck: catch-up card on opening a chat with news, and your move as the list's second line"`

### Task 5: Usage at a glance

**Files:**
- Modify: `server.py`. Add `codex_usage()` after `accounts()`. Add the route `GET /api/usage`.
- Modify: `index.html`. A strip in `drawHub()` above the filters, refreshed with the sessions poll at most once a minute.
- Test: `tests/test_usage.py` (new).

**Interfaces:**
- Produces:
  - `codex_usage() -> dict | None`: from the newest `rollout-*.jsonl` under `$CODEX_HOME/sessions` (newest year/month/day folder first, then file mtime), the last line containing `"rate_limits"`, read from the file's last 512 KB. It returns `{"h5": float, "week": float, "h5_reset": int, "week_reset": int, "plan": str|None, "at": mtime}`, or None. Cached 60 s. A percentage whose reset time has passed reads 0.
  - `GET /api/usage` → `{"plans": accounts(), "codex": codex_usage() if "codex" in ENGINES else None}`.
- [ ] **Step 1: Write the failing tests.**
  - `test_codex_usage_reads_latest`: two rollout files in `<tmp>/sessions/2026/12/{13,14}/`, the newer with `primary.used_percent 12, secondary.used_percent 40`. The result is `h5 == 12`, `week == 40`, `plan == "team"`.
  - `test_codex_reset_passed_reads_zero`: `resets_at` in the past gives `h5 == 0`.
  - `test_codex_none`: no sessions folder gives None.
- [ ] **Step 2: Run the tests and check they fail.** Then implement. Then run them again and check they pass.
- [ ] **Step 3: UI strip.** One row per plan: name, two thin bars (5h and wk, reusing the `bar()` used in Chat info), and "back <until>" when not available. Then a Codex row the same way, with "back <time>" from `h5_reset` when `h5 >= 100`. The strip is hidden when there are no plans and no Codex. It must fit a 375 px phone width on one line per plan.
- [ ] **Step 4: Commit.** `"Deck: every plan's 5-hour and weekly use, and Codex's, on the Sessions overview"`

### Task 6: The `deck` CLI and the overseer

**Files:**
- Create: `bin/deck` (executable, `#!/opt/homebrew/bin/python3`, standard library only).
- Modify: `server.py` `siri_prompt()`. Add the route `POST /api/overseer` → `{"pane": siri_pane()}`.
- Modify: `index.html` `home()`. Add an Overseer button beside New chat in `.hubhead`, which opens the returned pane.
- Modify: `README.md`. Add a Sessions overview bullet (usage, catch-up), a "Merge and Done" bullet, and an "Overseer" bullet with the `deck` commands and install line `ln -s "$PWD/bin/deck" ~/.local/bin/deck`.
- Test: `tests/test_deck_cli.py` (new). Start `server.H` on a free port in a thread, with `DECK_DRYRUN` and a temp `DECK_SECRETS`, as `test_aiva_proxy.py` does. Run `bin/deck` as a subprocess with `DECK_PORT` and `DECK_SECRETS` pointing at it.

**Interfaces:**
- Consumes: `/api/sessions`, `/api/session/<sid>?n=`, `/api/catchup/<sid>`, `/api/new`, `/api/send`, `/api/merge`, `/api/done`, `/api/usage`.
- Produces: the commands below. Each takes `--json` for raw output. Panes are given as shown by `deck list` (e.g. `ssh.42`). A chat can also be named by a unique title prefix.

  ```
  deck list                         pane, state, title, project, worktree, your move
  deck read <chat> [-n 6]           the last n messages, plain text
  deck catchup <chat>               You asked / Where it is / Your move
  deck start <folder> <prompt> [--worktree] [--model M] [--effort E] [--engine E] [--name N]
                                    starts the chat, waits until it is ready (up to 30 s), sends the prompt, prints the pane
  deck send <chat> <text>
  deck wait <chat> [--timeout 1800] blocks until the chat's turn ends or it needs you, then prints its catch-up
  deck merge <chat> | deck done <chat>
  deck usage
  ```

  `<folder>` is a path, or a name under `~/projects`.
- Exact `siri_prompt` addition (appended after the current text): `"You are also the user's overseer for their other Claude chats on this Mac. Use the deck command (run deck --help) to list chats, read and catch up on them, start new ones (use --worktree for code changes in a git repo), send them instructions, wait for them, merge finished worktrees and mark chats done. Never answer another chat's question or permission prompt unless the user has just told you the answer. Before merging or finishing a chat, say which one and why in your reply."`

- [ ] **Step 1: Write the failing tests.**
  - `test_list`: with `server.chats` patched to one chat, `deck list` exits 0 and prints its title and pane.
  - `test_no_server`: with `DECK_PORT` pointing at a closed port, it exits 1 and stderr is exactly `Session Deck isn't answering on 127.0.0.1:<port>.\n`.
  - `test_bad_token`: a wrong token file exits 1 with `Session Deck refused the token in <path>.`
  - `test_title_prefix`: `deck send "Write rel" hi` resolves to the chat titled "Write release notes". An ambiguous prefix exits 1 and lists the matches.
  - `test_overseer_prompt`: `"deck command" in server.siri_prompt("Deck")`.
- [ ] **Step 2: Run the tests and check they fail.**
- [ ] **Step 3: Implement `bin/deck`, the prompt addition, `/api/overseer` and the button.** Requests send headers `X-Deck-Token`, `Origin: http://127.0.0.1:<port>` and `Content-Type: application/json`.
- [ ] **Step 4: Run the tests and check they pass.** Then install with `ln -sf "$PWD/bin/deck" ~/.local/bin/deck`. That link points into this worktree until merge; re-point it at the main checkout after landing. Run `deck list` against the live deck and it should list the real chats.
- [ ] **Step 5: Commit.** `"Deck: the Siri chat is the overseer, with a deck command to list, start, message, wait for, merge and finish chats"`

### Task 7: Whole-branch check and landing

- [ ] **Step 1: Run every test** under `tests/` (the env-cleared command) and `npx playwright test tests/interface.spec.cjs`. All should pass.
- [ ] **Step 2: Review** the whole branch with a fresh reviewer (`superpowers:requesting-code-review`). Fix what it finds.
- [ ] **Step 3: Land** following the repo's landing rules. Rebase onto `main`. If the main checkout has uncommitted changes, ask its session through `ListAgents`. Fast-forward `main`, then run `sudo /usr/local/libexec/session-deck-deploy`, re-point `~/.local/bin/deck` at the main checkout, and restart the Siri chat so it picks up the overseer prompt (`deck done` on it, then any Siri request or the Overseer button starts it again). Don't push: tell the user it's ready to push.
