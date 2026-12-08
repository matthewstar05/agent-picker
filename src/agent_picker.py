#!/usr/bin/env python3
"""Agent selector: pick a coding agent or edit its local launch defaults.

Extra arguments are passed through to the chosen CLI.
Keys: up/down or j/k move, 1-5 jump, Enter launches, u usage panel, s settings,
q or Esc quits. The usage command runs this same program.
Draws on the alternate screen and fits itself to the terminal on every frame.
Each row shows the agent's plan limits (5-hour, weekly, or monthly) and when they reset.
"""

import provider_defaults
import base64
import colorsys
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path

if __name__ == "__main__":
    # The usage screen imports this module by name; run as a script, make that
    # import find this copy instead of loading a second one.
    sys.modules.setdefault("agent_picker", sys.modules[__name__])

import bloom
import grokbot_where
import model_catalog
import preferences
import provider_defaults
import rex_status
import usage_cache
from platform_runtime import Terminal, launch, resolve_argv, state_dir
from herdr_visibility import Visibility
from settings import ROOT, config_path, load_agents, update_checkout

try:
    AGENTS = load_agents()
except (OSError, ValueError) as exc:
    sys.exit(f"agent: invalid configuration: {exc}")

STATE = state_dir()

START = preferences.register(preferences.Setting(
    "start", "General", "Opens on", ["agents", "usage"], "agents",
    hint="The screen agent opens on; usage always opens the usage panel. u switches anytime.",
    names={"agents": "agent selector", "usage": "usage panel"}))
# Registered by usage_panel after its own settings, like STAR_RESETS below.
GROKBOT_WHERE = grokbot_where.WHERE
# Registered by usage_panel after its own settings, so the Star section lists after them.
STAR_RESETS = preferences.Setting(
    "star.resets", "Star", "Provider cooldowns", [False, True], False,
    hint="Under Star's meter, a dot for each provider it balances with when that limit resets.",
    names={False: "hidden", True: "shown"})


def star_resets():
    return preferences.get(STAR_RESETS.key) is True

ESC = "\x1b"
RESET = f"{ESC}[0m"
BOLD = f"{ESC}[1m"
DIM = f"{ESC}[2m"
MUTED = f"{ESC}[38;5;245m"
FAINT = f"{ESC}[38;5;247m"


def fg(rgb):
    return f"{ESC}[38;2;{rgb[0]};{rgb[1]};{rgb[2]}m"


def bg(rgb):
    return f"{ESC}[48;2;{rgb[0]};{rgb[1]};{rgb[2]}m"


def tint(rgb, amount):
    """Blend a brand color toward a dark background for the selection bar."""
    return (round(28 + (rgb[0] - 28) * amount),
            round(28 + (rgb[1] - 28) * amount),
            round(32 + (rgb[2] - 32) * amount))


def _write_json(path, data):
    """Atomic rewrite, so a CLI reading the file never sees half of it."""
    tmp = path.with_name(f".{path.name}.agent-picker.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def trust_claude(dirs):
    path = Path.home() / ".claude.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    projects = data.setdefault("projects", {})
    if all(projects.get(d, {}).get("hasTrustDialogAccepted") for d in dirs):
        return
    for d in dirs:
        projects.setdefault(d, {})["hasTrustDialogAccepted"] = True
    _write_json(path, data)


def trust_codex(dirs):
    path = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "config.toml"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    for d in dirs:
        esc = d.replace("\\", "\\\\").replace('"', '\\"')
        header = f'[projects."{esc}"]'
        if header not in text.splitlines():
            text += f'\n{header}\ntrust_level = "trusted"\n'
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8")


def trust_antigravity(dirs):
    path = Path.home() / ".gemini/antigravity-cli/settings.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    trusted = data.setdefault("trustedWorkspaces", [])
    missing = [d for d in dirs if d not in trusted]
    if missing:
        trusted.extend(missing)
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_json(path, data)


# Each CLI asks "do you trust this folder?" the first time it opens a
# directory. Record the answer the way the CLI itself would, so it starts
# straight into the session. Cursor takes --trust; Kiro has no folder prompt.
PRETRUST = {"Claude": trust_claude, "Codex": trust_codex, "Antigravity": trust_antigravity}


def pretrust(agent):
    trust = PRETRUST.get(agent["name"])
    if not trust:
        return
    cwd = os.getcwd()
    dirs = list(dict.fromkeys([cwd, os.path.realpath(cwd)]))
    try:
        trust(dirs)
    except Exception as exc:
        print(f"  {FAINT}couldn't pre-trust this folder for {agent['name']}: {exc}{RESET}")


def installed(agent):
    """Whether this provider can run here: its CLI is found and, for one that
    drives a Mac app (Grok Bot), that app is installed in Applications."""
    app = agent.get("requires_app")
    if app and sys.platform == "darwin" and not any(
            (base / app).exists() for base in (Path("/Applications"), Path.home() / "Applications")):
        return False
    return resolve_argv(agent) is not None


SHOWN_KEY = "shown."
CARD_KEY = "usage.card."    # usage_panel's Usage cards rows


def visibility_summary(children):
    listed = [s for s in children if s.key.startswith(SHOWN_KEY)]
    cards = [s for s in children if s.key.startswith(CARD_KEY)]
    parts = [f"{sum(preferences.get(s.key) is True for s in listed)} of {len(listed)} listed"] if listed else []
    if cards:
        parts.append(f"{sum(preferences.get(s.key) != 'off' for s in cards)} of {len(cards)} cards")
    return " · ".join(parts) or "nothing installed"


# One page for what each CLI shows up in, shared by the agent selector's,
# the usage panel's and herdr-ai's settings: the selector's list, then the usage cards.
VISIBILITY = preferences.register(preferences.Page(
    "visibility", "General", "Visibility",
    hint="Which CLIs the agent selector lists and which providers get a usage card. ⏎ opens.",
    summary=visibility_summary))
RUNS = preferences.register(preferences.Setting(
    "agent.opens", "General", "agent runs", ["selector", "workspace"], "selector",
    hint="What a bare agent command opens outside Herdr and Rex. The Herdr workspace puts a "
         "selector in each of its five agent panes. agent --picker-select skips workspace launch.",
    names={"selector": "agent selector", "workspace": "Herdr workspace"}))
MOUSE = preferences.register(preferences.Setting(
    "selector.mouse", "General", "Selector mouse", [True, False], True,
    hint="Click an agent to select it, double-click to launch it, the wheel moves. "
         "Off leaves the mouse to the terminal.",
    names={True: "on", False: "off"}))
bloom.register()


def shown_setting(agent):
    """The Visibility row that hides an installed CLI from the agent selector.
    An agents.json entry with "shown": false starts hidden until the user shows it."""
    return preferences.register(preferences.Setting(
        SHOWN_KEY + agent["name"], "Agent selector and herdr-ai", agent["name"], [True, False],
        agent.get("shown", True) is not False,
        hint="Hide a CLI from the selector, herdr-ai's setup menu and the usage Tab peek. "
             "--picker-launch and herdr-ai --setup still run it.",
        names={True: "shown", False: "hidden"}), parent=VISIBILITY)


def visibility_rows(agents):
    """Fill the Visibility page for these CLIs, for a settings screen that
    opens without the selector or the usage panel (herdr-ai's)."""
    import usage_panel   # registers the card rows; imported here so it can import this module
    for agent in agents:
        shown_setting(agent)
    for agent in agents:
        usage_panel.card_setting(agent["name"])


def is_shown(agent):
    """Whether the Visibility page lists this CLI: the selector, herdr-ai's
    setup menu and the usage panel's Tab peek all follow it."""
    return preferences.get(shown_setting(agent).key) is True


def shown(agents):
    """The agents the selector lists: all but the hidden ones, or all if every one is hidden."""
    return [a for a in agents if is_shown(a)] or list(agents)


# ---- usage limits -----------------------------------------------------------
# Each agent's plan limits, read from the same place the CLI itself reads them.
# Fetched in the background when the menu opens; the last result is cached so
# numbers appear instantly. Login tokens are only read, never refreshed, so the
# picker can't sign a CLI out; an expired token just keeps the cached numbers.

USAGE_CACHE = STATE / "usage.json"
USAGE_LOCK = threading.Lock()
USAGE = {}          # agent name -> {"windows": [...], "fetched": epoch}
PENDING = set()     # agent names still being fetched


def _keychain(service):
    if sys.platform != "darwin":
        return None
    out = subprocess.run(["security", "find-generic-password", "-s", service, "-w"],
                         capture_output=True, text=True, timeout=5)
    return out.stdout.strip() if out.returncode == 0 else None


def _http_json(url, headers, body=None):
    req = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=8) as resp:
        return json.load(resp)


def _epoch(iso):
    # Go's RFC3339 timestamps trim trailing zeros and can contain nanoseconds.
    # Python 3.9 only accepts three or six fractional-second digits.
    iso = re.sub(r"\.(\d+)(?=Z|[+-]|$)",
                 lambda m: "." + m.group(1)[:6].ljust(6, "0"), iso)
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def usage_claude():
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))
    raw = _keychain("Claude Code-credentials") if not os.environ.get("CLAUDE_CONFIG_DIR") else None
    credential_file = config / ".credentials.json"
    if not raw and credential_file.exists():
        raw = credential_file.read_text(encoding="utf-8")
    creds = json.loads(raw or "{}").get("claudeAiOauth", {})
    if not creds.get("accessToken") or creds.get("expiresAt", 0) / 1000 < time.time():
        return None
    d = _http_json("https://api.anthropic.com/api/oauth/usage", {
        "Authorization": f"Bearer {creds['accessToken']}",
        "anthropic-beta": "oauth-2025-04-20",
        "User-Agent": "claude-code",
    })
    return [{"label": label, "pct": d[key]["utilization"], "resets": _epoch(d[key]["resets_at"])}
            for label, key in (("5h", "five_hour"), ("wk", "seven_day")) if d.get(key)]


def usage_codex():
    # Codex records its rate limits in every session log. Use the newest
    # record, not the newest file: resuming or reading an old session bumps
    # its mtime while its last record is weeks old.
    root = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "sessions"
    logs = []
    for log in root.glob("*/*/*/rollout-*.jsonl"):
        try:
            logs.append((log.stat().st_mtime, log))
        except OSError:
            continue
    logs.sort(key=lambda pair: pair[0], reverse=True)
    best, best_stamp = None, None
    for mtime, log in logs[:20]:
        # A file's records are never newer than its last write.
        if best_stamp is not None and mtime < best_stamp:
            break
        found = _codex_limits(log, mtime)
        if found and (best_stamp is None or found[0] > best_stamp):
            best_stamp, best = found
    return best


def _codex_limits(log, mtime):
    """Return (record time, windows) for the last Codex rate-limit record in a log."""
    try:
        with open(log, "rb") as handle:
            handle.seek(max(0, log.stat().st_size - 400_000))
            tail = handle.read().decode(errors="ignore")
    except OSError:
        return None
    for line in reversed(tail.splitlines()):
        if '"rate_limits"' not in line:
            continue
        try:
            record = json.loads(line)
            limits = record["payload"]["rate_limits"]
        except Exception:
            continue
        if not limits or limits.get("limit_id") not in (None, "codex"):
            continue
        windows = []
        for key in ("primary", "secondary"):
            w = limits.get(key)
            if w:
                label = "5h" if w["window_minutes"] <= 300 else "wk"
                windows.append({"label": label, "pct": w["used_percent"], "resets": w["resets_at"]})
        if not windows:
            continue
        try:
            stamp = _epoch(record["timestamp"])
        except Exception:
            stamp = mtime
        return stamp, windows
    return None


def usage_cursor():
    token = _keychain("cursor-access-token")
    if not token:
        return None
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json",
               "Connect-Protocol-Version": "1"}
    windows = []
    # The monthly plan, split the way Cursor's own /usage splits it: "cr" is
    # Cursor's models (Grok, Composer, Auto), "ex" is external models.
    try:
        d = _http_json("https://api2.cursor.sh/aiserver.v1.DashboardService/GetCurrentPeriodUsage", headers, b"{}")
        plan = d.get("planUsage", {})
        resets = int(d["billingCycleEnd"]) / 1000
        windows = [{"label": label, "pct": float(plan[key]), "resets": resets}
                   for label, key in (("cr", "autoPercentUsed"), ("ex", "apiPercentUsed")) if key in plan]
    except (OSError, ValueError, TypeError, KeyError):
        pass
    # Grok Bot has its own weekly grant, independent of Cursor Agent's pools.
    # These are the same fields used by the Grok Bot desktop usage screen.
    try:
        d = _http_json("https://api2.cursor.sh/aiserver.v1.DashboardService/GetSandUsageStatus", headers, b"{}")
        if not d.get("usesPooledEnterpriseAllowance") and d.get("usagePercent") is not None and d.get("nextResetTimestampUtc"):
            windows.append({"label": "gb", "pct": float(d["usagePercent"]),
                            "resets": _epoch(d["nextResetTimestampUtc"])})
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return windows or None


def usage_kiro():
    import kiro_account
    return kiro_account.usage()


def usage_antigravity():
    raw = _keychain("gemini")
    if not raw:
        return None
    if raw.startswith("go-keyring-base64:"):
        raw = base64.b64decode(raw.split(":", 1)[1]).decode()
    token = json.loads(raw)["token"]
    if _epoch(token["expiry"]) < time.time():
        return None
    project_file = Path.home() / ".gemini/antigravity-cli/cache/default_project_id.txt"
    project = project_file.read_text().strip() if project_file.exists() else ""
    # The Gemini group is only reported to a current agy client: a bare
    # "antigravity" User-Agent (or an old version) now gets only Claude and GPT.
    d = _http_json("https://cloudcode-pa.googleapis.com/v1internal:retrieveUserQuotaSummary",
                   {"Authorization": f"Bearer {token['access_token']}", "Content-Type": "application/json",
                    "User-Agent": f"antigravity/cli/{_agy_version()}"},
                   json.dumps({"project": project} if project else {}).encode())
    for group in d.get("groups", []):
        if "gemini" not in group.get("displayName", "").lower():
            continue
        windows = []
        for bucket in group.get("buckets", []):
            label = {"5h": "5h", "weekly": "wk"}.get(bucket.get("window"))
            if label:
                windows.append({"label": label, "pct": 100 * (1 - bucket.get("remainingFraction", 1)),
                                "resets": _epoch(bucket["resetTime"])})
        return sorted(windows, key=lambda w: w["label"] != "5h") or None
    return None


def _agy_version():
    """The installed agy's version, e.g. '1.4.4' (the last one checked if it can't be run).

    agy is asked once per build of it and the answer is kept. It runs in a
    session of its own: started inside a Herdr pane's foreground job, Herdr
    would take the pane for an Antigravity agent and the usage pane would list
    Antigravity as open."""
    agent = next(a for a in AGENTS if a["name"] == "Antigravity")
    kept = STATE / "agy-version.json"
    try:
        argv = resolve_argv(agent)
        stamp = os.stat(shutil.which(argv[0]) or argv[0])
        build = [argv[0], stamp.st_mtime_ns, stamp.st_size]
    except (OSError, TypeError, IndexError):
        return "1.4.4"
    try:
        saved = json.loads(kept.read_text(encoding="utf-8"))
        if saved.get("build") == build and re.fullmatch(r"\d+\.\d+\.\d+", str(saved.get("version"))):
            return saved["version"]
    except (OSError, ValueError, AttributeError):
        pass
    apart = {"creationflags": 0x08000000} if sys.platform == "win32" else {"start_new_session": True}
    try:
        out = subprocess.run([argv[0], "--version"], capture_output=True, text=True, timeout=10,
                             stdin=subprocess.DEVNULL, **apart).stdout
        match = re.search(r"\d+\.\d+\.\d+", out)
        if match:
            try:
                kept.parent.mkdir(parents=True, exist_ok=True)
                kept.write_text(json.dumps({"build": build, "version": match.group(0)}), encoding="utf-8")
            except OSError:
                pass
            return match.group(0)
    except (OSError, subprocess.SubprocessError):
        pass
    return "1.4.4"


FETCHERS = {"Claude": usage_claude, "Codex": usage_codex, "Cursor": usage_cursor,
            "Kiro": usage_kiro, "Antigravity": usage_antigravity}


def load_usage():
    with USAGE_LOCK:
        USAGE.update(usage_cache.merge(USAGE, usage_cache.read(USAGE_CACHE)))


def numeric_windows(windows):
    """Drop limits a provider reported without a number (a null utilization)."""
    return [w for w in windows or [] if isinstance(w.get("pct"), (int, float))]


def keep_missing(name, previous, windows):
    """Cursor reads its bars from two endpoints, and one can fail while the other
    answers. Keep the last reading of a missing bar until that bar resets."""
    if name != "Cursor" or not windows:
        return windows
    have = {w.get("label") for w in windows}
    now = time.time()
    kept = [w for w in numeric_windows((previous or {}).get("windows"))
            if w.get("label") not in have and (w.get("resets") or 0) > now]
    return windows + kept


def _fetch(name):
    try:
        windows = numeric_windows(FETCHERS[name]())
    except Exception:
        windows = None
    with USAGE_LOCK:
        windows = keep_missing(name, USAGE.get(name), windows)
        PENDING.discard(name)
        if windows:
            USAGE[name] = {"windows": windows, "fetched": time.time()}
            try:
                USAGE.update(usage_cache.write(USAGE_CACHE, USAGE))
            except Exception:
                pass


def until(epoch):
    """Compact countdown: 42m, 5h 12m, 6d 4h, 18d."""
    if not epoch:
        return ""
    s = epoch - time.time()
    if s <= 0:
        return "now"
    m = int(s // 60)
    if m < 60:
        return f"{max(1, m)}m"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h}h {m:02d}m"
    d, h = divmod(h, 24)
    return f"{d}d {h}h" if d < 10 else f"{d}d"


# ---- drawing ----------------------------------------------------------------

BLOCKS = "▁▂▃▄▅▆▇█"
FRAME = (88, 88, 96)
MAX_IW = 68        # widest the panel gets (inside the outer frame)
FRAME_TIME = 1 / 60
OK, WARN, HOT = (120, 205, 145), (235, 185, 85), (240, 105, 95)
TRACK = (72, 72, 80)
LABEL = (150, 150, 160)
SOFT = (125, 125, 135)
LIGHT_INK = (32, 30, 42)


def mix(a, b, amount):
    return (round(a[0] + (b[0] - a[0]) * amount),
            round(a[1] + (b[1] - a[1]) * amount),
            round(a[2] + (b[2] - a[2]) * amount))


def light_ink(color):
    """Keep accents recognizable and give the light canvas a dark text hierarchy."""
    peak = max(color)
    if peak - min(color) <= 24:
        return mix((127, 124, 136), LIGHT_INK, 0.15 + 0.7 * peak / 255)
    return mix(LIGHT_INK, color, 0.34)


def light_surface(background):
    return mix(background, (222, 218, 227), 0.2)


def light_border(hue, background, illumination=0.0):
    dim = mix(hue, LIGHT_INK, 0.58)
    return mix(dim, mix(dim, background, 0.28), illumination)


def fade(amount):
    """Ease color changes with zero slope and curvature at each palette stop."""
    return amount * amount * amount * (amount * (amount * 6 - 15) + 10)


def rainbow_rgb(u, saturation=0.62):
    pos = (u % 1.0) * 6
    sector = int(pos)
    hue = (sector + fade(pos - sector)) / 6
    return tuple(round(c * 255) for c in colorsys.hsv_to_rgb(hue, saturation, 1.0))


def grad(agent, u):
    """The agent's highlight gradient at u (wraps around, so it can loop)."""
    stops = agent.get("gradient") or [agent["color"]]
    u %= 1.0
    if stops == "rainbow":
        return rainbow_rgb(u)
    pos = u * len(stops)
    i = int(pos)
    a, b = stops[i % len(stops)], stops[(i + 1) % len(stops)]
    f = pos - i
    f = fade(f)
    return mix(a, b, f)


def wave(pos, t, length=9.0, speed=5.0):
    """0..1 brightness of a wave rolling along pos over time t."""
    return 0.5 + 0.5 * math.sin(pos * 2 * math.pi / length - t * speed)


def clip(text, width, least=1):
    """Fit text to width with an ellipsis; give up (empty) below `least` chars."""
    if len(text) <= width:
        return text
    return text[: width - 1] + "…" if width - 1 >= least else ""


def heat(pct):
    return OK if pct < 50 else WARN if pct < 80 else HOT


class Line:
    """One row of cells (glyph, color, bold), so a row can be lit per cell."""

    def __init__(self):
        self.cells = []

    def put(self, text, color=None, bold=False):
        self.cells += [(ch, color, bold) for ch in text]
        return self

    def pad(self, width):
        self.cells += [(" ", None, False)] * max(0, width - len(self.cells))
        del self.cells[width:]
        return self

    def at(self, col, text, color, bold=False):
        self.pad(max(len(self.cells), col + len(text)))
        for i, ch in enumerate(text):
            self.cells[col + i] = (ch, color, bold)
        return self

    def paint(self, back=None, *, light=False):
        out = []
        for x, (ch, color, bold) in enumerate(self.cells):
            b = bg(back(x)) if back else ""
            if color is not None and light:
                color = light_ink(color)
            out.append(f"{b}{fg(color) if color else ''}{BOLD if bold else ''}{ch}{RESET}")
        return "".join(out)


# One setting for the bars in the agent selector, the usage panel and herdr-ai.
# The usage panel registers it beside its theme; herdr-ai lists it in its own
# settings. All three read preferences.json, so a change in one shows in the rest.
BARS = preferences.Setting(
    "usage.bars", "Usage panel", "Bars", ["left", "used"], "left",
    hint="Depleting bars start full and empty as a limit is used; filling bars grow toward 100%.",
    names={"left": "depleting", "used": "filling"})

CURSOR_MODEL_BARS = preferences.Setting(
    "usage.cursor_model_bars", "Usage panel", "Cursor model bars", ["always", "available"], "always",
    hint="Keep Cursor's cr and ex rows visible with a dash when a reading is unavailable, or show only available readings.",
    names={"always": "always visible", "available": "when available"})

CURSOR_GROK_TRANSIENT = preferences.Setting(
    "usage.cursor_grok_transient", "Usage panel", "Transient Grok Bot bar", [False, True], False,
    hint="Off keeps Cursor's Grok Bot bar visible even when its reading is unavailable. On shows it only with a reading.",
    names={False: "off · permanent", True: "on · when available"})


def display_windows(name, entry):
    windows = list((entry or {}).get("windows", []))[:3]
    if name == "Cursor":
        required = ["cr", "ex"] if preferences.get(CURSOR_MODEL_BARS.key) != "available" else []
        if preferences.get(CURSOR_GROK_TRANSIENT.key) is not True:
            required.append("gb")
        for label in required:
            if not any(w.get("label") == label for w in windows):
                windows.append({"label": label, "pct": None, "resets": None})
        order = {"cr": 0, "ex": 1, "gb": 2}
        windows.sort(key=lambda w: order.get(w.get("label"), 3))
    return windows


def depleting():
    return preferences.get(BARS.key) != "used"


def credits_text(w):
    """Kiro counts credits: '997.60/1000' left when depleting, '2.40/1000 used' when filling."""
    if not w.get("limit"):
        return None
    limit, used = w["limit"], min(w.get("used", 0), w["limit"])
    if w.get("resets") and w["resets"] < time.time():
        used = 0   # the window has rolled over since this was read
    return f"{limit - used:.2f}/{limit:.0f}" if depleting() else f"{used:.2f}/{limit:.0f} used"


def star_block(bar, reset):
    """StarCLI's two lines: its estimated limit as a bar split by provider (in
    reset order, each in its own colors), then when each provider resets."""
    import star_meter
    with USAGE_LOCK:
        usage = dict(USAGE)
    info = star_meter.summary(usage, {a["name"] for a in AGENTS if installed(a)}, {a["name"]: a for a in AGENTS})
    if not info:
        return [[("-  ", SOFT, False)], []]
    left = depleting()
    parts, sizes = [("∑  ", LABEL, False)], None
    if bar:
        cells, sizes = star_meter.bar(info, bar, left)
        parts += [(glyph, color, False) for glyph, color in cells] + [(" ", None, False)]
    shown = info["now"] if left else 100 - info["now"]
    parts.append((f"{shown:3.0f}%", star_meter.pct_color(), True))
    if reset and info["soonest"]:
        parts.append((f"  ↻ {until(info['soonest']['resets']):<7}", SOFT, False))
    if not star_resets():
        return [parts, []]
    room = usage_width(bar, reset) - 3
    second = [("   ", None, False)] + [(ch, color, False) for ch, color in star_meter.resets_row(info, room, sizes)]
    return [parts, second]


def usage_block(name, now_t, bar, reset):
    """Two lines of limit readouts for an agent: '5h ▰▰▱▱ 19%  ↻ 2h 31m'."""
    if name == "Star":
        return star_block(bar, reset)
    profile = next((a for a in AGENTS if a["name"] == name), {})
    source = profile.get("usage_provider", name)
    with USAGE_LOCK:
        entry = USAGE.get(source)
        pending = source in PENDING
    if entry and profile.get("usage_labels"):
        entry = dict(entry, windows=[w for w in entry["windows"] if w["label"] in profile["usage_labels"]])
        if not entry["windows"]:
            entry = None
    lines = []
    if not entry:
        dots = "·" * (1 + int(now_t * 3) % 3) if pending else "-"
        return [[(dots.ljust(3), SOFT, False)], []]
    stale = time.time() - entry.get("fetched", 0) > 3600 and not pending
    left = depleting()
    for w in entry["windows"][:2]:
        pct = w["pct"]
        if w.get("resets") and w["resets"] < time.time():
            pct = 0  # the window has rolled over since this was read
        color = mix(heat(pct), SOFT, 0.5) if stale else heat(pct)
        parts = [(w["label"] + " ", LABEL, False)]
        if bar and w["label"] != "mo":
            filled = round((100 - min(100, pct) if left else min(100, pct)) / 100 * bar)
            parts.append(("▰" * filled, color, False))
            parts.append(("▱" * (bar - filled) + " ", TRACK, False))
        elif bar:
            parts.append((" " * (bar + 1), None, False))
        parts.append((f"{max(0, 100 - pct) if left else pct:3.0f}%", color, True))
        if reset:
            parts.append((f"  ↻ {until(w.get('resets')):<7}", SOFT, False))
        lines.append(parts)
    credits = credits_text(entry["windows"][0]) if len(entry["windows"]) == 1 else None
    if credits:
        # a lone limit's spare line, ending under its percentage
        end = 3 + (bar + 1 if bar else 0) + 4
        lines.append([(credits.rjust(end), SOFT, False)])
    while len(lines) < 2:
        lines.append([])
    return lines


def usage_width(bar, reset):
    return 3 + (bar + 1 if bar else 0) + 4 + (11 if reset else 0)


LEFT = 16           # agent column: name over model
DIVIDER = 3         # " │ " between the agent column and its limits

# Richest first. As space runs out the block wave goes first (it is pure
# decoration), then the subtitle (see render), then the bars, then the agent
# column narrows, then the reset countdowns.
LAYOUTS = ((LEFT, 8, True, True), (LEFT, 8, True, False), (LEFT, 0, True, False),
           (12, 0, True, False), (12, 0, False, False))


def layout(width, spark_ok):
    """Pick the richest arrangement that fits a row `width` cells wide."""
    for left, bar, reset, spark in LAYOUTS:
        need = 5 + left + DIVIDER + usage_width(bar, reset) + (11 if spark and spark_ok else 0) + 1
        if need <= width:
            return left, bar, reset, spark and spark_ok
    return width - 5, None, False, False


def agent_rows(agent, ok, width, t, selected, *, light=False):
    """An agent's two lines: name over model, a divider, then its limits.

    Every row uses the same layout (sized as if it had the block wave), so the
    columns line up; only the selected row draws the wave."""
    color = agent["color"]
    left, bar, reset, spark = layout(width, not light)
    spark = spark and selected and not agent.get("aside")
    l1, l2 = Line(), Line()
    if selected:
        l1.put(" ❯ ", (255, 255, 255))
        l1.put("●", color).put(" ")  # brand dot: same color selected or not
        name_col, model_col = (245, 245, 245), (190, 190, 198)
        rule = mix(grad(agent, 0.5 - t * 0.15), (28, 28, 32), 0.35)
        model = agent["model"]
    else:
        dot = color if ok else SOFT
        l1.put("   ").put("●" if ok else "○", dot).put(" ")
        name_col, model_col, rule = ((225, 225, 230), SOFT, (64, 64, 72)) if ok else (SOFT, SOFT, (64, 64, 72))
        model = agent["short"] if ok else "not installed"
    name = clip(agent["name"], left)
    if selected and agent.get("pastel") == "rainbow":
        for i, ch in enumerate(name):
            l1.put(ch, rainbow_rgb(i / 11 - t * 0.24, 0.2), bold=True)
    elif selected:
        l1.put(name, agent.get("pastel", name_col), bold=True)
    else:
        l1.put(name, name_col)
    l2.put("     ").put(clip(model, left, least=4), model_col)
    if bar is not None:
        col = 5 + left
        for line in (l1, l2):
            line.at(col, " │ ", rule)
        if ok and agent.get("aside"):
            # a row that is not one provider (herdr-ai's Standard) says what it is instead
            for line, text in zip((l1, l2), agent["aside"]):
                line.pad(col + DIVIDER).put(clip(text, max(1, width - col - DIVIDER - (12 if spark else 1))), SOFT)
        elif ok:
            for line, parts in zip((l1, l2), usage_block(agent["name"], t, bar, reset)):
                line.pad(col + DIVIDER)
                for text, c, b in parts:
                    line.put(text, c, b)
    if spark:
        for row, line in enumerate((l1, l2)):
            for i in range(10):
                block = BLOCKS[int(wave(i + row * 1.5, t, length=6.0, speed=9.0) * 7.99)]
                line.at(width - 11 + i, block, mix(grad(agent, i / 10 - t * 0.25), (255, 255, 255), 0.15))
    return [l1.pad(width), l2.pad(width)]


def lit(lines, agent, t, sweep=None, *, light_background=None):
    """Paint the selected rows: the agent's gradient flowing across them under a
    rolling glow, or the launch bars."""
    width = len(lines[0].cells)
    light = light_background is not None
    surface = light_surface(light_background) if light else None
    out = []
    for y, line in enumerate(lines):
        if sweep is not None:
            for x in range(width):
                if abs(x + 0.5 - width / 2) <= sweep * width / 2:
                    # launch: two bars of blocks grow outward from the center
                    shade = mix(grad(agent, x / width - t * 0.4), (255, 255, 255), 0.2 * wave(x, t, 8.0, 12.0))
                    line.cells[x] = ("█", shade, False)

        def back(x, y=y):
            hue = grad(agent, x / width * 0.9 - y * 0.04 - t * 0.12)
            strength = agent.get("glow", 1.0)
            if surface is not None:
                return mix(surface, hue, strength * (0.07 + 0.06 * wave(x - y * 2, t, 22.0, 4.0) ** 3))
            return tint(hue, strength * (0.13 + 0.17 * wave(x - y * 2, t, 22.0, 4.0) ** 3))

        out.append(line.paint(back, light=light))
    return out


def border_ring(agent, t, bw, height=1, solid=None, *, light_background=None):
    """Box border glyphs in the agent's gradient, lit by a wave that travels
    around the perimeter."""
    w, h = bw + 2, height + 2
    ring = []  # (row, col, glyph) clockwise from the top-left corner
    ring += [(0, c, "╭" if c == 0 else "╮" if c == w - 1 else "─") for c in range(w)]
    ring += [(r, w - 1, "│") for r in range(1, h - 1)]
    ring += [(h - 1, c, "╯" if c == w - 1 else "╰" if c == 0 else "─") for c in range(w - 1, -1, -1)]
    ring += [(r, 0, "│") for r in range(h - 2, 0, -1)]
    cells = {}
    for i, (r, c, g) in enumerate(ring):
        if solid is not None:
            cells[(r, c)] = fg(solid) + g
            continue
        hue = grad(agent, i / len(ring) * 2 - t * 0.12)
        illumination = wave(i, t, length=16.0, speed=7.0) ** 2
        if light_background is None:
            dim, bright = mix(hue, (24, 24, 28), 0.5), mix(hue, (255, 255, 255), 0.45)
            shade = mix(dim, bright, illumination)
        else:
            shade = light_border(hue, light_background, illumination)
        cells[(r, c)] = fg(shade) + g
    return cells


HINTS = [" ↑↓ move · → defaults · ⏎ launch · u usage · \\ schedule · s settings · c connections ",
         " → defaults · ⏎ launch · u usage · \\ schedule · s settings · c connections ",
         " → defaults · ⏎ launch · \\ schedule · s · esc ", " ⏎ launch · \\ schedule ", ""]


def render(selected, available, t, cols, rows, sweep=None, agents=None, title="agent selector", hints=HINTS,
           owners=None, *, light_background=None):
    """Lines for the current terminal size, each at most cols wide.

    agents: the profiles to list (the installed ones); every profile by default.
    title and hints let herdr-ai's setup menu reuse the same panel.
    owners: a list filled with one entry per returned line, the index of the
    agent drawn on it or None, so a click can be matched to an agent."""
    agents = AGENTS if agents is None else agents
    light = light_background is not None
    iw = min(MAX_IW, cols - 2)
    edge = fg(FRAME)

    if iw < 22 or rows < len(agents) + 2:
        # Too small for the panel: a bare one-line list, still with the glowing row.
        lines = []
        for i, agent in enumerate(agents):
            active = i == selected
            if cols < 18:
                mark, tone = "  ", FAINT
                if active:
                    hue = grad(agent, -t * 0.15)
                    mark, tone = "❯ ", fg(light_ink(hue) if light else hue)
                lines.append(f"{tone}{clip(mark + agent['name'], cols)}{RESET}")
                continue
            first = agent_rows(agent, available[i], min(cols, MAX_IW), t, active, light=light)[0]
            lines.append(lit([first], agent, t, sweep, light_background=light_background)[0]
                         if active else first.paint(light=light))
        first = min(max(0, selected - rows // 2), max(0, len(lines) - rows))
        if owners is not None:
            owners[:] = list(range(len(lines)))[first:first + max(1, rows)]
        return lines[first:first + max(1, rows)]

    bw = iw - 4

    def framed(content, visible):
        return f"{edge}│{RESET}{content}{' ' * max(0, iw - visible)}{edge}│{RESET}"

    star = fg(mix((225, 165, 40), (255, 222, 120), wave(0, t, speed=3.0))) + "✦" + RESET  # gold, glinting
    title = clip(title, iw - 6)
    top = f"{edge}╭─{RESET} {star} {BOLD}{title}{RESET} {edge}{'─' * max(0, iw - len(title) - 5)}╮{RESET}"

    # body entries: (kind, line). "lid" lines are dropped first when short on rows,
    # then "second" lines (each agent collapses to its first line).
    body, whose = [], []     # whose[n]: the agent body[n] belongs to
    for i, agent in enumerate(agents):
        before = len(body)
        rows_i = agent_rows(agent, available[i], bw, t, i == selected, light=light)
        if i == selected:
            ring = border_ring(agent, t, bw, height=2, light_background=light_background)
            painted = lit(rows_i, agent, t, sweep, light_background=light_background)
            body.append(("lid", framed(" " + "".join(ring[(0, c)] for c in range(bw + 2)) + RESET, bw + 3)))
            for y, line in enumerate(painted):
                kind = "boxed" if y == 0 else "second"
                body.append((kind, framed(" " + ring[(y + 1, 0)] + RESET + line + ring[(y + 1, bw + 1)] + RESET,
                                          bw + 3)))
            body.append(("bare", framed("  " + painted[0], bw + 2)))  # first line without the box
            body.append(("lid", framed(" " + "".join(ring[(3, c)] for c in range(bw + 2)) + RESET, bw + 3)))
        else:
            for y, line in enumerate(rows_i):
                body.append(("first" if y == 0 else "second", framed("  " + line.paint(light=light), bw + 2)))
        whose.extend([i] * (len(body) - before))

    hint = next((h for h in hints if len(h) <= iw - 2), "")
    bottom = f"{edge}╰─{RESET}{FAINT}{hint}{RESET}{edge}{'─' * (iw - 1 - len(hint))}╯{RESET}"

    body = [(kind, line, who) for (kind, line), who in zip(body, whose)]

    def keep(test, padded=False):
        kept = [(line, who) for kind, line, who in body if test(kind)]
        edge_rows = [(framed("", 0), None)] if padded else []
        return [(top, None)] + edge_rows + kept + edge_rows + [(bottom, None)]

    lines = keep(lambda kind: kind != "bare", padded=True)
    if len(lines) > rows:   # drop the breathing room, then the box lids, then second lines
        lines = keep(lambda kind: kind != "bare")
    if len(lines) > rows:
        lines = keep(lambda kind: kind not in ("lid", "bare"))
    if len(lines) > rows:
        lines = keep(lambda kind: kind in ("first", "bare"))
    if owners is not None:
        owners[:] = [who for _, who in lines[:rows]]
    return [line for line, _ in lines[:rows]]


GOLD = {"color": (225, 165, 40), "gradient": [(225, 165, 40), (255, 222, 120), (255, 190, 90)]}


def panel(title, body, hints, cols, rows, t, plain):
    """The selector's frame around any screen: a glinting star title, framed rows,
    and the key hints set into the bottom border.

    body(bw) returns (kind, content, visible) rows. When rows run short, "gap"
    rows go first, then "lid" rows, then the rest scroll around "selected".
    plain is the fallback for panes too small for a frame: (text, active) pairs."""
    iw = min(MAX_IW, cols - 2)
    if iw < 26 or rows < 5:
        lines = [(BOLD if active else FAINT) + clip(text, cols) + RESET for text, active in plain]
        at = next((i for i, (_, active) in enumerate(plain) if active), 0)
        first = min(max(0, at - rows // 2), max(0, len(lines) - rows))
        return lines[first:first + max(0, rows)]
    edge = fg(FRAME)
    bw = iw - 4

    def framed(content, visible):
        return f"{edge}│{RESET}{content}{' ' * max(0, iw - visible)}{edge}│{RESET}"

    star = fg(mix((225, 165, 40), (255, 222, 120), wave(0, t, speed=3.0))) + "✦" + RESET
    title = clip(title, iw - 6)
    top = f"{edge}╭─{RESET} {star} {BOLD}{title}{RESET} {edge}{'─' * max(0, iw - len(title) - 5)}╮{RESET}"
    hint = next((h for h in hints if len(h) <= iw - 2), "")
    bottom = f"{edge}╰─{RESET}{FAINT}{hint}{RESET}{edge}{'─' * (iw - 1 - len(hint))}╯{RESET}"

    entries = [(kind, framed(content, visible)) for kind, content, visible in body(bw)]
    lines = [top, framed("", 0)] + [line for _, line in entries] + [framed("", 0), bottom]
    if len(lines) > rows:
        lines = [top] + [line for kind, line in entries if kind != "gap"] + [bottom]
    if len(lines) > rows:
        kept = [(kind, line) for kind, line in entries if kind not in ("gap", "lid")]
        at = next((i for i, (kind, _) in enumerate(kept) if kind == "selected"), 0)
        room = max(1, rows - 2)
        first = min(max(0, at - room // 2), max(0, len(kept) - room))
        lines = [top] + [line for _, line in kept[first:first + room]] + [bottom]
    return lines[:rows]


def ringed(agent, lines, t, bw, *, light_background=None):
    """Rows inside the agent's glowing ring and lit by its gradient, as panel rows."""
    ring = border_ring(agent, t, bw, height=len(lines), light_background=light_background)
    lid = lambda r: ("lid", " " + "".join(ring[(r, c)] for c in range(bw + 2)) + RESET, bw + 3)
    out = [lid(0)]
    for y, line in enumerate(lit(lines, agent, t, light_background=light_background)):
        out.append(("selected", " " + ring[(y + 1, 0)] + RESET + line + ring[(y + 1, bw + 1)] + RESET, bw + 3))
    return out + [lid(len(lines) + 1)]


def flat(line, bw, kind="row", *, light=False):
    return (kind, "  " + line.pad(bw).paint(light=light), bw + 2)


def section(text, bw):
    return ("gap", "  " + fg(LABEL) + clip(text.upper(), bw) + RESET, 2 + min(len(text), bw))


def note(text, bw, color=SOFT, kind="note"):
    shown = clip(text, bw - 1)
    return (kind, "   " + fg(color) + shown + RESET, 3 + len(shown))


def buttons(agent, labels, choice, t, bw, *, light_background=None):
    """A row of buttons; the chosen one sits in the agent's glowing ring."""
    total = sum(len(label) + 4 for label in labels) + 3 * (len(labels) - 1)
    if total > bw:
        out = []
        for i, label in enumerate(labels):
            text = ("❯ " if i == choice else "  ") + label
            out.append(("selected" if i == choice else "row",
                        "  " + (BOLD if i == choice else FAINT) + clip(text, bw) + RESET,
                        2 + min(len(text), bw)))
        return out
    left = (bw - total) // 2
    parts = [" " * left, " " * left, " " * left]
    for i, label in enumerate(labels):
        inner = len(label) + 2
        if i == choice:
            ring = border_ring(agent, t, inner, height=1, light_background=light_background)
            face = lit([Line().put(f" {label} ", (255, 255, 255), bold=True)], agent, t,
                       light_background=light_background)[0]
            parts[0] += "".join(ring[(0, c)] for c in range(inner + 2)) + RESET
            parts[1] += ring[(1, 0)] + RESET + face + ring[(1, inner + 1)] + RESET
            parts[2] += "".join(ring[(2, c)] for c in range(inner + 2)) + RESET
        else:
            parts[0] += " " * (inner + 2)
            parts[1] += f"  {fg(SOFT)}{label}{RESET}  "
            parts[2] += " " * (inner + 2)
        if i < len(labels) - 1:
            parts = [p + "   " for p in parts]
    visible = 2 + left + total
    return [("lid", "  " + parts[0], visible), ("selected", "  " + parts[1], visible), ("lid", "  " + parts[2], visible)]


def pair(label, value, bw, label_color, value_color, mark="   ", mark_color=None, bold=False):
    """'   Label ........ value' with the value right-aligned, as a Line bw wide."""
    line = Line().put(mark, mark_color or label_color).put(clip(label, bw // 2), label_color, bold=bold)
    shown = clip(value, max(1, bw - len(line.cells) - 3))
    line.at(max(len(line.cells) + 2, bw - len(shown) - 1), shown, value_color, bold=bold)
    return line.pad(bw)


def render_defaults(menu, cols, rows, t, *, light_background=None):
    """A provider's defaults, or its scrollable model list while browsing."""
    agent = menu.agent
    name = agent["name"]
    accent = tuple(agent.get("pastel")) if isinstance(agent.get("pastel"), list) else agent["color"]
    if menu.browsing:
        return render_models(menu, cols, rows, t, accent, light_background=light_background)
    title = getattr(menu, "TITLE", "{} defaults").format(name)
    if menu.original is None:
        message = "Defaults are managed by this provider."
        return panel(title, lambda bw: [note(message, bw)], [" esc back ", ""], cols, rows, t,
                     [(title, True), (message, False)])
    fields = menu.fields()
    menu.index = min(menu.index, len(fields) - 1)
    field = fields[menu.index]
    hint = {"model": "⏎ browse models", "effort": "←→ cycle effort", "role": "←→ lead or crew"}.get(field, "←→ toggle")

    def body(bw):
        out = [("row", "  " + fg(agent["color"]) + "●" + RESET + " " + fg(accent) + BOLD + clip(name, bw - 2) + RESET,
                4 + min(len(name), bw - 2)), ("gap", "", 0)]
        for i, key in enumerate(fields):
            value = menu.shown(key, menu.values[key])
            moved = menu.values[key] != menu.original[key]
            if i == menu.index:
                shown = f"{value}  ⏎" if key == "model" else f"◂ {value} ▸"
                line = pair(menu.LABELS[key], shown, bw, (245, 245, 245), (255, 255, 255), " ❯ ", (255, 255, 255), True)
                out += ringed(agent, [line], t, bw, light_background=light_background)
            else:
                line = pair(menu.LABELS[key], value, bw, (205, 205, 212), accent if moved else (190, 190, 198),
                            " • " if moved else "   ", agent["color"])
                out.append(flat(line, bw, light=light_background is not None))
        out.append(("gap", "", 0))
        if field == "fast_mode":
            out.append(note("Faster replies use more quota.", bw, accent))
        if field == "system_prompts":
            import system_prompts
            out += [note(line, bw, accent)
                    for line in textwrap.wrap(system_prompts.note(agent), max(20, bw - 4))]
        if field == "ultracode":
            text = ("Claude Code's ultracode: a workflow for every substantive task in new Claude sessions. "
                    "Uses more quota; narrow workflow agents use haiku.")
            out += [note(line, bw, accent) for line in textwrap.wrap(text, max(20, bw - 4))]
        if hasattr(menu, "note"):
            out += [note(line, bw, accent) for line in textwrap.wrap(menu.note(), max(20, bw - 4))]
        if menu.error:
            out.append(note(menu.error, bw, HOT))
        elif menu.changed:
            out.append(note("● changed · esc to review and save", bw, accent))
        else:
            out.append(note("✓ saved locally", bw, OK))
        return out

    plain = [(title, False)] + [
        (("❯ " if i == menu.index else "  ") + menu.LABELS[k] + ": " + menu.shown(k, menu.values[k]), i == menu.index)
        for i, k in enumerate(fields)] + [(menu.error or hint, False)]
    hints = [f" ↑↓ move · {hint} · esc back ", f" {hint} · esc back ", " esc back ", ""]
    return panel(title, body, hints, cols, rows, t, plain)


def render_models(menu, cols, rows, t, accent, *, light_background=None):
    agent = menu.agent
    models = menu.models()
    index = min(menu.model_index, len(models) - 1)
    current = menu.values["model"]

    def body(bw):
        room = max(1, rows - 8)
        first = min(max(0, index - room // 2), max(0, len(models) - room))
        out = [note(f"{index + 1} of {len(models)}", bw, LABEL, "gap")]
        for i, row in enumerate(models[first:first + room], first):
            label = row.get("name", row["id"])
            tag = "current" if row["id"] == current else ""
            if i == index:
                line = pair(label, tag, bw, (245, 245, 245), (255, 255, 255), " ❯ ", (255, 255, 255), True)
                out += ringed(agent, [line], t, bw, light_background=light_background)
            else:
                mark = " ● " if row["id"] == current else "   "
                out.append(flat(pair(label, tag, bw, (205, 205, 212), accent, mark, agent["color"]),
                                bw, light=light_background is not None))
        return out

    plain = [(("❯ " if i == index else "  ") + row.get("name", row["id"]), i == index) for i, row in enumerate(models)]
    hints = [" ↑↓ move · ⏎ choose · esc back ", " ⏎ choose · esc back ", " esc back ", ""]
    return panel(f"{agent['name']} models", body, hints, cols, rows, t, plain)


def render_back_confirmation(menu, choice, cols, rows, t=0, *, light_background=None):
    """Choose whether to save or discard pending provider settings."""
    agent = menu.agent
    accent = tuple(agent.get("pastel")) if isinstance(agent.get("pastel"), list) else agent["color"]
    selection, delta = menu.review()
    light = light_background is not None

    def body(bw):
        out = [section("selected", bw)]
        for label, value in selection:
            out.append(flat(pair(label, value, bw, (205, 205, 212), accent, bold=True), bw, light=light))
        out += [("gap", "", 0), section("changes", bw)]
        for label, old, new in delta:
            line = Line().put("   ").put(clip(label, bw // 2), (205, 205, 212))
            change = clip(f"{old} → {new}", max(1, bw - len(line.cells) - 3))
            col = max(len(line.cells) + 2, bw - len(change) - 1)
            split = change.find(" → ")
            if split < 0:
                line.at(col, change, accent, bold=True)
            else:
                line.at(col, change[:split], SOFT).at(col + split, " → ", LABEL)
                line.at(col + split + 3, change[split + 3:], accent, bold=True)
            out.append(flat(line, bw, light=light))
        return out + [("gap", "", 0)] + buttons(agent, ("Save settings", "Discard changes"), choice, t, bw,
                                               light_background=light_background)

    plain = [(f"Save {agent['name']} settings?", False)]
    plain += [(f"{label}: {value}", False) for label, value in selection]
    plain += [(f"{label}: {old} → {new}", False) for label, old, new in delta]
    plain += [("❯ " + ("Save settings" if choice == 0 else "Discard changes"), True)]
    hints = [" ←→ choose · ⏎ confirm · esc edit ", " ⏎ confirm · esc edit ", ""]
    return panel(f"Save {agent['name']} settings?", body, hints, cols, rows, t, plain)


def render_settings(menu, cols, rows, t, accent, *, light_background=None):
    """The settings screen: every registered setting, grouped by section, or
    the page opened from it."""
    items = menu.items
    index = min(menu.index, len(items) - 1)
    page = getattr(menu, "page", None)
    title = "settings" + (f" › {page.label.lower()}" if page else "")
    iw = min(MAX_IW, cols - 2)
    if iw < 26 or rows < 5:
        lines = []
        for i, setting in enumerate(items):
            mark = "❯ " if i == index else "  "
            text = f"{mark}{setting.label}: {setting.show(preferences.get(setting.key))}"
            lines.append(f"{BOLD if i == index else FAINT}{clip(text, cols)}{RESET}")
        first = min(max(0, index - rows // 2), max(0, len(lines) - rows))
        return lines[first:first + max(1, rows)]

    edge = fg(FRAME)
    bw = iw - 4

    def framed(content, visible):
        return f"{edge}│{RESET}{content}{' ' * max(0, iw - visible)}{edge}│{RESET}"

    star = fg(mix((225, 165, 40), (255, 222, 120), wave(0, t, speed=3.0))) + "✦" + RESET
    title = clip(title, iw - 8)
    top = f"{edge}╭─{RESET} {star} {BOLD}{title}{RESET} {edge}{'─' * (iw - 5 - len(title))}╮{RESET}"

    body = []   # (kind, line); kinds let short terminals drop the extras first
    section = None
    for i, setting in enumerate(items):
        if setting.section != section:
            if section is not None:
                body.append(("gap", framed("", 0)))
            section = setting.section
            body.append(("head", framed("  " + fg(LABEL) + clip(section.upper(), bw) + RESET, 2 + min(len(section), bw))))
        value = setting.show(preferences.get(setting.key))
        line = Line()
        opens = isinstance(setting, preferences.Page)
        if i == index:
            line.put(" ❯ ", (255, 255, 255)).put(clip(setting.label, bw - 8), (245, 245, 245), bold=True)
            shown = f"{value} ▸ " if opens else f"◂ {value} ▸ "
            line.at(max(len(line.cells) + 2, bw - len(shown)), clip(shown, bw // 2), (255, 255, 255), bold=True)
            painted = lit([line.pad(bw)], accent, t, light_background=light_background)[0]
        else:
            line.put("   ").put(clip(setting.label, bw - 8), (205, 205, 212))
            shown = f"{value} ▸ " if opens else f"{value}   "
            line.at(max(len(line.cells) + 2, bw - len(shown)), clip(shown, bw // 2), SOFT)
            painted = line.pad(bw).paint(light=light_background is not None)
        body.append(("row" if i != index else "selected", framed("  " + painted, bw + 2)))
    hint = items[index].hint if items else ""
    if hint:
        body.append(("gap", framed("", 0)))
        body.append(("hint", framed("  " + FAINT + clip(hint, bw) + RESET, 2 + min(len(hint), bw))))

    if isinstance(items[index] if items else None, preferences.Page):
        hints = [" ↑↓ move · ⏎ open · esc back ", " ⏎ open · esc back ", " esc back ", ""]
    elif page:
        hints = [" ↑↓ move · ⏎ on/off · ←→ change · esc back ", " ⏎ on/off · ←→ change · esc back ",
                 " ←→ change · esc back ", " esc back ", ""]
    else:
        hints = [" ↑↓ move · ←→ change · esc back ", " ←→ change · esc back ", " esc back ", ""]
    hint_text = next(h for h in hints if len(h) <= iw - 2)
    bottom = f"{edge}╰─{RESET}{FAINT}{hint_text}{RESET}{edge}{'─' * (iw - 1 - len(hint_text))}╯{RESET}"

    lines = [top, framed("", 0)] + [line for _, line in body] + [framed("", 0), bottom]
    if len(lines) > rows:
        lines = [top] + [line for kind, line in body if kind != "gap"] + [bottom]
    if len(lines) > rows:   # scroll the settings around the selected one
        kept = [(kind, line) for kind, line in body if kind in ("row", "selected")]
        at = next(i for i, (kind, _) in enumerate(kept) if kind == "selected")
        room = max(1, rows - 2)
        first = min(max(0, at - room // 2), max(0, len(kept) - room))
        lines = [top] + [line for _, line in kept[first:first + room]] + [bottom]
    return lines[:rows]


class Screen:
    """Writes frames to the terminal, resending only the rows that changed.

    A row is a string drawn from the first column, or (left edge, content,
    right edge) so an animated border can be redrawn without its content.
    Each frame is one synchronized write, so a frame is never seen half drawn."""

    def __init__(self, terminal):
        self.terminal = terminal
        self.size = None
        self.rows = []

    def reset(self):
        self.size = None

    def light_background(self):
        if hasattr(self.terminal, "poll_background"):
            self.terminal.poll_background()
            return self.terminal.light_background
        return None

    def show(self, frame, cols, rows):
        clear = ""
        if (cols, rows) != self.size:
            clear, self.size, self.rows = f"{ESC}[2J", (cols, rows), []
        out = []
        for y, row in enumerate(frame):
            before = self.rows[y] if y < len(self.rows) else None
            if row == before:
                continue
            if isinstance(row, tuple):
                same = isinstance(before, tuple)
                for part, col in ((0, 1), (1, 2), (2, cols)):
                    if not same or row[part] != before[part]:
                        out.append(f"{ESC}[{y + 1};{col}H{row[part]}")
            else:
                # Erase first: with autowrap off, a trailing erase would wipe a
                # row's last cell when that row fills the width.
                out.append(f"{ESC}[{y + 1};1H{ESC}[2K{row}")
        # A shorter frame (a card closed in a compact pane) leaves rows behind.
        out += [f"{ESC}[{y + 1};1H{ESC}[2K" for y in range(len(frame), min(len(self.rows), rows))]
        self.rows = frame
        if out or clear:
            self.terminal.write(f"{ESC}[?2026h{clear}{''.join(out)}{ESC}[?2026l")


def centered(lines, cols, rows):
    width = max((visible_len(line) for line in lines), default=0)
    left = " " * max(0, (cols - width) // 2)
    top = max(0, (rows - len(lines)) // 2)
    frame = [""] * rows
    for i, line in enumerate(lines[:rows - top]):
        frame[top + i] = left + line
    return frame


def hit_rows(lines, owners, cols, rows):
    """Where each agent sits once lines are centered on a cols by rows screen:
    (row, first column, last column, agent index), 1-based as the mouse reports."""
    width = max((visible_len(line) for line in lines), default=0)
    left = max(0, (cols - width) // 2)
    top = max(0, (rows - len(lines)) // 2)
    return [(top + n + 1, left + 1, left + max(width, 1), who)
            for n, who in enumerate(owners[:rows - top]) if who is not None]


def mouse_target(key, hits):
    """What a mouse report asks of the selector: (agent index, 0) for a left
    click on an agent's rows, (None, +1 or -1) for the wheel, else (None, 0)."""
    try:
        _, button, x, y, kind = key.split(":")
        button, x, y = int(button), int(x), int(y)
    except ValueError:
        return None, 0
    if button & 64:
        return None, 1 if button & 1 else -1
    if kind != "press" or button & 3 or button & 32:
        return None, 0
    for row, first, last, who in hits:
        if row == y and first <= x <= last:
            return who, 0
    return None, 0


def load_last(agents=None):
    try:
        name = (STATE / "last").read_text().strip()
        return next(i for i, a in enumerate(agents or AGENTS) if a["name"] == name)
    except Exception:
        return 0


def save_last(index):
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        (STATE / "last").write_text(AGENTS[index]["name"])
    except Exception:
        pass


def choose(screen=None, only=None):
    """Run the screens until an agent is picked (its index) or the user quits (None).

    only: provider names to show alone (a herdr-ai team's usage pane)."""
    import usage_panel   # registers its settings; imported here so it can import this module
    import scheduler_menu
    import connections

    # Only installed CLIs are listed; the rest of agents.json stays in the catalog
    # until its CLI shows up on this computer.
    found = [a for a in AGENTS if installed(a) and (only is None or a["name"] in only)]
    if screen != "scheduler" and (not found or (not (STATE / "last").exists() and
            not any(a["name"] not in ("Star", "Grok Bot") for a in found))):
        screen = "connections"
    # Hidden CLIs (settings) leave the selector only; usage still follows them.
    listed = shown(found) if found else AGENTS
    available = [installed(a) for a in listed]
    providers = list(dict.fromkeys(a.get("usage_provider", a["name"]) for a in found
                                  if a.get("usage_provider", a["name"]) in FETCHERS))
    load_usage()
    model_catalog.request_all(found)
    if providers:
        usage_panel.start(providers)   # live readers feed both screens
    rex_theme_changed = usage_panel.start_rex_theme()
    usage = usage_panel.View(found, pinned=only is not None)
    menu = preferences.Menu()
    screen = screen or preferences.get(START.key)
    came_from = screen               # where the settings screen returns to
    selected = load_last(listed)
    defaults_menu = None
    scheduler_view = scheduler_menu.Menu() if screen == "scheduler" else None
    connection_menu = connections.Menu(AGENTS)
    quit_choice = 0
    terminal = Terminal()
    writer = Screen(terminal)
    out = sys.stdout
    start = time.monotonic()
    visibility = Visibility()
    was_hidden = False
    hits = []                    # (screen row, first column, last column, agent) of the frame on screen
    clicked = (None, 0.0)        # the agent last clicked and when, to tell a double-click

    def draw(sweep=None):
        nonlocal was_hidden
        if not visibility.visible:
            was_hidden = True
            return
        if was_hidden:
            writer.reset()
            was_hidden = False
        # Sized to the terminal on every frame, so resizing or a narrow pane
        # can never wrap and smear.
        cols, rows = shutil.get_terminal_size((80, 24))
        t = time.monotonic() - start
        light_background = writer.light_background()
        terminal.keyboard(screen == "usage")   # key releases, for holding Tab there
        if screen == "usage":
            frame = usage_panel.render(usage, cols, rows, t, light_background=light_background)
        elif screen == "connections":
            frame = centered(connections.render(connection_menu, sys.modules[__name__], cols, rows), cols, rows)
        elif screen == "scheduler":
            frame = centered(scheduler_menu.render(scheduler_view, cols, rows, t,
                                                   light_background=light_background), cols, rows)
        elif screen == "settings":
            frame = centered(render_settings(menu, cols, rows, t, usage.frame_style(),
                                             light_background=light_background), cols, rows)
        elif screen == "defaults":
            frame = centered(render_defaults(defaults_menu, cols, rows, t, light_background=light_background),
                             cols, rows)
        elif screen == "confirm_back":
            frame = centered(render_back_confirmation(defaults_menu, quit_choice, cols, rows, t,
                                                      light_background=light_background), cols, rows)
        else:
            owners = []
            lines = render(selected, available, t, cols, rows, sweep, listed, owners=owners,
                           light_background=light_background)
            hits[:] = hit_rows(lines, owners, cols, rows)
            frame = centered(lines, cols, rows)
        if hasattr(terminal, "mouse"):
            terminal.mouse(screen == "agents" and bool(preferences.get(MOUSE.key)))
        writer.show(frame, cols, rows)

    def go(name):
        nonlocal screen, came_from, scheduler_view
        if name == "settings":
            came_from = screen
        if name == "scheduler" and scheduler_view is None:
            scheduler_view = scheduler_menu.Menu()
        if (screen == "scheduler") != (name == "scheduler"):
            terminal.write(f"{ESC}[?2004{'h' if name == 'scheduler' else 'l'}")
        screen = name
        writer.reset()

    def move(step):
        nonlocal selected
        selected = (selected + step) % len(listed)

    def relist():
        # Settings may have hidden or shown CLIs; keep the same one selected if it is still listed.
        nonlocal listed, available, selected, found, usage
        current = listed[selected]["name"]
        found = [a for a in AGENTS if installed(a) and (only is None or a["name"] in only)]
        providers[:] = list(dict.fromkeys(a.get("usage_provider", a["name"]) for a in found
                                        if a.get("usage_provider", a["name"]) in FETCHERS))
        if providers:
            usage_panel.start(providers)
        usage = usage_panel.View(found, pinned=only is not None)
        listed = shown(found) if found else AGENTS
        available = [installed(a) for a in listed]
        selected = next((i for i, a in enumerate(listed) if a["name"] == current), 0)

    out.write(f"{ESC}[?1049h{ESC}[?25l{ESC}[?7l")  # alt screen, hide cursor, no autowrap
    out.flush()  # frames go straight to the fd after this
    try:
        terminal.__enter__()
        if hasattr(terminal, "fd"):
            visibility.start()
        if screen == "scheduler":
            terminal.write(f"{ESC}[?2004h")
        draw()
        frame_at = time.monotonic()
        while True:
            # Frames on a fixed clock, so drawing time doesn't slow the rate:
            # 60 fps for the picker, less for the screens that sit open.
            step = (1.0 if not visibility.visible else FRAME_TIME if screen == "agents" else
                    usage_panel.frame_time(usage) if screen == "usage" else
                    1 if screen == "scheduler" and not preferences.get(usage_panel.ANIMATE.key) else 1 / 30)
            frame_at += step
            wait = frame_at - time.monotonic()
            if wait < 0:
                frame_at, wait = time.monotonic(), 0
            if not terminal.wait(wait):
                draw()  # next animation frame
                continue
            key = terminal.read_key()
            if not key or (key.startswith("release:") and screen != "usage"):
                continue
            if key.startswith("mouse:"):
                if screen != "agents":
                    continue
                target, step = mouse_target(key, hits)
                if step:
                    move(step)
                elif target is not None:
                    twice = clicked[0] == target and time.monotonic() - clicked[1] < 0.45
                    selected = target
                    clicked = (None, 0.0) if twice else (target, time.monotonic())
                    if twice:
                        key = "\r"          # a double-click launches, as Enter does
                if key.startswith("mouse:"):
                    draw()
                    continue
            previous_theme = preferences.get(usage_panel.THEME.key) if rex_theme_changed else None
            if screen == "connections":
                action = connection_menu.handle(key)
                if action == "close":
                    relist()
                    if not found:
                        return None
                    go("agents")
                elif action == "refresh":
                    relist()
                elif isinstance(action, tuple) and action[0] == "login":
                    # Restore the terminal before handing it to the provider's
                    # real sign-in, then reopen setup. Never collect credentials.
                    return action
            elif screen == "usage" and usage.theme_menu is not None:
                action = usage_panel.handle(usage, key, providers, getattr(terminal, "releases", False))
                if action == "quit":
                    return None
            elif key == "c" and screen in ("agents", "usage", "settings"):
                go("connections")
            elif screen == "scheduler":
                action = scheduler_view.handle(key)
                if action == "quit":
                    return None
                if action:
                    go(action)
            elif key == "\\" and screen in ("agents", "usage"):
                go("scheduler")
            elif screen == "usage":
                action = usage_panel.handle(usage, key, providers, getattr(terminal, "releases", False))
                if action == "quit":
                    return None
                if action:
                    go(action)
            elif screen == "settings":
                if key in ("\x03", "\x04"):
                    return None
                closed = menu.handle(key) == "close"
                sync_bloom()
                if closed:
                    relist()
                    usage_panel.rescope()   # card settings may have changed
                    go(came_from)
            elif screen == "defaults":
                if key in ("\x03", "\x04"):
                    return None
                if defaults_menu.handle(key) == "save":
                    if defaults_menu.changed:
                        quit_choice = 0
                        go("confirm_back")
                    else:
                        go("agents")
            elif screen == "confirm_back":
                if key in ("left", "right", "up", "down", "\t"):
                    quit_choice = 1 - quit_choice
                elif key in ("s", "S", "y", "Y") or (key in ("\r", "\n", " ") and quit_choice == 0):
                    try:
                        provider_defaults.save(defaults_menu.agent, defaults_menu.values, config_path())
                        go("agents")
                    except (OSError, ValueError) as exc:
                        defaults_menu.error = f"Could not save: {exc}"
                        go("defaults")
                elif key in ("\r", "\n", " ", "d", "D", "n", "N"):
                    go("agents")
                elif key in ("esc", "q"):
                    go("defaults")
                elif key in ("\x03", "\x04"):
                    return None
            elif key == "right":
                defaults_menu = (grokbot_where.Menu if listed[selected]["name"] == "Grok Bot"
                                 else provider_defaults.Menu)(listed[selected])
                go("defaults")
            elif key in ("up", "k"):
                move(-1)
            elif key in ("down", "j", "\t"):
                move(1)
            elif key.isdigit() and 1 <= int(key) <= len(listed):
                selected = int(key) - 1
            elif key in ("u", "U"):
                go("usage")
            elif key == "s":
                go("settings")
            elif key in ("\r", "\n"):
                if not available[selected]:
                    continue
                launch = time.monotonic()
                while (elapsed := time.monotonic() - launch) < 0.21:
                    draw(sweep=min(1.0, (elapsed / 0.18) ** 1.6))
                    time.sleep(1 / 120)
                draw(sweep=1.0)
                return AGENTS.index(listed[selected])
            elif key in ("q", "esc", "\x03", "\x04"):
                return None
            if rex_theme_changed and preferences.get(usage_panel.THEME.key) != previous_theme:
                rex_theme_changed.set()
            draw()
    finally:
        visibility.close()
        if hasattr(terminal, "mouse"):
            terminal.mouse(False)
        terminal.keyboard(False)
        if hasattr(terminal, "old") or hasattr(terminal, "modes"):
            terminal.__exit__()
        out.write(f"{ESC}[?2004l{ESC}[?7h{ESC}[?25h{ESC}[?1049l")
        out.flush()


_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def visible_len(text):
    return len(_ANSI.sub("", text))


def sync_bloom():
    """Apply a Bloom backdrop setting as soon as it changes; never break a screen over it."""
    try:
        bloom.sync()
    except Exception:
        pass


def doctor():
    print(f"Checkout: {ROOT}")
    print(f"Local config: {config_path()}")
    print(f"Local state: {STATE}")
    import themes   # only the doctor needs it in the selector
    print("Themes: " + ", ".join(f"{path}{'' if exists else ' (not created)'}" for path, exists in themes.sources()))
    for problem in themes.problems():
        print("  " + problem)
    print("\n".join(bloom.status()))
    missing = []
    for agent in AGENTS:
        argv = resolve_argv(agent)
        if not argv:
            missing.append(agent["name"])
            continue
        hidden = "" if preferences.get(shown_setting(agent).key) else " (hidden in selector)"
        print(f"{agent['name']}: {argv[0]}{hidden}")
        print("  arguments: " + json.dumps(agent["argv"][1:]))
    if missing:
        print("Not installed (listed once their CLI is found): " + ", ".join(missing))
    print("Usage meters are best effort; unavailable credentials show '-'.")


def catalog():
    """Every profile in agents.json with its colors, installed or not."""
    for agent in AGENTS:
        argv = resolve_argv(agent)
        swatch = "".join(fg(grad(agent, k / 16)) + "▰" for k in range(16)) + RESET
        name = fg(agent["color"]) + "●" + RESET + " " + BOLD + agent["name"].ljust(12) + RESET
        state = f"{FAINT}{argv[0]}{RESET}" if argv else f"{FAINT}not installed · {agent['argv'][0]}{RESET}"
        print(f"  {name} {swatch}  {state}")

def print_launch_banner(agent):
    # Leaving the selector's alternate screen brings back the shell's old
    # output; wipe it and the scrollback so the agent opens on a clean pane.
    if sys.stdout.isatty():
        sys.stdout.write(f"{ESC}[H{ESC}[2J{ESC}[3J")
    mascot = agent.get("mascot")
    if not mascot:
        print(f"  {fg(agent['color'])}●{RESET} {BOLD}{agent['name']}{RESET} {FAINT}{grokbot_where.detail(agent)}{RESET}\n", flush=True)
        return

    cwd = os.getcwd()
    home = os.path.expanduser("~")
    cwd_disp = "~" if cwd == home else (f"~/{os.path.relpath(cwd, home)}" if cwd.startswith(home + "/") else cwd)

    info_lines = [
        f"{BOLD}{agent['name']}{RESET} {FAINT}{agent.get('short', '')}{RESET}",
        f"{FAINT}{grokbot_where.detail(agent)}{RESET}",
        f"{FAINT}permissions: bypass{RESET}",
        f"{FAINT}{cwd_disp}{RESET}"
    ]

    lines = []
    num_rows = len(mascot)
    for y, art_row in enumerate(mascot):
        colored_art = ""
        row_len = len(art_row)
        for x, ch in enumerate(art_row):
            if ch == " ":
                colored_art += " "
            else:
                u = (x / max(1, row_len) * 0.5 + y / max(1, num_rows) * 0.5)
                colored_art += f"{fg(grad(agent, u))}{ch}{RESET}"
        info = info_lines[y] if y < len(info_lines) else ""
        lines.append(f"  {colored_art}   {info}")

    print("\n" + "\n".join(lines) + "\n", flush=True)


def bare_terminal_command(args, returning):
    return (not (args or returning or os.environ.get("HERDR_ENV") == "1")
            and sys.stdin.isatty() and sys.stdout.isatty())


def opens_workspace(args, returning=False):
    """Whether a bare `agent` should open the Herdr workspace."""
    return (bare_terminal_command(args, returning) and not rex_status.inside_rex()
            and preferences.get(RUNS.key) == "workspace")


def main():
    args = sys.argv[1:]
    # herdr-ai's workbench panes: quitting the agent reopens the selector, and
    # Esc there drops to the shell.
    returning = args[:1] == ["--picker-return"]
    if returning:
        args = args[1:]
    if args[:1] == ["--picker-relaunch"]:
        if len(args) != 2:
            raise ValueError("--picker-relaunch needs saved launch arguments")
        import session_refresh
        argv = session_refresh.decode(args[1])
        import agy_model
        argv = agy_model.prepare({"name": session_refresh.provider(Path(argv[0]).stem)}, argv)
        return launch_and_return(argv) if returning else launch(argv)
    start = None
    if args[:1] == ["--picker-select"]:
        args = args[1:]
    elif bare_terminal_command(args, returning) and rex_status.inside_rex():
        import rex_ai
        opened = rex_ai.main([], in_place_only=True)
        if opened is not None:
            return opened
        start = "agents"
    elif opens_workspace(args, returning):
        import herdr_ai
        opened = herdr_ai.agent_workspace()
        if opened is not None:
            return opened
    if args[:1] == ["--picker-update"]:
        update_checkout()
        return 0
    if args[:1] == ["--picker-schedule"]:
        import prompt_scheduler
        return prompt_scheduler.main(args[1:])
    if args[:1] == ["--picker-doctor"]:
        doctor()
        return 0
    if args[:1] == ["--picker-bloom"]:
        return bloom.command(args[1:])
    if args[:1] == ["--picker-catalog"]:
        catalog()
        return 0
    if args[:1] == ["--picker-help"]:
        print("agent [CLI arguments]                 open picker; forward arguments")
        print("agent --picker-launch NAME [args]     launch a provider directly")
        print("agent --picker-launch NAME --picker-lead PANES|--picker-crew PANE|--picker-peer PANE|--picker-plain")
        print("                                      launch as a herdr-ai team lead, worker, peer or plain peer")
        print("agent --picker-return [--picker-launch NAME]")
        print("                                      reopen the selector when the agent quits")
        print("agent --picker-launch NAME --picker-solo  launch with herdr-ai's usage and handoff rules")
        print("agent --picker-usage --picker-only NAMES  the usage panel for these providers (comma separated)")
        print("agent --picker-priority               explain the Cursor/Kiro workbench choice")
        print("agent --picker-select                 skip automatic workspace launch")
        print("agent --picker-update                 fast-forward this Git checkout")
        print("agent --picker-doctor                 show paths and launch profiles")
        print("agent --picker-catalog                every known CLI, its colors, and whether it is installed")
        print("agent --picker-bloom [on|off|toggle|status]  the pixel-art backdrop behind Herdr (Ghostty)")
        print("agent --picker-connect                provider install guides, sign-in, and checks")
        print("agent --picker-help                   show this help")
        print("usage                                 opens on the usage panel; u switches screens")
        print("schedule                              scheduled prompts; Tab switches provider")
        print("agent --picker-schedule               open scheduler; \\ opens it in the selector")
        print("Prefix CLI args with -- to escape picker management commands.")
        return 0
    if args[:1] in (["--picker-launch-priority"], ["--picker-priority"]):
        import provider_priority
        name, reason = provider_priority.select(sys.modules[__name__])
        print(f"agent: workbench chose {name}: {reason}", flush=True)
        if args[0] == "--picker-priority":
            return 0
        args = ["--picker-launch", name, *args[1:]]
    launching = args[:1] == ["--picker-launch"]
    if launching:
        if len(args) < 2:
            raise ValueError("--picker-launch needs a provider name")
        index = next((i for i, a in enumerate(AGENTS) if a["name"].lower() == args[1].lower()), None)
        if index is None:
            raise ValueError(f"Unknown provider: {args[1]}")
        args = args[2:]
    else:
        only = None
        if args[:1] == ["--picker-connect"]:
            start, args = "connections", args[1:]
        if args[:1] == ["--picker-usage"]:
            start, args = "usage", args[1:]
        if args[:1] == ["--picker-only"]:
            if len(args) < 2:
                raise ValueError("--picker-only needs a provider name")
            only = []
            for word in args[1].split(","):
                match = next((a for a in AGENTS if a["name"].lower() == word.strip().lower()), None)
                if match is None:
                    raise ValueError(f"Unknown provider: {word}")
                only.append(match["name"])
            args = args[2:]
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise RuntimeError("agent needs an interactive terminal; try --picker-doctor")
        try:
            index = choose(start, only)
            while isinstance(index, tuple) and index[0] == "login":
                subprocess.call(index[1])
                index = choose("connections", only)
        except KeyboardInterrupt:
            index = None
    if index is None:
        return 0
    if returning and not launching:
        # Re-exec so the pane's command line names the agent, which herdr-ai's
        # reroute restarts.
        # Inside herdr the chosen agent learns its usage rules like herdr-ai's own panes.
        # Star balances providers itself and takes no brief.
        solo = (["--picker-solo"] if os.environ.get("HERDR_ENV") == "1" and not args
                and AGENTS[index]["name"] != "Star" else [])
        os.execv(sys.executable, [sys.executable, str(Path(__file__).resolve()),
                                  "--picker-return", "--picker-launch", AGENTS[index]["name"], *solo, *args])
    import herdr_agent_context
    agent = herdr_agent_context.annotate(AGENTS[index])
    if args[:1] in (["--picker-lead"], ["--picker-crew"], ["--picker-peer"], ["--picker-plain"], ["--picker-solo"]):
        import team
        agent, args = team.prepare(agent, args)
    elif agent.get("_herdr_context"):
        import team
        agent, args = team.instruct(agent, args, "", opening=True, shared=False)
    argv = resolve_argv(agent)
    if not argv:
        raise RuntimeError(f"{agent['name']} is not installed. Run --picker-doctor.")
    if args[:1] == ["--"]:
        args = args[1:]
    import system_prompts
    argv = system_prompts.prepare(agent, argv + args)
    import agy_model
    argv = agy_model.prepare(agent, argv)
    import claude_ultracode
    argv = claude_ultracode.prepare(agent, argv)
    argv, rex_app = rex_status.prepare(agent, argv)
    save_last(index)
    defaults = provider_defaults.current(agent)
    if os.environ.get("AGENT_PICKER_NO_PRETRUST") != "1" and (defaults is None or defaults["bypass_permissions"]):
        pretrust(agent)
    print_launch_banner(agent)
    if rex_app:
        rex_status.report("idle", rex_app)   # lists the pane in Rex's sidebar from the start
    if returning:
        return launch_and_return(argv, rex_app)
    return launch(argv)


def launch_and_return(argv, rex_app=None):
    """Run the agent, then reopen the selector in return mode once it quits."""
    import signal
    stopped = []
    # The agent handles Ctrl+C itself; a no-op handler (unlike SIG_IGN) is not inherited.
    handlers = {signal.SIGINT: lambda *_: None}
    # herdr-ai's reroute and a closing pane signal the whole process group.
    # Wait for the agent instead of dying first: the shell takes the terminal
    # back as soon as this process exits, and an agent still restoring its
    # tty modes after that leaves the shell's line editor unable to read Enter.
    # Ctrl+\ (SIGQUIT) reaches the group too; the agent decides what it means.
    for name in ("SIGTERM", "SIGHUP", "SIGQUIT"):
        if hasattr(signal, name):
            handlers[getattr(signal, name)] = lambda sig, _: stopped.append(sig)
    previous = {sig: signal.signal(sig, handler) for sig, handler in handlers.items()}
    try:
        subprocess.call(argv)
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        if rex_app:
            import rex_status
            rex_status.report("clear")   # the selector is back; the agent left the sidebar
    if stopped:
        return 128 + stopped[0]
    os.execv(sys.executable, [sys.executable, str(Path(__file__).resolve()), "--picker-return"])


if __name__ == "__main__":
    from platform_runtime import configure_stdio
    configure_stdio()
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(f"agent: {exc}")
