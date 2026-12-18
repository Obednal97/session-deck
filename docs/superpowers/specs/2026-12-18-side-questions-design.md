# Side questions in the deck (approved 2026-12-18)

Why: ask Claude about a chat from the deck without interrupting it, the way /btw does in the terminal, and have the
terminal and the deck agree (closing in the deck closes it in the terminal).

How Claude Code's /btw behaves (2.1.352, tested):
- `/btw <q>` typed in the main prompt opens a new side-chat tab in a panel right of the chat, selected and focused.
- Text typed while the panel has the keyboard is a follow-up in the selected tab. ctrl+x tab moves the keyboard between
  panel and chat; ctrl+x x (panel focused) closes the selected tab; the panel goes when its last tab closes.
- Focused footer: "esc to go back|esc to stop · … ctrl+x x to close"; unfocused: "ctrl+x tab to type here · /btw to hide".
  The selected tab title is drawn reverse-bold (ESC[1;7m) when the panel is focused.
- When an answer finishes, the transcript gets a `system` row with
  `pluginRow: {plugin: "cc-plugin-btw", name: "state:kept", data: {key: "chat", id: "btw-N", value: [{question, answer, calls}]}}`
  holding the whole side chat; `value: null` once the tab is closed. Nothing is written while it is answering.

Design:
- Header button "Ask a side question" (Claude chats with a pane, not Codex, Aiva or a subagent) opens a right-hand panel
  (same drawer as Subagents): open side chats as chips, the chosen one's questions and answers, a box to ask.
- Asking continues the newest side chat when the terminal panel shows and its last tab is selected; otherwise (or with
  "New") it starts one with `/btw <q>` from the main prompt. The keyboard goes back to the main prompt afterwards.
- Answers come from the transcript rows; until one lands the deck shows its own question with "Answering…".
- The panel's ✕ closes every side chat in the terminal (ctrl+x tab / ctrl+x x until the panel is gone). Tapping outside or
  Esc only hides the deck's panel.

Approaches considered: scraping answers off the terminal panel (live, but it scrolls and wraps, so long answers can't be
read whole) and running side questions outside Claude Code (doesn't show or close in the terminal). Transcript rows chosen.

Not now: send an answer to the main chat (ctrl+x s), fork (ctrl+x f), switching terminal tabs from the deck.
