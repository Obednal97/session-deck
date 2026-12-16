# PR chip, worktree setup, diff comments and Codex chat: implementation plan

> **For agentic workers:** run these as separate tasks, one at a time. Each task gets an implementer, then a review, then fixes, and is landed and deployed before the next one starts.

**Goal:** four features adopted from other agent front ends (see the landscape research): a PR and checks chip per chat, worktree setup scripts, line comments on diffs sent to the agent, and Codex chats in the chat view.

**Architecture:** Session Deck stays one `server.py` (stdlib plus `cryptography`) and one `index.html` (vanilla JS, no build). Chats stay real CLI sessions in tmux, and the deck reads their transcripts and types into their panes. Nothing here replaces that coupling.

## Global constraints
- Lean code that matches the surrounding density. Comments only explain a non-obvious why.
- UI copy is British English, with no em dashes, short and plain. Everything works at 375 px in light and dark.
- The repo is public: tests and docs use example.com and generic names only.
- Every subprocess gets an argv list and a timeout. Nothing runs in a folder the page names unless that folder is a chat's own `cwd`, already known to the deck.
- External calls (`gh`, `git`, `codex`) are cached and never block `/api/sessions` for longer than a cache read. Refreshes run in the background.
- A deck without `gh`, without a repo, or without `codex` behaves exactly as today.
- Tests: TDD in `tests/test_<feature>.py`. Copy the env header from an existing test and pin patches with `tests/pins.py`. The whole suite must pass in one run with `DECK_*` cleared. Playwright checks for any page change go in the scratchpad `pw` setup.

## Task 1: PR and checks chip
- For each live chat whose `cwd` is a git repo on a branch other than its base, find that branch's pull request with `gh pr view <branch> --json number,url,state,isDraft,mergedAt,statusCheckRollup,reviewDecision`.
  - Run it in the repo root, in the background, and cache it per (root, branch).
  - Cache for about 60 s while checks are pending and about 5 minutes otherwise. Cache "no PR" too.
- Reduce the result to `{number, url, state: open|draft|merged|closed, checks: pending|failing|passing|none}`. Return it as `pr` on each chat in `/api/sessions`.
- The page shows a small chip, `#123`, in the chat row and the chat header, coloured by state:
  - yellow while checks are pending;
  - red when they fail;
  - green when they pass;
  - purple once merged;
  - grey when closed or a draft.
- Tapping the chip opens the PR.
- When the checks change from pending to failing, send a push notification ("CI failed on #123"), using the existing push helpers.
- Tests: the reduction from real-shaped `gh` JSON, caching and the background refresh, no `gh`, not a repo, the base branch, and a Playwright check of the chip.

## Task 2: Worktree setup
- A repo can hold `.deck/worktree.json`, `{"copy": [globs], "setup": "<command>", "ports": <n>}`. Claude Code's own `.worktreeinclude` is also honoured if Claude Code doesn't already apply it: check the current Claude Code docs and behaviour first.
- When the deck sees a new worktree for a chat (a chat started with "New git worktree", or any chat whose `cwd` is a worktree it hasn't set up before):
  1. Copy the matching files that git ignores (for example `.env*`) from the main checkout. Never overwrite, never follow symlinks out of the repo, and cap the total size.
  2. Run `setup` once in the worktree, in a hidden tmux window or a background job, with a timeout. Log its output to a file the chat's info sheet can show.
  3. Give the worktree a stable port block: `DECK_PORT_BASE` (and `PORT`) written to `.deck/env` in the worktree, and shown in chat info.
- Record what was set up per worktree path, so it happens once. A failure shows on the chat as "Setup failed", with the log.
- Decide whether this runs from the deck or from a Claude Code hook (for example a `WorktreeCreate` or `SessionStart` hook, if Claude Code offers one). Prefer the hook only if it runs for worktrees made outside the deck as well, and say why.
- Tests: copying (globs, ignored-only, no overwrite, no escaping the repo, size cap), setup running once, the failure state and port allocation.

## Task 3: Comment on a diff line
- The deck already shows each edit's diff (the `/api/diff/...` full-diff view, and the diffs inside tool calls in the chat).
- Tapping or clicking a diff line opens a small comment box under that line. Saved comments sit as a list of pending review comments above the composer, each with file and line, removable.
- Sending posts one message: an optional overall note, then each comment as `path:line` followed by the quoted line and the comment. The message goes through the normal send path (stop handling, queued state).
- Works on the iPhone: tap targets of at least 32 px, and no hover-only actions.
- Tests: the message format and Playwright checks (tap a line, add two comments, remove one, send, then assert the posted text).

## Task 4: Codex chats in the chat view
- Today Codex chats open only in the terminal view (`codex_screen` reads just the screen).
- Show them as a chat: user messages, replies, commands run, file changes and approvals, read from Codex's own session record.
  - First choice: the rollout JSONL files in `~/.codex/sessions`. They are read-only, thin coupling, and survive deck restarts.
  - Alternative: `codex app-server` (JSON-RPC), only if the rollout files can't support it.
  - Evaluate both against Codex 0.177.x and say which, and why. A process the deck owns must not lose a running turn when the deck restarts on deploy.
- Input stays typing into the tmux pane. Approvals become tap buttons, parsed from the screen as Claude's permission prompts are.
- Catch-up, "your move" and push notifications work for Codex chats too. The catch-up skips Codex today.
- Tests: rollout parsing from real-shaped fixture lines (no personal data), mapping to the chat items the page already renders, approvals parsing, and a Playwright check.
