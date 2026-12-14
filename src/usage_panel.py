"""The usage screen: every coding agent's plan limits, live, made to sit in a
Herdr pane all day. Opened from the agent picker with u; the same command runs
as both agent and usage.

Limits are read with the picker's readers into the picker's own cache, so both
screens always agree. Refreshing follows what the agents are doing: Herdr is
asked every couple of seconds which panes are working, a provider with a working
agent is re-read often, and a provider is re-read a few seconds after one of its
agents finishes a turn (that is when the numbers move). Idle providers are read
rarely, so the usage endpoints are never hammered.

By default each bar depletes: it starts full and empties as the limit is used,
and the percentage is what's left. The track behind it is brighter down to where
an even pace through the window would have left it by now, so the gap shows how
far ahead of pace the usage is. The Bars setting switches to filling bars, lit up
to what's been used. A limit turns a muted red only when it is 70% used with its
reset still far off (see concerning()).

Settings › Visibility lists every provider found on this computer under Usage cards.
Each one's card is off, or counts its agents in every Herdr workspace (the
default), this workspace or this tab, or is always shown, even with none open.
A card appears once its provider is open in this tab, or wider with universal
display. Off cards still show while Tab is held, except for a CLI hidden on the
Visibility page.

Keys: t theme selector, → next theme, T / ← previous, r refresh now,
hold Tab to see every connected provider until it's let go, s settings,
u or Esc back to the agents, q quit.
"""

import json
import math
import re
import os
import subprocess
import threading
import time
import urllib.error

import agent_picker as ap
import cursor_pools
import preferences
import rex_status
import themes

Line, mix, wave, clip, until = ap.Line, ap.mix, ap.wave, ap.clip, ap.until
ESC, RESET, BOLD, FAINT = ap.ESC, ap.RESET, ap.BOLD, ap.FAINT

STATE = ap.STATE / "usage-panel"
HERDR = os.environ.get("HERDR_BIN_PATH") or "herdr"

# ---- themes -----------------------------------------------------------------
# "brand" draws each agent in its own colors, like agent-picker. Every other
# theme paints the whole panel in one gradient, spread across the cards. The
# list lives in themes.py, shared with every screen.

THEMES = themes.THEMES     # the shared list from themes.json; it grows when a theme is added
BRAND_FRAME = {"color": (190, 190, 198)}


def rainbow_reference():
    """Use Agy's configured colors rather than a second, more saturated palette."""
    return next(agent for agent in ap.AGENTS if agent["name"] == "Antigravity")


def border_style(view, i):
    stops = THEMES[view.theme]["stops"]
    if stops is None:
        return view.agents[i]
    return rainbow_reference() if stops == "rainbow" else view.style(i)


WHITE, TEXT = (255, 255, 255), (232, 232, 238)
LABEL, SOFT, TRACK = ap.LABEL, ap.SOFT, ap.TRACK
AHEAD = (104, 104, 114)       # track up to where an even pace would be by now
WARN = ap.WARN
CONCERN = (196, 118, 122)     # muted pastel red: a limit worth a glance, nothing louder
SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def theme_index(name):
    return themes.index(name)


def _legacy(name, default):
    """A choice saved by the standalone usage command, kept as the default."""
    try:
        return (STATE / name).read_text().strip()
    except Exception:
        return default


THEME = themes.track(preferences.register(preferences.Setting(
    "usage.theme", "Usage panel", "Theme", themes.names(), _legacy("theme", "brand"),
    hint="Colors for the usage panel. t opens the selector; T cycles backward.")))
ANIMATE = preferences.register(preferences.Setting(
    "usage.animate", "Usage panel", "Animation", [True, False], _legacy("animate", "1") == "1",
    hint="Change animation here. Off redraws once a second and uses almost no CPU.",
    names={True: "on", False: "off"}))
FRAME_RATE = preferences.register(preferences.Setting(
    "usage.fps", "Usage panel", "Animation frame rate", [15, 30, 60], 60,
    hint="Lower rates reduce CPU and terminal drawing while keeping every animation.",
    names={15: "15 fps", 30: "30 fps", 60: "60 fps"}))

BARS = preferences.register(ap.BARS)
CURSOR_MODEL_BARS = preferences.register(ap.CURSOR_MODEL_BARS)
CURSOR_GROK_TRANSIENT = preferences.register(ap.CURSOR_GROK_TRANSIENT)
depleting = ap.depleting


def shown_pct(pct):
    """The number beside a bar: what's left of the limit, or what's been used."""
    return max(0.0, 100 - pct) if depleting() else pct


# Scopes, narrowest first: this pane's Herdr tab, its workspace, every workspace.
SCOPE_ORDER = ["tab", "workspace", "all"]

UNIVERSAL = preferences.register(preferences.Setting(
    "usage.universal", "Usage panel", "Universal display", [False, "workspace", True], False,
    hint="Which providers get a card: open in this tab (off), in this workspace, or anywhere (on).",
    names={False: "off", "workspace": "this workspace", True: "on"}))
UNIVERSAL_SCOPE = {False: "tab", "workspace": "workspace", True: "all"}
COUNT = preferences.register(preferences.Setting(
    "usage.count", "Usage panel", "Agent count", ["all", "workspace", "tab"], "all",
    hint="The number beside a provider's name: its agents open anywhere, in this workspace, or in this tab.",
    names={"all": "all workspaces", "workspace": "this workspace", "tab": "single tab"}))

CARD_KEY = ap.CARD_KEY
CARD_NAMES = {"all": "on · all workspaces", "workspace": "on · this workspace", "tab": "on · this tab",
              "always": "on · always shown", "off": "off"}


import keep_awake  # registers Keep awake while agents work, after the panel's own settings
STAR_RESETS = preferences.register(ap.STAR_RESETS)
GROKBOT_WHERE = preferences.register(ap.GROKBOT_WHERE)


def card_setting(name):
    """The Visibility page's Usage cards row: off, or which agents a provider's card counts."""
    return preferences.register(preferences.Setting(
        CARD_KEY + name, "Usage cards", name, list(CARD_NAMES), "all",
        hint=f"⏎ turns {name}'s card on or off. ←→ picks where its agents count.",
        names=CARD_NAMES, off="off"), parent=ap.VISIBILITY)


def card_settings():
    return [s for s in ap.VISIBILITY.children if s.key.startswith(CARD_KEY)]


def card_mode(name):
    """A scope, "always" or "off"; a provider without a settings row counts every workspace."""
    return preferences.get(CARD_KEY + name) if preferences.find(CARD_KEY + name) else "all"


# ---- live data --------------------------------------------------------------

LOCK = ap.USAGE_LOCK  # the picker's own cache, so both screens show the same numbers
USAGE = ap.USAGE     # provider -> {"windows": [...], "fetched": epoch}
INFLIGHT = ap.PENDING  # providers being read right now
PRESENT = {}         # provider -> its panes under the agent count setting: the cards drawn
WORKING = {}         # provider -> those panes that are working (drawn as working)
CURSOR_POOLS = {}    # cr / ex / gb -> working panes in Cursor's selected scope
BUSY = {}            # provider -> its panes working anywhere (paces the reads)
SESSIONS = {s: {} for s in SCOPE_ORDER}  # scope -> provider -> {"panes", "working"}
SCOPES = {"tab": "this tab", "workspace": "this workspace", "all": "any workspace"}  # for the empty state
SCOPE = "this tab"   # where a card can appear from, given the settings
HERDR_OK = False     # whether Herdr answered the last poll
FORCED = {}          # provider -> epoch it should be re-read at, regardless of its interval
LAST_TRY = {}        # provider -> epoch of the last read
FAILS = {}           # provider -> consecutive failed reads (backs the interval off)
HOLDS = {}           # provider -> epoch its endpoint asked every reader to wait until (HTTP 429)
HOLDS_FILE = ap.STATE / "usage-holds.json"  # shared, since every picker and panel polls on its own
HISTORY = {}         # provider -> [[epoch, pct of its first window], ...]
HISTORY_FILE = STATE / "history.json"
STAR = "Star"
STAR_LIVE = ap.STATE / "star" / "live"   # one file per turn StarCLI is running
STAR_DRIVING = set()  # providers StarCLI is running a turn on right now
STAR_POOLS = {}       # StarCLI pid -> the Cursor pool its current turn uses
GROKBOT_LIVE = ap.STATE / "grokbot" / "live"   # one file per turn Grok Bot is running

# Seconds between reads while one of its agents is working, when Herdr isn't
# available to say, and while all of its agents are idle. Codex is a local file
# read; Kiro starts a CLI; the rest are web endpoints that rate-limit polling.
INTERVALS = {
    "Claude": (60, 120, 300),
    "Codex": (5, 15, 60),
    "Cursor": (45, 120, 300),
    "Kiro": (120, 300, 900),
    "Antigravity": (60, 120, 300),
}
MIN_GAP = {"Claude": 20, "Codex": 2, "Cursor": 15, "Kiro": 60, "Antigravity": 20}
SETTLE = 4           # seconds after an agent finishes a turn before re-reading
WINDOW_LEN = {"5h": 5 * 3600, "wk": 7 * 86400, "gb": 7 * 86400}   # anything else is a month


def provider_of(agent):
    """The profile a Herdr agent id or a process name belongs to (by its "detect" names)."""
    a = (agent or "").lower()
    for ext in (".js", ".mjs", ".py"):
        if a.endswith(ext):
            a = a[:-len(ext)]
    if not a:
        return None
    for profile in ap.AGENTS:
        for key in profile["detect"]:
            if a == key or a.startswith(key + "-"):
                return profile.get("usage_provider", profile["name"])
    return None


LAUNCHERS = ("node", "bun", "bunx", "deno", "npx", "python", "uv", "uvx")


def from_argv(argv):
    """The profile a command line runs, looking past node/bun/python launchers.
    Only the program counts, so `vim codex-plan.md` is not a Codex agent."""
    if not argv:
        return None
    program = os.path.basename(argv[0])
    name = provider_of(program)
    if name or not program.lower().startswith(LAUNCHERS):
        return name
    script = next((t for t in argv[1:3] if not t.startswith("-")), "")
    return provider_of(os.path.basename(script))


def processes():
    """[(pid, ppid, argv)] for this user's processes; empty where ps doesn't exist."""
    import sys
    if sys.platform == "win32":
        from platform_runtime import windows_processes
        return windows_processes()
    out = subprocess.run(["ps", "-xo", "pid=,ppid=,args="], capture_output=True, text=True, timeout=5)
    rows = []
    for line in out.stdout.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            rows.append((int(parts[0]), int(parts[1]), parts[2].split()))
    return rows


def agents_under(roots, procs):
    """Profiles running at or below the given pids, one per agent (not per subprocess)."""
    children = {}
    for pid, ppid, argv in procs:
        children.setdefault(ppid, []).append((pid, argv))
    found = {}
    stack = [(r, None) for r in roots]
    by_pid = {pid: argv for pid, _, argv in procs}
    while stack:
        pid, parent_agent = stack.pop()
        name = from_argv(by_pid.get(pid, []))
        if name and name != parent_agent:
            found[name] = found.get(name, 0) + 1
        for child, _ in children.get(pid, []):
            stack.append((child, name or parent_agent))
    return found


_pane_cache = {}  # Herdr pane id -> (read at, profile from its foreground process)


def pane_agent(pane_id):
    """For panes Herdr doesn't recognize (OpenCode, Aider, ...): read the foreground process."""
    read_at, name = _pane_cache.get(pane_id, (0, None))
    if time.time() - read_at < 6:
        return name
    try:
        out = subprocess.run([HERDR, "pane", "process-info", "--pane", pane_id],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5)
        info = json.loads(out.stdout)["result"]["process_info"]
        name = next((n for n in (from_argv(p.get("argv") or [p.get("name", "")])
                                 for p in info.get("foreground_processes", [])) if n), None)
    except Exception:
        name = None
    _pane_cache[pane_id] = (time.time(), name)
    return name


_pool_cache = {}


def cursor_pool(pane):
    """Attribute a working pane without making the other two bars move."""
    agent = str(pane.get("agent") or "").lower()
    if agent in ("grok", "grokbot", "grok-bot"):
        return "gb"
    ident = pane["pane_id"]
    session = (pane.get("agent_session") or {}).get("value")
    key = (ident, session)
    read_at, pool = _pool_cache.get(key, (0, None))
    if time.time() - read_at < 6:
        return pool
    pool = None
    try:
        out = subprocess.run([HERDR, "agent", "read", ident, "--source", "detection", "--lines", "12"],
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2)
        pool = cursor_pools.screen_pool(out.stdout)
        if pool is None:
            out = subprocess.run([HERDR, "pane", "process-info", "--pane", ident],
                                 capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2)
            info = json.loads(out.stdout)["result"]["process_info"]
            for process in info.get("foreground_processes", []):
                argv = process.get("argv") or [process.get("name", "")]
                if from_argv(argv) == "Cursor":
                    program = " ".join(argv[:3]).lower()
                    pool = "gb" if "grokbot" in program else cursor_pools.argv_pool(argv)
                    if pool:
                        break
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        pass
    # An unknown model still animates the card background, without guessing a bar.
    _pool_cache[key] = (time.time(), pool)
    return pool


def herdr_sessions(me):
    """({scope: agents in this pane's tab, its workspace, every workspace},
    working pane ids per profile). Herdr lists every workspace's panes."""
    out = subprocess.run([HERDR, "pane", "list"], capture_output=True, text=True, encoding="utf-8",
                         errors="replace", timeout=5)
    panes = json.loads(out.stdout)["result"]["panes"]
    mine = next((p for p in panes if p.get("pane_id") == me), {})
    tab = mine.get("tab_id") or os.environ.get("HERDR_TAB_ID")
    space = mine.get("workspace_id") or os.environ.get("HERDR_WORKSPACE_ID")
    found, working = {s: {} for s in SCOPE_ORDER}, {}
    grok = grokbot_turns()
    for pane in panes:
        if pane.get("pane_id") == me:
            continue
        name = provider_of(pane.get("agent")) or pane_agent(pane["pane_id"])
        if not name:
            continue
        # Herdr can ignore Grok Bot's own reports, so its turn file counts too.
        if name == "Cursor" and pane["pane_id"] in grok:
            busy, pool = True, "gb"
        else:
            busy = pane.get("agent_status") == "working"
            pool = cursor_pool(pane) if busy and name == "Cursor" else None
        if busy:
            working.setdefault(name, set()).add(pane["pane_id"])
        scopes = ["all"] + ["workspace"] * (pane.get("workspace_id") == space) + ["tab"] * (pane.get("tab_id") == tab)
        for scope in scopes:
            slot = found[scope].setdefault(name, {"panes": 0, "working": 0})
            slot["panes"] += 1
            slot["working"] += busy
            if pool:
                pools = slot.setdefault("pools", {})
                pools[pool] = pools.get(pool, 0) + 1

    def reach(pane_id, pid=None):
        pane = next((p for p in panes if p.get("pane_id") == pane_id), None)
        if pane is None:
            return ["all"]
        return (["all"] + ["workspace"] * (pane.get("workspace_id") == space)
                + ["tab"] * (pane.get("tab_id") == tab))

    add_star_turns(found, working, reach)
    return found, working


def star_turns():
    """[(provider, pane id, pid)] for each turn StarCLI is running right now."""
    turns = []
    STAR_POOLS.clear()
    for path in STAR_LIVE.glob("*.json") if STAR_LIVE.is_dir() else ():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            pid = int(data["pid"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        # A stale file from a StarCLI that died mid-turn.
        from star_mesh import alive
        if not alive(pid):
            try:
                path.unlink()
            except OSError:
                pass
            continue
        turns.append((data.get("provider"), data.get("pane"), pid))
        if data.get("provider") == "Cursor":
            STAR_POOLS[pid] = cursor_pools.model_pool(data.get("model"))
    return turns


def grokbot_turns():
    """Herdr pane ids where Grok Bot is running a turn right now."""
    panes = set()
    for path in GROKBOT_LIVE.glob("*.json") if GROKBOT_LIVE.is_dir() else ():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            pid = int(data["pid"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        from star_mesh import alive
        if not alive(pid):
            try:
                path.unlink()
            except OSError:
                pass
            continue
        if data.get("pane"):
            panes.add(data["pane"])
    return panes


def add_star_turns(found, working, reach=lambda pane, pid=None: list(SCOPE_ORDER)):
    """Light up StarCLI where its pane is, and note the providers it is driving
    (Star's card shows them). Star keeps its own pane count, or one when its pane
    wasn't seen (StarCLI outside Herdr)."""
    driving = set()
    for provider, pane, pid in star_turns():
        # The provider is shown inside Star's card, not as a card of its own.
        for scope in reach(pane, pid):
            slot = found[scope].setdefault(STAR, {"panes": 0, "working": 0})
            slot["working"] += 1
            slot["panes"] = max(slot["panes"], 1)
        working.setdefault(STAR, set()).add(f"star:{pid}")
        if provider:
            driving.add(provider)
    with LOCK:
        STAR_DRIVING.clear()
        STAR_DRIVING.update(driving)


REX = os.environ.get("REX_BIN_PATH") or "rex"
_rex_roots = {}   # Rex block id -> the pid its terminal started, which lasts the block's life


def rex_json(*args):
    out = subprocess.run([REX, *args], capture_output=True, text=True, encoding="utf-8",
                         errors="replace", timeout=5)
    return json.loads(out.stdout)


def rex_root(session, block):
    if block not in _rex_roots:
        try:
            _rex_roots[block] = int(rex_json("block", "call", "-s", session, "-b", block, "process")["child"]["pid"])
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            return None
    return _rex_roots[block]


def descendants(roots, procs):
    children = {}
    for pid, ppid, _ in procs:
        children.setdefault(ppid, []).append(pid)
    seen, stack = set(), list(roots)
    while stack:
        pid = stack.pop()
        if pid not in seen:
            seen.add(pid)
            stack.extend(children.get(pid, ()))
    return seen


def rex_text(*args):
    out = subprocess.run([REX, *args], capture_output=True, text=True, encoding="utf-8",
                         errors="replace", timeout=5)
    return out.stdout if out.returncode == 0 else ""


def bottom(screen, n):
    return [line.lower() for line in screen.splitlines() if line.strip()][-n:]


# Herdr's screen rules (herdr/distribution/agent-detection) for agents that do
# not report their state to Rex. An approval prompt on screen means blocked.
BLOCKED_HINTS = ("write to this file?", "run this command?", "(y) (enter)", "skip (esc or n)", "keep (n)")
SPINNER_WORKING = re.compile(r"^\s*(⬡|⬢|[\u2800-\u28ff]+)\s+[^\W\d_]\w*ing\b")
BACKGROUND_WORKING = re.compile(r"\b[1-9][0-9]*\s+background\s+tasks?\b")
KIRO_TITLE = re.compile(r"(?i)^[◐◓◑◒/|\\-]\s+kiro:")
KIRO_WORKFLOW_HEADER = re.compile(r"^workflow\(s\)(?:\s|$)")
KIRO_WORKFLOW_STATUS = re.compile(r"^[│|]\s+.+? - running\s*[│|]")
KIRO_WORKFLOW_TAB = re.compile(r"(?:^|\s)[1-9]:[▶>]\s+")
KIRO_WORKFLOW_SUMMARY = re.compile(r"^[●*]\s+[1-9]\d*(?: workflows?)? running(?:\s*[,·.]|$)")
KIRO_WORKFLOW_LIST = re.compile(r"^workflows \([1-9]\d*\)$")
KIRO_WORKFLOW_ROW = re.compile(r"^(?:[├└]──|\+--) .+ [·.] running [·.] steps \d+/\d+")


def cursor_screen_working(screen, title=""):
    if any(hint in line for line in bottom(screen, 12) for hint in BLOCKED_HINTS):
        return False
    return (any("ctrl+c to stop" in line for line in bottom(screen, 6))
            or any(BACKGROUND_WORKING.search(line) for line in bottom(screen, 5))
            or any(SPINNER_WORKING.search(line) for line in bottom(screen, 8)))


def kiro_screen_working(screen, title=""):
    lines = bottom(screen, 32)
    if any(hint in line for line in lines[-12:] for hint in BLOCKED_HINTS):
        return False
    if KIRO_TITLE.search(title or "") or any("kiro is working" in line for line in lines[-4:]):
        return True

    # The full-screen Workflow Monitor replaces the chat prompt and its busy footer.
    top = [line.strip().lower() for line in screen.lstrip().split("\n", 3)[:3]]
    if top and KIRO_WORKFLOW_HEADER.match(top[0]):
        return any(KIRO_WORKFLOW_STATUS.match(line) or KIRO_WORKFLOW_TAB.search(line) for line in top[1:])

    # In chat, background workflows appear in the collapsed or expanded activity tray.
    if any(KIRO_WORKFLOW_SUMMARY.match(line.strip()) for line in lines[-12:]):
        return True
    for i, line in enumerate(lines):
        if i and KIRO_WORKFLOW_LIST.fullmatch(line.strip()) and "ctrl+x collapse" in lines[i - 1]:
            for row in lines[i + 1:]:
                row = row.strip()
                if not row.startswith(("├──", "└──", "+--")):
                    break
                if KIRO_WORKFLOW_ROW.match(row):
                    return True
    return False


SCREEN_WORKING = {"Cursor": cursor_screen_working, "Kiro": kiro_screen_working}


def rex_working(session, block, agents=()):
    """Whether the block's agent is working: its program tells Rex so (Claude,
    Codex and Antigravity report Rex's program status), or, for agents that do
    not, its screen shows it the way Herdr's detection reads it."""
    try:
        records = rex_json("block", "call", "-s", session, "-b", block, "program_status").get("records") or []
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        records = []
    if any(r.get("state") == "working" for r in records):
        return True
    readers = [SCREEN_WORKING[name] for name in agents if name in SCREEN_WORKING]
    if not readers:
        return False
    try:
        screen = rex_text("capture", "-s", session, "-b", block, "--trim")
        title = rex_json("block", "call", "-s", session, "-b", block, "title").get("title", "")
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return False
    return any(read(screen, title) for read in readers)


def rex_sessions(me, working):
    """{scope: agents in this pane's Rex tab, its session, every session}, from
    the process tree under each block, each working while its program tells
    Rex so. working collects the working blocks per provider.

    This pane's session is the one that holds it: Rex 1.0 sets only REX_BLOCK
    in a terminal, and a tab can move to another session."""
    tabs, live = [], set()
    for entry in rex_json("ls", "--json").get("sessions", []):
        session = entry["session_id"]
        for window in rex_json("session", "inspect", session, "--json").get("windows", []):
            blocks = [b["block_id"] for layer in window.get("layers", []) for b in layer.get("blocks", [])]
            live.update(blocks)
            tabs.append((session, blocks))
    here = next((session for session, blocks in tabs if me in blocks), None)
    placed = []
    for session, blocks in tabs:
        scopes = ["all"] + ["workspace"] * (session == here) + ["tab"] * (me in blocks)
        placed.extend((session, block, scopes) for block in blocks if block != me)
    for block in set(_rex_roots) - live:
        del _rex_roots[block]
    procs = processes()
    by_pid = {pid: argv for pid, _, argv in procs}
    found = {scope: {} for scope in SCOPE_ORDER}
    under = {scope: set() for scope in SCOPE_ORDER}
    for session, block, scopes in placed:
        root = rex_root(session, block)
        if root is None:
            continue
        tree = descendants([root], procs)
        for scope in scopes:
            under[scope] |= tree
        agents = agents_under([root], procs)
        if not agents:
            continue
        busy = rex_working(session, block, agents)
        pool = None
        if busy and "Cursor" in agents:
            argv = next((by_pid[pid] for pid in tree if from_argv(by_pid.get(pid, [])) == "Cursor"), None)
            if argv:
                pool = "gb" if "grokbot" in " ".join(argv[:3]).lower() else cursor_pools.argv_pool(argv)
        for name, count in agents.items():
            if busy:
                working.setdefault(name, set()).add(block)
            for scope in scopes:
                slot = found[scope].setdefault(name, {"panes": 0, "working": 0})
                slot["panes"] += count
                slot["working"] += busy
                if pool and name == "Cursor":
                    pools = slot.setdefault("pools", {})
                    pools[pool] = pools.get(pool, 0) + 1
    # A StarCLI turn lights Star's card only where its process runs.
    add_star_turns(found, working, lambda pane, pid=None: [s for s in SCOPE_ORDER if pid in under[s]] or ["all"])
    return found


def tmux_sessions():
    """{scope: agents in this tmux window, its session, every session}; tmux
    can't say which are working."""
    procs = processes()

    def agents(*scope):
        out = subprocess.run(["tmux", "list-panes", *scope, "-F", "#{pane_pid}"],
                             capture_output=True, text=True, timeout=5)
        roots = [int(p) for p in out.stdout.split() if p.isdigit()]
        return {name: {"panes": n, "working": 0} for name, n in agents_under(roots, procs).items()}

    return {"tab": agents(), "workspace": agents("-s"), "all": agents("-a")}


def local_sessions():
    """Without a multiplexer: agents running anywhere on this computer."""
    procs = processes()
    roots = [pid for pid, ppid, _ in procs if ppid not in {p for p, _, _ in procs}]
    return {name: {"panes": n, "working": 0} for name, n in agents_under(roots, procs).items()}


def watch_sessions(stop):
    """Every two seconds: which agents run in this pane's tab, its workspace and
    every workspace (what the cards count) and which are working anywhere (read
    more often). A pane leaving "working" queues a re-read."""
    global HERDR_OK, SCOPES
    seen = {}  # provider -> set of working pane ids
    me = os.environ.get("HERDR_PANE_ID")
    while not stop.is_set():
        now_working, herdr = {}, False
        try:
            if me:
                found, now_working = herdr_sessions(me)
                scopes, herdr = {"tab": "this tab", "workspace": "this workspace", "all": "any workspace"}, True
            elif os.environ.get("REX_BLOCK"):
                found = rex_sessions(os.environ["REX_BLOCK"], now_working)
                scopes = {"tab": "this tab", "workspace": "this session", "all": "any session"}
            elif os.environ.get("TMUX"):
                found = tmux_sessions()
                scopes = {"tab": "this window", "workspace": "this session", "all": "any session"}
                add_star_turns(found, now_working)
            else:
                local = local_sessions()
                found = {scope: {k: dict(v) for k, v in local.items()} for scope in SCOPE_ORDER}
                scopes = dict.fromkeys(SCOPE_ORDER, "this computer")
                add_star_turns(found, now_working)
        except Exception:
            found, scopes = {s: {} for s in SCOPE_ORDER}, SCOPES
        with LOCK:
            for name, before in seen.items():
                if before - now_working.get(name, set()):  # a turn just ended
                    FORCED[name] = min(FORCED.get(name, math.inf), time.time() + SETTLE)
            BUSY.clear()
            BUSY.update({k: len(v) for k, v in now_working.items()})
            for scope in SCOPE_ORDER:
                SESSIONS[scope].clear()
                SESSIONS[scope].update(found[scope])
            HERDR_OK, SCOPES = herdr, scopes
        rescope()
        seen = now_working
        try:
            keep_awake.tick()   # looks at the agents itself, at most every few seconds
        except Exception:
            pass
        stop.wait(2)


_rex_theme_changed = None


def start_rex_theme():
    """Return the event that wakes this picker's Rex theme updater."""
    global _rex_theme_changed
    if not rex_status.inside_rex():
        return None
    if _rex_theme_changed is None:
        _rex_theme_changed = threading.Event()
        threading.Thread(target=watch_rex_theme, args=(_rex_theme_changed,), daemon=True).start()
    return _rex_theme_changed


def watch_rex_theme(changed):
    """Apply saved theme changes promptly and still watch for edits from other processes."""
    while True:
        changed.clear()
        try:
            import rex_theme
            stamp = os.stat(rex_theme.__file__).st_mtime_ns
            if stamp != getattr(rex_theme, "_loaded", stamp):
                import importlib   # an update replaced the file: an open panel takes it up
                importlib.reload(rex_theme)
            rex_theme._loaded = stamp
            rex_theme.sync()
        except Exception:
            pass
        changed.wait(2)


def rescope():
    """Count each card's working agents where its setting says. A provider gets a
    card when it is open where universal display reaches (this tab, workspace,
    or anywhere); the agent count beside its name follows its own setting.
    Run after every poll and when the settings screen closes."""
    global SCOPE
    reach = UNIVERSAL_SCOPE[preferences.get(UNIVERSAL.key)]
    counted = SESSIONS[preferences.get(COUNT.key)]
    with LOCK:
        PRESENT.clear()
        WORKING.clear()
        CURSOR_POOLS.clear()
        for name in SESSIONS["all"]:
            mode = card_mode(name)
            if mode == "off":
                continue
            slot = SESSIONS["all" if mode == "always" else mode].get(name)
            if slot and (mode == "always" or name in SESSIONS[reach]):
                PRESENT[name] = counted.get(name, {}).get("panes", 0)
                if slot["working"]:
                    WORKING[name] = slot["working"]
                    if name == "Cursor":
                        CURSOR_POOLS.update(slot.get("pools", {}))
        # A card needs its provider both within reach and within its own scope.
        modes = [preferences.get(s.key) for s in card_settings()]
        widest = max((min(SCOPE_ORDER.index(reach), SCOPE_ORDER.index(m)) for m in modes
                      if m in SCOPE_ORDER),
                     default=SCOPE_ORDER.index(reach))
        SCOPE = SCOPES[SCOPE_ORDER[widest]]


def load_holds():
    try:
        holds = json.loads(HOLDS_FILE.read_text())
    except Exception:
        return
    with LOCK:
        for name, until in holds.items():
            HOLDS[name] = max(HOLDS.get(name, 0), until)


def hold(name, seconds):
    """Make every reader of this provider wait, here and in the other pickers and panels."""
    load_holds()
    with LOCK:
        HOLDS[name] = max(HOLDS.get(name, 0), time.time() + seconds)
        holds = {n: u for n, u in HOLDS.items() if u > time.time()}
    try:
        ap.STATE.mkdir(parents=True, exist_ok=True)
        tmp = HOLDS_FILE.with_name(f".holds.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(holds))
        os.replace(tmp, HOLDS_FILE)
    except Exception:
        pass


def retry_after(error):
    try:
        seconds = int(error.headers.get("Retry-After") or 60)
    except (TypeError, ValueError):
        seconds = 60
    return min(900, max(30, seconds))


def merge_cache():
    """Adopt anything newer that agent-picker wrote, and write back what's newer here."""
    with LOCK:
        try:
            USAGE.update(ap.usage_cache.write(ap.USAGE_CACHE, USAGE))
        except OSError:
            USAGE.update(ap.usage_cache.merge(USAGE, ap.usage_cache.read(ap.USAGE_CACHE)))


def load_history():
    try:
        HISTORY.update(json.loads(HISTORY_FILE.read_text()))
    except Exception:
        pass


def record(name, windows):
    series = HISTORY.setdefault(name, [])
    series.append([time.time(), windows[0]["pct"]])
    cutoff = time.time() - 6 * 3600
    HISTORY[name] = [s for s in series if s[0] >= cutoff][-2000:]
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        tmp = HISTORY_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(HISTORY))
        os.replace(tmp, HISTORY_FILE)
    except Exception:
        pass


def fetch(name):
    try:
        windows = ap.numeric_windows(ap.FETCHERS[name]())
    except urllib.error.HTTPError as error:
        if error.code == 429:
            hold(name, retry_after(error))
        windows = None
    except Exception:
        windows = None
    with LOCK:
        INFLIGHT.discard(name)
        windows = ap.keep_missing(name, USAGE.get(name), windows)
        if windows:
            USAGE[name] = {"windows": windows, "fetched": time.time()}
            FAILS[name] = 0
            record(name, windows)
        else:
            FAILS[name] = FAILS.get(name, 0) + 1
    if windows:
        merge_cache()


def interval(name):
    working, unknown, idle = INTERVALS[name]
    base = working if BUSY.get(name) else idle if HERDR_OK else unknown
    return min(900, base * 2 ** min(FAILS.get(name, 0), 4))


def next_read(name, now):
    """When this provider's next read is due. Call with LOCK held."""
    entry = USAGE.get(name)
    # Another picker or panel's read counts too: the cache is shared.
    last = max(LAST_TRY.get(name, 0), entry["fetched"] if entry else 0)
    if entry and any(w.get("resets") and entry["fetched"] < w["resets"] < now for w in entry["windows"]):
        # a window rolled over since the last read: read it soon, once
        FORCED[name] = min(FORCED.get(name, math.inf), max(now, entry["fetched"] + 30))
    due = last + interval(name)
    if name in FORCED:
        due = min(due, max(FORCED[name], last + MIN_GAP[name]))
    return max(due, HOLDS.get(name, 0))  # a forced read waits out a 429 too


def schedule(providers, stop):
    """Start each provider's read once it's due; never two at once per provider."""
    tick = 0
    while not stop.is_set():
        now = time.time()
        with LOCK:
            for name in providers:
                if name not in INFLIGHT and now >= next_read(name, now):
                    FORCED.pop(name, None)
                    LAST_TRY[name] = now
                    INFLIGHT.add(name)
                    threading.Thread(target=fetch, args=(name,), daemon=True).start()
        tick += 1
        if tick % 30 == 0:
            merge_cache()
            load_holds()
        stop.wait(0.5)


def force_all(providers):
    load_holds()
    with LOCK:
        for name in providers:
            FORCED[name] = 0
            LAST_TRY[name] = 0  # a manual refresh skips the minimum gap


# ---- drawing ----------------------------------------------------------------

class View:
    def __init__(self, agents, pinned=False):
        # Provider-specific layouts can name Grok Bot; its quota still occupies
        # Cursor's third bar, including in pinned herdr-ai usage panes.
        profiles = {a["name"]: a for a in ap.AGENTS}
        agents = list({a.get("usage_provider", a["name"]):
                       profiles.get(a.get("usage_provider", a["name"]), a) for a in agents}.values())
        self.installed = agents   # every listed profile, in picker order
        self.pinned = pinned      # draw every listed profile, even ones not beside this pane
        self.toast_until = 0
        self.theme_menu = None
        self.peek_until = 0       # while Tab is held: every connected provider gets a card
        for agent in agents:
            card_setting(agent["name"])
        self.agents = self.present()  # the ones with a card; refreshed each frame

    def present(self):
        if self.pinned:
            return list(self.installed)
        peek = self.peeking()
        with LOCK:
            return [a for a in self.installed if a["name"] in PRESENT
                    or (peek and (a["name"] in ap.FETCHERS or a["name"] == STAR) and ap.is_shown(a))
                    or card_mode(a["name"]) == "always"]

    def peeking(self):
        return time.time() < self.peek_until

    def hold(self, releases):
        """Tab is down. With release events the peek lasts until Tab comes up; the
        deadline only covers a release that never arrives. Without them, key
        repeat keeps it alive: the first repeat comes after the keyboard's
        initial delay, the rest close together."""
        gap = 1.0 if releases else 0.25 if self.peeking() else 0.6
        self.peek_until = time.time() + gap

    @property
    def theme(self):
        themes.reload()     # rate limited; picks up a theme added to either file
        return theme_index(self.theme_menu.value if self.theme_menu else preferences.get(THEME.key))

    @property
    def anim(self):
        return preferences.get(ANIMATE.key)

    def style(self, i):
        """The gradient a card is drawn in under the current theme."""
        stops = THEMES[self.theme]["stops"]
        agent = self.agents[i]
        if stops is None:
            # bars can use a lighter gradient than the picker's highlight
            return dict(agent, gradient=agent["bar_gradient"]) if agent.get("bar_gradient") else agent
        if stops == "rainbow":
            reference = rainbow_reference()
            return dict(reference, gradient=reference["bar_gradient"])
        theme = {"gradient": stops}
        return {"gradient": stops, "glow": 1.0,
                "color": ap.grad(theme, i / max(1, len(self.agents)) * 0.85)}

    def frame_style(self):
        stops = THEMES[self.theme]["stops"]
        if stops == "rainbow":
            return rainbow_reference()
        return BRAND_FRAME if stops is None else {"gradient": stops}


def window_len(label):
    return WINDOW_LEN.get(label, 30 * 86400)


def pace(w, now):
    """(fraction of the window elapsed, epoch the limit runs out at this pace or None)."""
    resets, pct = w.get("resets"), w["pct"]
    if not resets:
        return None, None
    length = window_len(w["label"])
    elapsed = now - (resets - length)
    frac = max(0.0, min(1.0, elapsed / length))
    out = None
    if pct > 0 and elapsed > length * 0.05:
        rate = pct / elapsed
        left = (100 - pct) / rate
        if now + left < resets:
            out = now + left
    return frac, out


# A limit is flagged once it is 70% used while its reset is still further away
# than this; a monthly limit that resets within five days is never flagged.
CONCERN_PCT = 70
CONCERN_LEFT = {"5h": 2 * 3600, "wk": 2 * 86400, "gb": 2 * 86400}   # anything else is monthly: 5 days


def concerning(w, now):
    if w["pct"] < CONCERN_PCT or not w.get("resets"):
        return False
    return w["resets"] - now > CONCERN_LEFT.get(w["label"], 5 * 86400)


def pct_color(w, st, now):
    return CONCERN if concerning(w, now) else mix(st["color"], WHITE, 0.6)


def ago(epoch):
    s = int(time.time() - epoch)
    if s < 10:
        return "just now"
    if s < 60:
        return f"{s}s ago"
    if s < 3600:
        return f"{s // 60}m ago"
    return f"{s // 3600}h ago"


SPARK_FULL = 5.0   # percent of a limit used in one slice that draws a full block
SPARKS = {}  # (provider, slices) -> (computed at, rates); recomputed every few seconds


def spark(name, n, now):
    cached = SPARKS.get((name, n))
    if cached and now - cached[0] < 5:
        return cached[1]
    rates = _spark(name, n, now)
    SPARKS[(name, n)] = (now, rates)
    return rates


def _spark(name, n, now):
    """Burn rate over the last five hours: how much of the first limit each slice used."""
    series = list(HISTORY.get(name) or [])
    if len(series) < 2 or series[0][0] > now - 3600:
        return None  # under an hour of history is too little to show a trend
    start, step = now - 5 * 3600, 5 * 3600 / n

    def value_at(t):
        v = None
        for ts, pct in series:
            if ts > t:
                break
            v = pct
        return v

    deltas = []
    for k in range(n):
        a, b = value_at(start + k * step), value_at(start + (k + 1) * step)
        deltas.append(None if b is None else max(0.0, b - (a if a is not None else b)))
    # Fixed scale, so a 1% blip stays a small tick: a full block is 5% of the
    # limit used in one slice (about 25 minutes), or the busiest slice if more.
    scale = max([SPARK_FULL] + [d for d in deltas if d])
    return [None if d is None else d / scale for d in deltas]


def title_color(style, pos, t):
    """One readable text gradient, shared by every provider in a theme."""
    phase = pos / 11 - t * 0.24
    if style.get("gradient") == "rainbow" or style.get("pastel") == "rainbow":
        return ap.rainbow_rgb(phase, 0.2)
    return mix(ap.grad(style, phase), WHITE, 0.2)


def put_name(line, agent, t, bold=True, panes=None, style=None):
    name = agent["name"]
    suffix = f" ({panes})" if panes is not None and panes > 1 else ""
    if style is not None:
        for k, ch in enumerate(name + suffix):
            line.put(ch, themes.label_color(title_color(style, k, t)), bold=bold and k < len(name))
    elif agent.get("pastel") == "rainbow":
        for k, ch in enumerate(name + suffix):
            line.put(ch, themes.label_color(ap.rainbow_rgb(k / 11 - t * 0.24, 0.2)), bold=bold and k < len(name))
    else:
        color = themes.label_color(agent.get("pastel") or agent["color"])
        line.put(name, color, bold=bold).put(suffix, color)


def draw_bar(line, w, bar, st, t, live, stale, now, offset, pulses=1):
    """pulses: how many bright waves run along the bar, one per working instance."""
    if st.get("bar_gradient"):
        st = dict(st, gradient=st["bar_gradient"])
    pct = min(100.0, w["pct"])
    concern = concerning(w, now)
    frac, _ = pace(w, now)
    left = depleting()
    bar_t = -t if left else t
    if left:
        # Lit for what's left; the brighter track runs on to where an even pace
        # would have left the bar by now, so it shows only when ahead of pace.
        pct, frac = 100 - pct, None if frac is None else 1 - frac
    filled = round(pct / 100 * bar)
    if pct >= 0.5 and filled == 0:
        filled = 1
    ahead = round(frac * bar) if frac is not None else 0
    for x in range(bar):
        if x < filled:
            c = ap.grad(st, x / max(1, bar) * st.get("bar_span", 0.5) + offset - bar_t * 0.08)
            if concern:
                c = mix(c, CONCERN, 0.45)
            if live:
                glint = max(wave(x + k * 12.0 / pulses, bar_t, 12.0, 7.0) for k in range(pulses)) ** 6
                c = mix(c, WHITE, 0.5 * glint)
            if stale:
                c = mix(c, SOFT, 0.55)
            line.put("▰", c)
        else:
            line.put("▱", AHEAD if x < ahead else TRACK)


CARDS = {}  # still cards, keyed by everything they show; moving ones are drawn every frame


def card(view, i, cw, t, now, rows=3, light_background=None):
    """The agent and its status, then a bar per limit, centered in `rows` lines
    (three at the least; a working card's glow fills all of them).

    Only a card with a working agent moves. The rest only change once a second
    (their countdowns), so they are drawn once and reused, and the redraw skips
    their lines entirely."""
    name = view.agents[i]["name"]
    with LOCK:
        entry = USAGE.get(name)
        fetching = name in INFLIGHT
        working = WORKING.get(name, 0)
        panes = PRESENT.get(name, 0)
        held = HOLDS.get(name, 0)
        driving = frozenset(STAR_DRIVING) if name == STAR else None
        drain_read = tuple(sorted((n, (USAGE.get(n) or {}).get("fetched"))
                                  for n in STAR_DRIVING)) if name == STAR else ()
        pools = tuple(sorted(CURSOR_POOLS.items())) if name == "Cursor" else ()
    held = held if held > now else 0
    # Working cards share the border's continuous 60 fps clock. Idle cards
    # still reuse their cached contents between countdown updates.
    step = t if working and view.anim else 0.0
    dots = int(t * 3) % 3 if fetching else 0
    key = (i, name, cw, rows, view.theme, view.anim, light_background, depleting(), int(now), entry and entry["fetched"], fetching,
           dots, working, len(HISTORY.get(name) or ()), step, panes, held, driving, pools, drain_read, tuple(sorted(map(str, STAR_POOLS.values()))),
           preferences.get(CURSOR_MODEL_BARS.key), preferences.get(CURSOR_GROK_TRANSIENT.key))
    if CARDS.get(i, (None,))[0] != key:
        CARDS[i] = (key, _card(view, i, cw, step, now, entry, fetching, working,
                             dots=dots, rows=rows, panes=panes, held=held,
                             light_background=light_background))
    return CARDS[i][1]


def _card(view, i, cw, t, now, entry, fetching, working, dots=None, rows=3, panes=None, held=0,
          light_background=None):
    agent = view.agents[i]
    name, st = agent["name"], view.style(i)
    themed = THEMES[view.theme]["stops"] is not None
    rainbow = THEMES[view.theme]["stops"] == "rainbow"
    live = working > 0
    dots = int(t * 3) % 3 if dots is None else dots
    stale = bool(entry) and now - entry["fetched"] > 20 * 60 and not fetching
    if panes is None:
        with LOCK:
            panes = PRESENT.get(name, 0)

    head = Line().put(" ")
    clock = t if view.anim else 0.0
    dot_color = WHITE if rainbow else title_color(st, 0, clock) if themed else agent["color"]
    if live:
        head.put(SPIN[int(t * 6) % len(SPIN)], dot_color, bold=True)
    else:
        head.put("●", dot_color)
    head.put(" ")
    put_name(head, agent, clock if themed else t, panes=panes, style=st if themed else None)
    if live:
        status, scol = f"{working} working", TEXT
    elif fetching:
        status, scol = "syncing" + "·" * (1 + dots), SOFT
    elif held:
        status, scol = f"limited {math.ceil(held - now)}s", WARN
    elif entry:
        status, scol = ago(entry["fetched"]), (WARN if stale else SOFT)
    elif name == STAR:
        status, scol = "estimated", SOFT
    else:
        status, scol = "", SOFT
    status = status.ljust(10) if fetching else status
    name_end = len(head.cells)
    available = max(0, cw - name_end - 2)
    if len(status) > available:
        if live:
            status = f"{working}×"
        status = clip(status, available)
    right = cw - 1 - len(status)
    # Burn-rate sparkline, switched off: uncomment to draw it before the status.
    # end = right - 2
    # if cw >= 50 and entry:
    #     rates = spark(name, 12, now)
    #     if rates and end - name_end >= 12 + 2:
    #         end -= 12
    #         for k, r in enumerate(rates):
    #             glyph = "·" if r is None else ap.BLOCKS[int(r * 7.99)]
    #             color = TRACK if r is None or r == 0 else ap.grad(st, k / 12 * 0.5 + i * 0.13 - t * 0.05)
    #             head.at(end + k, glyph, color)
    if live:
        clock = t if view.anim else 0.0
        count_color = (WHITE if rainbow or agent.get("pastel") == "rainbow"
                       else agent.get("pastel") or agent["color"])
        lead = len(str(working)) + 1
        for k, ch in enumerate(status):
            if ch.isdigit():
                color = title_color(st, k, clock) if themed and not rainbow else count_color
            else:
                pos = k - lead
                if themed and not rainbow:
                    color = title_color(st, pos, clock)
                    color = mix(color, WHITE, 0.3 * wave(pos, clock))
                else:
                    hue = ap.grad(st, pos / 7 * 0.7 - clock * 0.15)
                    color = mix(hue, WHITE, 0.2 + 0.3 * wave(pos, clock))
            head.at(right + k, ch, color, bold=ch.isdigit())
    else:
        head.at(right, status, scol)
    lines = [head.pad(cw)]

    if name == STAR:
        targets = drain_targets(now) if live else []
        if targets:
            lines += drained_lines(cw, t, now, view.anim, st, rainbow, targets)
        else:
            lines += star_lines(cw, t, now, live, view.anim, st if themed else None, rainbow)
    elif not entry and not ap.display_windows(name, entry):
        if name not in ap.FETCHERS:
            msg = "no usage reader for this CLI yet"
        else:
            msg = ("reading limits" + "·" * (1 + dots)) if fetching else f"no data · is {name} signed in?"
        lines.append(Line().put("   ").put(clip(msg, cw - 4), SOFT).pad(cw))
    else:
        for k, w in enumerate(ap.display_windows(name, entry)):
            w = dict(w)
            if w.get("pct") is None:
                line = Line().put("   ").put(w["label"].ljust(2), LABEL).put(" ")
                bar = min(40, max(0, cw - 23))
                line.put("▱" * bar, TRACK).put("   —", SOFT)
                lines.append(line.pad(cw))
                continue
            if w.get("resets") and w["resets"] < now:
                w["pct"] = 0  # rolled over since this was read
            pct = w["pct"]
            line = Line().put("   ").put(w["label"].ljust(2), LABEL).put(" ")
            tail = f"↻ {until(w.get('resets'))}" if w.get("resets") else ""
            tail_w = 12 if cw - 6 - 5 - 12 >= 6 else 0
            bar = min(40, cw - 6 - 5 - tail_w - 1)
            if bar >= 3:
                active = CURSOR_POOLS.get(w["label"], 0) if name == "Cursor" else working
                bar_t = t if view.anim and (active or name != "Cursor") else 0
                draw_bar(line, w, bar, st, bar_t, bool(active and view.anim), stale, now,
                         0 if themed else i * 0.13,
                         pulses=max(1, min(active, 4)))
            pcol = pct_color(w, st, now)
            pcol = WHITE if rainbow else (mix(pcol, SOFT, 0.5) if stale else pcol)
            line.put(f" {shown_pct(pct):3.0f}%", pcol, bold=True)
            if tail_w and tail:
                line.put("  " + tail, CONCERN if concerning(w, now) else (TEXT if live else SOFT))
            lines.append(line.pad(cw))
        raw_windows = (entry or {}).get("windows", [])
        credits = ap.credits_text(raw_windows[0]) if len(raw_windows) == 1 else None
        if credits:
            # a lone limit's spare row, lined up with the start of its bar
            lines.append(Line().put("      ").put(clip(credits, cw - 7), SOFT).pad(cw))
    while len(lines) < 3:
        lines.append(Line().pad(cw))
    if rows >= 7:
        lines.insert(1, Line().pad(cw))   # room to breathe between the name and its bars
    top = max(0, (rows - len(lines)) // 2)
    lines = [Line().pad(cw) for _ in range(top)] + lines
    lines += [Line().pad(cw) for _ in range(rows - len(lines))]
    if live and (view.anim or light_background is not None):
        return ap.lit(lines, st, t if view.anim else 0.0,
                      light_background=light_background)
    return [line.paint(light=light_background is not None) for line in lines]


def star_info(now):
    import star_meter
    with LOCK:
        usage, driving = dict(USAGE), set(STAR_DRIVING)
    info = star_meter.summary(usage, {a["name"] for a in ap.AGENTS if ap.installed(a)},
                              {a["name"]: a for a in ap.AGENTS}, now)
    return star_meter, info, driving


def drained(info, driving):
    """The part of Star's meter for the provider StarCLI is draining right now (the
    one with the least left when several run), or None when it is idle."""
    if not info:
        return None
    active = [p for p in info["parts"] if p["name"] in driving]
    return min(active, key=lambda p: p["now"]) if active else None


def drain_targets(now):
    """[(part, usage entry, pools)] for each provider StarCLI is draining right now,
    in the meter's order. pools is the Cursor pools its turns use (else empty)."""
    _, info, driving = star_info(now)
    if not info:
        return []
    out = []
    for part in info["parts"]:
        if part["name"] not in driving:
            continue
        with LOCK:
            entry = USAGE.get(part["name"])
            pools = set(STAR_POOLS.values()) - {None} if part["name"] == "Cursor" else set()
        out.append((part, entry, pools))
    return out


def only_pools(windows, pools):
    return [w for w in windows if w.get("label") in pools] if pools else windows


def drained_lines(cw, t, now, anim, st, rainbow, targets):
    """Star's card body while StarCLI drains providers: each one's name where the
    sigma was, then a bar per limit (5h and wk, or Cursor's pool), in Star's colors
    except Gemini, which keeps its own gradient."""
    lines = []
    shorts = [meter_short(part["name"]) for part, _, _ in targets]
    width = max(map(len, shorts))
    for (part, entry, pools), short in zip(targets, shorts):
        own = part["name"] == "Antigravity"
        style = part["agent"] if own else st
        windows = only_pools(ap.display_windows(part["name"], entry), pools)[:2]
        pad = width + 1
        for k, w in enumerate(windows):
            w = dict(w)
            line = Line().put("   ")
            if k == 0:
                for n, ch in enumerate(short.ljust(width)):
                    line.put(ch, WHITE)
            else:
                line.put(" " * width)
            line.put(" ").put(w["label"].ljust(2), LABEL).put(" ")
            if w.get("pct") is None:
                line.put("▱" * max(3, min(40, cw - 14 - pad)), TRACK).put("   —", SOFT)
                lines.append(line.pad(cw))
                continue
            if w.get("resets") and w["resets"] < now:
                w["pct"] = 0
            tail_w = 12 if cw - 6 - pad - 5 - 12 >= 6 else 0
            bar = min(40, cw - 7 - pad - 5 - tail_w - 1)
            if bar >= 3:
                draw_bar(line, w, bar, style, t if anim else 0.0, anim, False, now, 0, pulses=1)
            pcol = WHITE if rainbow else pct_color(w, style, now)
            line.put(f" {shown_pct(w['pct']):3.0f}%", pcol, bold=True)
            if tail_w and w.get("resets"):
                line.put("  ↻ " + until(w["resets"]), CONCERN if concerning(w, now) else TEXT)
            lines.append(line.pad(cw))
    return lines


def meter_short(name):
    import star_meter
    return star_meter.SHORT.get(name, name)[:11]


def star_lines(cw, t, now, live, anim, style=None, rainbow=False):
    """Star's card body: its estimated limit as one bar split by provider, in the
    order their limits reset and in their own colors (the providers StarCLI is
    driving shimmer), then, when that setting is on, each provider's countdown."""
    meter, info, driving = star_info(now)
    if not info:
        return [Line().put("   ").put(clip("no provider readings yet", cw - 4), SOFT).pad(cw)]
    left = depleting()
    part = drained(info, driving)
    shown_info = {**info, "now": part["now"]} if part else info
    label = part["label"].ljust(2) if part else "∑ "
    line = Line().put("   ").put(label, LABEL).put(" ")
    tail_w = 12 if cw - 6 - 5 - 12 >= 6 else 0
    bar = min(40, cw - 6 - 5 - tail_w - 1)
    sizes = None
    if bar >= 3:
        cells, sizes = meter.bar(shown_info, bar, left, t if anim else 0.0, driving, live and anim,
                                 style=style or (part["agent"] if part else None))
        for glyph, color in cells:
            line.put(glyph, color)
    shown = shown_info["now"] if left else 100 - shown_info["now"]
    line.put(f" {shown:3.0f}%", WHITE if rainbow else meter.pct_color(-t * 0.1 if live and anim else 0.0), bold=True)
    soon = part if part and part["resets"] else info["soonest"]
    if tail_w and soon:
        line.put("  ↻ " + until(soon["resets"]), TEXT if live else SOFT)
    if not ap.star_resets():   # the cooldown dots are opt-in (settings, Star section)
        return [line.pad(cw)]
    second = Line().put("      ")
    for ch, color in meter.resets_row(info, cw - 7, sizes, now):
        second.put(ch, color)
    return [line.pad(cw), second.pad(cw)]


def compact_row(view, i, width, t, now, light_background=None):
    """One line per agent for short panes: ● Claude  5h ▰▰▱ 23%  wk ▰▱▱ 18%."""
    agent = view.agents[i]
    name, st = agent["name"], view.style(i)
    brand = THEMES[view.theme]["stops"] is None
    rainbow = THEMES[view.theme]["stops"] == "rainbow"
    with LOCK:
        entry = USAGE.get(name)
        working = WORKING.get(name, 0)
        panes = PRESENT.get(name, 0)
    targets = drain_targets(now) if name == STAR and working else []
    target = min(targets, key=lambda x: x[0]["now"]) if targets else None
    star_row = name == STAR and not target
    border_space = width >= 4
    if border_space:
        width -= 2
    t = (t if view.anim else 0.4) if brand else (t if working and view.anim else 0.0)
    line = Line()
    dot = SPIN[int(t * 12) % len(SPIN)] if working else "●"
    dot_color = WHITE if rainbow else agent["color"] if brand else title_color(st, 0, t)
    line.put(dot, dot_color).put(" ")
    suffix = f" ({panes})" if panes > 1 else ""
    name_w = min(max(11, len(name) + len(suffix)), max(4, width // 2))
    start = len(line.cells)
    put_name(line, agent, t, panes=panes, style=None if brand else st)
    del line.cells[start + name_w:]
    line.pad(start + name_w)
    meter, info, driving = star_info(now) if star_row else (None, None, None)
    if info:
        part = drained(info, driving)
        if part:
            info = {**info, "now": part["now"]}
        line.put(f" {part['label'].ljust(2)} " if part else " ∑  ", LABEL)
        bar = min(24, width - len(line.cells) - 6)
        if bar >= 3:
            cells, _ = meter.bar(info, bar, depleting(), t if view.anim else 0.0, driving, bool(working and view.anim),
                                 style=None if brand and not part else part["agent"] if brand else st)
            for glyph, color in cells:
                line.put(glyph, color)
        shown = info["now"] if depleting() else 100 - info["now"]
        line.put(f"{shown:4.0f}%", WHITE if rainbow else meter.pct_color(), bold=True)
    elif target or entry or ap.display_windows(name, entry):
        if target:
            part, entry, pools = target
            if part["name"] == "Antigravity":
                st = part["agent"]
            line.put(" " + meter_short(part["name"]), WHITE)
            windows = only_pools(ap.display_windows(part["name"], entry), pools)[:2]
        else:
            windows = ap.display_windows(name, entry)
        credits = ap.credits_text(windows[0]) if len(windows) == 1 else None
        share = (width - len(line.cells)) // max(2, len(windows))
        if credits:
            # the bar gives up whatever the credits need from the second half
            share = min(share, width - len(line.cells) - len(credits) - 1)
        for w in windows:
            w = dict(w)
            if w.get("pct") is None:
                line.put(" " + w["label"] + "  —", SOFT)
                continue
            if w.get("resets") and w["resets"] < now:
                w["pct"] = 0
            seg_start = len(line.cells)
            line.put(" " + w["label"].ljust(2) + " ", LABEL)
            bar = min(16, share - 9)
            if bar >= 2:
                active = CURSOR_POOLS.get(w["label"], 0) if name == "Cursor" else working
                bar_t = t if view.anim and (active or name != "Cursor") else 0
                draw_bar(line, w, bar, st, bar_t,
                         bool(active and view.anim and (rainbow or name == "Cursor")), False, now,
                         i * 0.13 if brand else 0, pulses=max(1, min(active, 4)))
            line.put(f"{shown_pct(w['pct']):4.0f}%", WHITE if rainbow else pct_color(w, st, now), bold=True)
            line.pad(max(len(line.cells), seg_start + share))
        if credits:
            line.put(" " + clip(credits, width - len(line.cells) - 1), SOFT)
    else:
        line.put(" ··", SOFT)
    line.pad(width)
    if light_background is not None and working:
        content = ap.lit([line], border_style(view, i), t,
                         light_background=light_background)[0]
    else:
        content = line.paint(light=light_background is not None)
    if border_space:
        if working:
            ring = ap.border_ring(border_style(view, i), t, width,
                                  light_background=light_background)
            return ring[(1, 0)] + RESET + content + ring[(1, width + 1)] + RESET
        return " " + content + " "
    return content


GAP_X = 3
MIN_CW, MAX_CW = 24, 66


def plan(n, width, height, heights=None):
    """Arrange the cards in the fewest columns that fit: tall panes stack them,
    wide short panes put them side by side."""
    heights = heights or [3] * n
    for ncols in range(1, n + 1):
        cw = min(MAX_CW, (width - GAP_X * (ncols - 1)) // ncols)
        if cw < MIN_CW:
            return None
        nr = math.ceil(n / ncols)
        body_h = sum(max(heights[r * ncols:(r + 1) * ncols]) for r in range(nr))
        for gap in (2, 1, 0):
            if body_h + (nr - 1) * gap <= height - (2 if gap == 2 else 0):
                return ncols, cw, nr, gap
    return None


def overlay(cells, col, text, color, bold=False, style=None, t=0.0, readable=False):
    for k, ch in enumerate(text):
        if 0 <= col + k < len(cells):
            shade = title_color(style, k, t) if style is not None else color
            shade = themes.label_color(shade) if readable else shade
            cells[col + k] = f"{ap.fg(shade)}{BOLD if bold else ''}{ch}{RESET}"


def working_card(view, i, width, t, now, lids=True, active=True, height=None, light_background=None):
    """Reserve the selector's border space, drawing it only while working.
    height: total lines including lids; the card grows to fill it."""
    minimum = card_rows(view.agents[i])
    inner = minimum if height is None else max(minimum, height - (2 if lids else 0))
    content = card(view, i, width - 2, t, now, rows=inner,
                   light_background=light_background)
    style = border_style(view, i)
    tick = t if view.anim else 0.4
    ring = ap.border_ring(style, tick, width - 2, len(content),
                          light_background=light_background) if active else None
    lines = [(ring[(y + 1, 0)] + RESET if active else " ") + line
             + (ring[(y + 1, width - 1)] + RESET if active else " ")
             for y, line in enumerate(content)]
    if lids:
        lines.insert(0, "".join(ring[(0, c)] for c in range(width)) + RESET if active else " " * width)
        lines.append("".join(ring[(len(content) + 1, c)] for c in range(width)) + RESET
                     if active else " " * width)
    return lines


def card_rows(agent):
    if agent["name"] == STAR:
        targets = drain_targets(time.time()) if STAR_DRIVING else []
        return max(3, 1 + sum(len(only_pools(ap.display_windows(p["name"], e), pl)[:2]) for p, e, pl in targets))
    windows = ap.display_windows(agent["name"], USAGE.get(agent["name"]))
    # Permanent mode reserves the third row even before the first read.
    return max(4 if agent["name"] == "Cursor" and preferences.get(CURSOR_GROK_TRANSIENT.key) is not True else 3,
               1 + len(windows))


def empty_state(width, height):
    """Shown until an agent is open beside this pane."""
    title = f"no agents in {SCOPE}"
    lines = [(title, TEXT, True), ("", None, False)]
    hint = "open one with agent and its limits show up here"
    if height >= 4:
        lines.append((hint, SOFT, False))
    out = []
    for text, color, bold in lines:
        text = clip(text, width)
        left = (width - len(text)) // 2
        out.append(" " * left + (ap.fg(color) + (BOLD if bold else "") + text + RESET if text else "")
                   + " " * (width - left - len(text)))
    return out


class ThemeMenu:
    """Preview themes without changing the saved preference until applied."""
    def __init__(self, current):
        themes.reload()
        self.items = themes.names()
        self.original = current
        self.index = self.items.index(current) if current in self.items else 0
        self.columns = 1

    @property
    def value(self):
        return self.items[self.index]

    def handle(self, key):
        if key.startswith("release:"):
            return None
        if key in ("esc", "q", "t", "\x7f", "\b"):
            return "cancel"
        if key in ("\r", "\n", " ", "shift-enter"):
            return "apply"
        if key in ("left", "h"):
            delta = -1
        elif key in ("right", "l", "\t"):
            delta = 1
        elif key in ("up", "k"):
            delta = -self.columns
        elif key in ("down", "j"):
            delta = self.columns
        else:
            return None
        self.index = (self.index + delta) % len(self.items)
        return None


def theme_panel(menu, cols, rows, t, light_background=None):
    """A scrollable grid when space permits, otherwise a compact list."""
    if cols <= 0 or rows <= 0:
        return []
    grid = cols >= 60 and rows >= 12
    menu.columns = min(4, cols // 25) if grid else 1
    width = max(1, cols // menu.columns)
    chrome = 2 if rows >= 3 else 0
    available = max(1, (rows - chrome) // (3 if grid else 1))
    selected_row = menu.index // menu.columns
    total_rows = math.ceil(len(menu.items) / menu.columns)
    first = max(0, min(selected_row - available + 1, total_rows - available))
    out = [clip(" themes · preview · enter apply · esc cancel", cols)] if chrome else []
    for row in range(first, min(total_rows, first + available)):
        parts = [[], [], []] if grid else [[]]
        for col in range(menu.columns):
            i = row * menu.columns + col
            if i >= len(menu.items):
                break
            name = menu.items[i]
            entry = THEMES[theme_index(name)]
            selected, saved = i == menu.index, name == menu.original
            marker = "❯" if selected else "•" if saved else " "
            label = f"{marker} {name}" + (" ✓" if saved else "")
            sample_width = min(5, max(0, width - 8))
            label_width = max(0, width - sample_width - 1)
            label = clip(label, label_width).ljust(label_width)
            stops = entry["stops"]
            style = BRAND_FRAME if stops is None else rainbow_reference() if stops == "rainbow" else {"gradient": stops}
            color = themes.label_color(ap.grad(style, 0.35))

            def shade(pos):
                return ap.rainbow_rgb(pos, 0.25) if stops == "rainbow" else ap.grad(style, pos)

            def painted_label(text):
                weight = BOLD if selected else ""
                background = (ap.bg(ap.light_surface(light_background))
                              if selected and light_background is not None else "")
                if stops != "rainbow":
                    foreground = ap.light_ink(color) if light_background is not None else color
                    return background + ap.fg(foreground) + weight + text + RESET
                painted = []
                for k, ch in enumerate(text):
                    foreground = shade((k - 2) / max(1, len(name) - 1))
                    if light_background is not None:
                        foreground = ap.light_ink(foreground)
                    painted.append(background + ap.fg(foreground) + weight + ch + RESET)
                return "".join(painted)

            part = painted_label(label)
            for k in range(sample_width):
                part += ap.fg(shade(k / max(1, sample_width - 1))) + "▰" + RESET
            if grid:
                inner = width - 3
                edge = (ap.light_ink(WHITE) if light_background is not None else WHITE) if selected else SOFT
                border = ap.fg(edge)
                text = clip(f"{marker} {name}" + (" ✓" if saved else ""), inner).ljust(inner)
                samples = "".join(ap.fg(shade(k / max(1, inner))) + "▰" + RESET
                                  for k in range(inner))
                parts[0].append(border + "╭" + "─" * inner + "╮" + RESET + " ")
                parts[1].append(border + "│" + RESET + painted_label(text) + border + "│" + RESET + " ")
                parts[2].append(border + "╰" + RESET + samples + border + "╯" + RESET + " ")
            else:
                parts[0].append(part + " ")
        out.extend("".join(line) for line in parts)
    if chrome:
        while len(out) < rows - 1:
            out.append("")
        out.append(clip(" arrows preview · enter apply · esc cancel", cols))
    return out[:rows]


def render(view, cols, rows, t, light_background=None):
    """The frame's rows. A framed body row is (left edge, content, right edge), so
    the redraw can rewrite the animated border without resending the content."""
    if view.theme_menu is not None:
        return theme_panel(view.theme_menu, cols, rows, t, light_background=light_background)
    now = time.time()
    view.agents = view.present()   # one consistent list for the whole frame
    n = len(view.agents)
    framed = cols >= 26 and rows >= max(n, 4) + 2
    if not n and not framed:
        return [clip(f"no agents in {SCOPE}", cols)]
    if not framed:
        return [compact_row(view, i, cols, t, now, light_background=light_background) for i in range(n)][:rows]

    ring = ap.border_ring(view.frame_style(), t if view.anim else 0.4, cols - 2, rows - 2,
                          light_background=light_background)
    top = [ring[(0, c)] for c in range(cols)]
    bottom = [ring[(rows - 1, c)] for c in range(cols)]

    # title, and the theme name (bright for a moment after switching)
    themed = THEMES[view.theme]["stops"] is not None
    text_style = view.frame_style() if themed else None
    clock = t if view.anim else 0.0
    star = mix((225, 165, 40), (255, 222, 120), wave(0, t, speed=3.0)) if view.anim else (240, 195, 80)
    overlay(top, 2, " ", TEXT)
    overlay(top, 3, "✦", star, style=text_style, t=clock)
    titles = (" usage · every provider ", " usage · all ") if view.peeking() else ()
    title = next((h for h in titles if 4 + len(h) + 2 <= cols), " usage ")
    overlay(top, 4, title, TEXT, bold=True, style=text_style, t=clock, readable=True)
    th = THEMES[view.theme]["name"]
    tag = f" ◂ {th} ▸ "
    if now < view.toast_until and cols >= 5 + len(title) + len(tag) + 3:
        overlay(top, cols - 2 - len(tag), tag, TEXT, bold=True, style=text_style, t=clock, readable=True)

    with LOCK:
        active = [WORKING.get(a["name"], 0) > 0 for a in view.agents]
        working = sum(WORKING.values())
        herdr = HERDR_OK
    status = f" {working} working " if working else " idle " if herdr else " live "
    hints = next((h for h in (" hold tab all · t theme · r refresh · s settings · u agents · q quit ",
                              " t theme · r refresh · s settings · u agents · q quit ",
                              " t theme · s settings · u agents · q ", " t theme · s · u · q ", "")
                  if len(h) + max(13, len(status)) + 6 <= cols), "")
    overlay(bottom, 2, status, TEXT if working else SOFT)
    if hints:
        overlay(bottom, cols - 2 - len(hints), hints, SOFT)

    inner_w, inner_h = cols - 4, rows - 2
    body = []
    # Two ways to lay the cards out, best first. Working and idle cards always
    # get the same space, so the panel never bunches up around a border:
    #  uniform  every card reserves border space, so nothing moves when an
    #           agent starts or stops working;
    #  bare     no lids at all, for panes too short for uniform.
    heights = [card_rows(a) for a in view.agents]
    arrangement = plan(n, inner_w, inner_h, [h + 2 for h in heights])
    lids = arrangement is not None
    if arrangement is None:
        arrangement = plan(n, inner_w, inner_h, heights)
    if arrangement:
        ncols, cw, nr, gap = arrangement
        # Cards tile the whole panel: bordered cards take every column and their
        # share of the height, so neighbouring working cards' borders touch.
        gap_x = 0 if lids else GAP_X
        if lids:
            cw = inner_w // ncols
        grid_w = ncols * cw + (ncols - 1) * gap_x
        left = (inner_w - grid_w) // 2
        gap = 0 if lids else min(gap, 1)
        def join(segs):
            # an incomplete last row still spans the grid, so no cell keeps
            # whatever the previous frame drew there
            segs = list(segs) + [" " * cw] * (ncols - len(segs))
            text = (" " * gap_x).join(segs)
            return " " * left + text + " " * (inner_w - left - ap.visible_len(text))

        # Each row of cards is as tall as its tallest card (Cursor's extra
        # limit) plus the same share of the spare rows, so every card gets the
        # same breathing room; rows that don't divide evenly go above and below.
        need = [h + 2 * lids for h in heights]
        rows_h = [max(need[r * ncols:(r + 1) * ncols]) for r in range(nr)]
        spare = max(0, inner_h - (nr - 1) * gap - sum(rows_h)) // nr
        cards = [working_card(view, i, cw, t, now, lids, active[i], height=rows_h[i // ncols] + spare,
                              light_background=light_background)
                 for i in range(n)]
        for r in range(nr):
            if r:
                body += [""] * gap
            row_cards = cards[r * ncols:(r + 1) * ncols]
            for y in range(max(len(c) for c in row_cards)):
                body.append(join([c[y] if y < len(c) else " " * cw for c in row_cards]))
        if not lids:
            # Center what shows, not the slots: a short last card (Kiro's
            # single limit) would otherwise leave its spare rows at the bottom.
            while body and not ap._ANSI.sub("", body[-1]).strip():
                body.pop()
            while body and not ap._ANSI.sub("", body[0]).strip():
                body.pop(0)
        pad_top = max(0, (inner_h - len(body)) // 2)
    elif n:
        body = [compact_row(view, i, inner_w, t, now, light_background=light_background) for i in range(n)]
        pad_top = max(0, (inner_h - len(body)) // 2)
    else:
        body = empty_state(inner_w, inner_h)
        pad_top = max(0, (inner_h - len(body)) // 2)
    blank = " " * inner_w
    body = [blank] * pad_top + body
    body += [blank] * (inner_h - len(body))

    lines = ["".join(top) + RESET]
    for r, content in enumerate(body[:inner_h]):
        content = content or blank
        if not content.strip():
            content = blank
        # The redraw puts the right edge at a fixed column, so a short row would
        # leave the previous frame's cells frozen between them.
        content += " " * (inner_w - ap.visible_len(content))
        lines.append((ring[(r + 1, 0)] + RESET, " " + content + " ", ring[(r + 1, cols - 1)] + RESET))
    lines.append("".join(bottom) + RESET)
    return lines


# ---- screen -----------------------------------------------------------------

_stop = None


def start(providers):
    """Start the live readers once; they keep the cache fresh for both screens."""
    global _stop
    if _stop:
        return
    _stop = threading.Event()
    merge_cache()
    load_history()
    now = time.time()
    with LOCK:
        for name in providers:
            entry = USAGE.get(name)
            if entry and now - entry["fetched"] < 60:
                LAST_TRY[name] = entry["fetched"]  # just read; no need to read it again yet
    threading.Thread(target=watch_sessions, args=(_stop,), daemon=True).start()
    threading.Thread(target=schedule, args=(providers, _stop), daemon=True).start()


def frame_time(view):
    if view.peeking():
        return ap.FRAME_TIME   # the peek ends on a deadline when the terminal can't report Tab's release
    return 1 / preferences.get(FRAME_RATE.key) if view.anim else 1.0   # once a second keeps countdowns current


def handle(view, key, providers, releases=False):
    """Apply a key on the usage screen. Returns "agents", "settings", "quit", or None.

    releases: the terminal reports key releases, so Tab's comes as "release:\\t"."""
    if view.theme_menu is not None:
        if key in ("\x03", "\x04"):
            return "quit"
        result = view.theme_menu.handle(key)
        if result == "apply":
            preferences.put(THEME.key, view.theme_menu.value)
            view.toast_until = time.time() + 2.5
            view.theme_menu = None
        elif result == "cancel":
            view.theme_menu = None
        return None
    if key == "t":
        view.theme_menu = ThemeMenu(preferences.get(THEME.key))
    elif key == "\t":
        view.hold(releases)
    elif key == "release:\t":
        view.peek_until = 0
    elif key.startswith("release:"):
        pass
    elif key in ("right", "l", "T", "left", "h"):
        preferences.cycle(THEME.key, -1 if key in ("T", "left", "h") else 1)
        view.toast_until = time.time() + 2.5
    elif key == "r":
        force_all(providers)
    elif key == "s":
        return "settings"
    elif key in ("u", "U", "esc", "\x7f", "\b"):
        return "agents"
    elif key in ("q", "\x03", "\x04"):
        return "quit"
    return None
