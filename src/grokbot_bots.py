"""Browse saved CLI bots across every workspace and pick one to continue.

The desktop sidebar names each CLI bot after its workspace folder ("CLI · JOB").
Bots started from the home folder ("star") and JobHub's scratch runs ("run-…")
are automated noise there, so the browser leaves them out.
"""

import os
from pathlib import Path
import re
import shutil
import sys
import time

import grokbot_sessions as store
from star_input import cell_width, fuzzy

RESET = "\x1b[0m"
CONTROL = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))|[\x00-\x08\x0b-\x1f\x7f]")
INK, DIM, PINK, RULE = (225, 225, 230), (135, 135, 145), (240, 130, 175), (70, 70, 76)
ROSE, GREEN = (235, 165, 200), (130, 215, 150)        # idle and working bots, like Codex's task colors
BAR, BAR_TEXT = (240, 130, 175), (30, 18, 26)          # the selection bar and the active tab


def title(row):
    """The bot's sidebar name without the "CLI · " prefix."""
    return CONTROL.sub("", row.get("reuse_name") or Path(row["cwd"]).name or row["cwd"])


def hidden(row, home=None):
    name = title(row)
    return name == Path(home or Path.home()).name or name.startswith("run-")


def last_task(row):
    messages = row.get("messages") or []
    pending = (row.get("pending") or {}).get("text")
    text = pending or (messages[-1].get("user", "") if messages else "")
    if text.startswith(("[Goal]", "[Goal, step ")):
        text = (row.get("goal") or {}).get("text") or text
    return " ".join(CONTROL.sub(" ", str(text)).split())


def browsable(home=None):
    """Saved bots worth continuing, newest first: not hidden, workspace still present."""
    return [row for row in store.sessions() if not hidden(row, home) and Path(row["cwd"]).is_dir()]


def ago(seconds):
    seconds = max(0, int(seconds))
    for size, unit in ((86400 * 7, "w"), (86400, "d"), (3600, "h"), (60, "m")):
        if seconds >= size:
            return f"{seconds // size}{unit}"
    return "now"


def shorten(path):
    user = str(Path.home())
    path = str(path)
    return "~" + path[len(user):] if path == user or path.startswith(user + os.sep) else path


def where_label(row):
    return "cloud" if not row.get("machine") else (row.get("where") or "local")


def haystack(row):
    users = " ".join(str(m.get("user", "")) for m in (row.get("messages") or [])[-6:])
    return " ".join((title(row), row["cwd"], last_task(row), users))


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


def subject(row):
    """What the conversation is about: its name, or the first thing asked in it."""
    if row.get("reuse_name"):
        return title(row)
    messages = row.get("messages") or []
    first = (messages[0].get("user", "") if messages else "") or (row.get("pending") or {}).get("text") or ""
    if first.startswith(("[Goal]", "[Goal, step ")):
        first = (row.get("goal") or {}).get("text") or first
    return " ".join(CONTROL.sub(" ", str(first)).split()) or "(no messages)"


# The tabs under the header, as in Codex's command center. Tab cycles them.
FILTERS = (("All", lambda row: True), ("Working", lambda row: bool(row.get("pending"))),
           ("Local", lambda row: bool(row.get("machine"))), ("Cloud", lambda row: not row.get("machine")))


class View:
    """What the picker shows: the search, the tab, grouping, and the selection."""

    def __init__(self, query=""):
        self.query, self.searching, self.tab, self.grouped = query, False, 0, True
        self.index = self.top = 0

    def shown(self, rows):
        return [row for row in matches(rows, self.query) if FILTERS[self.tab][1](row)]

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


def item_line(row, selected, grouped, width, now, color=True):
    """One bot: a status dot, what it is about, and on the right its age (and folder when ungrouped)."""
    working = bool(row.get("pending"))
    age = ago(now - row.get("updated", now))
    right = (age if grouped else title(row) + " · " + age) + " "
    lead = "› " if selected else "  "
    dot = "● " if working or selected else "○ "
    room = width - cells(lead + dot) - cells(right) - 2
    text = fit(subject(row), room)
    gap = " " * max(1, width - cells(lead + dot + text) - cells(right))
    if selected:
        return paint(lead + dot + text + gap + right, BAR_TEXT, True, BAR, color)
    return (paint(lead, DIM, color=color) + paint(dot, GREEN if working else DIM, color=color)
            + paint(text, GREEN if working else ROSE, color=color) + gap + paint(right, DIM, color=color))


def details(row, now, width, color=True):
    """The selected bot's folder, age, place and last task, under the list."""
    turns = len(row.get("messages") or [])
    facts = [shorten(row["cwd"]), ago(now - row.get("updated", now)) + " ago", where_label(row),
             f"{turns} turn{'s' if turns != 1 else ''}"] + (["working"] if row.get("pending") else [])
    head = paint(fit(" · ".join(facts), width), DIM, color=color)
    last = last_task(row)
    tail = paint(fit("Last: " + last, width), DIM, color=color) if last and last != subject(row) else ""
    return [head, tail]


def tabs(rows, view, width, color=True):
    matched = matches(rows, view.query)
    line, used = "", 0
    for number, (name, keep) in enumerate(FILTERS):
        label = f" {name} {sum(1 for row in matched if keep(row))} "
        if used + cells(label) + 2 > width:
            break
        line += (paint(label, BAR_TEXT, True, BAR, color) if number == view.tab else paint(label, DIM, color=color)) + "  "
        used += cells(label) + 2
    return line


def keys_line(view, width, color=True):
    pairs = ([("esc", "done"), ("↑/↓", "move"), ("enter", "open")] if view.searching else
             [("←", "back"), ("↑/↓", "move"), ("enter", "open"), ("tab", "filter"), ("/", "search"),
              ("g", "group"), ("n", "new")])
    line, used = "", 0
    for key, label in pairs:
        piece = key + " " + label + "   "
        if used + cells(piece) > width:
            break
        line += paint(key, INK, True, color=color) + paint(" " + label + "   ", DIM, color=color)
        used += cells(piece)
    return line


def render(rows, view, width, height, now=None, color=True):
    """The whole picker screen as exactly height lines, scrolled so the selection shows."""
    now = time.time() if now is None else now
    entries = view.entries(rows)
    items = [number for number, entry in enumerate(entries) if entry[0] == "item"]
    view.index = min(view.index, max(0, len(items) - 1))
    head_title = "Grok Bot command center"
    group = "   Group: " + ("Folder" if view.grouped else "None")
    head = [paint(fit(head_title, width), INK, True, color=color)
            + paint(fit(group, width - cells(head_title)), DIM, color=color)
            + paint(fit("  g", width - cells(head_title + group)), DIM, color=color),
            tabs(rows, view, width, color), paint("─" * width, RULE, color=color)]
    if view.searching or view.query:
        head.append(paint("/ ", PINK, True, color=color) + paint(fit(view.query, width - 3), INK, color=color)
                    + (paint("▏", PINK, color=color) if view.searching else ""))
    head.append("")
    selected = entries[items[view.index]][1] if items else None
    foot = (details(selected, now, width, color) if selected else ["", ""]) + ["", keys_line(view, width, color)]
    room = max(1, height - len(head) - len(foot) - 1)
    body = []
    for number, entry in enumerate(entries):
        if entry[0] == "gap":
            body.append("")
        elif entry[0] == "group":
            label = fit(shorten(entry[1]), width - 6)
            body.append(paint(label, DIM, color=color) + paint(f"  {entry[2]}", DIM, color=color))
        else:
            body.append(item_line(entry[1], items and number == items[view.index], view.grouped, width, now, color))
    if not entries:
        body.append(paint("  No saved bots match." if view.query or view.tab else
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


def pick(query="", rows=None, out=None):
    """Let the user choose a saved bot. Returns its session, NEW for a new
    conversation, or None when the user goes back."""
    from platform_runtime import Terminal
    rows = browsable() if rows is None else rows
    out = out or sys.stdout
    view = View(query)
    terminal = Terminal()
    out.write("\x1b[?1049h\x1b[?25l")
    try:
        with terminal:
            while True:
                width, height = shutil.get_terminal_size((100, 30))
                lines = render(rows, view, width - 1, height)
                out.write("\x1b[H" + "\r\n".join(line + "\x1b[K" for line in lines) + "\x1b[J")
                out.flush()
                entries = view.entries(rows)
                items = [entry[1] for entry in entries if entry[0] == "item"]
                key = terminal.read_key()
                if key in ("\r", "\n"):
                    if items:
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
                elif key in ("esc", "left", "q", "\x03", "\x04"):
                    if view.query and key == "esc":
                        view.query, view.index = "", 0     # the first Esc clears the search
                    else:
                        return None
                elif key == "\t":
                    view.tab, view.index, view.top = (view.tab + 1) % len(FILTERS), 0, 0
                elif key == "g":
                    view.grouped, view.top = not view.grouped, 0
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


def listing(rows, now=None):
    """Plain lines for a pipe: id, name, folder, age and last task."""
    now = time.time() if now is None else now
    if not rows:
        return ["No saved bots outside star and run-* yet."]
    return [f"{row['id']}  {title(row)}  {shorten(row['cwd'])}  {ago(now - row.get('updated', now))} ago  "
            f"{fit(last_task(row), 60)}" for row in rows]
