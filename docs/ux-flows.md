# Session Deck UX review

14 December 2026 · Local redesign · Reviewed against `index.html` (Git blob `567a6ec`)

**The local build fixes all four reported issues and a fifth issue found while resizing during an upload.** Chrome checks used sample chats and intercepted requests. The remaining checks require a physical device or a connected test installation.

The core journey is visible in the [phone overview](screenshots/phone-sessions.png), [working chat](screenshots/phone-working.png), [question](screenshots/phone-decision.png) and [desktop overview](screenshots/desktop-sessions.png). These are sample data. The last two columns below distinguish what happens from how it was checked.

## Open, find and start work

| Action | What the user sees | Evidence |
| --- | --- | --- |
| Open the app | Local access uses a saved token or asks for one. The Tailscale route shows the passkey screen if sign-in is required. The last live chat can reopen. If you chose Sessions, the overview stays open when you reload. | Code review of sign-in. Chrome startup and reload |
| Open Sessions | Local chats are ordered by Needs you, New reply, Working and Idle. Waiting rows preview the question. All also shows up to four recent chats, excluding archived history. No live chats brings up a start prompt. | Chrome, screenshots and simulated empty state |
| Choose a status filter | Counts reflect the current list. Empty filters disappear. If a selected group empties, the view returns to All. The menu badge combines pending questions and new replies, including remote chats. | Screenshots, simulation and code review |
| Search all chats | Titles and projects match immediately. After three characters and a short pause, message results join the list. Arrow keys and Enter keep working through the refresh. A failed transcript search leaves the local matches visible. | Chrome keyboard use and delayed results. Simulated search failure |
| Open a recent chat | A running chat opens directly. Otherwise the choices are Resume, Just read it or Fork. Read-only mode hides the composer. | Simulated read-only path. Resume and fork reviewed in code |
| Start a chat | Pick the folder and engine. Local chat permissions initially show **Bypass permission prompts**. More options include model, effort and worktree. Starting disables repeat taps. Failure restores the form. A slow launch points back to Active or SSH. | Simulated setup, double tap, failure and sample launch. No real session created |

## Work through a conversation

| Action | What the user sees | Evidence |
| --- | --- | --- |
| Read a running chat | The status line shows progress and context. Tool details expand. At the bottom, the transcript follows new output. When reading older text, a jump button offers the latest messages. | Screenshot and code review. Scrolling needs a rendered test |
| Find an earlier request | The header list or ⌘⇧J opens a filter once there are two loaded prompts. Selecting a result jumps to that turn. Load earlier expands the search range. | Simulated selection and jump target. Scroll position needs a device check |
| Type, send or stop | While working, an empty composer shows Stop. Typing changes it to Send. A normal message appears immediately with Sending feedback. Stop sends Escape and refreshes status. A dropped connection gets one retry with the same message ID. A pending send blocks duplicate submissions in that chat. You can reply in another chat. | Chrome delay, retry and switching. Simulated Stop |
| Leave a draft or attach a file | Text returns per chat. If delivery fails, an empty box restores the message. If you have started typing, Review saved draft lets you copy or swap the two texts. Files stay in place when text is swapped. Pending uploads disable Send. Uploads stay with the original chat when you change columns or resize the window. Closing or reloading the tab clears unsent attachments. | Chrome mid-upload switch, completion, failed send and draft recovery. File lifetime reviewed in code |
| Tap the waiting count | Cycles through waiting local chats in session order. A visible desktop chat takes focus in its existing column. The shortcut hides with attachments and in short windows. | Chrome with three pending questions and two desktop columns |
| Answer a question | Choose a tab, tap an option or type an answer. A single choice collapses the card. Checkboxes leave it open. If the server says the question changed, the app shows the reason and refreshes. A rejected typed answer stays in the composer. | Screenshot and simulated tab, choice, typed reply and stale question. Checkbox path reviewed in code |
| Lose the connection | Repeated failed requests show Reconnecting. Polling slows down, then resumes on a successful response. Returning to the app triggers a refresh. | Simulated send failures and code review. Full offline recovery needs a connected test |

## Layout and secondary flows

| Action | What the user sees | Evidence |
| --- | --- | --- |
| Change screen size | Narrow screens use a drawer. At 700 px, sheets become dialogues. At 1,000 px, navigation docks. A mouse or trackpad enables up to four columns as space allows. | Chrome touch emulation from 320 to 1,024 px wide, plus desktop checks |
| Add or close a column | New columns start on Sessions. Picking an open chat focuses it. Narrowing the window keeps the focused column visible and can unload other columns. | Chrome two-column resize and reload with two text drafts. Chrome also checked a pending upload during resize |
| Open Projects, Schedule, Artifacts or Settings | Each opens its own panel. Projects groups history by day. Schedule shows jobs and logs. Artifacts links outputs to chats. Settings controls appearance and device options. | Simulated panel entry and dismissal. No jobs run or sharing changed |
| Open chat details or Terminal | Details lead to changes, processes and subagents. Terminal replaces the transcript and offers a way back to chat. SSH chats live under their host. Aiva has a separate composer and upload limits. | Chrome tested Aiva draft recovery with a simulated failure. Live terminal, SSH and Aiva untested |
| Tap a notification | The app looks up the target pane and opens the matching session. A recent pending link can be picked up when the app wakes. | Code review only. Push delivery and cold launch untested |

## Regression results

| Scenario | Before | Verified in Chrome after the fix |
| --- | --- | --- |
| Send A, type B, then fail both attempts to send A | Only B remained, despite a notice claiming A was restored. | Both survive reload. Review saved draft shows A. Swap drafts exchanges A and B without sending. The notice leaves the button accessible. |
| Leave a send pending and answer another chat | The second chat could not submit a typed reply. | The second chat sends its answer. Returning to the first chat still blocks duplicates until its request finishes. |
| Open three unanswered questions | Repeated taps alternated between A and B. | The shortcut visits A → B → C → A without posting an answer. |
| Choose Sessions and reload | Phone reopened the last chat. Desktop could lose the overview column. | Phone restores Sessions until another chat is chosen. Desktop restores the chosen column and its neighbour. |
| Narrow the window during an upload in a second chat | The file disappeared when its column unloaded. | On widening the window, the original chat regains its file and can send it. The other chat never sees that attachment. |

## What was checked

- Ran the 12 scenarios in `tests/interface.spec.cjs` in isolated Chromium with a Playwright adapter for the test fixtures and assertions. All 12 passed. Repeated the nine non-split scenarios with touch and a mobile user agent. All nine passed. The standalone test runner could list the tests but could not launch Chrome directly.
- Used touch input at 320 × 568, 375 × 667, 390 × 398, 430 × 932, 844 × 390, 768 × 1,024 and 1,024 × 768. Checked that the overview, question, send, recovery and swap controls stayed on screen, including with long unbroken text. The short viewport approximates an open keyboard.
- Resized desktop from 1,600 to 1,200 px and back. Both text drafts survived the resize and reload. The focused chat remained visible. Escape returned keyboard focus to the prompt list button after the panel closed.
- Passed 111 simulated assertions across three width and input combinations. The backend test results match the baseline, with 14 socket errors, three tmux failures and one skipped test.

## Before release

1. On an iPhone, check Safari and the Home Screen app with the real keyboard, large text, rotation, VoiceOver, backgrounding and a failed upload. The device connection timed out and the local iOS simulator service was unavailable.
2. On a connected test installation, verify sign-in, real permission prompts, reconnect, notification links, resume and fork. Exercise SSH, Terminal and Aiva with test data. Re-run the backend suite where sockets and tmux work.
