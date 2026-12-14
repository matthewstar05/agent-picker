#!/usr/bin/env python3
"""rexai: herdr-ai's Standard workbench, laid out in Rex instead of Herdr.

  +--------------+--------------+--------------+
  | Antigravity  | Codex        |              |
  |              |              | Claude       |
  +--------------+--------------+              |
  | agent        | Cursor/Kiro  +--------------+
  | selector     |              | usage        |
  +--------------+--------------+              |
  | terminal (fs browser)       |              |
  +-----------------------------+--------------+

Every pane starts in the directory you run it from. The three columns
are equal widths, with a short fs row and Claude a little taller than usage
in the right column. Some panes' text is zoomed (ZOOM), which Rex allows only with
Remote Control on in its Settings, under General; otherwise it stays as is.
The agents launch through this checkout's picker, so models, effort and
permission flags follow your picker defaults, and quitting one reopens the
selector in its pane. The terminal pane runs the fs file browser in icon view
(Shift+Q drops to its shell), opening where fs's "Opens in" setting says.

Run inside Rex from a tab with a single pane and the pane you ran it in
becomes the workbench's terminal, in a tab that replaces its own. From a tab that
already has other panes it opens a new tab, and outside Rex a new session.

fs's Shift+Enter moves the tab's idle agents into a folder and Tab+Enter moves
one (rexai --refresh and --assign-panel, run from that folder).

Herdr-only features stay with herdr-ai: provider teams and Star, handoff, and
the sidebar.

Usage: rexai [--selectors] [--no-fs] [label]
       rexai --refresh | --assign-panel 1..5
         label        names the tab (defaults to the directory name)
         --selectors  an agent selector in each of the five agent panes, as agent opens
         --no-fs      leave the terminal pane a shell
         --refresh    restart this tab's idle agents in the current directory,
                      keeping conversations where the provider allows; working
                      and blocked agents keep running. Status 3 with no agents
         --assign-panel N  the same for one agent pane: 1-3 across the top, 4-5 below
Env:   REXAI_DRY=1    build the layout with plain shells only
       REX_BIN_PATH   rex executable to use

A local rexai-layout.json in the picker state directory can set split ratios,
font steps, and provider names by pane role under "providers" for both rexai
and bare agent in a single-pane Rex tab.
"""

import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENTRY = HERE / "agent_picker.py"
FS_ENTRY = HERE / "fs_browser.py"
SHELL = "com.superlogical.terminal.shell"

# The same panes as herdr-ai's Standard, without --picker-solo: its handoff
# rules restart panes through Herdr, which Rex does not have.
PANES = {
    "agy": ["--picker-return", "--picker-launch", "Antigravity"],
    "codex": ["--picker-return", "--picker-launch", "Codex"],
    "claude": ["--picker-return", "--picker-launch", "Claude"],
    "cursor": ["--picker-return", "--picker-launch-priority"],
    "picker": ["--picker-return"],
    "usage": ["--picker-usage"],
}
AGENT_PANES = ("agy", "codex", "claude", "picker", "cursor")
SELECTORS = {**{role: ["--picker-return"] for role in AGENT_PANES}, "usage": ["--picker-usage"]}

# Each is the share kept by the left or upper part. Three equal columns, the
# 2x2 agents in equal rows, and Claude a little over half of the right
# column, above usage. "terminal" is the fallback when
# the tab's height is unknown; otherwise the fs row gets FS_ROWS rows.
SIZES = {"side": 0.6667, "usage": 0.5541, "terminal": 0.85, "columns": 0.5, "rows": 0.5}
# fs's large icon tile is 7 rows (ring, icon, two name lines) inside its frame,
# which 9 rows just hold.
FS_ROWS = 9
# Font steps from Rex's terminal font size, per pane; the rest stay at it.
# Applied after the fs row is fitted, so FS_ROWS counts rows at that size.
ZOOM = {"agy": -2, "codex": -2, "picker": -1, "cursor": -1, "claude": -1}
# Rows each Rex pane spends on its title bar and gaps (a lone pane of a 74-row
# tab shows 70). fit_terminal measures it on every drawn tab and remembers it
# in CHROME_FILE, so the next layout starts at the right height.
CHROME = 4


class Rex:
    def __init__(self, binary):
        self.binary = binary

    def __call__(self, *args, json_out=True, parse=False):
        argv = [self.binary, *args] + (["--json"] if json_out else [])
        out = subprocess.run(argv, capture_output=True, text=True)
        if out.returncode != 0:
            raise RuntimeError(f"rex {' '.join(args[:2])}: {(out.stderr or out.stdout).strip()}")
        return json.loads(out.stdout) if (json_out or parse) and out.stdout.strip() else {}

    def text(self, *args):
        out = subprocess.run([self.binary, *args], capture_output=True, text=True, encoding="utf-8",
                             errors="replace")
        if out.returncode != 0:
            raise RuntimeError(f"rex {args[0]}: {(out.stderr or out.stdout).strip()}")
        return out.stdout

    def api(self, session, method, payload):
        argv = [self.binary, "api", "call", "-s", session, method, json.dumps(payload)]
        out = subprocess.run(argv, capture_output=True, text=True)
        if out.returncode != 0:
            raise RuntimeError(f"rex {method}: {(out.stderr or out.stdout).strip()}")
        return json.loads(out.stdout)


def chrome_file():
    from platform_runtime import state_dir
    return state_dir() / "rexai.json"


def load_layout():
    """Read the machine's saved workbench layout, if present."""
    try:
        saved = json.loads(chrome_file().with_name("rexai-layout.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(saved, dict):
        return {}
    sizes = saved.get("sizes")
    if not isinstance(sizes, dict) or sizes.keys() != SIZES.keys() or not all(
            type(ratio) in (float, int) and 0 < ratio < 1 for ratio in sizes.values()):
        return {}
    zoom = saved.get("zoom")
    if not isinstance(zoom, dict) or not zoom.keys() <= {*PANES, "terminal"} or not all(
            type(steps) is int and -10 <= steps <= 10 for steps in zoom.values()):
        return {}
    return saved


def chrome():
    try:
        value = json.loads(chrome_file().read_text(encoding="utf-8"))["chrome"]
        return value if isinstance(value, int) and 0 <= value <= 12 else CHROME
    except (OSError, ValueError, KeyError, TypeError):
        return CHROME


def remember_chrome(value):
    if not (isinstance(value, int) and 0 <= value <= 12) or value == chrome():
        return
    try:
        path = chrome_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"chrome": value}), encoding="utf-8")
    except OSError:
        pass


def find_rex():
    found = os.environ.get("REX_BIN_PATH") or shutil.which("rex")
    return found if found and os.path.isfile(found) else None


def picker_command(args):
    return shlex.join([sys.executable, str(ENTRY), *args])


def fs_command(cwd):
    """The browser in icon view, starting where fs's Opens in setting points
    for herdr-ai's pane, with cwd as herdr-ai's folder."""
    start = cwd
    try:
        sys.path.insert(0, str(HERE))
        import fs_browser
        start = str(fs_browser.herdr_start(cwd))
    except Exception:
        pass
    return shlex.join([sys.executable, str(FS_ENTRY), "--view", "icon", start])


def browser_wanted(no_fs=False):
    if no_fs or dry() or not FS_ENTRY.is_file():
        return False
    try:
        sys.path.insert(0, str(HERE))
        import team
        return team.terminal_files()
    except Exception:
        return True


def dry():
    return os.environ.get("REXAI_DRY", "0") == "1"


def shell(cwd, label=None):
    block = {"flavor": SHELL, "options": {"cwd": cwd}}
    if label is not None:
        block["label"] = label
    return {"block": block}


def split(left, right, direction, ratio):
    return {"split": {"direction": direction, "ratio": ratio, "before": left, "after": right}}


def block_rect(rex, session, block):
    """The block's [x, y, width, height] as fractions of its tab, or None."""
    def walk(node):
        if node.get("block_id") == block:
            return node.get("rect")
        split = node.get("split")
        if not split:
            return None
        return walk(split.get("before") or {}) or walk(split.get("after") or {})
    for window in rex("session", "inspect", session).get("windows", []):
        for layer in window.get("layers", []):
            found = walk(layer.get("layout") or {})
            if found:
                return found
    return None


def tab_rows(rex, session, block):
    """The height in rows of the tab holding block, from block's size as the
    app shows it; None when no app has sized it."""
    try:
        size = rex("block", "call", "-s", session, "-b", block, "size", json_out=False, parse=True)
        rows = size["rows"]
        if not size.get("desired") or not isinstance(rows, int):
            return None
        rect = block_rect(rex, session, block)
        share = rect[3] if rect and rect[3] > 0 else 1
        return round(rows / share)
    except (RuntimeError, KeyError, TypeError, ValueError, IndexError):
        return None


def this_pane(rex):
    """(session, window, block) of the pane this runs in, None for each part
    Rex cannot place. Rex 1.0 sets only REX_BLOCK in a terminal, and a tab can
    move to another session, so the session comes from Rex itself."""
    session, block = os.environ.get("REX_SESSION"), os.environ.get("REX_BLOCK")
    if not block:
        return session or None, None, None
    try:
        where = rex("whoami")
    except RuntimeError:
        return None, None, None
    session = where.get("session_id") or session
    if not session or where.get("block_id") != block:
        return session or None, None, None
    return session, where.get("window_id"), block


def terminal_ratio(rex, session, root, here=(None, None)):
    """The agents' share of the left column, leaving fs FS_ROWS rows. A new
    tab no app has drawn yet has the height of the tab rexai ran from (here, its
    session and block); with neither, SIZES' fallback."""
    rows = tab_rows(rex, session, root)
    if rows is None and all(here) and here[1] != root:
        rows = tab_rows(rex, *here)
    if not rows or rows < 3 * FS_ROWS:
        return SIZES["terminal"]
    # rows is what one pane shows; the tab is one pane's chrome taller, and fs pays it too.
    extra = chrome()
    return round(1 - (FS_ROWS + extra) / (rows + extra), 4)


def drawn_rows(rex, session, block):
    """block's height in rows once an app has drawn it, else None."""
    try:
        size = rex("block", "call", "-s", session, "-b", block, "size", json_out=False, parse=True)
        return size["rows"] if size.get("desired") and isinstance(size.get("rows"), int) else None
    except (RuntimeError, KeyError, TypeError, ValueError):
        return None


def borders(panes, terminal, sizes=SIZES):
    """Every border rexai sets, as session.resize_pane takes them: the blocks
    on either side, the direction, and the share of the part before it."""
    return [("terminal", "claude", "horizontal", sizes["side"]),
            ("claude", "usage", "vertical", sizes["usage"]),
            ("agy", "codex", "horizontal", sizes["columns"]),
            ("agy", "picker", "vertical", sizes["rows"]),
            ("codex", "cursor", "vertical", sizes["rows"]),
            ("agy", "terminal", "vertical", terminal)]


def resize(rex, session, panes, before, after, direction, ratio):
    rex.api(session, "session.resize_pane", {"session_id": session, "before_block_id": panes[before],
                                             "after_block_id": panes[after], "direction": direction,
                                             "ratio": ratio})


def fit_terminal(rex, session, panes, ratio, wait=1.5, sleep=time.sleep, *, saved_sizes=None):
    """Once an app draws the tab, set every border again and move the one
    above fs until it has FS_ROWS rows. Rex's Autobalance Splits setting
    evens out a tab's panes as the app shows them, and each pane's title bar
    and gaps take rows a ratio does not see. A second pass a moment later
    catches a late rebalance. Gives up quietly when no app draws the tab
    within wait seconds: the app draws a tab only while it shows it."""
    roles = ("terminal",) if saved_sizes else ("agy", "picker", "terminal")
    measure = lambda: [drawn_rows(rex, session, panes[r]) for r in roles]
    deadline = time.monotonic() + wait
    rows = measure()
    while None in rows and time.monotonic() < deadline:
        sleep(0.1 if saved_sizes else 0.5)
        rows = measure()
    if None in rows:
        return ratio
    if saved_sizes:
        # A saved layout uses the same proportions at every window size.
        for border in borders(panes, ratio, saved_sizes):
            resize(rex, session, panes, *border)
        return ratio
    right = [drawn_rows(rex, session, panes[r]) for r in ("claude", "usage")] if "claude" in panes else [None]
    if None not in right:
        # Both columns fill the tab: two panes on the right, three on the left.
        remember_chrome(sum(right) - sum(rows))
    sleep(0.5)
    for _ in range(2):
        for border in borders(panes, ratio):
            resize(rex, session, panes, *border)
        for _ in range(4):
            sleep(0.25)
            rows = measure()
            if None in rows or rows[2] == FS_ROWS:
                break
            ratio = round(min(0.95, max(0.5, ratio - (FS_ROWS - rows[2]) / max(1, sum(rows)))), 4)
            resize(rex, session, panes, "agy", "terminal", "vertical", ratio)
        sleep(1)
    return ratio


def cell_height(rex, session, block):
    size = rex("block", "call", "-s", session, "-b", block, "size", json_out=False, parse=True)
    return size.get("cell_height_px")


def show(rex, session, window):
    """Show the tab in the Rex app, which focusing it on the server does not
    do. False when Remote Control is off or there is no one app to ask."""
    try:
        rex("do", "session.select", f"session_id={session}", f"window_id={window}", json_out=False)
        return True
    except RuntimeError:
        return False


def apply_zoom(rex, session, panes, sleep=time.sleep, *, zoom=ZOOM):
    """Zoom each pane's text by its saved steps, or to the minimum for None.
    Rex's font actions work on the focused pane, so each pane is focused in
    turn and the original focus is restored. Stops when Remote Control is off, the tab or focus changes
    under it, or a step does not show in the pane it was meant for."""
    def shown():
        """The active tab and its focused block."""
        view = rex("session", "inspect", session)
        for w in view.get("windows", []):
            if w.get("window_id") == view.get("active_window_id"):
                return w["window_id"], w.get("focused_block_id")
        return None, None

    done, first, focused = False, None, None
    try:
        window, first = shown()
        focused = first
        if first not in panes.values() or drawn_rows(rex, session, panes["terminal"]) is None:
            return False
        if not show(rex, session, window):   # refused before any focus moves
            return False
        for role, steps in zoom.items():
            block = panes[role]
            if steps == 0 and cell_height(rex, session, block) == cell_height(rex, session, panes["usage"]):
                continue
            if focused != block:
                if shown() != (window, focused):
                    raise RuntimeError("focus moved")
                rex("focus", "-s", session, block, json_out=False)
                focused = block
                sleep(0.12)  # let the app receive the server's focus update
            minimum = steps is None
            action = "reset"
            if steps != 0:
                action = "decrease" if minimum or steps < 0 else "increase"
            limit = 64 if minimum else abs(steps) or 1
            for _ in range(limit):
                if shown() != (window, block):
                    raise RuntimeError("focus moved")
                before = cell_height(rex, session, block)
                try:
                    rex("do", "-s", session, "-b", block, "client.font." + action, json_out=False)
                except RuntimeError as exc:
                    # Rex disables Decrease Font Size at the minimum.
                    if minimum and '"Decrease Font Size" isn\'t available here right now' in str(exc):
                        break
                    raise
                for _ in range(25):
                    if cell_height(rex, session, block) != before:
                        break
                    sleep(0.04)
                else:
                    raise RuntimeError("zoom did not reach the pane")
            else:
                if minimum:
                    raise RuntimeError("Rex did not reach its minimum font size")
        done = True
    except RuntimeError:
        pass
    try:
        if focused != first and shown() == (window, focused):
            rex("focus", "-s", session, first, json_out=False)
    except RuntimeError:
        pass
    return done


def spawn_fit(rex, session, panes, ratio, *, christmas=False):
    """Fit the tab in the background: an app draws a new tab only once it
    shows it, which can be after rexai has returned."""
    argv = [sys.executable, str(Path(__file__).resolve()), "--fit", rex.binary, session,
            json.dumps(panes), str(ratio)]
    if christmas:
        argv.append("--christmas")
    kwargs = {"creationflags": 0x00000008} if sys.platform == "win32" else {"start_new_session": True}
    subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, **kwargs)


def fit_main(argv):
    binary, session, panes, ratio, *options = argv
    rex, panes = Rex(binary), json.loads(panes)
    saved = load_layout()
    fit_terminal(rex, session, panes, float(ratio), wait=600, saved_sizes=saved.get("sizes"))
    zoom = saved.get("zoom", ZOOM)
    if "--christmas" in options:
        zoom = {"picker": None, **{role: steps for role, steps in zoom.items() if role != "picker"}}
    apply_zoom(rex, session, panes, zoom=zoom)
    return 0


def build(rex, session, root, cwd, commands, *, saved_sizes=None, here=(None, None)):
    """Split root into the workbench. root stays the terminal, bottom left.
    Returns {role: block_id}, with the fs border's share under "ratio"."""
    panes = {"terminal": root}
    sizes = saved_sizes or SIZES
    # Without a saved ratio, measure before the splits shrink root.
    ratio = sizes["terminal"] if saved_sizes else terminal_ratio(rex, session, root, here)
    rex("block", "rename", "-s", session, root, "fs", json_out=False)
    # The right column: Claude over usage.
    out = rex.api(session, "session.new_split", {
        "anchor_id": root, "direction": "horizontal", "side": "after", "ratio": sizes["side"],
        "layout": split(shell(cwd), shell(cwd, label="usage"), "vertical", sizes["usage"])})
    panes["claude"], panes["usage"] = out["block_ids"]
    # The 2x2 grid above the terminal: Antigravity and the selector on the left,
    # Codex and Cursor/Kiro on the right.
    rows = sizes["rows"]
    grid = split(split(shell(cwd), shell(cwd), "vertical", rows),
                 split(shell(cwd), shell(cwd), "vertical", rows),
                 "horizontal", sizes["columns"])
    out = rex.api(session, "session.new_split", {
        "anchor_id": root, "direction": "vertical", "side": "before", "ratio": ratio,
        "layout": grid})
    panes["agy"], panes["picker"], panes["codex"], panes["cursor"] = out["block_ids"]
    panes["ratio"] = ratio
    if not dry():
        for role, args in commands.items():
            type_line(rex, session, panes[role], args)
    return panes


def type_line(rex, session, block, line):
    """Type line at the block's shell and press Return, as herdr-ai's pane run
    does, so quitting the program leaves the pane at its shell."""
    # Ctrl+U first drops whatever a quit program left on the input line, such
    # as late replies to its keyboard-protocol queries.
    rex("send", "-s", session, "-b", block, "\x15" + line, json_out=False)
    rex("send-key", "-s", session, "-b", block, "enter", json_out=False)


def window_blocks(rex, session, window):
    for w in rex("session", "inspect", session).get("windows", []):
        if w.get("window_id") == window:
            return [b["block_id"] for layer in w.get("layers", []) for b in layer.get("blocks", [])]
    return []


def main(argv=None, rex=None, cwd=None, *, in_place_only=False):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] in (["-h"], ["--help"]):
        print(__doc__.strip())
        return 0
    if argv[:1] == ["--fit"]:
        return fit_main(argv[1:])
    moving = argv[:1] in (["--refresh"], ["--assign-panel"])
    if argv[:1] == ["--refresh"] and len(argv) > 1:
        sys.exit("rexai: --refresh takes no arguments; cd to the target directory first")
    # --from-fs: fs is running this, so a tab laid out around its pane needs no second fs.
    no_fs, selectors, from_fs = "--no-fs" in argv, "--selectors" in argv, "--from-fs" in argv
    argv = [a for a in argv if a not in ("--no-fs", "--selectors", "--from-fs")]
    if argv and argv[0].startswith("-") and not moving:
        sys.exit(f"rexai: unknown option {argv[0]}; see rexai --help")
    if len(argv) > 1 and not moving:
        sys.exit("rexai: takes one label; quote it if it has spaces")
    if rex is None:
        binary = find_rex()
        if not binary:
            if in_place_only:
                return None
            sys.exit("rexai: rex not found; open Rex once, or set REX_BIN_PATH")
        rex = Rex(binary)
    cwd = cwd or os.getcwd()
    if moving:
        import rex_route
        return rex_route.refresh_main(rex, cwd) if argv[0] == "--refresh" else \
            rex_route.assign_main(rex, argv[1:], cwd)
    label = argv[0] if argv else (Path(cwd).name or "home")
    saved = load_layout()
    launches = (SELECTORS if selectors else PANES).copy()
    if not selectors:
        provider = saved.get("cursor_provider")
        if provider in ("Cursor", "Kiro"):
            launches["cursor"] = ["--picker-return", "--picker-launch", provider]
        providers = saved.get("providers")
        if isinstance(providers, dict):
            for role in AGENT_PANES:
                provider = providers.get(role)
                if isinstance(provider, str) and provider.strip():
                    launches[role] = ["--picker-return", "--picker-launch", provider.strip()]
    commands = {role: picker_command(args) for role, args in launches.items()}
    christmas_launched = False
    if not selectors and launches["picker"] == PANES["picker"]:
        christmas = saved.get("christmas")
        if isinstance(christmas, str):
            executable = shutil.which(os.path.expanduser(christmas))
            if executable:
                commands["picker"] = shlex.quote(executable)
                christmas_launched = True

    session, window, block = this_pane(rex)
    here = None
    if window:
        try:
            if window_blocks(rex, session, window) == [block]:
                here = window
        except RuntimeError:
            session = None
    inside = bool(session)
    in_place = bool(here) and sys.stdin.isatty() and sys.stdout.isatty()
    if in_place_only and not in_place:
        return None
    fs = browser_wanted(no_fs) and not (from_fs and in_place)

    # Build in a tab no app shows yet: Rex's Autobalance Splits evens out a
    # tab as panes open in it on screen, which would show every pane jumping
    # to its size. The finished tab is then shown in one step.
    if session:
        out = rex("window", "new", "-s", session, label, "-c", cwd, "--focus=false")
        window, root = out["window_id"], out["block_ids"][0]
    else:
        out = rex("new", label, "-c", cwd, "--window", label)
        session = out["session_id"]
        first = out["initial_windows"][0]
        window, root = first["window_id"], first["block_ids"][0]

    panes = build(rex, session, root, cwd, commands, saved_sizes=saved.get("sizes"),
                  here=(session, block) if inside else (None, None))
    ratio = panes.pop("ratio")
    if in_place:
        # The pane rexai runs in takes the terminal's place, keeping its
        # history, and its old tab closes with the spare shell.
        rex("swap", "-s", session, block, root, json_out=False)
        rex("block", "rename", "-s", session, block, "fs", json_out=False)
        panes["terminal"] = block
    role = saved.get("focus")
    initial = panes.get(role, window) if isinstance(role, str) else window
    if inside or initial != window:
        rex("focus", "-s", session, initial, json_out=False)
    if inside:
        if not dry():
            show(rex, session, window)
    if in_place:
        rex("window", "close", "-s", session, here, json_out=False)
    if not dry():
        spawn_fit(rex, session, {k: v for k, v in panes.items()}, ratio, christmas=christmas_launched)
    print(f"rexai: laid out {label} in {cwd}")
    if in_place:
        if fs:
            sys.stdout.flush()
            line = shlex.split(fs_command(cwd))
            if sys.platform == "win32":
                return subprocess.call(line)
            os.execv(line[0], line)
        return 0
    if fs:
        type_line(rex, session, root, fs_command(cwd))
    if not inside:
        try:
            rex("do", "session.select", f"session_id={session}", f"window_id={window}", json_out=False)
        except RuntimeError:
            print(f"rexai: open session {label} in Rex to see it")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(f"rexai: {exc}")
