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
INK, DIM, PINK = (225, 225, 230), (135, 135, 145), (240, 130, 175)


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
    if not query:
        return list(rows)
    scored = [(score, index, row) for index, row in enumerate(rows)
              if (score := fuzzy(query, haystack(row))) is not None]
    # Prefix beats substring beats subsequence; within each, newest first.
    return [row for _, _, row in sorted(scored, key=lambda item: (-int(item[0]), item[1]))]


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


def paint(text, rgb, bold=False, back=None, color=True):
    if not color:
        return text
    return (("\x1b[1m" if bold else "") + (f"\x1b[48;2;{';'.join(map(str, back))}m" if back else "")
            + f"\x1b[38;2;{';'.join(map(str, rgb))}m" + text + RESET)


def row_lines(row, selected, width, now, color=True):
    """Two lines per bot: name, folder and age; then the last task."""
    mark = "❯ " if selected else "  "
    pending = " · pending" if row.get("pending") else ""
    meta = f"  {shorten(row['cwd'])} · {ago(now - row.get('updated', now))} ago · {where_label(row)}{pending}"
    name = fit(title(row), width - 2)
    head = paint(mark, PINK, True, color=color) + paint(name, INK, selected, color=color) \
        + paint(fit(meta, width - 2 - len(name)), DIM, color=color)
    task = paint("    " + fit(last_task(row) or "(no messages)", width - 4), DIM if not selected else INK, color=color)
    return [head, task]


def render(rows, query, index, top, width, height, now=None, color=True):
    """The whole picker screen as lines, and the scroll offset that keeps the selection visible."""
    now = time.time() if now is None else now
    lines = [paint("Continue a Grok Bot conversation", PINK, True, color=color)
             + paint(fit(f"  {len(rows)} bot{'s' if len(rows) != 1 else ''}", width - 32), DIM, color=color),
             paint("Search: ", DIM, color=color) + paint(fit(query, width - 9), INK, color=color)
             + paint("▏", PINK, color=color), ""]
    fits = max(1, (height - len(lines) - 2) // 2)
    top = min(max(top, index - fits + 1), index) if rows else 0
    for offset, row in enumerate(rows[top:top + fits]):
        lines += row_lines(row, top + offset == index, width, now, color)
    if not rows:
        lines.append(paint("  No saved bots match." if query else "  No saved bots outside star and run-* yet.", DIM, color=color))
    lines += [""] * max(0, height - 1 - len(lines))
    lines.append(paint(fit("↑↓ move · type to search · enter continue · esc cancel", width), DIM, color=color))
    return lines[:height], top


def pick(query="", rows=None, out=None):
    """Let the user choose a saved bot. Returns its session, or None when cancelled."""
    from platform_runtime import Terminal
    rows = browsable() if rows is None else rows
    out = out or sys.stdout
    index = top = 0
    terminal = Terminal()
    out.write("\x1b[?1049h\x1b[?25l")
    try:
        with terminal:
            while True:
                shown = matches(rows, query)
                index = min(index, max(0, len(shown) - 1))
                width, height = shutil.get_terminal_size((100, 30))
                lines, top = render(shown, query, index, top, width - 1, height)
                out.write("\x1b[H" + "\r\n".join(line + "\x1b[K" for line in lines) + "\x1b[J")
                out.flush()
                key = terminal.read_key()
                if key in ("\r", "\n"):
                    if shown:
                        return shown[index]
                elif key in ("esc", "\x03", "\x04"):
                    return None
                elif key in ("up", "\x10") or (key == "k" and not query):
                    index = max(0, index - 1)
                elif key in ("down", "\x0e") or (key == "j" and not query):
                    index = min(len(shown) - 1, index + 1)
                elif key in ("\x7f", "\x08"):
                    query, index = query[:-1], 0
                elif key == "\x15":
                    query, index = "", 0
                elif key.startswith("paste:"):
                    query, index = query + " ".join(key[6:].split()), 0
                elif len(key) == 1 and key.isprintable():
                    query, index = query + key, 0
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
