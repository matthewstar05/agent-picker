# agent-picker

The source for the `agent` command on Windows and macOS. Edit, commit, and push, then run `agent --picker-update` to pull the change. Installed launchers run the checkout directly, so copying or reinstalling the application is unnecessary after ordinary code and profile updates.

The picker preserves the original animated gradients, usage meters, remembered selection, adaptive layout, launch animation, arrow keys, j/k navigation, number keys, Enter, and q/Escape. Extra arguments go to the selected CLI.

## Requirements

- Python 3.9 or later. The macOS one-line installer downloads its own when the Mac has none. Git is optional when installing from a release ZIP.
- macOS needs no third-party Python packages. The Windows installer supplies timezone data in its own environment.
- At least one provider CLI installed and signed in on that computer.
- Windows 10/11 or macOS and an interactive terminal. Windows Terminal is recommended on Windows.

The CLI installer lets you toggle the usage panel, file browser, StarCLI, Grok Bot CLI, scheduler, and Herdr helpers. It installs selected command shortcuts without installing vendor CLIs or account credentials. Providers missing from PATH are disabled in the menu. Credentials and usage caches remain local.

## Setup

The quickest install brings agent-picker and its own Herdr together, the way Herdr itself installs:

```sh
# macOS
curl -fsSL https://github.com/matthewstar05/agent-picker/releases/latest/download/install.sh | sh
```

```powershell
# Windows PowerShell
irm https://github.com/matthewstar05/agent-picker/releases/latest/download/install.ps1 | iex
```

It downloads the release bundle for your computer, checks it against the release's checksums, unpacks it into `~/.local/share/agent-picker` (`%LOCALAPPDATA%\agent-picker\app` on Windows), and installs every command. On macOS it needs nothing else: when the Mac has no Python 3.9 or later (a new Mac has none until the Command Line Tools are installed), it downloads a private, checksum-verified Python into `~/.local/share/agent-picker-python`. Windows needs Python 3.9 or later. The bundle carries a Herdr built from this repository's `herdr/` folder, a fork of [herdrdev/herdr](https://github.com/herdrdev/herdr) that is not an official Herdr release. If the computer has no Herdr, `herdr` becomes a command for the bundled one; a Herdr you already have is left alone, and `agent` then runs the bundled one in a session of its own (`agent-picker`), with its own server. Run the same line again, or `agent --picker-update`, to update.

Run from a terminal, the macOS installer then opens the workspace right away, zooming a small Terminal.app window to fill the screen (`AGENT_PICKER_NO_OPEN=1` skips this), and it turns off Herdr's first-run welcome screen. Grok Bot is listed only on a Mac with the Grok Bot app installed.

After this install a bare `agent` in a terminal outside Herdr and Rex opens Herdr in the Standard layout with an agent selector in each of the five agent panes, the usage panel, and the file browser. Running it again in the same folder returns to that workspace. `agent --picker-select` opens only the selector, and **agent runs** on the General settings page switches a bare `agent` back to it. Inside a Herdr pane, and with any arguments, `agent` is the selector as before.

To work on the code instead, clone the repository as described below.

For a release ZIP, use the [Windows and macOS install guide](docs/INSTALL.md).
Windows: double-click **Install agent-picker.cmd** after installing Python.
Use `agent --picker-connect`, or press **c** in the selector or usage screen,
for provider installation guides, sign-in and executable checks. Missing
providers stay disabled until you install them and sign in yourself.

For a macOS Git checkout:

```sh
git clone https://github.com/matthewstar05/agent-picker.git ~/Desktop/Projects/agent-picker
cd ~/Desktop/Projects/agent-picker
python3 scripts/install.py
```

The installer opens a component checklist: type a number to toggle an option, or several numbers separated by spaces, then Enter to install. Every selected alias gets a real launcher, including `agent`, `usage`, `fs`, `star`/`starcli`, and `grok`/`grokbot`/`grokbotcli`. On Windows use `py -3 scripts\install.py`, or double-click **Install agent-picker.cmd**.

For a scripted install, use `python3 scripts/install.py --components usage,fs`, `--all`, or `--without starcli,grokbotcli`. Run the installer again to change the shortcuts; only deselected launchers managed by this checkout are removed, with backups. See the [install guide](docs/INSTALL.md) for all options and aliases.

Open a new terminal, or run the activation command the installer prints, then run `agent --picker-doctor` and `agent`. Shell PATH is configured automatically. Existing provider installs, settings and credentials are preserved. Keep the checkout in place and rerun the installer if you relocate it or Python.

## Commands

```text
agent                                open the picker
agent "help me understand this repo"  forward this prompt to the chosen CLI
agent --picker-launch Codex           directly launch Codex
agent --picker-priority               explain the Cursor/Kiro workbench choice
agent --picker-doctor                 inspect detected providers and local paths
agent --picker-update                 pull shared updates from GitHub, or rerun the release installer
agent --picker-select                 open the selector when agent is set to open Herdr
agent --picker-catalog                every known CLI, its colors, and whether it is installed
agent --picker-help                   show picker help
agent -- --picker-help                pass a management-looking argument to the CLI
usage                                opens straight on the usage panel
schedule                             open the local prompt scheduler
grok                                 open the Grok Bot terminal client
grok -p "fix the failing test"        run one Grok Bot task headless
fs                                   browse files Finder-style in the terminal
fs ~/code --view details             open a folder in the details view
agent --picker-schedule               the same scheduler inside agent
```

Inside the command: `u` switches between the agent selector and the usage panel, and `s` opens general settings from either one. In the selector the mouse works too: click an agent to select it, double-click to launch it, and the wheel moves the selection. **Selector mouse** on the General settings page turns that off and leaves the mouse to the terminal.

## Grok Bot CLI

`grok` and `grokbot` run the bundled terminal client through Grok Bot's native gateway, using its included allowance. The installer creates both launchers and manages the `grok` shell alias. An existing `gbot` management CLI stays available under its original name. Re-run `python3 scripts/install-macos.py` once after updating an older installation to add the launchers.

Sign in to Cursor and Grok Bot on this Mac, and enable the Mac's local connection in Grok Bot. `grok status` checks the gateway, registered machine, and existing local tool permission policy; `grok machines` lists connections. The CLI selects this Mac by hostname or an explicit `--machine ID`. An offline or ambiguous connection stops the task before submission. `--cloud` explicitly selects the bot's cloud computer instead.

```sh
grok --workspace ~/project
grok -p "inspect and fix the failing tests" --workspace ~/project
grok -p --output-format json "summarize the changes" --workspace ~/project
grok -p --cloud --reuse smoke "Run the smoke check"
printf '%s\n' 'Review this project without editing it' | grok -p --output-format stream-json
grok --continue                      # last conversation in this workspace
grok --resume SESSION_ID             # exact ID or unique prefix from grok ls (also -r)
grok -p "explain this" < file.py     # piped input becomes the prompt's context
grok --append-system-prompt "Be brief" -C ~/project
grok usage
```

Print mode works without a Grok Bot terminal tab or open app window, accepts a prompt argument or piped stdin, and emits text, final JSON, or newline-delimited stream JSON. Local tools still need the signed-in Grok Bot background process connected to this Mac. Closing its window preserves that connection; quitting the app or disconnecting the Mac removes local execution. Cloud mode uses the bot's own computer. Without a bypass flag, headless runs never accept an approval automatically: a required approval remains pending in the app, with the session saved for continuation. `--dangerously-skip-permissions` (or `--yolo`) is Grok Bot's equivalent of the other agents' bypass flags: it approves every approval card as it appears, in interactive and `--print` runs alike, and prints each one it approved. The picker launches Grok Bot with it, as it launches Claude, Codex, Antigravity, Cursor and Kiro with theirs. The CLI does not change the machine's permission policy, so a machine set to never allow local tools still refuses before submission.

The interactive CLI looks like Codex: a rounded header card with the Grok Bot mascot (a pixel-art bot drawn with colored half blocks), its version, model, folder and where it works, then a few commands to try; a shaded input box with a `›` prompt; `•` before replies and tool calls; a shimmering working line that names what the bot is doing, as the Grok Bot app does (its own words when it sets a status, such as `Planning the final prep`, otherwise `Thinking`, `Running commands`, `Searching the web` and the like, read from Grok Bot every 2 seconds, and `Working` when it reports nothing); and a full-width `Worked for` rule after each turn. It keeps up with the terminal's size: the box is redrawn as soon as the window or pane is resized, including a narrower one that rewraps it, so no stale copies are left behind, and goal, route and header lines fit the pane. The editor has multiline paste, history, slash completion and `@` file completion. The footer under the box names where Grok Bot works, `Local`, `Cloud` or `Any` (Grok Bot picks per request), and Shift+Tab at the prompt steps through them, as `/where` does. A saved conversation keeps its machine, so it switches only between Local and Any (or stays Cloud), and Shift+Tab never waits on the app: if this Mac is not connected it skips the modes that need it and says so. Use `/new` (or `/clear`), `/resume`, `/sessions`, `/bots`, `/usage`, `/status`, `/model`, `/goal`, `/where`, `/stop`, `/help`, and `/quit` (or `/exit`). While a turn runs, the input box stays open below a working line, as in Codex: Enter or Tab queues a message (shown as `↳` above the box and sent in order once the turn ends), `/stop`, Esc, or Ctrl+C in an empty box interrupts, and an interrupt returns queued messages to the box. Replies are wrapped with an indent. A turn ends at the bot's final reply, including one it posts under a follow-up request after background work, or, if the bot leaves out the reply's end-of-turn marker, once it has sat idle for 90 seconds with nothing new, as any agent's turn ends when it stops. A kill or a closed pane interrupts the turn the way Ctrl+C does instead of leaving the CLI hung. A CLI opened on a conversation another CLI still holds, such as one that is still closing while it asks the bot to stop, waits for it instead of giving up: when it resumes a turn the bot is still running, it shows the working line meanwhile and takes over watching as soon as the other CLI lets go (saying so after 2 seconds); a new prompt waits up to 10 seconds. `/goal <objective>` keeps taking turns until the bot's final line reports `GOAL COMPLETE` or `GOAL BLOCKED` (40 steps at most); Esc or a queued message pauses it, `/goal resume` continues it, `/goal clear` drops it, and the footer shows its state. `/goal` is highlighted in pink wherever it appears: as you type it, in the sent message, on each step's `◎ /goal · step N` line, and on the working line while a goal runs. A goal is saved with the conversation and comes back paused. When this Mac's machine is offline because Grok Bot is closed, the CLI opens it in the background and waits up to 30 seconds for it to connect. An approval prompt takes `y` (once), `a` (the same action for the rest of this run) or `n`. A confirmed stop preserves earlier file edits. `/bots`, or ← in an empty input box as in Codex (or `grokbot bots [search]` from a shell), opens a command center of saved CLI bots, styled after Codex's: bots from every folder in one list, newest first, leaving out JobHub `run-*` bots, agents' one-line smoke tests (a lone "Reply with exactly …" prompt) and any whose folder is gone. Bots started from the home folder are listed like any other. Tab cycles the All, Working, Ready, Local and Cloud tabs. Working and Ready come from Grok Bot itself, read once in the background while the list is up: Working (green) is a bot running a turn right now, and Ready (a blue ●) is a bot with something you have not seen: Grok Bot was active after the CLI last showed it, after you last opened it here, and after you last viewed it in the app. That includes a task a CLI stopped watching, whose reply opening the bot picks up. Read bots get a grey ○. As in Codex, each title keeps one color for life, picked from the bot's id; the colors only tell bots apart and say nothing about state. A bot renamed in the app shows that name. Then `f` and `F` step through the folders (newest first) to show one folder's bots, `g` groups the list under folder headings, `/` (or any other letter) searches, `n` starts a new conversation, Enter continues the selected bot in its own folder with its last exchange on screen, and → or Esc returns to the CLI. ← opens a menu for the selected bot: Rename (here and in Grok Bot; the name box starts with the current name and Ctrl+U clears it; a bot you name keeps that name instead of being retitled after its replies), Delete (also in Grok Bot, after a confirmation) and Hide. Deletes and renames finish in the background, so the list never waits on Grok Bot; a refused delete puts the bot back and says why. Piped, `grokbot bots` prints the list instead.

The flags follow Claude and Codex where Grok Bot has an equivalent: `-r`/`--resume`, `-c`/`--continue`, `-C`/`--cd` (or `--workspace`), `--verbose`, and `--append-system-prompt TEXT`, whose standing instructions are saved with the conversation and sent with every turn, so a resumed or refreshed session keeps them. As with `claude -p`, text-mode `-p` writes only the final answer to stdout; `--verbose` shows progress messages and tool calls on stderr. Piped stdin is the task on its own, or the context after a prompt argument. JSON results include `duration_ms` and `num_turns`. `-p` exits 0 on a correlated final reply, 1 on error or an unresolved approval, and 130 on interruption. `--timeout SECONDS` ends observation while preserving the pending request. Resume without a new prompt to keep watching, without submitting it twice.

**Which model served each prompt.** Grok Bot routes every turn itself and reports only its router label (`grok-bot-default`, or `grok-bot-automation` for its subagents) to Cursor's usage records, the only place a client can see it. After each reply the CLI reads those records for the conversation and prints a StarCLI-style route line, such as `◆ Grok Bot grok-4.7   by rate via grok-bot-default · 2 calls · 110.9k in · 116 out · 5.98¢`. The model is named from the billed rate: Cursor charges each model family its own per-token rates (`RATES` in `src/grokbot.py`, fitted exactly from calls that name their model), so a call priced at grok-4.7's rates was served by grok-4.7. Efforts within a family share a rate and aren't distinguished. A call matching no known rate shows the router label alone, never a guess. `/model` repeats the last turn's line, `-p` text mode writes it to stderr (stdout stays the answer), and JSON results add `model`, `models`, `served`, and `usage`. A failed usage lookup never affects the turn.

Each new CLI conversation creates its own bot and retains its native conversation across turns. Private session bindings and transcripts live under `~/.local/state/agent-picker/grokbot`, with file locks and atomic saves. Credentials are read from the existing `cursor-access-token` Keychain item or `CURSOR_ACCESS_TOKEN` and are never written into session records. The selected machine and workspace are retained when resuming.

For recurring print commands, pass the same `--reuse NAME` from the same workspace. The name reopens its own conversation for the same execution mode, machine, approval flags, and standing instructions. If an interrupted command is retried while its request is pending, the CLI waits for that reply without submitting it again. Use a standalone `-p` call when you need a fresh conversation. Recognized Starployment calls on macOS reuse distinct cloud conversations for inbox batches and connection tests. Each inbox batch is requested as a standalone classification, with prior batches still present in that conversation's history.

In Rex, the pane title follows the first line of the current task. It stays visible after the reply, follows the next submitted message, and comes back when you resume its conversation. `/new` and `/clear` reset it to **Grok Bot**.

**Where Grok Bot works.** The **Grok Bot → Works on** setting chooses where a new conversation works: this Mac (the default), the bot's cloud computer, or auto. It appears in the agent selector's and usage panel's settings (`s`), in `herdr-ai --settings`, and on the Grok Bot defaults screen (→ on Grok Bot's row in the picker or the herdr-ai setup). Each saves the same preference as soon as it changes. Every Grok Bot launch reads it, including picker launches, herdr-ai panes and scheduled prompts. The picker's launch line names the current mode. In auto, the Mac stays connected, and the prompt lets the bot choose for each request. It uses the cloud computer for computation, research and changes to a project that lives entirely in its GitHub repository: it uses the remote checkout, follows the repository's AGENTS.md, and verifies the work. It commits and pushes when authorized and reports the resulting commit. It uses this Mac when a request needs something only the Mac has: uncommitted or unpushed changes, files outside the repository, apps, browsers, devices, local services or credentials. If the cloud computer cannot reach the repository, it can work in the existing Mac checkout when available. Each turn tells the bot the checkout's branch, its origin remote (without embedded credentials), and whether there are uncommitted or unpushed changes. A new auto conversation works on the cloud computer when the Mac is offline. `--where local|auto|cloud` overrides the setting for one run, and `--cloud` equals `--where cloud`. A saved conversation keeps its mode. `/where` shows the mode, and `/where local|auto|cloud` changes it. A conversation can switch between local and auto, but moving to or from the cloud needs `/new`.

In the Grok Bot desktop app, CLI conversations are grouped into sidebar sections by week (Monday to Sunday), such as `CLI · Oct 26 – Nov 1`, newest first. A new conversation files itself in the background; `grok sections` files existing ones. These are the app's own sections, saved the same way the app saves them. Sections and bots you arrange yourself are left alone, and renamed week sections keep their names.

Grok Bot also appears in the `herdr-ai` setup menu. Use `herdr-ai --setup grokbot` (also `grok`, `grok-bot`, or `"Grok Bot"`) for five Grok Bot panes in the current project, with the existing Off, Individual, and Orchestrator-crew modes. Models stay provider-managed. Each pane owns a separate conversation; a context-preserving refresh resumes its exact saved session and keeps working or blocked panes running. The setup's usage pane shows Cursor's three bars, and `herdr-ai --usage` checks Grok Bot's `gb` allowance separately for handoff decisions.

Grok Bot manages model selection, so `--model auto` is the supported choice. Use `grokbotcli status` to check the signed-in Mac connection and its execution policy. A saved turn can be observed while the Mac is offline. Before sending a new Mac-bound turn, the CLI checks that the same Mac is reachable again and starts the desktop app in the background if needed.

Grok Bot uses its connected apps for hosted services such as Google Calendar and GitHub. Connect Google Calendar in Grok Bot to use it while the Mac is offline. For Apple Calendar, the bot can use the Mac's native Calendar tools or a configured local iMCP server. When a tool is available only in an installed local CLI, the bot can use that CLI through its Mac connection. The optional `gbot` Codex bridge uses the Mac's existing Codex daemon and MCP configuration. Local tools still depend on the Mac being awake, able to connect, and permitted to run the tool. [Grok Bot computer and apps](https://docs.grok.com/grok-bot/computer-and-apps) and [MCP support](https://docs.grok.com/grok-bot/mcp) describe the two environments.

## Scheduled prompts

Press `\` in the agent selector or usage panel, or run `schedule`. Tab switches between Claude, Codex, and Gemini. Gemini uses this picker's configured Antigravity (`agy`) CLI; a separately installed native `gemini` is used when Antigravity is unavailable. The menu shows the actual executable. Missing providers stay disabled, without installing or authenticating anything.

Use ↑↓ to highlight a schedule and Enter to inspect it. `n` creates one, `e` edits it, `p` pauses or resumes it, `d` opens a removal confirmation with Keep selected, and `l` reads its latest run log. `\` or Esc returns to the selector; `q` exits. The scheduler uses the selector's gradients, moving glow, animated selection borders, and the usage panel's selected color theme.

`t` / `T` cycles the shared color theme. Change animation through `s` → Usage panel → Animation. With animations off, the open menu redraws once a second. The background dispatcher has no animations.

In a new schedule, choose a prompt, working directory, date, time, and frequency, then select **Save schedule**. Enter opens each field. The prompt editor supports multiline paste, Ctrl+N for a newline, Ctrl+U to clear, Enter to accept, and Esc to cancel the field. Esc in the form discards the unsaved draft. The calendar uses ←→ for days, ↑↓ for weeks, and `[` / `]` for months; you can also type `YYYY-MM-DD`. The time picker accepts `14:30`, `1430`, or `2:30 PM`; ↑↓ adjusts five minutes and ←→ adjusts an hour. Clear the existing time with Ctrl+U before typing a replacement. Under `s` settings, **Scheduler > Time display** switches military time and AM/PM.

Frequencies are once, hourly, daily, weekdays, weekly, and monthly. Daily and longer repeats retain the chosen local clock time in the saved time zone through daylight-saving changes. Nonexistent times are skipped; an ambiguous fall-back time runs once, at its first occurrence. Monthly schedules retain the original day and use the last day in shorter months. Hourly means every elapsed hour. If several runs were missed during sleep, the dispatcher runs the prompt once and advances to the next future occurrence. Pausing leaves the current run alone; resuming an overdue schedule catches up once. Completed one-time schedules stay visible until edited to a new time or removed.

Saving the first schedule enables a macOS LaunchAgent, independent of terminal windows. This Mac's setup can also enable it explicitly with `schedule --install-service`; `schedule --status` reports its status and paths. The Python dispatcher sleeps for 60 seconds between small local checks. It does not request system wake-ups, poll provider accounts, or require the menu to stay open. Due prompts start within about a minute while awake, including after opening the lid or logging back in. The Mac must be logged in, with the checkout and the provider available. Closing the lid during a run follows the CLI's normal sleep/network behavior, unless **Keep awake while agents work** is on (see the usage panel).

Schedules live in `~/.local/state/agent-picker/scheduler/schedules.json` with private permissions, atomic writes, and process locks. Output, errors, and logs stay in the same directory; none belong in Git. `AGENT_PICKER_STATE_HOME` or `XDG_STATE_HOME` relocates this state. The LaunchAgent lives at `~/Library/LaunchAgents/com.agent-picker.scheduler.plist`. Run logs are retained until you remove them locally; the menu shows the last 128 KB of the latest log.

Each occurrence opens a fresh headless CLI run in its saved working directory, using that provider's current picker model, effort, and permission flags. The scheduler adds no permission bypass. Unattended CLIs cannot ask you to approve tools: a denied action or authentication/network problem is recorded in the run log for review. Up to three schedules can run concurrently, with no overlap for one schedule. A durable claim prevents automatic replay of a possibly interrupted run. Failed occurrences are recorded without automatic retries; repeating schedules continue at their next time. A lost or interrupted worker pauses its schedule so you can inspect its effects and choose a new time.

To stop the dispatcher, run `launchctl bootout gui/$(id -u)/com.agent-picker.scheduler`. Saved schedules and logs remain local. `schedule --install-service` starts it again. Ordinary code updates use the live checkout; restart the service after an update with no prompts running to load changes to the dispatcher.

In the agent selector, highlight a provider and press `→` to open its defaults. `↑↓` moves between **Model**, **Effort**, and **Bypass Permissions**. Arrow keys do not change the model. Enter opens a scrollable model list; `↑↓` or `←→` move through it and Enter chooses the model. On Effort, `←→` cycles levels; on Bypass Permissions the same keys toggle On/Off. Space or Enter also changes Effort or Bypass Permissions. Esc returns to the selector. If nothing changed, it returns immediately. If something changed, Esc shows the new model and effort, each changed value, and offers **Save settings** or **Discard changes**, with Save settings selected. Enter confirms the selected action and returns to the selector; Esc returns to editing. After saving or discarding, Esc or q exits the selector directly. The saved defaults remain when you reopen `agent`.

The five original providers support these controls. Cursor effort is part of its model identifier; changing it preserves any fast suffix or existing bracket parameters. Gemini effort is also part of the model id (`gemini-4-hydrogen-high`), so those models have no separate Effort control and do not pass `--effort`. Other catalog providers keep their own defaults until their launch controls are supported. Model choices come from bundled provider catalogs, refreshed locally from installed CLIs or their caches in the background. Your current model stays selectable. Cursor effort choices follow the available model variants; Codex and Claude use the effort levels reported in their catalogs. Model access still depends on your account.

Updates are explicit, use `git pull --ff-only`, and refuse a dirty checkout. If the two machines have diverging commits, resolve them with normal Git operations before updating. The command does not commit, stash, reset, push, or update provider CLIs automatically.

## StarCLI

`star` opens StarCLI, one terminal for every installed provider. You type a request; StarCLI picks the provider and model for that turn and runs it on the provider's own CLI headless, with the same bypass-permissions flags as its picker profile, so each turn keeps that CLI's tools (edits, shell, MCP, web search). Shift+Tab switches to plan mode, where providers may read but not change anything. `star -p "prompt"` runs one prompt and exits; `star -c` continues the last conversation; `star --route "prompt"` shows how a prompt would be routed without spending anything.

Routing never calls a model. A prompt is classified by keywords and shape into a kind (debug, design, edit, build, review, write, search, chat...) and a tier (light, standard, heavy), and every model and effort a provider offers is weighed on its Artificial Analysis Intelligence Index score against its price per task. Each tier needs a level of intelligence; a model gains from being likely to meet it and loses for its price, which counts more on lighter tiers, on smaller plans and on quota that could buy a top model instead. A fixed monthly allowance (Cursor, Kiro) costs more to spend than a subscription whose limits refill every few hours and weeks (Antigravity, Claude, Codex), so Gemini 4 Hydrogen on Antigravity comes before Gemini 4 Neon on Cursor unless Antigravity is tight or the month's allowance would go unused. The best-value model per provider is then scored with how freely the quota can be spent: what is left in its tightest window divided by the share of the window still to run, plus a bonus for quota that would go unused at this pace or that will reset unused within a few hours (Codex with 40% of its 5-hour window left and an hour to go is run close to empty, unless its weekly window is the tight one). Grunt work goes to Grok 4.7 xhigh on Cursor's included pool, which can't buy anything stronger; everyday and hard work goes to the cheapest model likely to get it right whose quota has room, Gemini 4 Hydrogen included. Models an account's CLI no longer lists, and models billed outside the plan (Fable), are never picked automatically. A provider at 90% of a window is skipped, or at 96% when that window resets within the hour. The benchmark scores and prices (with the date they were read), each provider's candidate models and how much work its quota buys live in `star.json`; `/models` shows the current picks and `/why` the numbers behind a choice.

A conversation stays with one provider while that is sensible, since its session keeps the context cached. When a turn moves elsewhere, the new provider gets a short recap of recent replies and the earlier user requests and constraints. Those requests survive transcript trimming and `/compact`. A failed provider's partial work and error are saved before the next provider continues. Quota failures can rejoin after their recorded reset or a newer meter showing recovered capacity. Authentication and configuration failures stay set aside until an explicit retry through `/auto`, `/use`, or `/goal resume`.

Use `star --persistence N` or `/persistence N` to set how strongly Star prefers the provider with an up-to-date native session. The default is `0.15`, the maximum bonus added to the provider's routing score. It shrinks as quota gets tight. Use `0` to disable the bonus, or a higher value up to `1` to favor staying with the same provider. Quota limits and explicit provider requests still take precedence. Star saves the setting with the conversation. `/persistence` shows it and `/persistence default` restores the default.

A standalone `/goal` turns the whole prompt into a goal. It appears in pink while you type and after you submit, including in prompts like `Fix the parser /goal and verify the result`. The same syntax works with `star -p`. Star keeps taking turns until the final plain status line reports `GOAL COMPLETE` or `GOAL BLOCKED`. It waits for outstanding crew tasks without spending model turns on polling, then integrates their reports before completing. A mesh lead defaults to the heavy tier; `/tier` can override that choice. Provider pins respect quota and image capabilities. Before each turn, Star adopts newer shared usage readings and refreshes stale meters. Concurrent panes, the picker, and the usage panel preserve each other's newest readings.

`star -p` returns 0 for success, 1 for an unavailable or failed provider, and 130 for interruption. With `--goal`, a blocked goal returns 2 and a paused goal returns 3. The saved objective remains resumable. Explicit `--name` and `--role` flags also work in print mode.

The input box works like Claude Code's: `/` opens a filtered command menu with descriptions and ghost-text completion (Tab or → accepts, the commands you use most rank first), `@` completes file paths, history completes the rest, `!` runs a shell command, `#` adds a line to AGENTS.md, Esc interrupts a turn, and text typed during a turn is kept for the next prompt. `/help` lists every command: `/goal`, `/plan`, `/status`, `/usage`, `/cost`, `/route`, `/why`, `/use`, `/model`, `/tier`, `/auto`, `/models`, `/crew`, `/panel`, `/peers`, `/send`, `/open`, `/new`, `/clear`, `/compact`, `/resume`, `/export`, `/init`, `/review`, `/memory`, `/doctor`, `/cd`. Any other `/name` that a provider's own interface would accept also works: Claude skills, plugin skills (`/design:ux-copy`), and command files in `.claude/commands`, `.cursor/commands` or `~/.codex/prompts` (`/prompts:name`), plus Codex, Cursor, Kiro and `.agents` skills. StarCLI expands the command, or points at the skill's SKILL.md, so whichever provider takes the turn can follow it; a crew task that starts with such a name is expanded the same way.exe.

StarCLIs in the same herdr tab form a mesh. Each registers what it is doing; the agents inside it are told who their peers are and how to hand them work (`star --send NAME "task" --wait` prints the peer's reply), so a lead fans tasks out to its crew in parallel and every crew member routes its task across the providers again. The agents inside are told to check `herdr-ai --usage` and to leave the pane in place; StarCLI routes the next turn. `herdr-ai --setup star` lays out a lead and four crew StarCLIs with a usage panel; inside herdr, `/crew [n]` opens crew panes beside the current StarCLI and `/panel` opens the usage panel. StarCLI reports its idle and working state to herdr, so its panes appear in herdr's Agents sidebar, and the usage panel shows a Star card (an estimated combined limit) that lights up together with the provider StarCLI is driving.

Mesh tasks stay in their recipient's inbox until an answer is saved and delivered. Refreshing an unfinished task asks the provider to inspect earlier effects before continuing. If an answer was already saved, delivery can retry without executing the task again. Peer replies are saved before removal from the inbox. Mesh names have OS locks, so concurrent startup assigns distinct automatic names and refuses a duplicate explicit name within the same mesh.

A saved conversation has one Star writer. A second resume is refused while it is open, and missing or invalid explicit resume IDs fail instead of opening a blank session. A small process guardian stops a headless provider and its child tools when Star crashes or the turn is interrupted; its lock protects the conversation during cleanup. The request is saved before launch, and the native provider session ID is saved as soon as it arrives. Recovery retains that request and asks the provider to inspect earlier effects before repeating actions. Reopening a goal that was running at a crash continues it automatically; deliberately paused and blocked goals stay paused.

Mesh names and inboxes are scoped to their Herdr server and tab. On Herdr versions that omit Star session references, refresh uses a fresh local record tied to the exact Star process, pane, server and saved conversation, then rechecks it before stopping the process. Missing or changed identities leave the pane running. Herdr 0.9.3 shows Star lifecycle state but its native `agent prompt` does not accept custom Star agents; use the mesh send command to delegate to them.

Refresh also keeps panes with typed drafts or an editor that is still starting. `/open` protects the pane while a native provider interface is active. Leave Star plan mode before opening a native interface, which uses its own picker permission profile. Claude, Codex and Kiro with Bypass Permissions Off ask in the Star pane instead: each permission prompt from the profile's permission mode, Codex's approval policy and sandbox, or Kiro's trusted tools shows the action, and `y` allows it, `a` allows that tool for the rest of the session, `n` denies it, and Esc denies it and stops the turn. The pane shows as blocked while it waits, as a native pane does. For Claude, a small MCP server started for that turn carries the question; Codex turns run through `codex app-server` and Kiro turns through `kiro-cli acp`, whose approval requests Star answers. Star never adds a bypass flag. Cursor and Antigravity headless modes cannot ask, so Star routes around a profile of theirs with Bypass Permissions Off. When no provider can take the request, Star blocks it, saves the unexecuted request, and suggests `/open <provider>`. Plan mode remains available for read-only analysis. Star does not turn bypass back on.

Light Claude, Codex, and Kiro turns omit MCP startup only for clearly local work, arithmetic, or greetings. Other requests keep MCP available, including unfamiliar service names. Standard and heavy Kiro turns inherit global, workspace, and agent MCP servers. Stdio servers use a local schema bridge: unsupported root unions are nested under an `input` field, preserving their constraints, and calls are unwrapped before reaching the original server. Source profiles and MCP configs are unchanged. Claude and Codex mesh turns use the native teams' iMCP exclusions. Codex also passes a nearest valid value when `config.toml` carries an `approval_mode` that the installed Codex rejects.

The [StarCLI parity checklist](docs/STARCLI_PARITY.md) tracks remaining capability gaps and distinguishes automated coverage from native runtime verification.

## herdr-ai, agent-route and herdr-reset

Run `herdr-ai` in a herdr pane to lay out that tab as the workbench: Antigravity, Codex, Cursor or Kiro, the agent selector, Claude, the usage panel, and a terminal along the bottom. The pane you ran it from becomes that terminal. Nothing else on the tab is touched, and no new tab is created. Outside herdr it opens a new workspace and attaches. An optional label renames the tab; otherwise the tab is named after the directory, unless you already renamed it in herdr (herdr names new tabs with a number).

In every setup, Standard and each provider's team alike, that bottom-left terminal becomes `fs`, the file browser, in icon view. It opens on the Desktop by default; its **Herdr pane opens in** setting (`s` in the browser) picks another folder. Shift+Q in it drops to the pane's shell, and `fs` reopens it there. Shift+Enter on a folder refreshes the tab's agents into that folder, the way running `herdr-ai` from it would (`herdr-ai --refresh`); on a tab herdr-ai has not laid out it offers to run `herdr-ai` instead. Set **Terminal pane** to **shell** in `herdr-ai --settings` (or pass `--no-fs` for one run) to keep a plain shell there.

In the five Standard agent panes, quitting an agent (`/quit`, `/exit`, or Ctrl+C or Ctrl+D) reopens the agent selector in that pane, so you can switch the pane to another provider. Esc or q in that selector leaves you at the pane's shell. Rerouting keeps the provider you switched to. Teams and plain `agent` runs still exit to the shell. The same goes for an agent started any other way in a tab herdr-ai laid out, such as one typed at a pane's shell or a pane split off: herdr-ai's background watcher notices it quit back to the shell prompt and opens the selector there within a second or two. The watcher leaves the tab's bottom terminal alone, whether it shows the file browser or a shell, and a pane you left with Esc from the selector stays a shell.

`herdr-ai` first opens a menu drawn like the agent selector, with each provider's usage beside it. **Standard** (sakura pink) is the workbench above, unchanged. Choosing a provider lays out five agents of that provider instead: one on the right, four in a 2x2 grid on the left, the terminal under them, and a short usage panel for that provider alone under the right-hand agent. The launch animation and key bindings match the selector; Esc quits without touching the tab, and the menu remembers your last choice. `herdr-ai --setup NAME [label]` skips the menu (`standard`, `claude`, `codex`, `antigravity`, `cursor`, `kiro`), and without a terminal to draw in it lays out Standard.

How those five agents work is the **System prompt** setting: **off**, **individual** (the default), or **orchestrator-crew**. Press `m` in the setup menu to cycle it (each row's summary changes to match), change it under `s` or `herdr-ai --settings`, or pass `--mode off|individual|orchestrator` for one layout.

**Off** and **individual** both run five independent agents. Each works for you directly, nobody delegates, and every one runs the model and effort the agent picker launches that provider with. The two stay in sync: change a provider's model in `agent` (→ on its row) or in herdr-ai's setup menu (→ on its row, with off or individual selected) and both use it. Quitting one reopens the selector, as in Standard, and all five appear in the Agents sidebar.

Every Herdr agent learns the same position names, regardless of provider: **agent 1, 2, 3** across the top from left to right, then **agent 4, 5** across the bottom from left to right. The tall right-hand agent is **agent 3**. The terminal/file browser and usage panel are not numbered. Launch context includes the saved tab's actual pane IDs, so "look at agent 2" means that pane, even after switching providers. Star includes this context in its routed turns too. Existing native conversations need the context sent once or a new launch to learn it.

With **off**, herdr-ai omits teamwork and handoff instructions; the position names above still apply. Only the iMCP server stays out of Claude and Codex, since five panes connect at once.

With **individual**, the agents share context through one notes file per tab in the local state directory (`herdr-ai-shared/<tab>.md`). Each reads it before a task, appends a line when it starts (the task and the files it is touching) and when it finishes or learns something the others need, and checks a peer's pane with `herdr agent read` before editing a file that peer has claimed. They do not prompt each other. With handoff on, an agent near its limit hands off only its own pane.

**Orchestrator-crew** is the lead and four cheaper crew described below.

Team leads always run Sol 6.2 or Opus 5.5. Claude, Codex, Cursor and Kiro lead their own crew on their team model. Antigravity's Gemini never orchestrates: an Antigravity team is led by the first provider with quota in the order Codex, Claude, then Cursor or Kiro (whichever resets sooner), with all four crew on Gemini. Other teams put Gemini in crew4 when Antigravity is installed, so harder work (implementation, debugging, refactors, reviews) can run on Antigravity's separate quota. The lead is told which workers are which: simple work goes to the cheaper crew, and Gemini is the strongest worker. A team's usage pane shows every provider on the team.

Automatic handoff is off by default. Turn on "Hand off at 90%" in `herdr-ai --settings` to enable it; while it is off, lead and solo agents get no usage instructions and `herdr-ai --handoff` refuses to run. Crew are always told to stop near a limit and tell their lead. With it on, every lead or solo agent `herdr-ai` starts, including ones picked from the selector inside herdr, is told how to check its usage and what to do near a limit. `herdr-ai --usage` prints each provider's windows, marks the caller, and names who would take over. At 90% of any limit with the user's goal unfinished, an agent writes handoff notes and runs `herdr-ai --handoff "<goal>" <notes file>`. Once its turn ends, a detached helper restarts its pane on the next provider with quota (the same order as above, Gemini excluded) and submits `/goal <goal>` pointing at the notes. A team lead whose crew share its quota moves the whole team (except a Gemini crew4); the lead of an Antigravity team is replaced alone. Crew never hand off; they report the limit to the lead. The helper logs to `herdr-ai-handoff.log` in the local state directory.

Press `s` in the `herdr-ai` setup menu to open its settings, or run `herdr-ai --settings` from any terminal to change them without restarting or rerouting agents. **Hide crew agents** defaults to **on**: crew panes remain running and available to the lead, but only the lead appears in Herdr's Agents sidebar. Use Left/Right or Enter to toggle, then Esc to return; the preference is saved immediately. Existing teams are migrated from saved pane identities or their exact team launch brief. This changes the Agents view only, so `herdr agent list`, delegation, usage counts, and notifications still include crew.

**Agent order** is a separate setting in the same panel and defaults to **priority**. It works together with crew hiding: blocked agents come first, then finished agents, working agents, idle agents, and unknown agents. Within a priority level, recent state changes come first. Choose **grouped** to order agents by workspace, tab, and pane. Crew visibility is independent, so all four combinations of priority/grouped and crew hidden/shown are available.

Herdr 0.9.3 or newer is required for sidebar filtering. The first `herdr-ai` run links a local **Herdr AI** startup hook to restore the saved visibility after a server restart. The hook only refreshes role metadata and the view filter; it does not launch agents. Herdr supports one active Agents view filter, so setting crew visibility replaces another plugin's view filter. Turning hiding off keeps the selected ordering active. The sidebar keeps Herdr's normal Agents heading. The local plugin also provides a settings popup through `herdr-ai --open-settings`. To bind it, add this to Herdr's `config.toml` and reload the config:

```toml
[[keys.command]]
key = "prefix+shift+s"
type = "plugin_action"
command = "local.herdr-ai.settings"
description = "Herdr AI settings"
```

Press Ctrl+B, then Shift+S to open it; Esc saves and closes the popup. Herdr 0.9.3 does not expose custom buttons beside the Agents heading.

| Team | Lead | Crew (x4) |
| --- | --- | --- |
| Claude | Opus 5.5, high | Haiku 5.5, high |
| Codex | GPT-6.2-Sol, high | GPT-6-Luna, high |
| Kiro | Opus 5.5, high | Sonnet 5.5, low (Kiro has no Haiku 5.5) |
| Cursor | Opus 5.5, high | Grok 4.7, xhigh |
| Antigravity | Sol 6.2 or Opus 5.5 | Gemini 4 Hydrogen, High |

With Herdr AI's system prompt Off or Individual, a provider's `team` entry may also name a `bottom` model for the two bottom panes (`crew3` and `crew4`, agents 4 and 5); the other three panes keep the picker's model. Cursor's bottom panes run Grok 4.7 Fast, high (`grok-4.7-high-fast`), and the other providers have no bottom model.

The pairs are the `team` entry of each profile in `agents.json`. Orchestrator-crew keeps them apart from the picker's model: with orchestrator-crew selected, press → on a provider's row in the setup menu to change the lead's and the crew's model and effort (←→ on Role switches between them). They save as that provider's `team` in the local config, one role at a time, and never change what `agent` launches. The other picker defaults, such as permissions, still apply. The lead is told to hand searches, test runs, builds, research and well specified edits to the crew panes through `herdr agent prompt`, run them in parallel when they can be, ask for replies of at most 15 lines, read only the end of each reply, and keep planning, decisions and the final check for itself, so its own context and quota stay small. The crew are told to stay in the scope they are given and to finish with that short summary. Claude and Grok Bot take these instructions as an appended system prompt and Codex as developer instructions. Cursor and Antigravity have no such flag either, so herdr-ai writes the instructions to a small folder the CLI reads at startup, and they never appear in the pane: Antigravity gets it with `--add-dir` as an always-on rule, and Cursor with `--plugin-dir` as a plugin whose sessionStart hook adds the text to Cursor's hidden context. Folders are named by a hash of their text, kept 30 days after their last use, and rebuilt on refresh if the system cleared them. agy runs commands in the first workspace in sorted order, so when the system temporary directory would sort before your project (as it usually does on Windows), Antigravity falls back to the opening prompt. Kiro also receives its instructions as an opening prompt (one short turn). Flagless leads pass the reply rules to the crew inside each task. Claude and Codex team panes start without the iMCP server, which drops every client when several connect at once.

A small background observer keeps the expanded Agents sidebar's team indicators current. An idle or finished orchestrator shows an orange working indicator while any crew agent on its tab is working, then returns to its own state when the last crew member stops. An orchestrator asking for approval keeps its blocked indicator. Completed work stays marked finished until its pane is focused. The indicators and priority ranks come from display-only metadata; provider lifecycle hooks, session identity, prompts, waits, and notifications remain native. The observer polls once per second, refreshes short-lived metadata, and uses a per-server lock to avoid duplicate observers. It starts with `herdr-ai` and after server restores, and preserves the existing task-label rows and other Herdr configuration.

The expanded Spaces sidebar derives its indicators from orchestrators and standalone agents only. Crew completions and approval prompts do not set a space indicator. A lead still inherits its orange working state while its crew is working, so the space reflects that displayed lead state. Space indicators use the same priority and completion acknowledgement as the Agents sidebar, regardless of whether crew rows are shown. The compact sidebar rail and mobile status badges remain native Herdr aggregates.

Run `herdr-ai` again from a tab it already laid out, usually from the bottom terminal (Shift+Q leaves the file browser first; Shift+Enter in it does the same refresh), to refresh it without adding panes or clearing conversations. Run from the terminal pane, it reopens the file browser there when it finishes. `herdr-ai --refresh` refreshes the same way but never lays out a tab; on one herdr-ai has not laid out it exits with status 3 and changes nothing. Idle agents restart with their exact conversation IDs and existing native launch arguments, preserving their provider, model, effort, permission flags, and team instructions. This supports Claude, Codex, Cursor, Kiro, Antigravity, and a Star mesh (each idle StarCLI restarts with `--resume-id`, so its conversation, name, role, provider pin, tier, and plan mode come back). Old opening prompts are removed so refreshing never submits the same task or team introduction again. Quitting a Standard agent still opens the selector.

Working or blocked agents stay running so refresh cannot interrupt unfinished work or approval requests. A pane whose exact session ID or launch options cannot be safely identified is also left unchanged, with the reason printed in the bottom terminal. Refresh never guesses the latest session, which could belong to a different pane in the same directory. Panes left at the shell with a recorded agent session are retained rather than silently replaced by a blank agent. The caller's pane and unrelated programs are left alone.

The selector and usage panel reload on every refresh so local UI fixes appear immediately. After a `cd`, restarted panes use the new directory; retained panes keep their current directory until they can be refreshed. The restart lines are typed as raw text rather than key presses, because an agent stopped mid-session can leave Herdr encoding Ctrl+C and Enter as kitty keyboard sequences that the shell would only print. The installed Mac launcher reads this checkout directly, so source changes need no reinstall.

`agent-route` explicitly reroutes every agent Herdr detects on the current tab, including ones `herdr-ai` did not start. Each one restarts with its original command line in the directory you ran `agent-route` from. Unlike `herdr-ai` refresh, this does not add conversation-resume arguments and can start a fresh conversation or interrupt working agents. Panes running something other than an agent are left alone, as is the pane you run it from.

`herdr-reset` closes every other pane on the current tab, agents included, and leaves only the pane you run it from, usually the bottom terminal, with its history and directory intact. Run `herdr-ai` from there to lay the tab out again.

To switch a tab between Standard and a team, to a different team, or between system prompt modes, run `herdr-reset` and then `herdr-ai`; `herdr-ai --setup` refuses a tab laid out differently, and a team whose lead pane was closed is not rerouted.

Rerouting stops the agents, so unsaved conversation state in them is lost. herdr-ai remembers each tab's panes in `herdr-ai-tabs.json` in the local state directory.

## rexai

In a Rex tab with a single pane, bare `agent` starts `rexai` in that tab. In a split tab, including an existing RexAI workbench, it opens the agent selector in the current pane. Use `agent --picker-select` to skip workspace launch from a single pane.

`rexai` lays out herdr-ai's Standard workbench in [Rex](https://www.superlogical.com/rex) instead of Herdr: Antigravity, Codex, the agent selector and Cursor or Kiro in an even 2x2 grid, Claude over a slightly shorter usage panel on the right in a column of the same width, and `fs` in icon view along the bottom, 9 rows tall whatever the window's height so its icons show whole. Then it zooms some panes' text by the steps in `ZOOM` (`src/rex_ai.py`), counted from Rex's terminal font size; this needs Remote Control on in Rex's Settings under General, and is skipped without it. Every pane starts in the directory you run it from. Quitting an agent reopens the selector in its pane, and Esc there leaves the pane's shell. The usage panel shows a card only for the providers open on that tab, as in Herdr, and animates a provider's card while its agent tells Rex it is working; its Universal display setting widens that to the Rex session or every session. rexai builds the tab out of sight and shows it finished, so Rex's Autobalance Splits never evens it out, and the pane you ran it from moves into it.

Run it in a Rex tab with a single pane and that tab becomes the workbench, the pane you ran it in becoming the file browser. From a tab with other panes it opens a new tab, and outside Rex a new session. `rexai --selectors` puts an agent selector in each of the five agent panes, as `agent` does in Herdr; `--no-fs` keeps a shell in the terminal pane; a label names the tab. Teams, Star, handoff and the sidebar remain Herdr-only.

`rexai --refresh` restarts the tab's idle agents in the current directory, and `rexai --assign-panel 1..5` restarts one; `fs` runs both (Shift+Enter and Tab+Enter). They follow herdr-ai's refresh rules: working and blocked agents, and programs rexai does not know, keep running, and a pane keeps its current provider. Rex does not report conversation IDs, so rexai reads them from what the live process itself owns, for Claude, Codex, Kiro and Antigravity. When the ID is unknown, or the provider ties conversations to a folder (Claude and Cursor), the agent starts fresh in the new folder and the old conversation stays resumable from its own. An agent that does not report its state to Rex moves only while its screen holds still. Moving agents in Rex needs macOS or Linux.

## File browser (fs)

`fs` is a Finder-style file browser for the terminal, drawn like the agent selector. herdr-ai runs it in every setup's bottom-left pane in icon view (see above). Anywhere else, `fs` opens the current directory, `fs DIR` opens that folder, and `fs FILE` opens its folder with the file selected.

```
fs [DIR|FILE] [--icons|--details] [--hidden] [--sort name|kind|date|size] [--theme NAME] [--herdr]
```

The options apply to that run only. `--herdr` is how herdr-ai starts it: it opens where **Herdr pane opens in** says, and treats the current directory as herdr-ai's folder. `herdr-fs` is the launcher behind the `fs` alias.

**Views.** Icon view lays the folder out as a grid of pixel-art icons drawn with half blocks: Finder-blue folders (Desktop, Documents, Downloads and the other home folders carry their emblems, and a repository with a GitHub remote gets a white band across the folder), paper documents tagged with their type (`PY`, `MD`, `{}`), pictures, movies, archives, apps and terminal tiles for executables. Long names wrap onto a second line and shorten in the middle like Finder's, keeping the extension. The grid fits the pane: two or more rows of large icons when there is room, one row in a short pane such as herdr-ai's (about 7 to 10 rows), smaller icons below that, and a line of names in the smallest panes. Details view is Finder's list view: Name, Date Modified, Size and Kind, dropping columns as the pane narrows. `v` switches between them and remembers the choice.

**The highlight.** The selected item sits in the same animated ring and rolling glow as a working agent's usage card, in the theme's gradient (with the brand theme, in the item's own color). Holding Shift or Tab brightens it, a reminder that Enter will now move your agents. That needs a terminal that reports the Shift key on its own (Herdr passes the kitty keyboard protocol through from Ghostty, kitty, WezTerm and similar terminals); elsewhere the highlight brightens only once Shift+Enter is pressed. While the pane is not focused, the highlight holds still and turns grey like Finder's, and fs redraws about once a second. Set **Animation** to **always on** to keep it moving in color whichever pane has focus in the selected tab, or **off** to draw it still. In an unselected Herdr tab or workspace, fs, the usage panel, and the selector stop rendering entirely, even with **always on**. A socket event listener detects tab switches; rendering resumes when the tab is selected again. Agents and background usage reads continue at their normal cadence.

**Keys.**

- Arrows (and `j`/`k`) move. In details view, Left goes to the enclosing folder and Right opens a folder.
- Enter opens a folder, or previews a file (below). Apps and other bundles preview too; Enter in that preview shows the package contents.
- Shift+Enter moves this tab's agents into the selected folder, or the current folder when a file is selected. fs runs `herdr-ai --refresh` there, so every agent pane restarts in that folder the way rerunning `herdr-ai` from it would: idle agents keep their conversations where the provider allows, and working or blocked agents keep running. The browser then follows the agents into the folder and reports who moved. On a tab herdr-ai has not laid out, it offers to lay herdr-ai out in that folder; outside herdr, it offers to open a herdr-ai workspace there. In a Rex tab it runs `rexai --refresh` instead, and offers a rexai workbench when the tab has no agents.
- Tab+Enter opens a text menu to assign the selected directory to one agent: top row `1` left, `2` middle, `3` right; bottom row `4` left, `5` right. Press a number to assign, or Esc to cancel. A selected file uses the current folder. The browser keeps its folder and selection. The assigned pane keeps its currently open provider, including when it needs a fresh conversation in the new folder. This uses the same safe resume behavior as refresh, leaving working or blocked agents running, and requires an existing herdr-ai layout, or rexai's five agent panes in a Rex tab.
- Esc goes back one step: it closes a preview or clears a filter, and otherwise goes to the enclosing folder, like Backspace or `-`. `[` and `]` go back and forward through the folders you visited, and `~` goes home.
- `.` shows hidden files (dotfiles and the ones Finder hides), `,` cycles the sort (name, kind, date modified, size), `/` filters by name (Enter keeps the filter, Esc clears it).
- Space opens Quick Look on macOS (Space again closes it), `o` opens the item with its default app, `e` edits it in `$VISUAL` or `$EDITOR`, `y` copies its path, and `!` opens a shell in the folder (exit returns to fs).
- `p` pins the folder as the place herdr-ai's pane opens.
- `r` reloads; fs also notices files added, removed or renamed within a second.
- `t` opens the theme menu, `s` the settings, `?` every key.
- Shift+Q quits to the shell. Nothing else does: not `q`, not Esc, not Ctrl+C.
- With the mouse, a click selects, a double-click opens, and the wheel moves the selection.

**Previews.** Enter on a file shows it full screen. Text and code get line numbers, wrapping (`w` toggles it) and paging (Space and `b`); markdown headings and code comments are shaded. On macOS, pictures, PDFs, movies, documents, fonts and apps are drawn as true-color pixel art from `sips` or Quick Look's thumbnail. Anything else shows its details: kind, size, dates, permissions, and where an alias points. Inside herdr, a pane shorter than 20 rows fills the tab while it previews and goes back to its place after (**Zoom pane for previews**). **Enter on a file** can send Enter to Quick Look or the default app instead. On Windows, `o` uses the default app, Space falls back to the preview, and pictures preview as their details.

**Settings.** `s` opens fs's own settings, saved with every other preference: **View**, **Herdr pane opens in** (Desktop by default, or home, herdr-ai's folder, or the folder `p` pinned), **Hidden files**, **Sort by**, **Folders on top**, **Enter on a file**, **Zoom pane for previews**, **Theme**, **Animation** and **Mouse**, followed by herdr-ai's **Terminal pane**.

**Themes.** `t` opens a theme menu rather than cycling. Each theme shows its gradient; moving through the list previews it on the browser behind the menu, Enter applies it and Esc goes back. The first entry, the default, follows the usage panel's theme, so the two panes match until you pick something else. The list is the shared one described in Themes below.

## Workbench agent priority

The middle-bottom agent pane automatically chooses Cursor or Kiro. Usable quota resetting within five days takes priority, with the earlier reset winning when both are close. Otherwise it chooses the larger remaining percentage divided by days until reset. Cursor uses the Auto pool for `--model auto` and the external-model pool for named models; Kiro uses its monthly pool. Exhausted pools do not outrank usable ones. The chooser uses the shared usage cache, gives stale readers up to two seconds to refresh, and ignores data older than a day or whose reset has passed. With no usable data it falls back to an installed provider, preferring Cursor on ties. It prints the choice and reason before launching with your existing defaults. `agent --picker-priority` explains the current choice without opening an agent session. The choice is evaluated at launch, including when rerouting restarts this pane; running sessions stay on their provider.

## Agent selector defaults

Codex has a **Fast Mode** toggle below Bypass Permissions. Highlight Codex, press `→`, move down to Fast Mode, and use `←→`, Space, or Enter to toggle it. Esc offers Save settings or Discard changes. The choice is saved locally and applies to future picker and team launches; it starts Off. On uses Codex's `service_tier=fast` with `features.fast_mode=true`; Off explicitly selects `service_tier=default`. The selector shows `fast` beside the model when enabled. Existing sessions keep their current mode.

Fast mode gives faster replies in exchange for higher usage, not higher usage limits. Speed depends on the model; the documented 1.5x speedup applies to GPT-5.6 and GPT-5.5. Included subscription usage is consumed at 2.5x the Standard rate; purchased credits and Enterprise pay-as-you-go usage use a 2x rate. Availability depends on the model and account. See [OpenAI's speed documentation](https://learn.chatgpt.com/docs/agent-configuration/speed).

Claude has an **Ultracode** toggle below Bypass Permissions. Highlight Claude, press `→`, move down to Ultracode, and toggle it the same way. The choice is saved locally and applies to new Claude sessions the picker starts, including `--picker-solo` and herdr-ai lead, peer and plain panes (crew panes are told not to start subagents, so they stay without it); it starts Off. On turns on Claude Code's ultracode, which runs a workflow for every substantive task, so it needs a Claude Code version with workflows and uses more quota than single-agent turns. The picker passes one `--settings` file (in the local state directory) with `"ultracode": true` and `"enableWorkflows": true`, merged with any settings a team pane already passes, such as its iMCP denial. It also adds a short note to Claude's system prompt (after any herdr-ai brief) asking workflows to use `haiku` for mechanical or narrow agents such as searching, reading files or reformatting data, and to keep the session model for design, important code changes, judging, synthesis and verification, or whenever you ask for a specific model. The same note keeps reviews lean: when the relevant tests pass, workflows add no review or verify stage; an untested or risky change (security, credentials, data loss, concurrency, money) gets at most one haiku reviewer, and a full review runs only when you ask for one. The selector shows `ultracode` beside the model when enabled. Existing sessions keep their current mode.

Choices come from bundled model catalogs, refreshed from installed CLIs, their local caches, or the Kiro account in the background (`kiro-cli chat --list-models` when the saved Kiro login has lapsed). Your current model stays selectable, except a model a provider has withdrawn: a saved Antigravity model that agy no longer lists (Gemini 4 Neon, Carbon, Argon, the Orchestrators, or agy's Claude and GPT-OSS models) becomes Gemini 4 Hydrogen at the same effort. Cursor, Claude, Codex, and Kiro effort choices use model-specific catalog data when available.

Changes are saved in the machine-local config as `agents.<Provider>.defaults`, preserving local paths and unrelated arguments. Turning Bypass Permissions Off removes that provider's bypass flags and skips new picker folder-trust writes. Claude uses its default permission mode; Codex uses on-request approvals and the workspace-write sandbox.

## Shared defaults and local overrides

[agents.json](agents.json) contains the original launch settings, colors, and display labels. These model identifiers and flags were copied from the working Mac command; they are configurable preferences, not a promise that every provider version or account supports them.

| Provider | Default model argument | Effort |
| --- | --- | --- |
| Claude | opus | medium |
| Codex | gpt-6.2-sol | high |
| Cursor | grok-4.7-high | encoded in model argument |
| Kiro | claude-opus-5.5 (`--v3` agent) | medium |
| Antigravity | gemini-4-hydrogen-high | encoded in model argument |

The defaults retain the original permission bypass flags and automatic current-folder trust behavior. Turn **Bypass Permissions** Off in a provider's defaults to remove its bypass flags and skip new folder-trust writes for that launch. Claude explicitly uses its default permission mode; Codex uses on-request approvals with the workspace-write sandbox. Set `AGENT_PICKER_NO_PRETRUST=1` to skip all picker folder-trust writes. Only the selected provider's current directory is pre-trusted when bypass is On.

Use the config path printed by `--picker-doctor` for machine-specific executable paths or launch arguments. It is normally `~/.config/agent-picker/config.json`.

```json
{
  "agents": {
    "Cursor": {
      "command": "C:\\Users\\Example\\.local\\bin\\agent.exe"
    }
  }
}
```

Use `command` to override only the executable path while continuing to inherit shared model and flag changes. An `argv` override replaces the entire argument array and intentionally pins that machine's launch settings. Do not set a provider command to bare `agent`, which would reopen this picker. Use an absolute vendor path for Cursor when its CLI is named `agent`. `AGENT_PICKER_CONFIG` can select a different local config file, and `AGENT_PICKER_STATE_HOME` can select a different local state directory. Shared edits to `agents.json` apply to both computers unless the corresponding field has a local override.

## Usage meters

Usage collection runs in background threads and never refreshes authentication tokens. Failure does not block launching a provider. The previous successful numbers are cached locally and dim when stale. A dash means no usable usage data is available, not zero usage.

| Provider | Source |
| --- | --- |
| Claude | Existing Keychain credentials or credentials file |
| Codex | Local session rate-limit records |
| Cursor | Existing macOS Keychain token |
| Kiro | CLI `/usage` output |
| Antigravity | Existing macOS Keychain token |

Claude's [authentication documentation](https://code.claude.com/docs/en/authentication#credential-management) describes its platform-specific credential files. `CLAUDE_CONFIG_DIR` and `CODEX_HOME` are respected by the usage readers. Cursor and Antigravity usage endpoints and credential formats come from the original Mac implementation and may change. Login, expired credentials, provider-specific model access, and live usage accuracy need verification.

Cursor's usage card has three bars: `cr` for Cursor models (Grok 4.7, Composer and Auto), `ex` for external models such as Opus, and `gb` for Grok Bot's separate weekly allowance. Each has its own reset. All three rows stay visible by default, with a dash when a reading is unavailable. In `s` → **Usage panel → Cursor model bars**, choose **always visible** or **when available** for `cr` and `ex`. The separate **Transient Grok Bot bar** setting controls `gb`: On hides it when no reading is available; Off keeps it permanent. Grok Bot processes count on Cursor's card rather than creating a fourth provider card.

While Cursor works, the whole card retains its animated background. Depletion pulses and moving bar gradients follow only the active model's pool. Several simultaneous model pools can animate independently, with one pulse per working instance up to four. The panel checks the native model footer to follow `/model` changes and falls back to the process's model argument. An unidentified model keeps the background moving without guessing which bar to animate. StarCLI reports its selected model directly. See Cursor's [Grok 4.7 allowance](https://prod.cursor.com/help/models-and-usage/grok-4-7) and [Grok Bot plan limits](https://cursor.com/help/grok-bot/plans).

## Agent catalog

[agents.json](agents.json) is a catalog of agent CLIs: the five original profiles plus OpenCode, Qwen Code, GitHub Copilot CLI, Amp, Aider, Goose, Crush, Factory Droid, Cline, Auggie, Kimi CLI, and Continue. The picker lists only the ones installed on this computer, found on PATH or in common install folders that aren't always on it (`~/.opencode/bin`, `~/.bun/bin`, npm-global, cargo, Homebrew). The rest stay in the catalog with their color schemes and appear as soon as their CLI is installed. `agent --picker-catalog` shows every entry with its colors and status.

Catalog entries other than the original five launch their CLI with no arguments, so they use that CLI's own default model and permission prompts. Add model or permission flags in the local config once a CLI is installed and you have checked its flags. To add a CLI, append a profile with `name`, `color`, `pastel`, `gradient`, `short`, `detail`, `argv`, and `detect` (the names it shows up under in Herdr and in process lists). Usage limits are read only for Claude, Codex, Antigravity, Cursor, and Kiro; other CLIs' cards say no usage reader exists yet.

## Usage panel

The usage panel is a screen of the same command (press `u`), a full-pane dashboard of the meters meant to stay open in a Herdr pane. `usage` opens on the usage panel. `agent` opens on the picker; set **Opens on** in settings to start it on the usage panel instead. A shell opened before the `usage` alias changed still runs the old one until you run `source ~/.zshrc` or open a new shell.

The panel shows a card for each provider with agents open in its own Herdr tab or tmux window, counting agents Herdr recognizes plus panes whose foreground process is a catalog CLI. Three scope settings (settings, Usage panel section) each choose among this tab, this workspace, and every workspace; under tmux those are the window, the session, and every session. **Universal display** sets where a provider has to be open to get a card: **off** (the default) means this tab, so a Kiro-only `herdr-ai` team in another tab adds no Kiro card here; **this workspace** also counts other tabs of the panel's workspace; **on** counts every workspace. **Agent count** sets the number in parentheses beside a provider's name: its agents open in **all workspaces** (the default), **this workspace**, or a **single tab**. The **Usage cards** section of the **Visibility** page (below) lists every provider found on this computer. Enter or Space turns a provider's card on or off; an off card never appears, except while Tab is held (unless its CLI is hidden on the Visibility page). `←→` sets where an on card counts working agents: **all workspaces** (the default), so Codex agents working in another tab show as working on the Codex card here too; **this workspace**; **this tab**; or **always shown**, which keeps the card up even when none of that provider's agents are open and counts every workspace. Esc returns to the main settings. Without Herdr or tmux, every mode counts the whole computer. With no card to show, the panel shows an empty state; cards appear and disappear as agents open and close. Limits are still read for every installed provider, so the picker's meters stay current. Its live readers start with the command, so the picker's meters are live too, and both screens share one cache. Cards stack in tall panes and sit side by side in wide, short ones; very small panes fall back to one line per provider.

Refreshing follows the agents. Every two seconds the panel asks Herdr (`herdr pane list`) which panes are working. A provider with a working agent is read often (Codex every 5 seconds from its local logs, the web endpoints every 45 to 60 seconds). It is read again a few seconds after one of its agents finishes a turn, and only every 5 to 15 minutes while idle. Failed reads back off. Without Herdr it falls back to fixed intervals between those two.

By default each bar depletes: it starts full, empties as the limit is used, and the percentage shows what is left. The empty track is brighter down to where an even pace through the window would have left the bar by now, so a bright gap means usage is ahead of pace. Set **Bars** (Usage panel section) to **filling** to have bars grow toward 100% and show the percentage used, with the track brighter up to the even-pace point. The agent selector's meters follow the same setting. Every row shows its reset countdown. A limit is tinted a muted red only when it is at least 70% used and its reset is still far off: more than 2 hours away for the 5-hour limit, 2 days for weekly, and 5 days for monthly (a monthly limit resetting within 5 days is never flagged). When several instances of one provider are working, its card shows a spinner per instance, a shimmering count, and one light pulse per instance along its bars. History for a burn-rate sparkline is still recorded, but drawing it is commented out in `usage_panel.py`.

**Keep awake while agents work** (Usage panel section, macOS only, off by default) starts an [Amphetamine](https://apps.apple.com/app/amphetamine/id937984704) session whenever an agent is working, so turning the display off or closing the lid does not put the Mac to sleep and pause it. The session lets the display sleep and keeps the system awake, including with the lid closed. It ends a minute after the last agent stops working, which bridges the gaps between turns, or as soon as the setting is turned off. Its own Claude, Codex or other agent pane counts too, so an agent you are talking to keeps the Mac awake while it answers. An agent counts as working when Herdr reports its pane as working, a StarCLI or Grok Bot turn is running, or a scheduled prompt is running. The running Starployment app also counts while JARVIS is enabled, including gaps between scans and sends. The agent selector, the usage panel and the scheduler's background dispatcher all follow the agents, and turning the setting on installs that dispatcher if it isn't already, so the session keeps following them after the panel closes. **Keep awake while docked** (on by default) holds that same session while an external display is online and the Mac is drawing AC power; it only applies when Keep awake while agents work is on. This avoids ending and restarting Amphetamine during idle periods at a dock. The display may still sleep, and the setting does not change the user's display timeout. Only the session it started is ever ended: a session you start yourself, a timed session you start over it, or a Trigger session is left alone. If its session ends while agents are still working (from the menu bar, or Amphetamine's low-battery cutoff), it is not restarted until the agents go idle and start again. Amphetamine must be installed; the first session may ask to allow controlling it (System Settings > Privacy & Security > Automation). On battery with no external display, keeping the lid closed also needs Amphetamine's closed-display support enabled (Amphetamine Enhancer's Closed-Display Mode Fail-Safe is recommended). The state is kept in `keep-awake.json` in the local state directory; its `reason` lists what was working at the last look, to answer why the Mac is being kept awake. If Amphetamine can't be asked when the session should end, it keeps trying instead of forgetting the session.

Filled-bar gradients and light pulses move left in depleting mode and right in filling mode. Background and border waves keep their usual direction.

Keys: `t` opens the theme selector, `→` next theme, `T` or `←` previous theme, `r` refresh now, hold Tab to see every connected provider (each installed provider with a usage reader) until Tab is let go, `s` settings, `u` or Esc back to the picker, `q` quit.

Holding Tab relies on key release events. On the usage screen the panel turns on the kitty keyboard protocol, which Ghostty, kitty, WezTerm, and Herdr support, and the peek ends the moment Tab is released. Where releases never arrive (other terminals), the peek follows key repeat instead: it opens on the press and closes about a quarter second after the repeats stop, so a quick tap shows it for just over half a second.

Brand uses an animated gray outer border and each provider's own title, count, status, and bar colors. Each working provider gets the same animated border as its row in the agent selector. Every other theme gives all providers one shared palette: the panel title, provider names and instance counts, status dots and spinners, working count and text, borders, glow, and bars follow the selected gradient in both full cards and compact rows. Rainbow uses Antigravity as its reference: all providers share its pastel bar palette and working glow, rainbow borders and titles, white status dots, spinners, working counts, and usage percentages. Filled bars keep the pastel palette while idle and shimmer while working, in full cards and compact rows. Star’s combined meter follows the same palette in Rainbow. Short panes drop the top and bottom of provider borders to keep the limits visible. Border space is reserved even while idle, so titles, bars, and card positions stay fixed as providers start or stop working. The layout changes only when the pane size or installed providers change. The theme name appears in the outer border for 2.5 seconds after changing themes, then disappears.

## Themes

Every screen uses one shared theme list: the usage panel (`t` opens the selector, or Settings, Usage panel, Theme), the fs file browser's theme menu, and anything added later. A theme you add once shows up in all of them.

- Built-in themes in `themes.json` include brand, aurora, sunset, vapor, ocean, matrix, ember, sakura, glacier, mono, rainbow, latte, solar, galaxy and Christmas.
- Latte blends roast, caramel and cream. Solar blends near-white starlight, pale blue and yellow. Galaxy blends deep blue, nebula violet and icy cyan, with gold filenames in fs. Christmas pairs bright red with light green.
- Your own themes go in `themes.json` next to your local config: `~/.config/agent-picker/themes.json` on macOS and `%APPDATA%\agent-picker\themes.json` on Windows. `agent --picker-doctor` prints both paths and any problems with them.

The file holds a list of themes, or `{"themes": [...]}`. Each theme has a `name` and `stops`:

- `null`: each item keeps its own brand colors, like `brand` (providers in the usage panel, file kinds in fs).
- `"rainbow"`: the animated rainbow.
- A list of 1 to 8 colors, each `[r, g, b]` (0 to 255) or `"#rrggbb"`. The screens blend smoothly between them.

In usage, `t` opens a theme selector with palette tiles in roomy panes and a scrolling list in smaller ones. Arrow keys preview, Enter applies, and Esc cancels. `T` and the left/right arrows still cycle themes outside the selector. Provider names and the usage title brighten where needed for readable contrast; borders, bars, glow, and working text keep their original palette.

Every built-in theme also colors fs filenames and preview titles. Brand and Mono use white. Rainbow paints a gradient across each name. GitHub repository folder names use a nearby shade, or a shifted rainbow gradient.

Optional `file_color` and `repo_color` values (a single RGB or hex color, or `"rainbow"`) customize those labels. Selected names brighten and hidden names dim. Without overrides, fs derives label colors from the theme gradient.

```json
[
  {"name": "dusk", "stops": ["#ff9a5a", "#c050a0", "#4030a0"]},
  {"name": "ocean", "stops": [[20, 60, 160], [60, 200, 240]]}
]
```

Using a built-in's name (like `ocean` above) replaces that theme in place. New names are added after the built-ins, in file order. Running screens notice edits within about a second, so there is no need to restart them. Entries that can't be used are skipped, and a file that can't be parsed keeps the themes it last loaded; `--picker-doctor` shows why.

## Settings

Provider defaults are saved as an `agents.<Provider>.defaults` object in the machine-local config, separately from the general settings below. This preserves local executable paths and unrelated arguments without changing `agents.json` or writing your preferences into Git.

**System Prompts (Antigravity and Cursor):** highlight the provider in `agent`, press `→`, select **System Prompts**, and toggle On/Off. Esc reviews and saves the change. On is the default and launches the provider normally. Off asks the provider's own CLI to leave out the prompt layers it adds by itself. The choice applies wherever the picker starts that provider: the selector, herdr-ai panes, StarCLI turns and native StarCLI sessions, and scheduled prompts. Models, permissions and Herdr instructions are unchanged. The toggle comes from `src/system_prompts.py`, which holds one small adapter per provider (`agy_prompts.py`, `cursor_prompts.py`); a provider without an adapter has no toggle.

- **Antigravity (agy):** Off selects a managed native custom agent with no conversation system prompt sections, including agy's built-in instructions and automatically included rules, skills, workspace and MCP descriptions. Its normal tools, MCP connections and hooks remain available. The profile is registered at `~/.gemini/config/agents/agent-picker-no-system-prompt-v1.md`; existing files with different contents are never overwritten. A conflicting explicit `--agent` is rejected while Off. Requires agy with `excludeDefaultComponents` support (CLI 1.2.1 or later). agy can still run its small internal title-generation prompt.
- **Cursor:** Cursor's base system prompt is assembled on Cursor's servers and cannot be removed: the CLI's only replacement flag, the hidden `--system-prompt <file>`, is limited to Cursor's own team. Off adds the CLI's hidden `--exclude-workspace-context` flag instead, which strips workspace-sourced context (rules, skills, transcripts, notes) from the session. Because the flag is undocumented, Cursor may change or remove it in an update. A refresh keeps it.

This setting is independent of **Herdr AI → System prompt**. With the provider Off and Herdr Individual or Orchestrator enabled, Herdr still adds its instructions. agy's Off profile drops every rule, so Antigravity then carries Herdr's instructions in a matching profile inside the instructions folder. With the provider On and Herdr Off, the provider keeps its normal system prompt without Herdr instructions. Both Off gives a conversation without either layer, apart from Cursor's server-side base prompt. The provider toggle affects new sessions; a resumed conversation can retain its original configuration and history. It does not change a bare `agy` or `cursor-agent` command launched outside the picker. Tool schemas still consume tokens, and shorter context does not guarantee a particular response time. Removing coding instructions or rules can also change how the agent uses its tools.

Press `s` on any screen. `↑↓` choose a setting, `←→` or Enter change it, Esc returns to the screen you came from. Changes apply immediately and are saved to `preferences.json` in the local state directory.

**Visibility** (under General) is one page shared by the agent selector, the usage panel and `herdr-ai --settings`. Its **Agent selector and herdr-ai** section shows or hides each installed CLI everywhere it is offered: the agent selector, herdr-ai's setup menu, and the cards the usage panel adds while Tab is held. A hidden CLI still runs through `--picker-launch` and `herdr-ai --setup NAME`, and its card still shows when it is open and its usage card is on. Its **Usage cards** section turns each provider's usage card on or off (see the usage panel above). StarCLI starts hidden, because its `agents.json` entry has `"shown": false`; show it here to list it again. Any entry can start hidden the same way.

**Bloom backdrop** (under General, macOS and Linux) draws a pixel-art scene behind Herdr in the [Ghostty](https://ghostty.org) terminal. Turning **Backdrop** on writes a Ghostty include file with a palette and a background image, adds one optional `config-file` line to Ghostty's config, and adds a marked `[theme.custom]` block to Herdr's `config.toml` so panes and the sidebar let the picture through. Turning it off removes the include file and the block, which restores your normal look; the `config-file` line stays and loads nothing. **Herdr colors** keeps the Bloom colors, still following the usage theme, while the backdrop is off. The other rows choose the **Scene**, its **Strength** (0% hides the picture and keeps the Bloom colors), the **Tree side** and **Tree offset** (left with offset 26 puts the trunk behind the sidebar), and whether **Theme colors** and **Theme tint** follow the usage panel's theme: blossoms, wisteria and glows take the theme's colors, and the sky and terminal background lean toward its first color. `rainbow` paints the canopy as a rainbow and `brand` keeps the scene as drawn. Themes with no single color to lend (`brand`, `rainbow`, and grays such as `mono`) give Herdr and the terminal a black and white look instead: a black background with white text and accent. Changes apply within about a second while herdr-ai is running, and at once from a settings screen. `agent --picker-bloom on|off|toggle|status` does the same from a shell, so a Herdr key can toggle it:

```toml
[[keys.command]]
key = "prefix+shift+b"
type = "shell"
command = "agent --picker-bloom toggle"
description = "Toggle the Bloom backdrop"
```

Scenes are 378 by 246 pixel PNGs in [bloom/scenes](bloom/scenes); an 8-bit RGB PNG added there becomes a choice. A `[theme.custom]` block of your own in Herdr's config is left alone, and then only the Ghostty side changes. The feature lives in [src/bloom.py](src/bloom.py) and uses only the standard library.

In [Rex](https://www.superlogical.com/rex), while **Backdrop** or **Herdr colors** is on, a richer version of these colors (not the picture) becomes a Rex theme named Agent Picker. White text takes the color `fs` labels folders with in that theme, or stays white with **Rex text** set to white; backgrounds and accents are stronger; `brand`, `rainbow` and `mono` stay black and white. Rex selects it as its dark theme. Saving a usage theme in Rex updates it immediately. An open picker also checks for theme changes saved by other processes. On macOS, turning both off selects the theme Rex had before. Outside Rex it does nothing. A theme you pick in Rex yourself stays until the usage theme next changes. This needs Remote Control on in Rex's Settings under General; without it, `agent --picker-bloom status` shows why the theme wasn't applied. The code is in [src/rex_theme.py](src/rex_theme.py).

Settings live in [src/preferences.py](src/preferences.py). To give a new feature a setting, register it where the feature lives and read it with `preferences.get`; the settings screen lists it under its section with no other changes:

```python
import preferences

SOUND = preferences.register(preferences.Setting(
    "sound", "General", "Sound", [False, True], False,
    hint="Play a chime when an agent finishes.", names={False: "off", True: "on"}))

if preferences.get(SOUND.key):
    ...
```

## Iterate

```sh
git pull --ff-only
# Edit agents.json or src/, then:
python3 -m unittest discover -s tests -v
git add agents.json src tests docs README.md scripts .github
git commit -m "Describe the command update"
git push
```

Then run:

```text
agent --picker-update
```

The next invocation uses the new code. If installer or shell-integration behavior changed, rerun the relevant installer after pulling. Machine-specific local overrides stay in the local config.

### Herdr and agent-picker together

The Herdr source is in `herdr/`, so one commit can change both the terminal and the tools built on it. `agent` runs the binary in `bin/` (ignored by Git) when there is one:

```sh
python3 scripts/herdr_bin.py build    # compile herdr/ with cargo into bin/herdr
python3 scripts/herdr_bin.py fetch    # or download the latest release's build
python3 scripts/herdr_bin.py status
```

`build` needs the Rust toolchain named in `herdr/rust-toolchain.toml`, Zig 0.16, cmake and ninja; `herdr/CONTRIBUTING.md` and `herdr/AGENTS.md` describe the Herdr code. `herdr/FORK.md` lists what differs from upstream and how to pull a newer upstream version in. Herdr's own tests run with `cargo test` inside `herdr/`; they are not part of this repository's CI.

A release is a tag: `git tag v2.0.1 && git push origin v2.0.1` runs the Release workflow, which builds Herdr for macOS (Apple silicon and Intel) and Windows, bundles each with agent-picker, tries the one-line installers against the bundles, and publishes them. Running that workflow by hand does everything except publish.

GitHub Actions tests macOS with Python 3.9 and 3.13, including process argument forwarding, exit codes, rendering bounds, and configuration. Tests use fake providers and do not open paid agent sessions. CI does not verify authentication or provider model availability.
