"""Browse saved CLI bots across every workspace and pick one to continue.

The desktop sidebar names each CLI bot after its conversation ("CLI · Vercel setup").
JobHub's scratch runs ("run-…") and the one-line smoke tests agents send to
check the CLI works ("Reply with exactly the word OK…") are automated noise
there, so the browser leaves them out. Bots started from any other folder,
the home folder included, are the user's own and stay listed.
"""

import os
from pathlib import Path
import re
import shutil
import sys
import threading
import time

import grokbot_sessions as store
from star_input import cell_width, fuzzy

RESET = "\x1b[0m"
CONTROL = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))|[\x00-\x08\x0b-\x1f\x7f]")
INK, DIM, PINK, RULE = (225, 225, 230), (135, 135, 145), (240, 130, 175), (70, 70, 76)
GREEN, BLUE, GREY = (130, 215, 150), (59, 130, 246), (128, 128, 128)   # working, unread and read, as in Codex
# Title colors only tell bots apart, as in Codex: each bot keeps one for life,
# picked from its id. They say nothing about state, and two bots may share one.
PALETTE = ((240, 170, 120), (190, 160, 240), (235, 140, 170), (160, 220, 140),
           (130, 190, 240), (230, 210, 130), (120, 210, 200), (225, 150, 225))
UNREAD_SLACK = 5    # seconds: the CLI saves a turn just after Grok Bot logs its last activity
BAR, BAR_TEXT = (240, 130, 175), (30, 18, 26)          # the selection bar and the active tab
NAME_PREFIX = "CLI · "   # how Grok Bot's sidebar marks bots the CLI made, as grokbot.NAME_PREFIX


def title(row):
    """The bot's sidebar name without the "CLI · " prefix."""
    return CONTROL.sub("", row.get("reuse_name") or Path(row["cwd"]).name or row["cwd"])


# How agents' smoke tests open: "Reply with exactly the word OK", "Reply with JSON only: …".
PROBE = re.compile(r"\s*reply with (?:exactly|just|only|json|one word)\b", re.IGNORECASE)


def probe(row):
    """A smoke test: one prompt, or one /goal, that only asks for a fixed reply."""
    asked = [str(m.get("user", "")) for m in row.get("messages") or []]
    if row.get("pending"):
        asked.append(str(row["pending"].get("text") or ""))
    # A /goal's steps are sent for it, so the goal itself is the one prompt.
    goal = [text for text in asked if text.startswith(("[Goal]", "[Goal, step "))]
    asked = [text for text in asked if text not in goal]
    if goal:
        asked.append(str((row.get("goal") or {}).get("text") or goal[0]))
    return len(asked) == 1 and bool(PROBE.match(asked[0]))


def hidden(row):
    return Path(row["cwd"]).name.startswith("run-") or probe(row)


def identity(ident):
    """A bot's title color: FNV-1a of its id, so it never depends on its name or place in the list."""
    value = 0xcbf29ce484222325
    for byte in str(ident).encode():
        value = ((value ^ byte) * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF
    return PALETTE[value % len(PALETTE)]


def seen_path():
    return store.directory().parent / "seen.json"


def seen():
    """When each bot was last opened from the picker, in seconds."""
    try:
        import json
        data = json.loads(seen_path().read_text())
        return {key: float(value) for key, value in data.items()} if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def mark_seen(ident, now=None):
    marks = seen()
    marks[ident] = time.time() if now is None else now
    try:
        store.write_json(seen_path(), marks)
    except OSError:
        pass


def hidden_path():
    return store.directory().parent / "hidden.json"


def hidden_ids():
    """Bots hidden from the picker with ← Hide. They stay in Grok Bot and on disk."""
    try:
        import json
        data = json.loads(hidden_path().read_text())
        return {str(ident) for ident in data} if isinstance(data, list) else set()
    except (OSError, ValueError, TypeError):
        return set()


def set_hidden(ident, hide):
    ids = hidden_ids()
    ids = ids | {ident} if hide else ids - {ident}
    try:
        store.write_json(hidden_path(), sorted(ids))
    except OSError:
        pass
    return ids


def unread(row, remote, marks):
    """Grok Bot did something after the CLI last showed this bot, it was last
    opened here, or it was last viewed in the app."""
    activity = (remote.get("lastActivityAt") or 0) / 1000
    looked = max(row.get("updated") or 0, marks.get(row["id"], 0), (remote.get("lastViewedAt") or 0) / 1000)
    return activity > looked + UNREAD_SLACK


def last_task(row):
    messages = row.get("messages") or []
    pending = (row.get("pending") or {}).get("text")
    text = pending or (messages[-1].get("user", "") if messages else "")
    if text.startswith(("[Goal]", "[Goal, step ")):
        text = (row.get("goal") or {}).get("text") or text
    return " ".join(CONTROL.sub(" ", str(text)).split())


def browsable():
    """Saved bots worth continuing, newest first: not hidden, workspace still present."""
    return [row for row in store.sessions() if not hidden(row) and Path(row["cwd"]).is_dir()]


def ago(seconds):
    seconds = max(0, int(seconds))
    for size, unit in ((86400 * 7, "w"), (86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= size:
            return f"{seconds // size}{unit}"
    return "now"


def when(seconds):
    age = ago(seconds)
    return "just now" if age == "now" else age + " ago"


def shorten(path):
    user = str(Path.home())
    path = str(path)
    return "~" + path[len(user):] if path == user or path.startswith(user + os.sep) else path


def where_label(row):
    return "cloud" if not row.get("machine") else (row.get("where") or "local")


def haystack(row):
    users = " ".join(str(m.get("user", "")) for m in (row.get("messages") or [])[-6:])
    return " ".join((str(row.get("title") or ""), title(row), row["cwd"], last_task(row), users))


def matches(rows, query):
    """The rows that match, still newest first."""
    return [row for row in rows if not query or fuzzy(query, haystack(row)) is not None]


def fit(text, room):
    if room <= 0:
        return ""
    out, used = "", 0
    for ch in text:
        width = cell_width(ch)
        if used + width > room:
            return out[:-1] + "…" if out else ""
        out, used = out + ch, used + width
    return out


def cells(text):
    return sum(cell_width(ch) for ch in text)


def paint(text, rgb, bold=False, back=None, color=True):
    if not color or not text:
        return text
    return (("\x1b[1m" if bold else "") + (f"\x1b[48;2;{';'.join(map(str, back))}m" if back else "")
            + f"\x1b[38;2;{';'.join(map(str, rgb))}m" + text + RESET)


class Live:
    """Which bots are really running, read from Grok Bot once, in the background.

    A saved pending task only means a CLI stopped watching a turn. The bot may
    have finished long ago, so the picker asks Grok Bot instead of trusting it.
    """

    def __init__(self, gateway, rows, start=True):
        self.roster, self.done, self.failed = {}, not start, False
        self.marks = seen() if start else {}
        if start:
            threading.Thread(target=self.load, args=(gateway, rows), daemon=True).start()

    def load(self, gateway, rows):
        try:
            roster = {row["id"]: row for row in gateway.agents()}
            for row in rows:
                # Temporal bots answer through their own status call, not the roster.
                if row.get("harness") == "temporal" and row["id"] not in roster:
                    gateway.temporal_agents.add(row["id"])
                    status = gateway.agent(row["id"])
                    if status:
                        roster[row["id"]] = status
            self.roster = roster
        except Exception:
            self.failed = True
        finally:
            self.done = True

    def state(self, row):
        """working (running now), ready (something you have not seen yet), pending
        (a saved task whose state is unknown yet), or idle."""
        remote = self.roster.get(row["id"])
        if remote and (remote.get("isRunningTurn") or remote.get("isRunning") or remote.get("isComposingMessage")):
            return "working"
        if remote and unread(row, remote, self.marks):
            return "ready"
        if row.get("pending"):
            return "ready" if remote is not None else "pending"
        return "idle"

    def name(self, row):
        """The bot's name in Grok Bot when someone renamed it there."""
        name = str((self.roster.get(row["id"]) or {}).get("name") or "")
        return " ".join(CONTROL.sub(" ", name).split()) if name and not name.startswith("CLI · ") else ""


OFFLINE = Live(None, [], start=False)    # no status reads: every saved task stays "pending"


def subject(row, live=OFFLINE):
    """What the conversation is about: its name, or the first thing asked in it."""
    if live.name(row):
        return live.name(row)
    if row.get("title"):        # the title Grok Bot gave the conversation, also its sidebar name
        return " ".join(CONTROL.sub(" ", str(row["title"])).split())
    if row.get("reuse_name"):
        return title(row)
    messages = row.get("messages") or []
    first = (messages[0].get("user", "") if messages else "") or (row.get("pending") or {}).get("text") or ""
    if first.startswith(("[Goal]", "[Goal, step ")):
        first = (row.get("goal") or {}).get("text") or first
    return " ".join(CONTROL.sub(" ", str(first)).split()) or "(no messages)"


# The tabs under the header, as in Codex's command center. Tab cycles them.
FILTERS = (("All", lambda row, state: True), ("Working", lambda row, state: state == "working"),
           ("Ready", lambda row, state: state == "ready"),
           ("Local", lambda row, state: bool(row.get("machine"))), ("Cloud", lambda row, state: not row.get("machine")))


def folders(rows):
    """Every folder with a saved bot, the one used most recently first."""
    return list(dict.fromkeys(row["cwd"] for row in rows))


class View:
    """What the picker shows: the search, the tab, the folder, grouping, and the selection.
    By default every folder's bots are in one list, newest first."""

    def __init__(self, query="", live=OFFLINE, hidden=None):
        self.query, self.searching, self.tab, self.grouped, self.live = query, False, 0, False, live
        self.hidden = set(hidden or ())   # ids hidden with ← Hide
        self.show_hidden = False          # list the hidden bots instead of the others
        self.menu = None                  # the ← menu: {"index": n, "confirm": bool, "rename": text}
        self.notice = ""                  # what the last menu action did
        self.jobs = []                    # deletes and renames still talking to Grok Bot
        self.folder = None      # None: all folders
        self.by_name = False    # s: sort by title A to Z instead of newest first
        self.index = self.top = 0

    def in_folder(self, row):
        return (self.folder is None or row["cwd"] == self.folder) and (row["id"] in self.hidden) == self.show_hidden

    def cycle_folder(self, rows, step):
        """f and F: step through all folders, then each folder, newest first."""
        choices = [None] + folders(rows)
        at = choices.index(self.folder) if self.folder in choices else 0
        self.folder, self.index, self.top = choices[(at + step) % len(choices)], 0, 0

    def shown(self, rows):
        shown = [row for row in matches(rows, self.query)
                 if self.in_folder(row) and FILTERS[self.tab][1](row, self.live.state(row))]
        return sorted(shown, key=lambda row: subject(row, self.live).casefold()) if self.by_name else shown

    def entries(self, rows):
        """Display order: ("group", folder, count) headings and ("item", row) lines.
        Folders come in order of their newest bot, and each folder's bots newest first."""
        shown = self.shown(rows)
        if not self.grouped:
            return [("item", row) for row in shown]
        groups = {}
        for row in shown:
            groups.setdefault(row["cwd"], []).append(row)
        out = []
        for folder, members in groups.items():
            out += ([("gap",)] if out else []) + [("group", folder, len(members))] + [("item", row) for row in members]
        return out


# The dot is the state; the title color is only the bot's identity.
DOTS = {"working": ("● ", GREEN), "ready": ("● ", BLUE), "pending": ("◌ ", GREY), "idle": ("○ ", GREY)}


def item_line(row, selected, grouped, width, now, color=True, live=OFFLINE):
    """One bot: a status dot, what it is about, and on the right its age (and folder when ungrouped)."""
    dot, dot_color = DOTS[live.state(row)]
    ink = identity(row["id"])
    age = ago(now - row.get("updated", now))
    right = (age if grouped else (Path(row["cwd"]).name or row["cwd"]) + " · " + age) + " "
    lead = "› " if selected else "  "
    if selected:
        dot = "● " if dot == "○ " else dot
    room = width - cells(lead + dot) - cells(right) - 2
    text = fit(subject(row, live), room)
    gap = " " * max(1, width - cells(lead + dot + text) - cells(right))
    if selected:
        return paint(lead + dot + text + gap + right, BAR_TEXT, True, BAR, color)
    return (paint(lead, DIM, color=color) + paint(dot, dot_color, color=color)
            + paint(text, ink, color=color) + gap + paint(right, DIM, color=color))


STATES = {"working": "working now", "ready": "new since you last opened it", "pending": "unopened task, checking…"}


def details(row, now, width, color=True, live=OFFLINE):
    """The selected bot's folder, age, place and last task, under the list."""
    turns = len(row.get("messages") or [])
    facts = [shorten(row["cwd"]), when(now - row.get("updated", now)), where_label(row),
             f"{turns} turn{'s' if turns != 1 else ''}"]
    state = live.state(row)
    if state in STATES:
        facts.append("unopened task" if state == "pending" and live.done else STATES[state])
    head = paint(fit(" · ".join(facts), width), DIM, color=color)
    last = last_task(row)
    tail = paint(fit("Last: " + last, width), DIM, color=color) if last and last != subject(row, live) else ""
    return [head, tail]


def tabs(rows, view, width, color=True):
    """The tab row, wrapped onto more lines when the pane is too narrow for all of them."""
    matched = [row for row in matches(rows, view.query) if view.in_folder(row)]
    lines, line, used = [], "", 0
    for number, (name, keep) in enumerate(FILTERS):
        count = "…" if name in ("Working", "Ready") and not view.live.done else \
            sum(1 for row in matched if keep(row, view.live.state(row)))
        label = fit(f" {name} {count} ", width)
        if used and used + cells(label) > width:
            lines.append(line)
            line, used = "", 0
        line += (paint(label, BAR_TEXT, True, BAR, color) if number == view.tab else paint(label, DIM, color=color))
        used += cells(label)
        if used + 2 <= width:
            line, used = line + "  ", used + 2
    return lines + [line]


def keys_lines(view, width, color=True):
    """The key hints, wrapped onto a second line in a narrow pane rather than cut."""
    pairs = ([("esc", "done"), ("↑/↓", "move"), ("enter", "open")] if view.searching else
             [("→", "back to CLI"), ("←", "manage"), ("↑/↓", "move"), ("enter", "open"), ("tab", "filter"),
              ("/", "search"),
              ("f", "folder"), ("g", "group"), ("s", "sort"), ("n", "new")])
    lines, line, used = [], "", 0
    for key, label in pairs:
        piece = key + " " + label
        if used and used + 3 + cells(piece) > width:
            lines.append(line)
            line, used = "", 0
        gap = "   " if used else ""
        line += paint(gap, DIM, color=color) + paint(key, INK, True, color=color) + paint(" " + label, DIM, color=color)
        used += cells(gap + piece)
    return lines + [line]


def menu_items(view, row):
    """The ← menu for the selected bot: (action, label) pairs."""
    if view.show_hidden:
        items = [("unhide", "Unhide"), ("rename", "Rename"), ("delete", "Delete (also in Grok Bot)")] if row else []
        return items + [("visible", "Back to visible bots")]
    items = [("rename", "Rename"), ("delete", "Delete (also in Grok Bot)"), ("hide", "Hide")] if row else []
    return items + [("hidden", f"Show hidden bots ({len(view.hidden)})")]


def menu_lines(view, row, width, color=True):
    """The ← menu, in place of the selected bot's details."""
    name = subject(row, view.live) if row else "No bot selected"
    lines = [paint(fit("Manage: " + name, width), INK, True, color=color)]
    if view.menu.get("rename") is not None:
        text = view.menu["rename"]
        room = max(1, width - cells("New name: ") - 1)
        shown = text[-room:] if cells(text) > room else text     # keep the end, where typing happens
        lines += [paint("New name: ", DIM, color=color) + paint(shown, INK, True, color=color)
                  + paint("▏", PINK, color=color),
                  "", paint("enter", INK, True, color=color) + paint(" save   ", DIM, color=color)
                  + paint("ctrl+u", INK, True, color=color) + paint(" clear   ", DIM, color=color)
                  + paint("esc", INK, True, color=color) + paint(" cancel", DIM, color=color)]
        return lines
    if view.menu.get("confirm"):
        lines += [paint(fit("Delete this bot here and in the Grok Bot app? This cannot be undone.", width), PINK, color=color),
                  "", paint("enter", INK, True, color=color) + paint(" delete   ", DIM, color=color)
                  + paint("esc", INK, True, color=color) + paint(" cancel", DIM, color=color)]
        return lines
    items = menu_items(view, row)
    view.menu["index"] = max(0, min(view.menu["index"], len(items) - 1))
    for number, (_, label) in enumerate(items):
        if number == view.menu["index"]:
            lines.append(paint(fit("› " + label, width).ljust(min(width, 34)), BAR_TEXT, True, BAR, color))
        else:
            lines.append(paint(fit("  " + label, width), INK, color=color))
    return lines + ["", paint("↑/↓", INK, True, color=color) + paint(" choose   ", DIM, color=color)
                    + paint("enter", INK, True, color=color) + paint(" do it   ", DIM, color=color)
                    + paint("esc", INK, True, color=color) + paint(" close", DIM, color=color)]


def act(view, rows, row, action, gateway=None):
    """Do a ← menu action. Returns the notice to show."""
    if action == "hide":
        view.hidden = set_hidden(row["id"], True)
        return "Hidden: " + subject(row, view.live) + ". ← Show hidden bots to see it again."
    if action == "unhide":
        view.hidden = set_hidden(row["id"], False)
        return "Unhidden: " + subject(row, view.live)
    if action in ("hidden", "visible"):
        view.show_hidden = action == "hidden"
        view.index = view.top = 0
        return ""
    if action == "delete":
        # The bot leaves the list at once and Grok Bot is asked in the background, so
        # the picker never stalls on the network; a refusal puts the bot back.
        name, at = subject(row, view.live), rows.index(row)
        rows.remove(row)

        def finish(ok, error):
            if not ok:            # the network, a signed-out account, a refusal
                rows.insert(min(at, len(rows)), row)
                return "Not deleted: " + name + ": " + CONTROL.sub(" ", str(error))
            store.remove(row["id"])
            if row["id"] in view.hidden:
                view.hidden = set_hidden(row["id"], False)
            return "Deleted: " + name

        background(view, lambda: connected(gateway, row).delete(row["id"]), finish)
        return "Deleting: " + name + "…"
    return ""


def connected(gateway, row):
    if gateway is None:
        from grokbot_gateway import Gateway
        gateway = Gateway()
    if row.get("harness") == "temporal":
        gateway.temporal_agents.add(row["id"])
    return gateway


def rename(view, row, text, gateway=None):
    """Give a bot a name of the user's own, here at once and in Grok Bot in the
    background. A named bot keeps it: the CLI stops naming it after its replies."""
    name = " ".join(CONTROL.sub(" ", text).split())
    if not name:
        return "Not renamed: the name is empty."
    row["title"], row["named"] = name, True
    try:
        # Written straight to the file: saving would mark the bot as just updated.
        stored = store.load(row["id"])
        stored.update(title=name, named=True)
        store.write_json(store.directory() / (row["id"] + ".json"), stored)
    except Exception:
        pass
    app_name = NAME_PREFIX + name
    if row["id"] in view.live.roster:
        view.live.roster[row["id"]] = {**view.live.roster[row["id"]], "name": app_name}

    def finish(ok, error):
        return ("Renamed: " + name) if ok else \
            "Renamed here, not in Grok Bot: " + CONTROL.sub(" ", str(error))

    background(view, lambda: connected(gateway, row).rename(row["id"], app_name, force=True), finish)
    return "Renaming: " + name + "…"


def background(view, work, finish):
    """Run work on a thread; settle() hands its outcome to finish on the picker's own thread."""
    job = {"done": False, "finish": finish}

    def run():
        try:
            work()
            job["outcome"] = (True, None)
        except Exception as exc:
            job["outcome"] = (False, exc)
        job["done"] = True

    job["thread"] = threading.Thread(target=run, daemon=True)
    view.jobs.append(job)
    job["thread"].start()


def settle(view, wait=None):
    """Finish the jobs that are done (all of them, waiting up to wait seconds, when given).
    Returns whether any finished."""
    if wait is not None:
        deadline = time.monotonic() + wait
        for job in view.jobs:
            job["thread"].join(max(0, deadline - time.monotonic()))
    done = [job for job in view.jobs if job["done"]]
    for job in done:
        view.jobs.remove(job)
        view.notice = job["finish"](*job["outcome"])
    return bool(done)


def render(rows, view, width, height, now=None, color=True):
    """The whole picker screen as exactly height lines, scrolled so the selection shows."""
    now = time.time() if now is None else now
    entries = view.entries(rows)
    items = [number for number, entry in enumerate(entries) if entry[0] == "item"]
    view.index = min(view.index, max(0, len(items) - 1))
    head_title = "Grok Bot command center"
    place = "All folders" if view.folder is None else (Path(view.folder).name or view.folder)
    folder = ("   Folder: " + place + ("  · grouped" if view.grouped else "") + ("  · A–Z" if view.by_name else "")
              + ("  · hidden bots" if view.show_hidden else ""))
    head = [paint(fit(head_title, width), INK, True, color=color)
            + paint(fit(folder, width - cells(head_title)), PINK if view.folder else DIM, color=color)
            + paint(fit("  f", width - cells(head_title + folder)), DIM, color=color),
            *tabs(rows, view, width, color), paint("─" * width, RULE, color=color)]
    if view.searching or view.query:
        head.append(paint("/ ", PINK, True, color=color) + paint(fit(view.query, width - 3), INK, color=color)
                    + (paint("▏", PINK, color=color) if view.searching else ""))
    head.append("")
    selected = entries[items[view.index]][1] if items else None
    if view.menu is not None:
        foot = menu_lines(view, selected, width, color)
    else:
        foot = (details(selected, now, width, color, view.live) if selected else ["", ""]) + [""] + keys_lines(view, width, color)
        if view.notice:
            foot[1] = paint(fit(view.notice, width), PINK, color=color)
    room = max(1, height - len(head) - len(foot) - 1)
    body = []
    for number, entry in enumerate(entries):
        if entry[0] == "gap":
            body.append("")
        elif entry[0] == "group":
            label = fit(shorten(entry[1]), width - 6)
            body.append(paint(label, DIM, color=color) + paint(f"  {entry[2]}", DIM, color=color))
        else:
            body.append(item_line(entry[1], items and number == items[view.index], view.grouped, width, now, color,
                                  view.live))
    if not entries:
        body.append(paint("  No hidden bots. ← for the menu." if view.show_hidden and not (view.query or view.tab) else
                          "  No saved bots match." if view.query or view.tab else
                          "  No saved bots outside star and run-* yet.", DIM, color=color))
    if items:
        line = items[view.index]
        # Keep the folder heading in view along with its first bot.
        above = line - 1 if view.grouped and line and entries[line - 1][0] == "group" else line
        view.top = min(max(view.top, line - room + 1), above)
    view.top = max(0, min(view.top, max(0, len(body) - room)))
    window = body[view.top:view.top + room]
    more = paint("↓", DIM, color=color) if view.top + room < len(body) else ""
    lines = head + window + [""] * (room - len(window)) + [more] + foot
    return lines[:height]


NEW = "new"


def pick(query="", rows=None, out=None, gateway=None):
    """Let the user choose a saved bot. Returns its session, NEW for a new
    conversation, or None when the user goes back. With a gateway, each bot's
    real state is read from Grok Bot while the list is already on screen."""
    from platform_runtime import Terminal
    rows = browsable() if rows is None else rows
    out = out or sys.stdout
    view = View(query, Live(gateway, rows) if gateway else OFFLINE, hidden_ids())
    terminal = Terminal()
    out.write("\x1b[?1049h\x1b[?25l")
    try:
        with terminal:
            drawn = None
            while True:
                if settle(view):
                    drawn = None
                    view.index = max(0, min(view.index, len(view.shown(rows)) - 1))
                size = shutil.get_terminal_size((100, 30))
                if drawn != size or not view.live.done or view.jobs:
                    width, height = drawn = size
                    lines = render(rows, view, width - 1, height)
                    out.write("\x1b[H" + "\r\n".join(line + "\x1b[K" for line in lines) + "\x1b[J")
                    out.flush()
                entries = view.entries(rows)
                items = [entry[1] for entry in entries if entry[0] == "item"]
                # Wait briefly for a key, so a resize or zoom redraws at once and Grok Bot's
                # statuses show as they arrive, instead of only after the next key.
                wait = getattr(terminal, "wait", None)
                if wait and not wait(0.15 if not view.live.done or view.jobs else 0.1):
                    continue
                drawn = None          # a key: draw its result
                key = terminal.read_key()
                view.notice = ""
                selected = items[view.index] if items else None
                if view.menu is not None:
                    actions = menu_items(view, selected)
                    if view.menu.get("rename") is not None:
                        text = view.menu["rename"]
                        if key in ("\r", "\n"):
                            view.menu = None
                            view.notice = rename(view, selected, text, gateway)
                        elif key in ("esc", "\x03", "\x04"):
                            view.menu = None
                        elif key in ("\x7f", "\x08"):
                            view.menu["rename"] = text[:-1]
                        elif key == "\x15":
                            view.menu["rename"] = ""
                        elif key.startswith("paste:"):
                            view.menu["rename"] = text + " ".join(key[6:].split())
                        elif len(key) == 1 and key.isprintable():
                            view.menu["rename"] = text + key
                        continue
                    if view.menu.get("confirm"):
                        if key in ("\r", "\n"):
                            view.notice = act(view, rows, selected, "delete", gateway)
                            view.index = max(0, min(view.index, len(view.shown(rows)) - 1))
                        view.menu = None            # any other key cancels
                    elif key in ("up", "k", "\x10"):
                        view.menu["index"] = max(0, view.menu["index"] - 1)
                    elif key in ("down", "j", "\x0e"):
                        view.menu["index"] = min(len(actions) - 1, view.menu["index"] + 1)
                    elif key in ("\r", "\n"):
                        action = actions[view.menu["index"]][0]
                        if action == "delete":
                            view.menu["confirm"] = True
                        elif action == "rename":
                            view.menu["rename"] = subject(selected, view.live)
                        else:
                            view.menu = None
                            view.notice = act(view, rows, selected, action, gateway)
                            view.index = max(0, min(view.index, len(view.shown(rows)) - 1))
                    elif key in ("esc", "left", "right", "q", "\x03", "\x04"):
                        view.menu = None
                    continue
                if key == "left":
                    view.menu, view.searching = {"index": 0, "confirm": False}, False
                    continue
                if key in ("\r", "\n"):
                    if items:
                        mark_seen(items[view.index]["id"])
                        return items[view.index]
                elif key in ("up", "\x10") or (key == "k" and not view.searching):
                    view.index = max(0, view.index - 1)
                elif key in ("down", "\x0e") or (key == "j" and not view.searching):
                    view.index = min(len(items) - 1, view.index + 1)
                elif view.searching:
                    if key == "esc":
                        view.searching = False
                    elif key in ("\x7f", "\x08"):
                        view.query, view.index = view.query[:-1], 0
                        view.searching = bool(view.query)
                    elif key == "\x15":
                        view.query, view.index = "", 0
                    elif key.startswith("paste:"):
                        view.query, view.index = view.query + " ".join(key[6:].split()), 0
                    elif len(key) == 1 and key.isprintable():
                        view.query, view.index = view.query + key, 0
                    elif key in ("\x03", "\x04"):
                        return None
                elif key in ("esc", "right", "q", "\x03", "\x04"):   # ← opened it, → returns to the CLI
                    if view.query and key == "esc":
                        view.query, view.index = "", 0     # the first Esc clears the search
                    else:
                        return None
                elif key == "\t":
                    view.tab, view.index, view.top = (view.tab + 1) % len(FILTERS), 0, 0
                elif key in ("f", "F"):
                    view.cycle_folder(rows, 1 if key == "f" else -1)
                elif key == "g":
                    view.grouped, view.top = not view.grouped, 0
                elif key == "s":
                    view.by_name, view.index, view.top = not view.by_name, 0, 0
                elif key == "n":
                    return NEW
                elif key in ("\x7f", "\x08"):
                    view.query, view.index = view.query[:-1], 0
                elif key == "/":
                    view.searching = True
                elif key.startswith("paste:") or (len(key) == 1 and key.isprintable() and key != " "):
                    view.searching = True
                    view.query, view.index = view.query + (" ".join(key[6:].split()) if key.startswith("paste:") else key), 0
    except KeyboardInterrupt:
        return None
    finally:
        out.write("\x1b[?25h\x1b[?1049l")
        out.flush()
        # A delete or rename still under way finishes before the CLI moves on,
        # so leaving right after one neither drops it nor races the bot's file.
        settle(view, wait=30)


def listing(rows, now=None):
    """Plain lines for a pipe: id, name, folder, age and last task."""
    now = time.time() if now is None else now
    if not rows:
        return ["No saved bots outside star and run-* yet."]
    return [f"{row['id']}  {fit(subject(row), 48)}  {shorten(row['cwd'])}  {when(now - row.get('updated', now))}  "
            f"{fit(last_task(row), 60)}" for row in rows]
