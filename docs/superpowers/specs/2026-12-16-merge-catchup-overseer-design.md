# Merge, catch-up, usage and overseer: design

Date: 2026-12-16. Approved by the user in chat (the four features, then "make the Siri chat the overseer").

## Why

The user runs many chats at once. Ideas from another agent-orchestration app suggested four ways that cut the attention each chat costs: finishing a worktree chat in one tap, a short "where is this up to" card, seeing every plan's limits at a glance, and an agent that runs the other chats for you. Session Deck should adopt them in its own style: one Python file, one HTML file, no framework.

## Goals

1. **Merge and Done.** A chat working in a git worktree gets Merge into main. Merge follows the landing rule (rebase onto the base branch, then fast-forward). The deck never resolves conflicts itself: it sends the work back to the chat. Done ends a chat and archives it, and removes its worktree once the work is merged.
2. **Catch-up card.** After each turn the deck writes a three-line summary: You asked / Where it is / Your move. The card shows when you open a chat with news. The "your move" line becomes the chat's second line in the list.
3. **Usage at a glance.** The Sessions overview shows every rclaude plan's 5-hour and weekly use, plus Codex's, with when a limited plan comes back.
4. **Overseer.** The Siri chat becomes the overseer. A `deck` command lets it list, read, start, message, merge and finish chats, and show usage. Siri, typing to it, and a new Overseer button all reach the same chat.

## Non-goals

- Remote (SSH) chats: no Merge, Done cleanup or catch-up in this round. They keep working as now.
- Pushing or deploying after a merge. Merge is a local fast-forward. Pushing stays a separate, deliberate step (pushes are batched).
- Codex catch-ups. Codex chats have no transcript the deck reads.
- Voice, wake word, canvas, themes.

## Anti-goals (a failure even if it works)

- The deck discards work: Done must never delete a worktree or branch that has unmerged commits or uncommitted changes.
- The deck changes a main checkout another session is editing: Merge refuses when the main checkout has uncommitted changes.
- The overseer answers a chat's question or permission prompt on its own. It may only pass on an answer the user gave it.
- Catch-ups cost real money or clutter History: they run on Haiku through the subscription, save no session, and skip unchanged transcripts.

## Approaches considered

- Overseer: (A) the Siri chat with a `deck` CLI, **picked by the user**; (B) a separate assistant app given deck tools (heavier); (C) a separate overseer chat (overlaps A).
- Catch-up writer: (a) `claude -p` on Haiku when a turn ends, cached, **my call**; (b) heuristic (first prompt + last reply): free, but it can't say "your move"; (c) the local Ollama model: free, but slow, and it competes with the local coding setup.
- Merge: (a) the chat rebases, the deck fast-forwards, **my call**, because it matches the repo's landing rule and keeps conflict work with the agent; (b) the deck makes merge commits: rejected, because it breaks the linear history rule.

## Decisions

- A worktree chat is any local chat whose folder is inside `<repo>/.claude/worktrees/<name>` and is a linked worktree. It doesn't matter how it got there (`--worktree`, EnterWorktree or agent isolation).
- Base branch: `origin/HEAD`'s branch, else `main`, else `master`. The main checkout must be on that branch.
- Merge states: `blocked` (main checkout dirty or on another branch), `nothing` (no commits ahead), `needs-chat` (worktree dirty or behind base), `ready` (clean, ahead, not behind).
  - `ready`: fast-forward now.
  - `needs-chat`: send the merge prompt to the chat and remember the request. When the chat's turn ends, check again. If it's ready, fast-forward and notify "Merged N commits into <base>". If not, notify "Merge needs you: <reason>".
- Done: if the chat is working, it refuses ("still working"). Otherwise it closes the pane (the transcript is kept, and History can resume it) and archives the session. For a worktree chat it then runs `git worktree remove` and `git branch -d` only if the branch is merged and the tree is clean. Otherwise it leaves both and says so.
- Catch-up runs `claude -p --model haiku --no-session-persistence --tools "" --setting-sources ""` in a scratch folder. Its input is the first prompt, the last prompt and the last reply, cut to 6,000 characters. The output is JSON `{asked, where, move}`, at most 140, 140 and 80 characters. It's cached per session in `~/Library/Caches/session-deck/catchup/<sid>.json` with the transcript size it was made from. One run at a time. `DECK_CATCHUP=0` turns it off.
- Codex usage comes from the `rate_limits` of the newest `~/.codex/sessions/**/rollout-*.jsonl` (primary = 5 hours, secondary = week, `resets_at` epoch).
- The `deck` CLI uses only the standard library. It talks to `http://127.0.0.1:$DECK_PORT` (default 8787) with the token from `$DECK_SECRETS/session-deck.json` and the local Origin header. It's installed to `~/.local/bin/deck` as a symlink into the repo.
- Overseer instructions go in `siri_prompt()`. A Siri chat that's already running keeps its old prompt until it's restarted.

## Left to the builder

The exact CSS and the card's look within the deck's existing style. Wording beyond the copy fixed in the plan. How the watcher thread runs merges and catch-ups off the 2-second loop.
