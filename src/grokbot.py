#!/usr/bin/env python3
"""Cursor-style terminal conversations on Grok Bot's own included usage."""

import argparse
import io
import json
import math
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import re
import select
import shutil
import socket
import subprocess
import sys
import threading
import time
import unicodedata

from grokbot_gateway import TRANSCRIPT_TAIL, Gateway, GrokError, entry_text, request_id
from grokbot_goal import Goal
import grokbot_bots as bots
import grokbot_sections as sections
import grokbot_where as where
import grokbot_sessions as store
from grokbot_screen import SCREEN, Recorder
import rex_status
from platform_runtime import state_dir

VERSION = "0.1.0"
COMMANDS = [("help", "", "show commands"), ("usage", "", "Cursor models, external models, and Grok Bot limits"),
            ("status", "", "account, machine and conversation"), ("new", "", "start a separate conversation"),
            ("clear", "", "start a separate conversation (same as /new)"), ("model", "", "show the model"),
            ("goal", "<objective>", "keep working until it is done; /goal resume, /goal clear"),
            ("resume", "[id]", "resume a saved conversation"), ("sessions", "", "list saved conversations"),
            ("bots", "[search]", "browse saved bots in every folder, newest first (← in an empty box)"),
            ("where", "[local|auto|cloud]", "show or change where Grok Bot works"),
            ("stop", "", "interrupt the current bot"), ("quit", "", "exit"), ("exit", "", "exit")]
CONTROL = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))|[\x00-\x08\x0b-\x1f\x7f]")


def clean(text):
    return CONTROL.sub("", str(text or ""))


def pane_title(text=None):
    """Use the first line of the task as a compact, terminal-safe Rex title."""
    from grokbot_ui import cell_width_of, fit_cells
    line = next((line for line in clean(text).splitlines() if line.strip()), "")
    printable = "".join(ch for ch in line.expandtabs() if ch.isprintable())
    title = " ".join(printable.split())[:96]
    title = title[:1].upper() + title[1:]
    return (fit_cells(title, 48) if cell_width_of(title) > 48 else title) or "Grok Bot"


def saved_task(session):
    session = session or {}
    messages = session.get("messages") or []
    task = (session.get("pending") or {}).get("text") or (messages[-1]["user"] if messages else "")
    if task.startswith(("[Goal]", "[Goal, step ")):
        return (session.get("goal") or {}).get("text")
    return task


def live_dir():
    """A file per running Grok Bot turn, so the usage panel can light up its bar."""
    return state_dir() / "grokbot" / "live"


def marker(nonce):
    return "<!-- grokbot-cli:" + nonce + ":done -->"


# Each final reply also carries a short title for the conversation so far, and the CLI
# renames the bot to it, so the sidebar and /bots read "CLI · Phone call setup" instead
# of the folder name, and the title follows the conversation as it moves on.
NAME_PREFIX = "CLI · "
TITLE_MARK = re.compile(r"<!--\s*grokbot-title:\s*(.*?)\s*-->", re.I | re.S)
DONE_MARK = re.compile(r"<!--\s*grokbot-cli:[^>]*?:done\s*-->")
TITLE_ASK = ("Also put <!-- grokbot-title: TITLE --> on its own line at the end of your final reply, where TITLE is "
             "2 to 5 words in sentence case naming what this conversation is about so far, updated as it moves on "
             "(for example: Phone call inquiry, later Phone call setup).")
TITLE_CELLS = 48


def reply_title(text):
    """The conversation title a reply carries, cleaned for a sidebar name, or None."""
    found = TITLE_MARK.findall(text or "")
    if not found:
        return None
    title = " ".join(clean(found[-1]).split()).strip(" \"'`*.:;,-")
    title = title.removeprefix(NAME_PREFIX).strip()
    if not re.search(r"\w", title):
        return None
    from grokbot_ui import cell_width_of, fit_cells
    title = title[:1].upper() + title[1:]
    return fit_cells(title, TITLE_CELLS) if cell_width_of(title) > TITLE_CELLS else title


def without_marks(text):
    """A reply as the user should read it: no done or title markers."""
    return TITLE_MARK.sub("", DONE_MARK.sub("", text or "")).strip()


def assistant_message(entry):
    message = entry.get("message") or {}
    if (entry.get("role") != "user" and entry.get("kind") == "send-message"
            and (not isinstance(message, dict) or message.get("type") in (None, "text"))):
        return entry_text(entry)
    return ""


def first_name(text):
    """A new bot's name before its first reply titles it: the start of the task."""
    from grokbot_ui import cell_width_of, fit_cells
    title = pane_title(text)
    if cell_width_of(title) <= 40:
        return title
    cut = fit_cells(title, 40)[:-1]
    return (cut.rsplit(" ", 1)[0] if " " in cut else cut).rstrip(" ,.;:-") + "…"   # end on a whole word


APP = Path("/Applications/Grok Bot.app")

# A prompt appears in the bot's transcript within seconds of being accepted. A lost
# receipt whose nonce is still absent this long after sending, from a transcript that
# reaches back past the send while the bot is idle, was never delivered.
ARRIVAL_GRACE = 90

# Watching a turn reads only the transcript tail each poll, quickly while entries keep
# arriving and at --poll pace once it has been quiet for a while. The bot's roster row
# (its idle state, 40 KB for the whole roster) is read only to confirm a final reply,
# to rule a lost prompt undelivered, and every few polls to notice a deleted bot.
FAST_POLL = 0.5
QUIET_POLLS = 20        # about 10 s without a new entry before slowing to --poll
CONFIRM_POLL = 0.25     # the second idle check after the final reply
ROSTER_EVERY = 8
# The bot is asked to end its final message with the request's marker, but a model can
# forget it. As in Claude Code and Codex, a turn also ends when the agent stops: once the
# bot has been idle this long with no new transcript entries, its last reply is the answer.
IDLE_FINISH = 90
ACTIVITY_EVERY = 2.0    # seconds between looks at what the bot says it is doing (the working line)
LEASE_GRACE = 10        # seconds a new prompt waits for another CLI to let go of the conversation
LEASE_NOTICE = 2        # seconds of waiting before saying so (a closing CLI usually lets go sooner)

# Point reverse-engineering requests to REA on the selected desktop.
REVERSE = re.compile(r"\brevers(?:e|ing)[- ]?engineer|\bdecompil|\bdisassembl|\bREA\b", re.I)
REA_HINT = ("For this reverse-engineering task, use the REA CLI on that machine (`rea --help`, `rea <command> --json`) "
            "and follow ~/.agents/skills/reverse-engineer-anything/SKILL.md. ")


# Cursor's per-million-token rates (input, output, cache read, cache write) in USD, fitted
# exactly from its own usage records for calls that name their model (October 2026).
# Grok Bot's router reports only its own label (grok-bot-default), so a call's billed
# rate is the one way to tell which model family served it. Efforts share a rate.
RATES = {"grok-4.7": (2, 6, 0.5, 2), "grok-4.7-fast": (4, 12, 1, 4), "claude-opus-5-5": (4, 20, 0.2, 5)}
TOKEN_FIELDS = ("inputTokens", "outputTokens", "cacheReadTokens", "cacheWriteTokens")


def billed_as(tokens):
    """The model family whose rates reproduce this call's charge exactly, or None."""
    counts = [int(tokens.get(field) or 0) for field in TOKEN_FIELDS]
    cents = float(tokens.get("totalCents") or 0)
    if not cents:
        return None
    hits = [name for name, rates in RATES.items()
            if abs(sum(n * rate for n, rate in zip(counts, rates)) / 1e4 - cents) <= max(0.0005, cents * 0.005)]
    return hits[0] if len(hits) == 1 else None


def routing(rows):
    """Summarize one turn's usage records: which models served it, and how much."""
    if not rows:
        return None
    models, served, usage, cents = {}, {}, {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}, 0.0
    for row in rows:
        models[row["model"]] = models.get(row["model"], 0) + 1
        tokens = row.get("tokenUsage") or {}
        family = row["model"] if row["model"] in RATES else billed_as(tokens)
        if family:
            served[family] = served.get(family, 0) + 1
        for key, field in (("input", "inputTokens"), ("output", "outputTokens"),
                           ("cache_read", "cacheReadTokens"), ("cache_write", "cacheWriteTokens")):
            usage[key] += int(tokens.get(field) or 0)
        cents += float(tokens.get("totalCents") or 0)
    return {"model": max(models, key=models.get), "models": models, "served": served, "calls": len(rows),
            "usage": usage, "cents": round(cents, 4)}


def tokens(count):
    return f"{count / 1000:.1f}k" if count >= 1000 else str(count)


def route_line(route, color=True, width=None):
    """The starcli-style line under a reply: the model(s) that served it, calls, tokens, and cost.
    With width, details that would run past the pane go on indented lines below."""
    def paint(text, rgb):
        return f"\x1b[38;2;{';'.join(map(str, rgb))}m{text}\x1b[0m" if color else text
    def listing(counts):
        return " · ".join(name + (f" ×{n}" if n > 1 and len(counts) > 1 else "") for name, n in counts.items())
    served = route.get("served") or {}
    models = listing(served) if served else listing(route["models"])
    usage = route["usage"]
    detail = [f"{route['calls']} call" + ("s" if route["calls"] != 1 else "")]
    if served and set(served) != set(route["models"]):
        # Named from the billed rate; the router itself reports only its label.
        detail.insert(0, "by rate via " + listing(route["models"]))
    if usage["input"] or usage["output"]:
        detail.append(f"{tokens(usage['input'] + usage['cache_read'] + usage['cache_write'])} in · {tokens(usage['output'])} out")
    if route["cents"]:
        detail.append(f"{route['cents']:.2f}¢")
    head = f"  {paint('◆', (240, 130, 175))} {paint('Grok Bot', (255, 190, 215))} {paint(models, (196, 230, 255))}   "
    used = len("  ◆ Grok Bot " + models + "   ")
    if width is None or used + len(" · ".join(detail)) <= width - 1:
        return head + paint(" · ".join(detail), (135, 135, 145))
    lines, line = [], []
    for part in detail:
        if line and used + len(" · ".join(line + [part])) > width - 1:
            lines.append(line)
            line, used = [], 4
        line.append(part)
    lines.append(line)
    return "\n".join((head if i == 0 else "    ") + paint(" · ".join(parts), (135, 135, 145))
                     for i, parts in enumerate(lines))


def machine_name(name):
    """Compare a display label with the spacing and punctuation used in hostnames."""
    name = unicodedata.normalize("NFC", str(name)).casefold().strip().rstrip(".")
    name = name.removesuffix(".local")
    name = name.replace("’", "").replace("'", "")
    return re.sub(r"[\s-]+", "-", name)


def this_mac(machine):
    label = machine_name(machine.get("label", ""))
    return bool(label and label in {machine_name(socket.gethostname()), machine_name(socket.getfqdn())})


def desktops(machines):
    return [m for m in machines if m.get("kind", "desktop") not in ("ios", "android")]


LOCAL_DISABLED = "Grok Bot local execution is disabled for this machine. Change it in Grok Bot settings before starting local work."


def select_machine(machines, requested=None):
    rows = [m for m in desktops(machines) if m.get("connected")]
    if requested:
        rows = [m for m in rows if m.get("machineId") == requested or m.get("label") == requested]
    else:
        rows = [m for m in rows if this_mac(m)]
    if len(rows) != 1:
        raise GrokError("No unique connected machine. Open Grok Bot on this Mac; use grokbot machines and --machine ID to select it.")
    if rows[0].get("localToolPermission") == "never":
        raise GrokError(LOCAL_DISABLED)
    return rows[0]


HIDE_SECONDS = 30
# Grok Bot has no hidden or menu-bar-only launch mode, and its local execution daemon
# runs inside the app, so the CLI must start the app. `open -g -j` asks for a hidden
# launch, but Electron shows and focuses its window once loaded. This watcher hides
# the app whenever it appears during startup (NSRunningApplication.hide, the same as
# Cmd+H, so no permission is needed) and hands focus back to the app that had it.
# The Dock icon cannot be removed without modifying the signed app bundle.
KEEP_HIDDEN = """
ObjC.import("AppKit");
function run(argv) {
  const bundle = argv[0], end = Date.now() + Number(argv[1]) * 1000;
  const workspace = $.NSWorkspace.sharedWorkspace, before = workspace.frontmostApplication;
  const isGrok = app => app && ObjC.unwrap(app.bundleIdentifier) === bundle;
  while (Date.now() < end) {
    for (const app of $.NSRunningApplication.runningApplicationsWithBundleIdentifier(bundle).js) {
      if (!app.hidden) app.hide;
    }
    if (isGrok(workspace.frontmostApplication) && before && !isGrok(before)) before.activateWithOptions(0);
    delay(0.25);
  }
}
"""


def bundle_id(app):
    try:
        import plistlib
        with open(Path(app) / "Contents" / "Info.plist", "rb") as handle:
            ident = plistlib.load(handle).get("CFBundleIdentifier")
        return ident if isinstance(ident, str) and ident else None
    except (OSError, ValueError, ImportError):
        return None


def app_running(app):
    """Grok Bot is already open, whether the user opened it or an earlier turn did."""
    try:
        return subprocess.run(["pgrep", "-f", str(Path(app) / "Contents" / "MacOS") + "/"],
                              capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def keep_hidden(app, seconds=HIDE_SECONDS, spawn=subprocess.Popen):
    """Start the background watcher that keeps a CLI-started Grok Bot out of sight."""
    ident = bundle_id(app)
    if not ident:
        return
    try:
        spawn(["osascript", "-l", "JavaScript", "-e", KEEP_HIDDEN, ident, str(seconds)],
              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass


def connect_machine(gateway, requested=None, wait=30, poll=1.5, app=APP, opener=subprocess.run,
                    running=app_running, hide=keep_hidden):
    """select_machine, but when this Mac is registered and offline because Grok Bot is
    closed, start the app hidden in the background and wait for it to connect. An app
    that is already open (for example one the user opened) is left exactly as it is."""
    machines = gateway.machines()
    try:
        return select_machine(machines, requested)
    except GrokError as exc:
        mine = [m for m in desktops(machines) if this_mac(m) and not m.get("connected")
                and (not requested or requested in (m.get("machineId"), m.get("label")))]
        if len(mine) == 1 and mine[0].get("localToolPermission") == "never":
            raise GrokError(LOCAL_DISABLED) from None
        if len(mine) != 1 or sys.platform != "darwin" or not Path(app).exists():
            raise
        error = exc
    target = mine[0]["machineId"]
    if running(app):
        print("Waiting for Grok Bot to connect this Mac...", file=sys.stderr, flush=True)
    else:
        print("Starting Grok Bot in the background to connect this Mac...", file=sys.stderr, flush=True)
        hide(app)   # first, so it records which app has focus before Grok Bot can take it
        opener(["open", "-g", "-j", "-a", str(app)], capture_output=True)
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        time.sleep(poll)
        try:
            return select_machine(gateway.machines(), target)
        except GrokError as exc:
            error = exc
    raise error


class Output:
    def __init__(self, kind="text", interactive=False, verbose=False):
        self.kind, self.interactive, self.verbose = kind, interactive, verbose
        self.answer = ""
        self.started = time.monotonic()
        self.sink = None        # grokbot_ui.Working.emit while an interactive turn runs on its thread
        self.status = None      # sets the working line's label while an interactive turn runs
        self.route = None       # the last turn's models and usage (routing())

    def show(self, text, err=False):
        """Print a line, or hand it to the running turn's box. text may be a function of
        the pane's width, so a resize redraws it at the new width."""
        if self.sink:
            self.sink(text)
        elif callable(text):
            SCREEN.write(lambda width: text(width) + "\n", out=sys.stderr if err else sys.stdout)
        else:
            print(text, file=sys.stderr if err else sys.stdout, flush=True)

    def event(self, event):
        if self.kind == "stream-json":
            print(json.dumps(event, ensure_ascii=False), flush=True)
        elif self.kind == "text":
            if event["type"] == "assistant":
                text = clean("".join(p.get("text", "") for p in event["message"]["content"]))
                if self.interactive:
                    from grokbot_ui import answer, wrap
                    color, reply = sys.stdout.isatty(), text
                    text = lambda width: "\n" + answer(wrap(reply, width), color)
                self.show(text)
            elif event["type"] == "tool_call" and (self.interactive or self.verbose):
                if self.interactive:
                    from grokbot_ui import fg as ui_fg
                    self.show(ui_fg("note", "• ") + ui_fg("label", clean(event["label"])[:180]))
                else:
                    self.show("  ⎿ " + clean(event["label"])[:180], err=True)
            elif event["type"] == "notice":
                self.show(("  " if self.interactive else "") + clean(event["text"]), err=True)
            elif event["type"] == "system" and event.get("subtype") == "model":
                # stdout keeps only the answer in -p text mode, so the route line goes to stderr there.
                if self.interactive:
                    self.show(lambda width: route_line(event, color=True, width=width))
                else:
                    self.show(route_line(event, color=sys.stderr.isatty()), err=True)

    def text(self, text, final=True):
        self.answer += ("\n\n" if self.answer else "") + text
        if self.kind == "text" and not self.interactive and not final:
            # Like claude -p: stdout carries only the final answer; --verbose shows progress on stderr.
            if self.verbose:
                print(clean(text), file=sys.stderr, flush=True)
            return
        self.event({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}})

    def result(self, session, status="success"):
        event = {"type": "result", "subtype": status, "is_error": status != "success",
                 "duration_ms": int((time.monotonic() - self.started) * 1000), "num_turns": 1,
                 "session_id": session["id"], "result": self.answer}
        if self.route:
            event.update({"model": self.route["model"], "models": self.route["models"],
                          "served": self.route.get("served") or {}, "usage": self.route["usage"]})
        if self.kind == "json":
            print(json.dumps(event, ensure_ascii=False), flush=True)
        elif self.kind == "stream-json":
            self.event(event)


class BotMissing(GrokError):
    """The gateway roster confirmed that the saved conversation is gone."""


class Conversation:
    def __init__(self, gateway, output, cwd, machine=None, session=None, timeout=1800, poll=1.5, bypass=False, system=None):
        self.gateway, self.output, self.cwd = gateway, output, str(Path(cwd).resolve())
        self.machine, self.session = machine, session
        self.where = where.LOCAL if machine else where.CLOUD   # main() sets the chosen mode
        self.timeout, self.poll = timeout, poll
        self.system = system    # --append-system-prompt: saved with the session, sent with every turn
        self.binding, self.reuse_name, self.starployment = None, None, False
        self.allowed = set()    # actions answered "always" this run, like the other agents' session approvals
        self.reply_cursor = None  # (bot ID, last displayed transcript entry ID)
        self.bypass = bypass    # --dangerously-skip-permissions: approve every card, like the other agents' bypass flags
        self.wait = time.sleep  # the interactive CLI's runner makes this interruptible
        self.ask = lambda prompt: input(prompt)   # and routes approval questions to the main thread
        self.activity_at = 0.0  # when show_activity last asked Grok Bot

    def report(self, state):
        self.mark(state)
        if getattr(self.output, "interactive", False):
            # Rex lists the pane in its sidebar from this (Program Status Protocol).
            # Rex picks its icon from the app id, so Grok Bot (it runs on Cursor) shows Cursor's logo.
            rex_status.report(state if state in ("working", "blocked") else "idle", rex_status.GROKBOT_APP,
                              kind="permission" if state == "blocked" else None)
        pane = os.environ.get("HERDR_PANE_ID")
        if os.environ.get("HERDR_ENV") != "1" or not pane:
            return
        cmd = ["herdr", "pane", "report-agent", pane, "--source", "grokbot-cli", "--agent", "grok", "--state", state]
        if self.session:
            cmd += ["--agent-session-id", self.session["id"]]
        try:
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
        except (OSError, subprocess.SubprocessError):
            pass

    def mark(self, state):
        """Herdr ignores report() while a stale built-in claim (such as a Cursor
        that ran in this pane before the picker) holds the pane, so the usage
        panel also reads this file to know a turn is running."""
        path = live_dir() / f"{os.getpid()}.json"
        try:
            if state == "working":
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({"pid": os.getpid(), "pane": os.environ.get("HERDR_PANE_ID"),
                                            "started": time.time()}), encoding="utf-8")
            else:
                path.unlink(missing_ok=True)
        except OSError:
            pass

    def release(self):
        self.mark("idle")
        pane = os.environ.get("HERDR_PANE_ID")
        if os.environ.get("HERDR_ENV") == "1" and pane:
            try:
                subprocess.run(["herdr", "pane", "release-agent", pane, "--source", "grokbot-cli", "--agent", "grok"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
            except (OSError, subprocess.SubprocessError):
                pass

    def ensure_session(self, text=None):
        if self.session:
            if self.session["cwd"] != self.cwd:
                raise GrokError("This session belongs to " + self.session["cwd"] + ". Use --workspace with that directory.")
            if self.machine and self.session.get("machine") != self.machine["machineId"]:
                raise GrokError("The selected machine differs from this conversation's saved machine.")
            if self.session.get("harness") == "temporal":
                self.gateway.temporal_agents.add(self.session["id"])
            return
        name = self.reuse_name or (first_name(text) if text else "") or Path(self.cwd).name
        row = self.gateway.create(NAME_PREFIX + name, sections.DESCRIPTION)
        self.session = {"id": row["id"], "cwd": self.cwd, "machine": self.machine["machineId"] if self.machine else None,
                        "machine_label": self.machine.get("label") if self.machine else "cloud", "where": self.where,
                        "created": time.time(), "messages": [], "pending": None, "system": self.system}
        if row.get("harness") == "temporal":
            self.session["harness"] = "temporal"
        if self.binding:
            self.session.update(reuse_key=self.binding.stem, reuse_name=self.reuse_name, starployment=self.starployment)
        store.save(self.session)
        if self.binding:
            store.write_json(self.binding, self.session["id"])
        # File the new bot under this week's sidebar section without delaying the first turn.
        threading.Thread(target=file_by_week, args=(self.gateway,)).start()

    def prompt(self, text, nonce):
        finish = "End only your final reply with " + marker(nonce) + "."
        if self.session.get("starployment"):
            return "Use only the input in this message. Do not use tools. " + finish + "\n\n" + text
        machine = self.session.get("machine")
        if not machine:
            location = ("Work on your cloud computer. " + where.CLOUD_TOOLS
                        + " For services like Apple Calendar, report when this conversation needs the Mac.")
        elif self.session.get("where") == where.AUTO:
            location = where.auto_location(machine, self.cwd)
        else:
            location = ("Use native machine-targeted Shell on " + json.dumps(machine) + " in " + json.dumps(self.cwd)
                        + " for all files and commands. The cloud is separate, so do not create a substitute project there. "
                        "Read AGENTS.md and preserve existing changes. " + where.LOCAL_TOOLS)
        if machine and REVERSE.search(text):
            location += " " + REA_HINT
        system = self.session.get("system")
        standing = ("Standing instructions for this session (follow them as a system prompt):\n" + system + "\n\n") if system else ""
        titled = "" if getattr(self, "binding", None) else TITLE_ASK + " "   # named --reuse bots keep their fixed name
        return standing + text + "\n\nCLI instructions: " + location.strip() + " Verify any changes. " + titled + finish

    def retitle(self, title):
        """Rename the bot to the title its latest reply gave. Naming is cosmetic: a failed
        rename never fails the turn, and a name the user gave in the app is kept."""
        if (not title or self.binding or self.session.get("starployment") or self.session.get("named")
                or title == self.session.get("title")):
            return
        self.session["title"] = title
        try:
            self.gateway.rename(self.session["id"], NAME_PREFIX + title)
        except Exception:
            pass

    def lease_wait(self, patient):
        """wait() for store.lease while another CLI holds this conversation. A CLI that is
        closing keeps it a few seconds while it asks the bot to stop, so a resumed turn waits
        for it however long it takes, showing the bot's activity meanwhile, and a new prompt
        waits LEASE_GRACE seconds. Esc interrupts the wait like any other."""
        start, noted = [], []   # the clock starts at the first busy try, so a free lease costs nothing

        def wait():
            if not start:
                start.append(time.monotonic())
            waited = time.monotonic() - start[0]
            if not patient and waited >= LEASE_GRACE:
                if noted:
                    self.report("idle")
                return False
            if not noted and waited >= LEASE_NOTICE:
                noted.append(True)
                self.output.event({"type": "notice", "text": "Another Grok Bot CLI has this conversation open. "
                                   "This one takes over watching as soon as it closes."})
                self.report("working")
            self.show_activity()
            self.wait(FAST_POLL)
            return True
        return wait

    def turn(self, text=None):
        self.ensure_session(text)
        # Resuming watches a turn already running, so it waits for the other CLI for as long as it takes.
        patient = text is None and getattr(self.output, "interactive", False)
        with store.lease(self.session, self.lease_wait(patient)):
            # Read after taking the lease so another pane cannot leave an unseen turn.
            self.session = store.load(self.session["id"], self.cwd)
            if (self.system or self.binding) and self.session.get("system") != self.system:
                self.session["system"] = self.system
                store.save(self.session)
            pending = self.session.get("pending")
            if pending and text:
                if not self.binding:
                    self.settle()
                elif text == pending["text"]:
                    text = None   # the caller retried the same unfinished request
                else:
                    # Keep the old result out of this caller's response while resolving it.
                    output, self.output = self.output, Output("json")
                    try:
                        self.observe(report=False)
                    finally:
                        self.output = output
            if not self.session.get("pending"):
                if not text:
                    return
                if self.session.get("machine"):
                    self.machine = connect_machine(self.gateway, self.session["machine"])
                remote = self.gateway.agent(self.session["id"])
                if not remote:
                    raise BotMissing("This bot no longer exists. Start a new CLI session.")
                # A new bot posts a greeting turn of its own; let a short turn like that finish.
                deadline = time.monotonic() + 30
                while remote and (remote.get("isRunningTurn") or remote.get("isRunning")) and time.monotonic() < deadline:
                    self.wait(FAST_POLL)
                    remote = self.gateway.agent(self.session["id"])
                if not remote:
                    raise GrokError("This bot no longer exists. Start a new CLI session.")
                if remote.get("isRunningTurn") or remote.get("isRunning"):
                    raise GrokError("The bot is already working. Resume observation or stop it before submitting another task.")
                pending = {"nonce": request_id(), "text": text, "root": None, "started": time.time(),
                           "before": [e.get("id") for e in self.gateway.transcript(self.session["id"])], "shown": []}
                self.session["pending"] = pending
                store.save(self.session)  # A crash or unknown receipt must never replay a prompt.
                try:
                    pending["root"] = self.gateway.send(self.session["id"], self.prompt(text, pending["nonce"]),
                                                         pending["nonce"], machine=self.session.get("machine"))
                except GrokError as exc:
                    if exc.delivery != "unknown":
                        self.session["pending"] = None
                        store.save(self.session)
                        raise
                    # A lost receipt does not mean execution failed. Observe the
                    # exact nonce's final reply instead of replaying the request.
                    pending["delivery"] = "unknown"
                    self.output.event({"type": "notice", "text": "Receipt not confirmed; checking the existing request without resending."})
                store.save(self.session)
            self.output.event({"type": "system", "subtype": "init", "session_id": self.session["id"],
                               "model": "provider-managed", "cwd": self.cwd})
            self.report("working")
            try:
                self.observe()
            finally:
                self.report("unknown" if self.session.get("pending") else "idle")

    def settle(self):
        """Finish an earlier request before sending a new one: watch it if the bot is
        still on it, show its final reply if it arrived, or close it as interrupted."""
        pending = self.session["pending"]
        remote = self.gateway.agent(self.session["id"])
        if remote is None:
            raise GrokError("This bot no longer exists. Start a new CLI session.")
        entries = self.gateway.transcript(self.session["id"])
        final = any(e.get("kind") == "send-message" and marker(pending["nonce"]) in entry_text(e) for e in entries)
        if remote.get("isRunningTurn") or remote.get("isRunning") or final:
            self.output.event({"type": "notice", "text": "Finishing the previous request first."})
            self.observe(report=False)
        elif pending.get("delivery") == "unknown":
            if not self.never_arrived(pending, entries, remote):
                raise GrokError("Delivery of the previous request is still unknown. Its request is saved; use grokbot --resume "
                                + self.session["id"] + " to keep watching before submitting another task.")
            self.undelivered(pending)
        else:
            self.session["messages"].append({"user": pending["text"], "assistant": "", "at": time.time(),
                                             "status": "interrupted"})
            self.session["pending"] = None
            store.save(self.session)
        self.output.answer = ""

    def never_arrived(self, pending, entries, remote):
        """True when a prompt whose receipt was lost provably never reached the bot.

        Without this, a refused or dropped send is watched until --timeout (30 minutes
        by default) for a reply that cannot come. The evidence must be complete: the
        grace period has passed, the bot is idle, the transcript reaches back past the
        send, and no entry carries this request's nonce or marker.
        """
        if not self.may_be_lost(pending):
            return False
        started = pending["started"]
        if not remote or remote.get("isRunningTurn") or remote.get("isRunning") or remote.get("isComposingMessage"):
            return False
        nonce = pending["nonce"]
        if any(e.get("clientNonce") == nonce or marker(nonce) in entry_text(e) for e in entries):
            return False
        stamps = [e["timestampMs"] for e in entries if isinstance(e.get("timestampMs"), (int, float))]
        return len(entries) < TRANSCRIPT_TAIL or bool(stamps and min(stamps) < started * 1000)

    @staticmethod
    def may_be_lost(pending):
        """A lost receipt old enough that the transcript can prove it never arrived."""
        started = pending.get("started")
        return pending.get("delivery") == "unknown" and bool(started) and time.time() - started >= ARRIVAL_GRACE

    def undelivered(self, pending):
        """Close a request that never reached Grok Bot. It is recorded, never resent."""
        self.session["messages"].append({"user": pending["text"], "assistant": "", "at": time.time(),
                                         "status": "not delivered"})
        self.session["pending"] = None
        store.save(self.session)
        self.output.event({"type": "notice", "text": "The previous request never reached Grok Bot, so nothing ran. It was not resent."})

    def watch_read(self, read, deadline):
        """Reconnect read-only observation without repeating the pending task."""
        reconnecting = False
        while time.monotonic() < deadline:
            try:
                result = read(self.session["id"])
            except GrokError as exc:
                if not exc.transient:
                    raise GrokError("Observation paused: " + str(exc)
                                    + " The task may still be running. Its request is saved; use grokbot --resume "
                                    + self.session["id"] + " to keep watching.") from None
                if not reconnecting:
                    self.output.event({"type": "notice", "text": "Connection interrupted; reconnecting to the existing task without resending it."})
                    reconnecting = True
                self.wait(min(5, max(0, deadline - time.monotonic())))
                continue
            if reconnecting:
                self.output.event({"type": "notice", "text": "Reconnected to the existing task."})
            return result
        raise GrokError("Observation timed out. The task may still be running. Its request is saved; use grokbot --resume "
                        + self.session["id"] + " to keep watching.")

    def show_activity(self):
        """Put what the bot says it is doing on the working line, as the Grok Bot app does
        ("Planning the final prep", "Running commands"). Every ACTIVITY_EVERY seconds at
        most, and only while an interactive turn shows the line; failures change nothing."""
        status = getattr(self.output, "status", None)
        if status is None or not self.session or time.monotonic() - self.activity_at < ACTIVITY_EVERY:
            return
        self.activity_at = time.monotonic()
        from grokbot_ui import activity_label
        try:
            status(activity_label(self.gateway.activity(self.session["id"])))
        except Exception:
            pass

    def observe(self, report=True):
        pending = self.session["pending"]
        deadline = time.monotonic() + self.timeout
        shown = set(pending.get("shown", []))
        done, final_text, settled, polls, quiet, seen = False, "", 0, 0, 0, None
        last_reply, idle_since = "", None   # the latest reply, and since when the bot has sat idle without new entries
        title = reply_id = final_id = None
        while time.monotonic() < deadline:
            entries = self.watch_read(self.gateway.transcript, deadline)
            polls += 1
            latest = [(e.get("id"), e.get("seq"), e.get("updatedAt")) for e in entries[-3:]]
            quiet, seen = (quiet + 1 if latest == seen else 0), latest
            accepted = next((e for e in entries if e.get("clientNonce") == pending["nonce"]
                             and e.get("role") == "user"), None)
            if accepted and (pending.get("root"), pending.get("delivery")) != (accepted.get("id"), "accepted"):
                quiet = 0
            if accepted:
                pending["root"] = accepted.get("id")
                pending["request_id"] = accepted.get("requestId")
                pending["delivery"] = "accepted"
            ids = [e.get("id") for e in entries]
            root = pending.get("root")
            # The receipt anchor must still be covered. Never mistake old messages
            # or another turn's response for this request after a transcript gap.
            if root and root not in ids:
                if any(marker(pending["nonce"]) in entry_text(e) and e.get("kind") == "send-message" for e in entries):
                    pass  # the request-specific final marker still proves correlation
                elif entries and not set(pending.get("before", [])).intersection(ids):
                    raise GrokError("Transcript coverage was lost. Inspect the bot in Grok Bot; the pending request has been preserved.")
            start = ids.index(root) + 1 if root in ids else 0
            # Grok Bot can carry a turn on under a new requestId with no user prompt of its
            # own, for example when it wakes after background work to post its report. Those
            # entries belong to this turn until someone sends another prompt from the app.
            prompted = {e.get("requestId") for e in entries if e.get("role") == "user" and e.get("requestId")}
            others = False
            for entry in entries[start:]:
                ident = entry.get("id")
                if entry.get("role") == "user" and entry.get("clientNonce") != pending["nonce"]:
                    others = True
                if not ident or ident in pending.get("before", []):
                    continue
                final = marker(pending["nonce"]) in entry_text(entry)
                if not root and not final:
                    continue  # Wait for the nonce anchor before displaying or approving anything.
                ours = pending.get("request_id")
                if ours and entry.get("requestId") != ours and not final and (
                        others or not entry.get("requestId") or entry.get("requestId") in prompted):
                    continue
                kind, message = entry.get("kind"), entry.get("message") or {}
                if kind == "send-message" and isinstance(message, dict):
                    approval = message.get("approval") if message.get("type") == "auto-review-approval" else message.get("ask")
                    if isinstance(approval, dict) and approval.get("status") == "pending":
                        approval_id = str(ident) + ":" + str(approval.get("requestId"))
                        if approval_id not in pending.get("approvals", []):
                            self.approve(entry, approval)
                            pending.setdefault("approvals", []).append(approval_id)
                            store.save(self.session)
                        continue
                reply = assistant_message(entry)
                if reply:
                    title = reply_title(reply) or title
                    last_reply = without_marks(reply)
                    reply_id = ident
                if kind == "send-message" and final:
                    done, final_text = True, last_reply
                    final_id = ident
                if ident not in shown:
                    if reply:
                        self.output.text(last_reply, final=final)
                    elif kind in ("tool-call", "tool-result"):
                        label = entry.get("toolName") or entry.get("name") or entry.get("tool") or kind
                        self.output.event({"type": "tool_call", "subtype": "started" if kind == "tool-call" else "completed",
                                           "label": str(label), "entry_id": ident})
                    shown.add(ident)
                if done:
                    break   # Follow-up messages after this marker are shown by the idle reader.
            if quiet == 0 or polls == 1 or done:
                pending["shown"] = list(shown)
                store.save(self.session)
            if quiet == 0:
                idle_since = None
            idle = False
            # One extra roster read confirms the bot is still idle once IDLE_FINISH has passed.
            if done or (not accepted and self.may_be_lost(pending)) or polls % ROSTER_EVERY == 0 \
                    or (accepted and last_reply and idle_since is not None and time.monotonic() - idle_since >= IDLE_FINISH):
                remote = self.watch_read(self.gateway.agent, deadline)
                if remote is None:
                    raise GrokError("The bot disappeared while this request was running.")
                if not accepted and self.never_arrived(pending, entries, remote):
                    self.undelivered(pending)
                    raise GrokError("Grok Bot never received this request, so nothing ran. Send it again once Grok Bot accepts prompts.")
                idle = remote.get("isRunningTurn") is False and not remote.get("isRunning") and not remote.get("isComposingMessage")
                if not idle:
                    idle_since = None
                elif idle_since is None:
                    idle_since = time.monotonic()
            settled = settled + 1 if done and idle else 0
            if not done and idle and accepted and last_reply and quiet >= QUIET_POLLS \
                    and time.monotonic() - idle_since >= IDLE_FINISH:
                # The bot stopped without the marker. Its last reply is the answer, as when any agent's turn ends.
                done, final_text, settled = True, last_reply, 2
                final_id = reply_id
                if self.output.kind == "text" and not self.output.interactive:
                    self.output.text(final_text)   # -p printed it only as progress, so print it as the answer
            if settled >= 2:
                route = self.routed(pending)
                self.retitle(title)
                self.session["messages"].append({"user": pending["text"], "assistant": final_text, "at": time.time(),
                                                 **({"route": route} if route else {})})
                self.session["messages"] = self.session["messages"][-100:]
                self.session["pending"] = None
                self.session["reply_anchor"] = final_id
                store.save(self.session)
                self.reply_cursor = (self.session["id"], final_id) if final_id else None
                self.output.answer = final_text
                if report:
                    self.output.result(self.session)
                return
            if not done:
                self.show_activity()
            self.wait(min(self.poll, CONFIRM_POLL if settled else FAST_POLL if quiet < QUIET_POLLS else self.poll))
        raise GrokError("Still waiting for a correlated final reply. The request is saved; use grokbot --continue to keep watching.")

    def routed(self, pending):
        """Show which model(s) Grok Bot's router used for this turn, from Cursor's usage records.

        The records arrive as each inference call finishes, so one short retry covers
        a late last call. Usage lookups never fail a turn.
        """
        since = int(float(pending.get("started") or time.time()) * 1000) - 2000
        rows = []
        for attempt in range(2):
            try:
                rows = self.gateway.usage_events(self.session["id"], since)
            except Exception:   # an older gateway, a signed-out dashboard, or the network
                return None
            if rows:
                break
            if attempt == 0:
                self.wait(self.poll)
        route = routing(rows)
        self.output.route = route
        if route:
            self.output.event({"type": "system", "subtype": "model", "session_id": self.session["id"], **route})
        return route

    def approve(self, entry, card):
        details = {key: card[key] for key in ("command", "action", "reason", "workingDirectory", "machineId") if key in card}
        if self.bypass:
            self.output.event({"type": "notice", "text": "Auto-approved: " + json.dumps(details, ensure_ascii=False)})
            fresh = next((e for e in self.gateway.transcript(self.session["id"]) if e.get("id") == entry["id"]), None)
            if fresh:
                self.gateway.approval(self.session["id"], fresh, True)
            return
        key = json.dumps({k: v for k, v in details.items() if k != "reason"}, sort_keys=True)
        if key in self.allowed:
            self.output.event({"type": "notice", "text": "Allowed for this session: " + json.dumps(details, ensure_ascii=False)})
            fresh = next((e for e in self.gateway.transcript(self.session["id"]) if e.get("id") == entry["id"]), None)
            if fresh:
                self.gateway.approval(self.session["id"], fresh, True)
            return
        self.output.event({"type": "notice", "text": "Approval required: " + json.dumps(details, ensure_ascii=False)})
        if not self.output.interactive:
            raise GrokError("Approval required in Grok Bot. The pending request is saved; resume after deciding in the app.")
        self.report("blocked")
        answer = self.ask("  Allow this action? [y] once, [a] always this session, [N] deny ").strip().lower()
        if answer == "a":
            self.allowed.add(key)
        # Refresh to avoid acting on a stale card.
        fresh = next((e for e in self.gateway.transcript(self.session["id"]) if e.get("id") == entry["id"]), None)
        if fresh:
            self.gateway.approval(self.session["id"], fresh, answer in ("y", "yes", "a"))
        self.report("working")

    def stop(self):
        if not self.session:
            return
        with store.lease(self.session):
            self.session = store.load(self.session["id"], self.cwd)
            row = self.gateway.agent(self.session["id"])
            if not self.session.get("pending") and not (row and (row.get("isRunningTurn") or row.get("isRunning"))):
                return
            self.gateway.interrupt(self.session["id"])
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                row = self.gateway.agent(self.session["id"])
                if row and row.get("isRunningTurn") is False and not row.get("isRunning"):
                    pending = self.session.get("pending")
                    if pending:
                        self.session["messages"].append({"user": pending["text"], "assistant": self.output.answer,
                                                         "at": time.time(), "status": "interrupted"})
                    self.session["pending"] = None
                    store.save(self.session)
                    self.output.event({"type": "notice", "text": "Bot interrupted. Earlier file changes are preserved."})
                    return
                time.sleep(0.5)
            self.output.event({"type": "notice", "text": "Stop requested; the bot has not confirmed it yet. Your next message waits for it to finish."})


def choose_where(args, session):
    """--cloud or --where for this run, else a saved conversation's own mode, else the picker setting."""
    saved = (session.get("where") or (where.LOCAL if session.get("machine") else where.CLOUD)) if session else None
    wanted = where.CLOUD if args.cloud else args.where
    if saved and wanted and wanted != saved:
        if where.CLOUD in (saved, wanted):
            raise GrokError("This conversation works on " + ("the cloud computer" if saved == where.CLOUD else "this Mac")
                            + ". Start a new conversation to use " + wanted + ".")
        session["where"] = wanted   # local and auto share the same machine binding
    return wanted or saved or where.preferred()


def machine_for(gateway, requested, mode, session, output):
    """The Mac for local or auto work. A new auto conversation falls back to the cloud when the Mac is offline."""
    if session and session.get("pending") and session.get("machine") and requested == session["machine"]:
        # A submitted turn can still be watched without a connected desktop. Recheck on the next new turn.
        return {"machineId": requested, "label": session.get("machine_label"), "localToolPermission": "check on next turn"}
    try:
        return connect_machine(gateway, requested)
    except GrokError as exc:
        if mode != where.AUTO or session or requested:
            raise
        output.event({"type": "notice", "text": clean(str(exc)) + " Working on the cloud computer instead."})
        return None


# The footer's names for where Grok Bot works; Shift+Tab steps through them in this order.
WHERE_LABELS = {where.LOCAL: "Local", where.CLOUD: "Cloud", where.AUTO: "Any"}
WHERE_CYCLE = (where.LOCAL, where.CLOUD, where.AUTO)


def fixed_machine(conversation, wanted):
    """A saved conversation keeps its machine: local and auto share one, the cloud is separate."""
    return bool(conversation.session) and where.CLOUD in (wanted, conversation.where) and wanted != conversation.where


def set_where(conversation, wanted, gateway, connect=connect_machine):
    """Change where Grok Bot works for this conversation and its next turns."""
    machine = conversation.machine
    if wanted != where.CLOUD and machine is None:
        machine = connect(gateway)
    conversation.where = wanted
    conversation.machine = None if wanted == where.CLOUD else machine
    if conversation.session:
        conversation.session["where"] = wanted
        store.save(conversation.session)
    return conversation.machine


def switch_where(conversation, wanted, gateway, machine, output):
    """/where: show the mode, or change it. Returns the machine now in use."""
    if not wanted:
        print("Grok Bot works on " + where.WHERE.show(conversation.where) + ".")
        return machine
    if wanted not in where.WHERE.choices:
        print("Use /where local, /where auto, or /where cloud.")
        return machine
    if fixed_machine(conversation, wanted):
        print("This conversation's machine is fixed. Use /new, then /where " + wanted + ".")
        return machine
    set_where(conversation, wanted, gateway)
    print("Grok Bot now works on " + where.WHERE.show(wanted) + ".")
    return conversation.machine


def cycle_where(conversation, gateway):
    """Shift+Tab: the next of Local, Cloud and Any that this conversation allows.
    Returns the footer notice. It never waits for the app: an offline Mac is skipped."""
    start = WHERE_CYCLE.index(conversation.where) if conversation.where in WHERE_CYCLE else 0
    skipped = None
    for step in range(1, len(WHERE_CYCLE)):
        wanted = WHERE_CYCLE[(start + step) % len(WHERE_CYCLE)]
        if fixed_machine(conversation, wanted):
            continue
        try:
            set_where(conversation, wanted, gateway, connect=lambda g: select_machine(g.machines()))
        except GrokError:
            skipped = skipped or wanted
            continue
        return WHERE_LABELS[wanted] + ": " + where.DETAIL[wanted] + (
            " (this Mac is not connected)" if skipped else "")
    if conversation.session:
        return "This conversation stays " + ("on the cloud computer" if conversation.where == where.CLOUD
                                             else "on this Mac") + ". /new to switch."
    return "This Mac is not connected. Open Grok Bot to work locally."


def file_by_week(gateway):
    try:
        sections.organize(gateway)
    except Exception:
        pass    # sidebar grouping is cosmetic; the conversation never depends on it


def usage():
    import agent_picker as ap
    windows = ap.usage_cursor()
    if not windows:
        raise GrokError("No current usage reading. Check your Cursor login.")
    names = {"cr": "Cursor models", "ex": "External models", "gb": "Grok Bot weekly"}
    for window in windows:
        print(f"{names.get(window['label'], window['label']):18} {max(0, 100 - window['pct']):5.1f}% left  resets in {ap.until(window.get('resets'))}")
    return windows


def recap(session, exchanges=2, lines=12):
    """The end of a saved conversation, so a picked bot opens with its context on screen."""
    from grokbot_ui import fg
    color = sys.stdout.isatty()
    for message in (session.get("messages") or [])[-exchanges:]:
        print(fg("goal", "› ", color) + fg("text", clean(message.get("user", "")).strip(), color))
        answer = clean(message.get("assistant", "")).strip().splitlines()
        if answer:
            shown = answer[:lines] + (["…"] if len(answer) > lines else [])
            print(fg("note", "\n".join("  " + line for line in shown), color))
        print()
    if (session.get("pending") or {}).get("text"):
        print(fg("note", "Still working on: " + clean(session["pending"]["text"]).strip(), color) + "\n")


STANDING = "Standing instructions for this session (follow them as a system prompt):\n"


class IdleReplies:
    """Read a bot's follow-ups without blocking the composer or taking a turn."""

    def __init__(self, gateway):
        self.gateway = gateway
        self.inflight = None
        self.next_poll = 0

    def poll(self, cursor):
        """Called by the composer. Return an updated cursor and newly arrived text."""
        if self.inflight:
            requested, result = self.inflight
            try:
                entries = result.get_nowait()
            except Empty:
                return cursor, []
            self.inflight = None
            self.next_poll = time.monotonic() + (3 if entries is not None else 10)
            if entries is not None and cursor == requested:
                return self.follow(cursor, entries)
        if cursor and time.monotonic() >= self.next_poll:
            result = SimpleQueue()
            self.inflight = (cursor, result)
            threading.Thread(target=self.read, args=(cursor, result), daemon=True).start()
        return cursor, []

    def read(self, cursor, result):
        bot, ident = cursor
        entries = None
        try:
            tail = self.gateway.transcript(bot, limit=32)
            if len(tail) == 32 and not any(e.get("id") == ident for e in tail):
                tail = self.gateway.history(bot)
            entries = tail
        except (GrokError, OSError):
            pass
        finally:
            result.put(entries)

    @staticmethod
    def follow(cursor, entries):
        bot, ident = cursor
        for index, entry in enumerate(entries):
            if entry.get("id") == ident:
                break
        else:
            # The bot may be between reads or the tail no longer covers this turn.
            return cursor, []
        replies = []
        for entry in entries[index + 1:]:
            if entry.get("role") == "user":
                return None, replies
            text = without_marks(assistant_message(entry))
            if entry.get("id") and entry["id"] != cursor[1]:
                cursor = (bot, entry["id"])
            else:
                continue
            if text:
                replies.append(text)
        return cursor, replies


def conversation_log(entries, session):
    """("user", text) and ("bot", text) pairs from a bot's transcript, oldest first, as the
    user wrote and read them: without the CLI's added instructions or markers. Anything the
    user or bot wrote in the Grok Bot app is included too. A turn that is still pending
    stops at what the CLI has already shown, since watching it shows the rest."""
    pending = session.get("pending") or {}
    root, shown = pending.get("root"), set(pending.get("shown") or [])
    started = (pending.get("started") or 0) * 1000
    standing = STANDING + session["system"] + "\n\n" if session.get("system") else ""
    log, after = [], False
    for entry in entries:
        ident = entry.get("id")
        if pending:
            after = after or ident == root or (not root and isinstance(entry.get("timestampMs"), (int, float))
                                                and entry["timestampMs"] >= started)
            if after and ident != root and ident not in shown:
                continue
        if entry.get("role") == "user":
            text = entry_text(entry)
            text = text[len(standing):] if standing and text.startswith(standing) else text
            head, cut, _ = text.rpartition("\n\nCLI instructions: ")
            text = (head if cut else text).strip()
            if text:
                log.append(("user", text))
        else:
            text = without_marks(assistant_message(entry))
            if text:
                log.append(("bot", text))
    return log


def local_log(session):
    """The same pairs from the CLI's own saved copy, when Grok Bot cannot be read."""
    log = []
    for message in session.get("messages") or []:
        log += [("user", message.get("user", ""))] + ([("bot", message["assistant"])] if message.get("assistant") else [])
    if (session.get("pending") or {}).get("text"):
        log.append(("user", session["pending"]["text"]))
    return [(who, text) for who, text in log if str(text).strip()]


def show_history(gateway, session, out=None, follow=None):
    """Print the bot's whole conversation, read from Grok Bot, so a resumed bot opens
    with everything said in it on screen. Falls back to the CLI's saved turns."""
    from grokbot_ui import answer, fg, wrap
    out = out or sys.stdout
    color = out.isatty()
    if follow is not None:
        anchor = session.get("reply_anchor") if not session.get("pending") else None
        follow.reply_cursor = (session["id"], anchor) if anchor else None
    try:
        if session.get("harness") == "temporal":
            gateway.temporal_agents.add(session["id"])
        entries = gateway.history(session["id"])
        log = conversation_log(entries, session)
        if follow is not None and not session.get("pending"):
            ident = next((e["id"] for e in reversed(entries) if e.get("id")), None)
            if ident:
                follow.reply_cursor = (session["id"], ident)
    except Exception:   # an older gateway, the network, or a deleted bot
        log = local_log(session)
    def asked(text):
        def render(width):
            lines = wrap(text, width, first="› ", rest="  ").split("\n")
            return ("\n" + fg("goal", "› ", color) + fg("text", lines[0][2:], color)
                    + "".join("\n" + fg("text", line, color) for line in lines[1:]) + "\n")
        return render

    def answered(text):
        return lambda width: "\n" + answer(wrap(text, width), color) + "\n"

    for who, text in log:
        text = clean(text).strip()
        SCREEN.write(asked(text) if who == "user" else answered(text), out=out)
    return log


def keep_name(session):
    """Take up a name given to this conversation in /bots, so the next save keeps it."""
    if not session or not session.get("id"):
        return
    try:
        stored = store.load(session["id"])
    except Exception:       # deleted in /bots, or never saved
        return
    if stored.get("named"):
        session.update(title=stored.get("title"), named=True)


def resumed_line(session, width=None, color=None):
    """ "Resumed - <bot title>", centered in the pane."""
    from grokbot_ui import cell_width_of, fg, fit_cells
    width = width or shutil.get_terminal_size((100, 30)).columns
    color = sys.stdout.isatty() if color is None else color
    label, room = "Resumed - ", max(12, width - 1)
    name = bots.subject(session)
    if cell_width_of(label + name) > room:
        name = fit_cells(name, room - len(label))
    pad = max(0, (room - cell_width_of(label + name)) // 2)
    return " " * pad + fg("note", label, color) + fg("text", name, color)


def list_sessions(cwd):
    rows = store.sessions(str(cwd))
    for row in rows:
        pending = " · pending" if row.get("pending") else ""
        name = " · " + clean(row["reuse_name"]) if row.get("reuse_name") else ""
        print(f"{row['id']}  {clean(row.get('machine_label', 'cloud'))}{name}{pending}")
    if not rows:
        print("No saved conversations in this project.")


# The Grok Bot mascot: a round bot with an antenna and a dark visor, as pixel art.
# Each terminal row shows two pixel rows with half blocks, so 8 rows draw in 4.
MASCOT = ("......E......",
          "......S......",
          "..PHHHHHHHP..",
          ".PHDDDDDDDHP.",
          "SPDEEDDDEEDPS",
          "SPDEEDDDEEDPS",
          ".PPDDDDDDDPP.",
          "..SSSSSSSSS..")
MASCOT_COLORS = {"P": (240, 130, 175), "H": (255, 190, 215), "D": (44, 22, 52),
                 "E": (80, 230, 255), "S": (196, 84, 138)}
MASCOT_WIDTH = len(MASCOT[0])
# Clear the screen and the terminal's scrollback, then home the cursor, so the header
# and prompt start at the top of the pane with nothing older to scroll back to.
FRESH_SCREEN = "\x1b[2J\x1b[3J\x1b[H"
TIPS = (("/goal", "keep working until a task is done"),
        ("/resume", "pick up a saved conversation"),
        ("/where", "choose where Grok Bot works"),
        ("/usage", "show Cursor's usage"))


def mascot(color=True):
    """The mascot's four rows, each MASCOT_WIDTH cells. Without color, the
    same shape in plain block characters."""
    rows = []
    for top, bottom in zip(MASCOT[::2], MASCOT[1::2]):
        line = ""
        for upper, lower in zip(top, bottom):
            a, b = MASCOT_COLORS.get(upper), MASCOT_COLORS.get(lower)
            if not color:
                line += "█" if a and b else "▀" if a else "▄" if b else " "
            elif a and b:
                line += f"\x1b[38;2;{a[0]};{a[1]};{a[2]}m\x1b[48;2;{b[0]};{b[1]};{b[2]}m▀\x1b[0m"
            elif a:
                line += f"\x1b[38;2;{a[0]};{a[1]};{a[2]}m▀\x1b[0m"
            elif b:
                line += f"\x1b[38;2;{b[0]};{b[1]};{b[2]}m▄\x1b[0m"
            else:
                line += " "
        rows.append(line)
    return rows


def home(path):
    path = str(path)
    user = str(Path.home())
    return "~" + path[len(user):] if path == user or path.startswith(user + os.sep) else path


def banner(cwd, session=None, mode=None, out=None):
    """Clear the pane and print the header. It starts what a resize redraws."""
    out = out or sys.stdout
    tty = out.isatty()
    if tty:
        with SCREEN.muted():
            out.write(FRESH_SCREEN)
    SCREEN.clear()
    SCREEN.write(lambda width: banner_text(cwd, session, mode, tty, width if tty else 100), out=out)


def banner_text(cwd, session, mode, tty, columns):
    """Codex-style header: a rounded card with the mascot, the name and version,
    and the model, folder and session, then a few commands to try, for a pane columns wide."""
    from star_input import cell_width

    def paint(text, rgb, bold=False):
        return (("\x1b[1m" if bold else "") + f"\x1b[38;2;{';'.join(map(str, rgb))}m{text}\x1b[0m") if tty else text

    def cells(text):
        return sum(cell_width(ch) for ch in text)

    def fit(text, room):
        if cells(text) <= room:
            return text
        result = ""
        for ch in text:
            if cells(result) + cell_width(ch) > room - 1:
                break
            result += ch
        return result + "…"

    dim, ink, pink = (135, 135, 145), (225, 225, 230), (255, 190, 215)
    rows = [(("Grok Bot Agent", pink, True), (" (v" + VERSION + ")", dim, False)), ()]
    fields = [("model:", "Grok Bot · Auto"), ("directory:", clean(home(cwd)))]
    if mode:
        fields.append(("where:", where.WHERE.show(mode)))
    if session:
        fields.append(("session:", session["id"]))
    label = max(len(name) for name, _ in fields) + 1
    rows += [((name.ljust(label), dim, False), (value, ink, False)) for name, value in fields]

    # Leave the last terminal cell unused so no line wraps; the card holds the
    # mascot beside the text when there is room for both.
    inner = max(8, columns - 1 - 4)
    beside = inner >= MASCOT_WIDTH + 2 + 24
    art = mascot(tty) if beside or columns - 1 >= MASCOT_WIDTH else []
    gutter = MASCOT_WIDTH + 2 if beside else 0
    text_width = min(inner - gutter, max(sum(cells(part[0]) for part in row) for row in rows))
    lines = []
    if art and not beside:
        lines += art + [""]          # a narrow pane: the mascot above the card
    border = (90, 90, 100)
    lines.append(paint("╭" + "─" * (gutter + text_width + 2) + "╮", border))
    for index in range(max(len(rows), len(art) if beside else 0)):
        left = (art[index] if index < len(art) else " " * MASCOT_WIDTH) + "  " if beside else ""
        room, body, used = text_width, "", 0
        for text, rgb, bold in (rows[index] if index < len(rows) else ()):
            piece = fit(text, room - used) if room - used > 0 else ""
            body += paint(piece, rgb, bold) if piece else ""
            used += cells(piece)
        lines.append(paint("│", border) + " " + left + body + " " * (text_width - used) + " " + paint("│", border))
    lines.append(paint("╰" + "─" * (gutter + text_width + 2) + "╯", border))
    def wrap(text, room):
        """Word-wrapped lines of at most room cells; a word longer than a line is split."""
        out, line = [], ""
        for word in text.split():
            while cells(word) > room:
                take = ""
                for ch in word:
                    if cells(take) + cell_width(ch) > room:
                        break
                    take += ch
                if line:
                    out.append(line)
                out.append(take)
                line, word = "", word[len(take):]
            if line and cells(line) + 1 + cells(word) > room:
                out.append(line)
                line = ""
            line = (line + " " + word) if line else word
        return out + [line] if line else out

    # The intro and tips wrap in a narrow pane instead of being cut off.
    room = max(8, columns - 1 - 2)
    lines.append("")
    lines += ["  " + paint(line, dim) for line in wrap("To get started, describe a task or try one of these commands:", room)]
    lines.append("")
    for name, desc in TIPS:
        lead = name + " - "
        hang = cells(lead) if room - cells(lead) >= 12 else 0    # continuation lines line up after the dash
        body = wrap(desc, room - hang)
        if hang:
            first, more = [lead + body[0]], body[1:]
        else:
            first, more = wrap(lead + desc, room)[:1], wrap(lead + desc, room)[1:]
        head, rest = first[0][:len(name)], first[0][len(name):]
        lines.append("  " + (paint(head, (240, 130, 175), True) if name == "/goal" else paint(head, ink)) + paint(rest, dim))
        lines += ["  " + " " * hang + paint(line, dim) for line in more]
    # Explicit carriage returns also work when the previous CLI left ONLCR off.
    newline = "\r\n" if tty else "\n"
    return newline + newline.join(lines) + newline * 2


def piped(wait=0.2):
    """Whether stdin has input ready, so a prompt plus an idle open pipe never blocks."""
    try:
        from platform_runtime import pipe_ready
        return pipe_ready(sys.stdin.fileno(), wait)
    except (OSError, ValueError, TypeError, io.UnsupportedOperation):
        return True


def starployment_task(args, cwd, prompt):
    """Recognize the installed app's cloud-only stdin protocol and scratch layout."""
    support = Path.home() / "Library" / "Application Support"
    if (not args.cloud or args.output_format != "json" or args.prompt or args.bypass or args.system
            or cwd != Path.cwd() or not cwd.name.startswith("run-") or cwd.parent not in
            (support / "Starployment" / "agent_scratch", support / "JobHub" / "agent_scratch")):
        return None
    if prompt in ("Reply with exactly one word: ready. Do not use any tools.",
                  "Reply with exactly one word: ready"):
        return "Starployment Connection Test"
    header, _, batch = prompt.partition("\n\n")
    if (header.startswith("Classify each email for a job seeker's application tracker. Stages:\n")
            and '\nReply with JSON only: {"results":' in header and batch.startswith("[0] FROM: ")):
        return "Starployment Inbox"
    return None


def named_turn(conversation, name, prompt):
    machine = conversation.machine["machineId"] if conversation.machine else None
    with store.named_lease(name, conversation.cwd, conversation.where, machine, conversation.bypass,
                           conversation.system, integration="starployment" if conversation.starployment else None) as (binding, session):
        if not prompt and not (session and session.get("pending")):
            raise GrokError("--print requires a prompt or a pending session.")
        conversation.binding, conversation.reuse_name, conversation.session = binding, name, session
        try:
            conversation.turn(prompt or None)
        except BotMissing:
            if not session:
                raise
            # A confirmed deletion before sending is safe to replace. Uncertain
            # reads and missing conversations with pending work are left saved.
            conversation.session = None
            conversation.turn(prompt)


def reuse_name(value):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,47}", value):
        raise argparse.ArgumentTypeError("use 1 to 48 letters, digits, dots, underscores or hyphens")
    return value


def parser():
    p = argparse.ArgumentParser(prog="grokbot", description="Run agentic tasks using your Grok Bot usage, in a Cursor-style terminal.")
    p.add_argument("prompt", nargs="*", help="initial task")
    p.add_argument("-v", "--version", action="version", version="grokbot " + VERSION)
    p.add_argument("-p", "--print", action="store_true", dest="printing", help="run one task and exit")
    p.add_argument("--output-format", choices=("text", "json", "stream-json"), default="text")
    p.add_argument("--stream-partial-output", action="store_true", help="emit messages as they arrive in stream-json mode")
    p.add_argument("--verbose", action="store_true", help="show progress messages and tool calls on stderr in --print text mode")
    p.add_argument("--append-system-prompt", dest="system", metavar="TEXT",
                   help="standing instructions for this conversation, saved with it and sent with every turn")
    p.add_argument("-C", "--cd", "--workspace", dest="workspace", type=Path, default=Path.cwd(), help="local project directory")
    p.add_argument("-r", "--resume", nargs="?", const="latest", help="resume a saved project session; a pending task is observed without resending")
    p.add_argument("-c", "--continue", action="store_true", dest="continuing", help="resume the last project conversation")
    p.add_argument("--reuse", type=reuse_name, metavar="NAME",
                   help="reuse a named conversation for recurring --print tasks in this workspace")
    p.add_argument("--machine", help="registered machine ID or exact label")
    p.add_argument("--cloud", action="store_true", help="work on the bot's cloud computer instead of this Mac")
    p.add_argument("--where", choices=(where.LOCAL, where.AUTO, where.CLOUD),
                   help="this Mac, its cloud computer, or auto to choose per request (default: the picker's Grok Bot setting)")
    p.add_argument("--model", choices=("auto",), default="auto", help="Grok Bot manages model selection")
    p.add_argument("--timeout", type=float, default=1800, help="seconds to observe a turn before leaving it saved")
    p.add_argument("--dangerously-skip-permissions", "--yolo", action="store_true", dest="bypass",
                   help="approve every Grok Bot approval card automatically, including in --print mode")
    return p


def main(argv=None):
    args_in = list(sys.argv[1:] if argv is None else argv)
    command = args_in.pop(0) if args_in and args_in[0] in ("status", "whoami", "machines", "usage", "ls", "resume", "agent", "sections", "bots") else None
    args = parser().parse_args(args_in)
    cwd = args.workspace.expanduser().resolve()
    if not cwd.is_dir():
        parser().error("--workspace must be an existing directory")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser().error("--timeout must be finite and positive")
    if args.cloud and args.machine:
        parser().error("--cloud and --machine cannot be combined")
    if args.cloud and args.where not in (None, where.CLOUD):
        parser().error("--cloud and --where " + args.where + " cannot be combined")
    if args.where == where.CLOUD and args.machine:
        parser().error("--where cloud and --machine cannot be combined")
    if command == "bots" and args.printing:
        parser().error("bots is interactive; continue a bot non-interactively with -C <folder> --resume <id> --print")
    if args.output_format != "text" and not args.printing:
        parser().error("--output-format requires --print")
    if args.reuse and (not args.printing or args.resume or args.continuing or command):
        parser().error("--reuse requires --print and cannot be combined with --continue, --resume or a subcommand")
    gateway, conversation = Gateway(), None
    output = Output(args.output_format, interactive=not args.printing and sys.stdin.isatty(), verbose=args.verbose)
    rex_title = False
    streams = None      # stdout and stderr, while an interactive session keeps what it prints

    def show_pane_title(text=None):
        if rex_title:
            print("\x1b]2;" + pane_title(text) + "\x07", end="", flush=True)

    if command not in ("usage", "ls", "machines"):
        gateway.warm()      # EnsureSandBox overlaps the machine lookup and the user's typing
    try:
        if command == "usage":
            usage()
            return 0
        if command == "ls":
            list_sessions(cwd)
            return 0
        if command == "sections":
            count = sections.organize(gateway)
            print("Desktop sidebar already grouped by week." if count is None
                  else f"Filed CLI conversations into {count} weekly section{'s' if count != 1 else ''}.")
            return 0
        if command == "machines":
            for machine in gateway.machines():
                print(f"{machine['machineId']}  {clean(machine.get('label'))}  "
                      f"{'connected' if machine.get('connected') else 'offline'} · {machine.get('localToolPermission', 'ask')}")
            return 0
        if command in ("status", "whoami"):
            gateway.connect()
            machine = connect_machine(gateway, args.machine)
            print("Grok Bot gateway: connected\nLocal machine: " + clean(machine.get("label"))
                  + "\nLocal execution policy: " + machine.get("localToolPermission", "ask"))
            return 0
        session = None
        if command == "bots":
            rows, search = bots.browsable(), " ".join(args.prompt).strip()
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                hidden = bots.hidden_ids()
                print("\n".join(bots.listing(bots.matches([row for row in rows if row["id"] not in hidden], search))))
                return 0
            session = bots.pick(search, rows, gateway=gateway)
            if session is None:
                return 0
            args.prompt = []
            if session == bots.NEW:
                session = None      # n: a new conversation in this folder
            else:
                cwd = Path(session["cwd"])
        elif args.resume or args.continuing or command == "resume":
            ident = args.resume if args.resume not in (None, "latest") else None
            if command == "resume" and args.prompt:
                ident = args.prompt.pop(0)
            session = store.load(ident, str(cwd))
            if args.cloud and session.get("machine"):
                raise GrokError("This is a local-machine conversation. Resume without --cloud, or start a new cloud conversation.")
        mode = choose_where(args, session)
        machine = None if mode == where.CLOUD else machine_for(gateway, args.machine or (session or {}).get("machine"),
                                                               mode, session, output)
        if machine is None and mode != where.CLOUD:
            mode = where.CLOUD
        conversation = Conversation(gateway, output, cwd, machine, session, args.timeout, bypass=args.bypass,
                                    system=args.system)
        conversation.where = mode
        prompt = " ".join(args.prompt).strip()
        if args.printing and not sys.stdin.isatty() and not (session and session.get("pending")) and (not prompt or piped()):
            # Like claude -p: piped input alone is the task, and with a prompt it is the task's context.
            prompt = "\n\n".join(part for part in (prompt, sys.stdin.read().strip()) if part)
        if args.printing:
            integration = starployment_task(args, cwd, prompt) if not (session or args.reuse or command) else None
            if integration:
                # Only the local session binding uses the stable path. The
                # app's process stays in its disposable, empty directory.
                conversation.cwd = str(cwd.parent)
                conversation.starployment = True
            if integration or args.reuse:
                named_turn(conversation, integration or args.reuse, prompt)
                return 0
            if not prompt and not (session and session.get("pending")):
                parser().error("--print requires a prompt or a pending session")
            conversation.turn(prompt or None)
            return 0
        if not sys.stdin.isatty():
            raise GrokError("Use --print for non-interactive tasks.")
        from grokbot_ui import CursorInput, Working, answer, chip as ui_chip, fg as ui_fg, goal_line, wrap
        from star_input import Wake
        if sys.stdout.isatty():
            # Keep what this session prints, so a resize can redraw it at the new width.
            streams = sys.stdout, sys.stderr
            SCREEN.start()
            sys.stdout, sys.stderr = Recorder(sys.stdout, SCREEN), Recorder(sys.stderr, SCREEN)
        if rex_status.inside_rex() and sys.stdout.isatty():
            rex_title = True
            show_pane_title(saved_task(session))
        banner(cwd, session, mode)
        if session:
            # --resume, --continue, resume and bots open with the whole conversation on screen.
            show_history(gateway, session, follow=conversation)
            SCREEN.write(lambda width: "\n" + resumed_line(session, width) + "\n\n")
        editor = CursorInput(COMMANDS, history=[m["user"] for m in (session or {}).get("messages", [])],
                             image_dir=str(store.directory().parent / "attachments"))
        runner, draft = Working(editor), ""
        follow = IdleReplies(gateway)
        goal = Goal((session or {}).get("goal"))

        def idle():
            if not conversation.session or conversation.session.get("pending"):
                return
            conversation.reply_cursor, replies = follow.poll(conversation.reply_cursor)
            for reply in replies:
                safe = clean(reply)
                runner.emit(lambda width, safe=safe: "\n" + answer(wrap(safe, width), sys.stdout.isatty()))
            runner.flush(raw=True)

        def hint():
            current = conversation.machine
            right = [current.get("localToolPermission", "ask")] if current else []
            return (WHERE_LABELS.get(conversation.where, "Local")
                    + (" · shift+tab to switch" if editor.working is None else "")
                    + (" · " + goal.status() if goal.text else ""),
                    " · ".join(right + (["bypass permissions"] if args.bypass else [])))

        def save_goal():
            if conversation.session:
                conversation.session["goal"] = goal.data()
                store.save(conversation.session)

        def pursue():
            """Take turns toward the goal until the bot reports it complete or blocked.
            Each step is marked with the highlighted /goal chip, as is the working line."""
            summary = clean(goal.text.splitlines()[0])
            try:
                while goal.state == "running":
                    if editor.queued:
                        goal.pause("for your queued message")
                        break
                    text = goal.prompt()
                    editor.badge = f"goal · step {goal.step}"
                    print(goal_line(f" ◎ /goal · step {goal.step} ", summary))
                    output.answer = ""
                    try:
                        interrupted = working(text, title_text=goal.text)
                    except GrokError as exc:
                        print(clean(str(exc)), file=sys.stderr)
                        goal.pause("after an error")
                        break
                    if interrupted:
                        goal.pause("interrupted")
                        break
                    goal.finish(output.answer)
                    save_goal()
            finally:
                editor.badge = None
            save_goal()
            if goal.state == "complete":
                print(goal_line(" ✓ " + goal.status() + " ", summary) + "\n")
            elif goal.state == "blocked":
                print(ui_chip(" ◎ Goal blocked ") + " " + clean(goal.detail) + ui_fg("note", "  (reply, then /goal resume)") + "\n")
            elif goal.state == "paused":
                print(ui_fg("goal", "◎ Goal paused", True) + ui_fg("note", " " + goal.detail + ". /goal resume continues it.") + "\n")

        def working(text=None, title_text=None):
            """One turn on a thread with the input box still live (Codex style)."""
            nonlocal draft
            if text:
                show_pane_title(text if title_text is None else title_text)
            output.sink, conversation.wait, conversation.ask = runner.emit, runner.wait, runner.ask
            output.status = lambda label: setattr(editor, "status", label)
            try:
                draft = runner.run(lambda: conversation.turn(text), draft, cwd=str(cwd), hint=hint)
            finally:
                output.sink, conversation.wait, conversation.ask = None, time.sleep, lambda prompt: input(prompt)
                output.status = None
            if isinstance(runner.error, KeyboardInterrupt):
                # Interrupted: queued messages go back into the box instead of being sent.
                draft = "\n".join(editor.queued + ([draft] if draft else []))
                editor.queued.clear()
                conversation.stop()
            elif runner.error:
                raise runner.error
            return isinstance(runner.error, KeyboardInterrupt)

        def resume_working():
            try:
                working()
            except GrokError as exc:
                print(clean(str(exc)), file=sys.stderr)

        conversation.report("idle")
        if session and session.get("pending"):
            resume_working()
        while True:
            if not prompt and editor.queued:
                prompt = editor.queued.pop(0)
                editor.echo(prompt)
            elif not prompt:
                try:
                    prompt, draft = editor.read(cwd=str(cwd), initial=draft, hint=hint, idle=idle,
                                                on_mode=lambda: cycle_where(conversation, gateway)), ""
                except EOFError:
                    break
                except Wake as woke:
                    if woke.payload != "bots":
                        raise
                    # ← in an empty box: open the picker without leaving /bots in the transcript or history.
                    prompt = "/bots"
                if prompt is None:
                    break
            prompt = prompt.strip()
            if prompt.startswith("/"):
                verb, _, rest = prompt[1:].partition(" ")
                if verb in ("quit", "exit"):
                    break
                elif verb == "help":
                    print("\n".join("/" + name + (" " + arg if arg else "") + "  " + desc for name, arg, desc in COMMANDS))
                elif verb == "usage":
                    usage()
                elif verb == "sessions":
                    list_sessions(cwd)
                elif verb in ("new", "clear"):
                    conversation.session = None
                    conversation.reply_cursor = None
                    goal.clear()
                    show_pane_title()
                    banner(cwd, None, conversation.where)   # a fresh screen, like Claude Code's /clear
                    print("New conversation. Your next task creates a separate bot.")
                elif verb in ("resume", "bots"):
                    if verb == "bots":
                        resumed = bots.pick(rest.strip(), gateway=gateway)
                        keep_name(conversation.session)
                        if resumed is None:
                            prompt = ""     # back to the CLI, as it was
                            continue
                        if resumed == bots.NEW:
                            prompt = "/new"
                            continue
                        # Continue the bot in its own folder, the way Claude Code's /resume switches projects.
                        cwd = Path(resumed["cwd"])
                        conversation.cwd = str(cwd)
                    else:
                        resumed = store.load(rest.strip() or None, str(cwd))
                    mode = resumed.get("where") or (where.LOCAL if resumed.get("machine") else where.CLOUD)
                    machine = None if mode == where.CLOUD else machine_for(gateway, resumed["machine"], mode, resumed, output)
                    conversation.session, conversation.machine = resumed, machine
                    conversation.where = mode
                    goal = Goal(resumed.get("goal"))
                    show_pane_title(saved_task(resumed))
                    banner(cwd, resumed, mode)
                    show_history(gateway, resumed, follow=conversation)
                    SCREEN.write(lambda width, resumed=resumed: "\n" + resumed_line(resumed, width) + "\n\n")
                    if conversation.session.get("pending"):
                        resume_working()
                elif verb == "where":
                    switch_where(conversation, rest.strip(), gateway, conversation.machine, output)
                elif verb == "status":
                    print("Session: " + ((conversation.session or {}).get("id") or "new") + "\nWorkspace: " + str(cwd))
                elif verb == "stop":
                    conversation.stop()
                elif verb == "goal":
                    arg = rest.strip()
                    if arg in ("clear", "stop", "off"):
                        goal.clear()
                        save_goal()
                        print("Goal cleared.")
                    elif arg == "resume":
                        if goal.resume():
                            pursue()
                        else:
                            print("No goal to resume. Start one with /goal <objective>.")
                    elif arg:
                        goal.start(arg)
                        pursue()
                    elif goal.text:
                        print(goal.status() + ": " + clean(goal.text) + (" (" + clean(goal.detail) + ")" if goal.detail else ""))
                    else:
                        print("No goal. Start one with /goal <objective>.")
                elif verb == "model":
                    last = next((m.get("route") for m in reversed((conversation.session or {}).get("messages", []))
                                 if m.get("route")), None)
                    print("Grok Bot · Auto. Grok Bot chooses the model for each turn."
                          + ("\nLast turn:\n" + route_line(last) if last else ""))
                else:
                    print("Unknown command. Use /help.")
            elif prompt:
                output.answer = ""
                title_text = prompt
                attachments = editor.attached(prompt)
                for number, path in editor.images.items():
                    prompt = prompt.replace("[Image #" + str(number) + "]", json.dumps(path))
                if attachments:
                    prompt += "\nAttached local file paths: " + json.dumps(attachments)
                try:
                    working(prompt, title_text=title_text)
                except GrokError as exc:
                    print(clean(str(exc)), file=sys.stderr)
            prompt = ""
        return 0
    except KeyboardInterrupt:
        if conversation and not conversation.binding:
            try:
                conversation.stop()
            except GrokError:
                print("Could not confirm interruption. The bot may still be working; inspect it in Grok Bot.", file=sys.stderr)
        return 130
    except (GrokError, OSError) as exc:
        if args.output_format != "text":
            print(json.dumps({"type": "result", "is_error": True, "subtype": "error", "result": str(exc),
                              "session_id": ((conversation.session or {}) if conversation else {}).get("id")}))
        else:
            print("grokbot: " + clean(str(exc)), file=sys.stderr)
        return 1
    finally:
        if streams:
            sys.stdout, sys.stderr = streams
            SCREEN.stop()
        if conversation:
            conversation.release()
        if rex_title:
            rex_status.report("clear")
            print("\x1b]2;\x07", end="", flush=True)


if __name__ == "__main__":
    from platform_runtime import configure_stdio
    configure_stdio()
    sys.exit(main())
