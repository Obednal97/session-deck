# Session Deck

Your Claude Code sessions on your phone. Session Deck is a small web app that shows the Claude Code sessions running in tmux on your Mac as chats: read them, reply, approve permission prompts, start new ones, and get a notification when one needs you. It works on a phone and on a desktop (where it shows up to four chats side by side), over [Tailscale](https://tailscale.com), so nothing is exposed to the internet.

<p>
<img src="docs/screenshots/phone-sessions.png" width="32%" alt="Sessions on a phone, with a question waiting above the working chats">
<img src="docs/screenshots/phone-working.png" width="32%" alt="A chat running tests, with a shortcut to a waiting question">
<img src="docs/screenshots/phone-decision.png" width="32%" alt="A question with two options and a field for a custom answer">
</p>
<img src="docs/screenshots/desktop-sessions.png" alt="The Sessions overview on a desktop in dark mode, showing sample projects">

<details>
<summary>Earlier interface and additional features</summary>

<p>
<img src="docs/screenshots/phone-chat.png" width="270" alt="A chat with an edit diff on a phone">
<img src="docs/screenshots/phone-list.png" width="270" alt="The chat list with Projects, Schedule, Artifacts and pinned items on a phone">
<img src="docs/screenshots/phone-question.png" width="270" alt="A question from Claude with topic tabs and a recommended answer on a phone">
</p>
<p>
<img src="docs/screenshots/phone-scheduled.png" width="270" alt="The Schedule page on a phone">
<img src="docs/screenshots/phone-agents.png" width="270" alt="Subagents on a phone">
</p>
<img src="docs/screenshots/desktop-split.png" alt="Two chats side by side on a desktop">
<img src="docs/screenshots/desktop-artifacts.png" alt="The Artifacts page on a desktop, with one not yet shared">
</details>

It's one Python file and one HTML file, with no build step and no framework.

## What it does

- **Sessions.** Select Sessions to see which chats need a decision, which are working and which have new replies. The waiting count beside the message box cycles through the unanswered questions. Returning to Sessions keeps the overview open on reload, including in a desktop column. Each plan's 5-hour and weekly use, and Codex's, sit at the top, and a chat with news opens on a short catch-up: what you asked, where it is and your move.
- **Merge and Done.** A chat in a git worktree has Merge: if its branch is ready the deck fast-forwards it into the base branch, otherwise it asks the chat to rebase first and finishes the merge when that turn ends. Done ends the chat, archives it and removes its worktree once the work has landed (an unmerged or dirty worktree is kept, and it says so).
- **Worktree setup.** A repo can commit `.deck/worktree.json`: `{"copy": [".env*", "config/local/*.json"], "setup": "npm ci", "ports": 10}`, all three optional. The deck reads it only from the base branch (`main`) in the main checkout, so only merged config runs: a file in a worktree, its index or its branch is ignored. The first time the deck sees a chat in a worktree (under `.claude/worktrees`) of that repo, it copies the matching files that git ignores from the main checkout (never over a file, never through a link, at most 500 files and 50 MB), runs `setup` once in the worktree in the background (15 minute limit, output in a log) and gives the worktree its own block of `ports` ports from 41000, written to `.deck/env` as `PORT`, `DECK_PORT_BASE` and `DECK_PORT_COUNT` (git-excluded, not written if `.deck` or `.deck/env` is a link or `.deck/env` is tracked) and passed to `setup`. `setup` is split into words and run directly, not through a shell and not in a login shell: it gets the deck's `PATH` and its environment without the `DECK_*` variables, so use full paths or `"zsh -lc '...'"` for `nvm`, pipes and `&&`. A worktree re-created at the same path is set up again. Chat info shows the state, ports and log (it never starts a setup), and the chat's row says "Setup failed" if it failed. A failed setup isn't retried: to retry, stop the deck, delete that worktree's entry from `~/Library/Application Support/session-deck/worktree-setup/state.json` and start it again, or remove and re-create the worktree. The config runs code on your Mac when a chat starts, so treat a merge that changes it like a change to the repo's own Claude Code hooks. Claude Code already copies `.worktreeinclude` files into the worktrees it makes, so the deck doesn't read that file.
- **Find your place.** Press `⌘K` on a Mac or `Ctrl+K` elsewhere to search chat titles and projects. After three characters, results include message text. Use the arrow keys and Enter to open a result. In a conversation, the list button in the header or `⌘⇧J` (`Ctrl+Shift+J`) searches your loaded prompts. Use Load earlier to include older prompts.
- **Drafts.** Each chat keeps its own text draft on the device. You can reply elsewhere while a message is sending. If delivery fails, the text returns to the message box. If you've already started typing, **Review saved draft** lets you copy or swap the earlier text without sending either message. Check the chat before resending if delivery is uncertain. Tap one of your messages and choose **Edit and resend** to put it back in the box: sending it stops a running reply first. If text is waiting in the terminal's own message box, the deck doesn't type after it and keeps your message.
- **Attachments.** Uploads stay with their chat when you switch chats, move between columns or resize the window. Reloading or closing the browser tab clears unsent files. Swapping text drafts leaves the attachments in place.
- **Live chats.** Every Claude Code session running in tmux shows up as a chat, with its project, whether it's working, waiting for you or done, and an attention count on the ones that need you.
- **History.** Past sessions, grouped by project and searchable. Resume or fork any of them.
- **Pins, projects and archive.** Pin chats and projects to the top of the list, archive chats you're done with, and browse every project on its own page, its chats grouped by day. Pins and archive are kept on the Mac, so your phone and computer agree.
- **Schedule.** Your launchd jobs in one place: each schedule in words, the next and last run, whether it worked, the log, and Run now or Pause. On an admin account the Mac's own LaunchDaemons are listed too, read-only. Loops running inside chats (`/loop`) are listed too.
- **Artifacts.** Every artifact your sessions published, found in their transcripts, with the chat it came from. With `rclaude`, it also shows which account owns each one and which still need sharing with your other accounts.
- **Reply and approve.** Type into a session, answer its questions (full text, several at once, multi-select) and permission prompts, or use the key bar (Esc, arrows, Tab, Ctrl-C) for anything else.
- **Start and end chats.** Pick a folder, a permission mode, model and effort, a git worktree, and which Claude to run, or Codex on a ChatGPT plan (see [Engines](#engines)), or with `rclaude`, which account. End a chat from its menu; chats idle for 3 days end themselves.
- **See the work.** Tool calls, edit diffs with real line numbers, the session's git changes, subagents (with tokens, time and nested subagents; a Workflow run's agents sit under the run, by phase), and background shell processes, which you can stop.
- **Side questions.** Ask a chat something on the side (`/btw`) without interrupting it: the answer shows in a panel beside the chat and stays out of its transcript. Send puts a question and its answer into the chat; Fork has a background agent follow it up. In chats started from the deck each answer shows with its own question as soon as it is done, even while Claude is busy: the deck loads a small Claude Code mod (`bin/side-mod`) into them that copies the side questions to `~/Library/Caches/session-deck/side`. In other chats an answer comes from the terminal's screen until Claude's turn ends.
- **Background commands.** Tap "N background" under a chat, or its title, to see what each background command is printing, such as a test run's progress.
- **Terminal view.** A live terminal (xterm.js) on the chat's tmux pane: type, scroll back, run `vi`, with an Esc, Tab, Ctrl and arrow key row on phones.
- **SSH.** Connect to other machines from the deck, with saved hosts (or one-off connections, or names from your `~/.ssh/config`), signing in with a password or the Mac's key. Each terminal is a real terminal that stays open on the Mac, so you can lock your phone and come back to it. Attach any file from your phone, as it is and under its own name, to `~/.cache/session-deck/uploads` on the server (its path lands at the prompt), and get a file back from the server.
- **Claude over SSH.** Start a Claude Code chat on a saved host from the new-chat sheet (Where: the host; the folder picker lists the server's folders), or run `claude` by hand in an SSH terminal and that terminal becomes a chat until Claude exits. A remote chat works like a local one: transcript, questions and approvals, status, tool calls and diffs, subagents, rename, end, notifications, git changes (git runs on the server), `@` file suggestions, uploads (copied to the server's uploads folder, then the path goes to Claude) and files named in replies. Remote chats are listed only under their host in the SSH section, never in Active, Pinned, History or Projects. The transcript is copied to `~/Library/Caches/session-deck/remote` on the Mac, only the new bytes each time, over the host's shared connection. A server comes in two kinds, and its page says which: with tmux there, Claude runs in a tmux session on the server, so a dropped link leaves it working and the deck reconnects (by itself for a host that signs in with a key, with Reconnect or from a device with the saved password for a password host); without tmux, a drop stops Claude and Resume picks up the same session. The host page also lists the server's past chats to resume, fork or just read. The engines offered are the ones found on the server; the account choice (`rclaude --account`) and "New git worktree" aren't offered remotely. Nothing is installed on the server: the deck uses its `sh`, git and tmux.
- **Uploads.** Paste, drag in or attach screenshots and files (up to 1 GB each); the session gets a path it can read.
- **Files back.** When Claude makes a PDF, spreadsheet, image or similar and names it in a reply, it shows under the reply to open or save on the device you are using.
- **Notifications.** Web Push when a session finishes or needs you, on every device you switch them on for, except the one you're looking at the chat on. App badge included.
- **Siri.** Say "Hey Siri, Deck" (the name is yours to choose), then your request when it asks, and it goes to a chat of that name on the Mac; Siri reads out the short reply, and longer jobs notify you when they finish. Settings › Siri copies your address and walks you through the three-action iPhone shortcut.
- **Overseer.** The Siri chat can run your other chats too. The Overseer button on Sessions opens it, and it uses `bin/deck`, a standard-library command that talks to the deck with its token: `deck list`, `read`, `catchup`, `start <folder> <prompt> [--worktree]`, `send`, `wait`, `merge`, `done` and `usage`, each with `--json`. A chat is a pane from `deck list` or a unique title prefix. It never answers another chat's question for you. Install it with `ln -s "$PWD/bin/deck" ~/.local/bin/deck`.
- **Face ID.** Each device signs in with a passkey, bound to your Tailscale login.
- **Several people** (optional). One shared address for everyone on the Mac: each person gets their own deck, running as their own macOS account, and only sees their own sessions.
- **Desktop.** Install it as an app from Chrome or Safari, open up to four chats side by side, and hide the list (it peeks out from the left edge).

## What you need

- **A Mac** running Claude Code. Session Deck uses macOS's launchd, `ps` and tmux layout, and has been built and tested on macOS 27 on a Mac mini. Linux isn't supported yet.
- **tmux** (`brew install tmux`). This is the one real requirement: the deck reads and types into tmux panes, so it can only drive sessions that run inside tmux. You don't have to use tmux yourself, though. When you start a chat from the deck, it starts tmux for you. Sessions started in a plain terminal window still appear under History, but you can't reply to them from the deck. Other multiplexers (screen, Zellij) aren't supported. A tmux server the deck starts is started through launchd, so its chats have the privacy grants you gave tmux, not the deck's Python: to let Claude reach protected folders without a prompt nobody sees, turn on Full Disk Access for tmux (System Settings > Privacy & Security) and again after each `brew upgrade tmux`, since Homebrew's tmux isn't signed.
- **Tailscale** with [HTTPS certificates](https://tailscale.com/kb/1153/enabling-https) switched on for your tailnet, on the Mac and on your phone or laptop. Face ID needs the HTTPS address.
- **Python 3 with `cryptography`** (`brew install python python-cryptography`), plus `ripgrep` for search and `git` (`brew install ripgrep git`).

### Works well with

- **[mac-ai-server](https://github.com/Obednal97/mac-ai-server)** turns a spare Mac into an always-on Claude Code machine: it stays awake, logs itself back in after a power cut, sets up Tailscale, puts every SSH login into tmux, and adds `claude-local` (Claude Code on a local model) and accounts for other people. It isn't required, but it's the setup Session Deck was built on, and the deck's defaults match it: it looks for sessions in the `ssh` tmux server first, then the default one, and starts new chats in a session called `work`.
- **[claude-statusline-kit](https://github.com/Obednal97/claude-statusline-kit)** adds a status line to Claude Code, and `rclaude`, which moves a session to your next Claude subscription when one hits its limit. If `rclaude` is installed, the deck offers it when you start a chat, and shows which subscription each session is on. You can also pick one account for a new, resumed or forked chat, which pins it there (`rclaude --account`, needs a kit version that has it). The model menu then lists the newest models that account can use, such as a model only one of your plans includes (`rclaude models`, from a kit version that has it).

## Set it up for yourself

1. Get the code: `git clone https://github.com/Obednal97/session-deck && cd session-deck`
2. Try it: `/opt/homebrew/bin/python3 server.py`. It listens only on `127.0.0.1`: port 8787 for use on the Mac itself, and 8788 for Tailscale. It reads your Mac's Tailscale name and login from `tailscale status`, so only you can sign in.
3. Point Tailscale at it: `tailscale serve --bg --https=443 --set-path=/deck http://127.0.0.1:8788`
4. Make a one-time setup code (valid for 10 minutes): `/opt/homebrew/bin/python3 server.py --setup-code`
5. On your phone, open `https://<your-mac>.<your-tailnet>.ts.net/deck/`, enter the code, and set up Face ID. Add it to your home screen if you like.

To keep it running after you log out or restart, use the installer below with just your own account in it: it runs the deck as a LaunchAgent and restarts it if it stops.

## Set it up for several people

For a Mac shared by several people, each with their own macOS account and Tailscale login:

1. Copy `multiuser.conf.example` to `multiuser.conf` and fill in the Mac's Tailscale name and one line per account (its macOS name and Tailscale login). The example explains each setting.
2. `./install-multiuser.sh --dry-run` shows what will change, then run `sudo ./install-multiuser.sh`. It installs the code where no account can change it, one deck per account running as that account, and a small router, running as a hidden service account, that sends each request to the deck of whoever is signed in to Tailscale.
3. Point `/deck` at the router (the installer prints the exact `tailscale serve` commands).
4. Give each person a setup code: `sudo ./install-multiuser.sh --code <account>`.

To share the Mac with people outside your tailnet, use Tailscale's [node sharing](https://tailscale.com/kb/1084/sharing). Each person's Tailscale login is what the router routes on, so they need their own.

Everyone gets Claude Rotate, OpenRouter and Codex without installing anything. Next to the code, the installer puts `bin/` (`claude-openrouter`) and `rotate/` (`rclaude` as committed on `main` in [claude-statusline-kit](https://github.com/Obednal97/claude-statusline-kit): the repo next to this one, or another folder given as `--kit <folder>` or a `DECK_KIT=<folder>` line in `multiuser.conf`; the installer stops if there's none), and each account's deck runs those: `DECK_ENGINES=rotate=/usr/local/libexec/session-deck/rotate/rclaude,claude,local,openrouter=/usr/local/libexec/session-deck/bin/claude-openrouter,codex`. Codex is the system-wide one (`brew install --cask codex`). Each person signs in to their own accounts in Settings › Connections (below); the first time, the Claude card offers Set up Claude Rotate, which starts it with the Claude account already signed in to that macOS account.

A deck that runs as a LaunchDaemon can't use its account's login keychain, so:

- Claude Code keeps that account's login in `~/.claude/.credentials.json`, and Claude Rotate reads it there.
- Claude Rotate keeps its fallback accounts' tokens in `~/.config/claude-rotate/tokens.json` (`RCLAUDE_TOKEN_FILE`, readable only by that account), and the deck passes that on to every chat it starts. To use `rclaude` in a terminal too, put `export RCLAUDE_TOKEN_FILE=~/.config/claude-rotate/tokens.json` in that account's shell profile.
- `CLAUDE_CONFIG_DIR` stays unset. Set to `~/.claude`, Claude Code looks for `~/.claude/.claude.json` instead of `~/.claude.json`, so chats would start without the account's settings.

A deck with `launch=agent` (an account logged in at the Mac, usually the owner) keeps its own `rclaude` and the Keychain.

To update the live code from `main` without the installer: `sudo ./setup-deploy.sh [--kit <folder>]` once, which installs `deploy.sh` as `/usr/local/libexec/session-deck-deploy` and lets you run it without a password, then `sudo -n /usr/local/libexec/session-deck-deploy` after each change. It copies what is committed on `main` in both repos, refuses symlinks, checks the Python compiles (as you, not root) and restarts every deck; if a deck isn't running 3 seconds later, it puts the previous code back, restarts again and exits with an error. The installer's code step runs the same script. Run `deploy.sh` straight from the repo with `DECK_LIVE=<folder>` (and `DECK_KIT=<folder>` if the kit isn't next to it; both absolute) to try it on a scratch folder: as you, with nothing restarted; `DECK_DRY_RUN=1` only checks the code and says what would change.

`sudo ./install-multiuser.sh --uninstall` removes it all.

## Engines

The new-chat sheet offers whichever of these are installed for that account (looked up in `~/.local/bin`, then `PATH`):

| Engine | Command | |
|---|---|---|
| `claude` | `claude` | Claude Code |
| `rotate` | `rclaude` | Claude Code across several subscriptions ([claude-statusline-kit](https://github.com/Obednal97/claude-statusline-kit)) |
| `local` | `claude-local` | Claude Code on a local model ([mac-ai-server](https://github.com/Obednal97/mac-ai-server)) |
| `codex` | `codex` | OpenAI's [Codex CLI](https://github.com/openai/codex), on your ChatGPT plan (`brew install --cask codex`, then `codex login --device-auth`) |
| `openrouter` | `claude-openrouter` | Claude Code on any [OpenRouter](https://openrouter.ai) model, paid from your OpenRouter credits (`bin/claude-openrouter` in this repo) |

Choose and order them with `DECK_ENGINES=claude,rotate,local,codex,openrouter`, and add your own as `id=command`.

A Codex chat opens as a chat, read from Codex's own session record (`~/.codex/sessions/.../rollout-*.jsonl`): what you asked, its replies, the commands it ran with their output, and its file changes as diffs. Messages are typed into Codex in its terminal, as for Claude. Its questions (a command or edit to approve, a folder to trust) become buttons with a plain-English explanation, and the chat list, notifications, the catch-up and "your move" work as for Claude. Terminal still opens Codex itself. A chat is matched to its record without guessing: by the id `codex resume` was given, the file its process holds open, else the one chat Codex began in its folder within 10 seconds of starting (or of its trust or update question going). Two Codex chats started in the same folder at the same moment can't be told apart, so they say so and Terminal opens Codex itself. After `/new` or `/fork` in Codex the chat follows the new one from its first message; after `/resume` it says it can't tell. Codex chats aren't in History, search or Projects, and Codex can't resume or fork a Claude chat. The permission choice maps to Codex's own modes: Bypass to `--dangerously-bypass-approvals-and-sandbox`, Accept edits to `--sandbox workspace-write`, Plan to `--sandbox read-only`, Auto to `--approve-for-me`, and Asks before acting to Codex's default. Model lists what Codex offers on your plan (from its own `~/.codex/models_cache.json`); Default leaves it to Codex. There is no effort choice for Codex: its command line can only set effort in ways that run the chat without Codex's shared background server, and there its commands fail. Use `/model` in Codex to change model or effort mid-chat. The first time Codex opens a folder, it asks whether to trust it, so the new chat shows as waiting for you.

An OpenRouter chat is an ordinary Claude Code chat (the unmodified `claude`) pointed at OpenRouter's Anthropic-compatible endpoint, so its transcript, History and search work as usual. To set it up:

1. Install the wrapper: `ln -s "$PWD/bin/claude-openrouter" ~/.local/bin/claude-openrouter`, and add `openrouter` to `DECK_ENGINES` if you set it.
2. In Settings, tap Connect OpenRouter and approve on openrouter.ai. The deck gets a key by OAuth (PKCE), so there's nothing to paste, and saves it as `openrouter.env` in the deck's secrets folder (`DECK_SECRETS`), readable only by you. The key starts with a $10 credit limit; change it at [openrouter.ai/keys](https://openrouter.ai/keys). Settings and the Sessions overview show the credit used. Disconnect removes the key from the Mac; delete it at openrouter.ai/keys too.
3. Choose OpenRouter in the new-chat sheet and pick a model. The list is OpenRouter's models that can use tools, with their price per million tokens in and out; Anthropic's models aren't listed, as Claude runs on your own plans. The wrapper gives every model slot the chosen model, so background calls and subagents don't bill a Claude model. `deck start --engine openrouter --model z-ai/glm-5.4 <folder> <prompt>` works too.

Worth knowing:

- Anthropic doesn't support Claude Code on non-Claude models. It treats them as unrecognised, so there's no adaptive thinking or effort (the deck hides Effort), and tool use is only as good as the model.
- OpenRouter only guarantees Claude Code with Anthropic as the provider; other models usually work, but not always.
- It's pay as you go: every request spends OpenRouter credits.
- The chosen model can read the key, as every command the chat runs inherits it, so keep a credit limit on the key.
- Remote Control needs a Claude subscription login, so it isn't available on this engine.

### Connecting accounts

Settings › Connections signs in to the accounts behind the engines from the phone, with no terminal. Each card shows only when its engine is installed:

- **Claude** (`rotate`) lists Claude Rotate's accounts in the order chats use them, with each one's status and 5-hour and weekly use. Drag the handle (or use the arrow keys on it) to reorder. Sign in again renews the main account's login. Add fallback account, or Add token on an account without one, makes a long-lived token with `claude setup-token` and hands it straight to `rclaude add-token` on its standard input; the token is never shown, logged or saved anywhere else. Remove deletes a fallback account and its saved token. With no `~/.config/claude-rotate/accounts.json` yet, it offers Set up Claude Rotate instead, which runs `rclaude init`: one account, the Claude login already on the Mac.
- **ChatGPT** (`codex`) signs Codex in with a device code: open the link, sign in to ChatGPT and enter the code the card shows. Once connected it shows your plan and use, and Sign out.
- **OpenRouter** connects and disconnects as described above.

Each sign-in runs on the Mac in a hidden tmux server of its own (`tmux -L deck-auth-<port>`), never listed as a chat, one of each kind at a time, and is stopped after 10 minutes. Paste the code the sign-in page gives you into the card.

## Settings

All optional, as environment variables:

| Variable | Default | |
|---|---|---|
| `CLAUDE_CONFIG_DIR` | `~/.claude` | Claude Code's config folder, where the sessions and transcripts are. Leave it unset for `~/.claude`: chats inherit it, and Claude Code treats an explicit `~/.claude` as another profile |
| `RCLAUDE_TOKEN_FILE`, `RCLAUDE_CONFIG`, `RCLAUDE_STATE_DIR` | unset | Claude Rotate's token file, config and state folder, passed on to every chat the deck starts (a LaunchDaemon deck needs `RCLAUDE_TOKEN_FILE`, as it can't use the Keychain) |
| `DECK_TMUX_SOCKET` | `ssh,default` | tmux servers to look in (`tmux -L <name>`), in order |
| `DECK_TMUX_SESSION` | `work` | the tmux session new chats open in |
| `DECK_FOLDERS` | `~/projects` | where the new-chat folder picker starts |
| `DECK_PORT` / `DECK_TS_PORT` | `8787` / `8788` | the local port (token) and the Tailscale port (Face ID); `0` turns one off |
| `DECK_IDLE_END_DAYS` | `3` | ends chats with no activity for this many days (they stay in History to resume); pinned chats and ones still running shells or subagents are left alone; `0` turns it off |
| `DECK_TS_USER` | the Mac's Tailscale login | the Tailscale logins allowed to sign in, comma-separated |
| `DECK_RP_ID` | the Mac's Tailscale name | the HTTPS name passkeys are bound to |
| `DECK_PREFS` | `~/Library/Application Support/session-deck/prefs.json` | where pins and archived chats are kept |
| `DECK_SECRETS` | `~/.secrets`, else `~/.config/session-deck` | where `session-deck.json` (token, cookie key, push key) is kept, created on first run |
| `DECK_AIVA_SOCKET` / `DECK_AIVA_KEY` | `~/Library/Application Support/aiva/aiva.sock` / `~/.secrets/aiva/deck.key` | Aiva's API socket and the key the deck signs its messages and approvals with; the Aiva section shows once Aiva answers, and the deck's address with `#aiva` on the end (`/deck/#aiva`) opens its chat; `#qbo-signin` opens the QuickBooks robot check over it (Aiva's sign-in tab as a picture you tap and type into, only while Aiva is waiting on it) |
| `DECK_SSH_HOSTS` | `ssh-hosts.json` next to `DECK_PREFS` | where saved SSH hosts are kept |
| `DECK_SSH_CM` | `/private/tmp/deck-ssh-<uid>` | the folder for SSH's shared connections (kept short: Unix socket paths stop at 104 bytes) |
| `DECK_SSH_BIN` | `ssh` | the `ssh` program to run |
| `DECK_CATCHUP` | on | `0` stops the deck asking Haiku (`claude -p`) for catch-up lines and plain-English permission prompts |
| `DECK_PUSH_HOSTS` | none | more Web Push services to allow, comma-separated, besides Apple's, Google's and Mozilla's |

## Tests

`python3 -m unittest discover -s tests` from the repo, or one file: `python3 -m unittest tests/test_ssh.py`. Use Homebrew's Python, which has `cryptography`. The tests run chats as `cat` in throwaway tmux servers (`tmux -L deck…test`) and fake `ssh`, so they never touch your chats, and `tests/helpers.py` drops the `DECK_*` settings a deck chat inherits, so they are safe to run from one. The page's browser tests are `tests/interface.spec.cjs` (Playwright).

## Security

Session Deck can type into your terminals, so anyone who gets into it can run anything as you. It's built for that:

- It only listens on `127.0.0.1` (and a Unix socket when installed for several people). Reach it through `tailscale serve` only, never a public port or Tailscale Funnel.
- Over Tailscale, every request needs your Tailscale login (set by Tailscale, which drops any copy a client sends) and a signed Face ID session cookie bound to that login. Faking the login isn't enough.
- The one exception is `/api/siri/<key>`, for the iPhone Shortcut (which can't use a passkey): it takes your Tailscale login plus a separate Siri key, and only sends to the Siri chat. Make a new key in Settings if a phone is lost; ten wrong keys lock it for ten minutes.
- On the Mac itself, the API takes the token from `session-deck.json` instead. Keep that file private.
- Tailscale's headers are believed only on the Tailscale route (`DECK_TS_PORT` or the router's socket). On the local port a request carrying them is refused, so another account on the Mac can't use your login or use up its sign-in tries. `DECK_TS_PORT` is TCP, which every account on the Mac can reach, so on a shared Mac use the installer, which serves the Tailscale route over the socket only.
- A link to a file Claude made needs your Tailscale login, or on the local port the token too.
- The page runs only its own scripts (a new nonce each load), chat HTML is cleaned with DOMPurify and can't carry styles, and transcript images are served only as PNG, JPEG, GIF or WebP (anything else downloads).
- Setup codes work once and expire: after 10 minutes from `server.py --setup-code`, 24 hours from the installer's `--code`.
- SSH hosts are kept on the Mac in `ssh-hosts.json` next to the prefs, readable only by you. A saved password is never kept on the Mac: it stays on the device, encrypted with a key the Mac gives a signed-in device, and goes when that device's passkey does.
- The deck types a saved password only into OpenSSH's own password prompt for that host (never a jump host's), once per connection, and never when a shared connection is already up. A wrong password isn't retried, and the password never goes on a command line or into a log.
- Host keys are never accepted for you. OpenSSH asks its own fingerprint question in the terminal, and a changed key is refused. "Remove old host key" on the host page clears the Mac's record so you can check the new one.
- The terminal's WebSocket checks the same sign-in as the rest of the deck, and the page's origin.
- Install key adds the Mac's `~/.ssh/id_ed25519.pub` to the server's `authorized_keys`. It switches the host to key sign-in only after a test sign-in with the key alone works. That test runs as its own launchd job, since macOS's Local Network privacy keeps the deck's python3 off the LAN.
- Install tmux shows on a host's page only when the server has no tmux. It uses the server's own package manager (apt, dnf, yum, apk, pacman, zypper or brew) as root, or with sudo only when sudo needs no password; otherwise it says to install it in a terminal. New chats there then start in tmux; chats already open keep their kind.

## Licence

MIT. Includes [marked](https://github.com/markedjs/marked) (MIT), [DOMPurify](https://github.com/cure53/DOMPurify) (Apache 2.0 or MPL 2.0) and [xterm.js](https://github.com/xtermjs/xterm.js) 5.5.0 with its fit addon 0.10.0 (MIT) in `vendor/`.
