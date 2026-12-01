"""Rex's terminal theme, a richer version of the colors bloom.py gives Ghostty:
white text takes the color fs labels folders with in that theme (the Rex text
setting keeps it white), and backgrounds and accents are stronger. Themes with
no color to lend (brand, rainbow, mono) stay black and white.

While the Bloom backdrop or its Herdr colors are on, agent-picker's screens in
Rex import these colors as a Rex theme named "Agent Picker" and select it,
and again whenever the usage theme changes. Rex replaces an imported theme of
the same name, so there is only ever one. On macOS, turning both off selects
the theme Rex had before, unless another was picked in the meantime.

Outside Rex nothing runs or is written, and Rex is never started.

Rex accepts this only with Remote Control on (its Settings, under General).
Until then the request is refused and tried again every RETRY seconds. A theme
you pick in Rex yourself stays until the usage theme next changes.
"""

import colorsys
import json
import os
import subprocess
import sys
import time

import bloom
import preferences
import rex_status
from file_lock import flock, LOCK_EX, LOCK_NB

NAME = "Agent Picker"       # Rex names an imported theme after its file
RETRY = 30
ACCENT_CONTRAST, DIM_CONTRAST = 5.0, 3.5
_retry_at = 0.0


def folder():
    return bloom.home() / "rex"


def record():
    try:
        value = json.loads((folder() / "applied.json").read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def remember(**values):
    bloom.write_text(folder() / "applied.json", json.dumps(values) + "\n")


def perform(*args):
    """Ask the Rex app to do something: None when it did, else its reason."""
    try:
        out = subprocess.run([os.environ.get("REX_BIN_PATH") or "rex", "--autostart=false", "do", *args],
                             capture_output=True, text=True, encoding="utf-8", errors="replace",
                             stdin=subprocess.DEVNULL, timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        return str(exc)
    return None if out.returncode == 0 else (out.stderr or out.stdout).strip() or "Rex refused"


def selected():
    """The id of Rex's dark theme, or None where it can't be read."""
    if sys.platform != "darwin":
        return None
    try:
        out = subprocess.run(["defaults", "read", "com.superlogical.rex", "Workspace.darkThemeID"],
                             capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None if out.returncode == 0 else None


def contrast(a, b):
    """WCAG contrast of two colors, 1 to 21."""
    def light(color):
        parts = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in (c / 255 for c in color)]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]
    high, low = sorted((light(a), light(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def rich(color, by=1.2):
    """color with more saturation, so a pastel stays a pastel and a gray a gray."""
    hue, saturation, value = colorsys.rgb_to_hsv(*(c / 255 for c in color))
    return tuple(round(c * 255) for c in colorsys.hsv_to_rgb(hue, min(1.0, saturation * by), value))


def readable(color, background, target):
    """color, lightened no further than target contrast needs, keeping its hue."""
    hue, lightness, saturation = colorsys.rgb_to_hls(*(c / 255 for c in color))
    while contrast(color, background) < target and lightness < 1:
        lightness = min(1.0, lightness + 0.01)
        color = tuple(round(c * 255) for c in colorsys.hls_to_rgb(hue, lightness, saturation))
    return color


def blend(a, b, amount):
    return tuple(round(x + (y - x) * amount) for x, y in zip(a, b))


def shade(color, value):
    """A dark, strongly colored background in color's hue."""
    hue, saturation, _ = colorsys.rgb_to_hsv(*(c / 255 for c in color))
    return tuple(round(c * 255) for c in colorsys.hsv_to_rgb(hue, max(0.4, min(0.85, saturation * 1.2)), value))


def label(name):
    """The color fs labels folders with in the named theme (fs_browser.filename_color),
    or None for a label that is a rainbow."""
    import themes
    theme = themes.get(name)
    color, stops = theme.get("file_color"), theme["stops"]
    if color is None and isinstance(stops, list):
        import agent_picker as ap
        color = ap.grad({"gradient": stops}, 0.3)
    if color == "rainbow" or (color is None and stops == "rainbow"):
        return None
    return themes.label_color(color or (255, 255, 255))


def vivid(want, text=None):
    """(colors, palette) for the settings, richer than Ghostty's. text: the
    color white text takes, or None to leave it."""
    stops = want["stops"]
    colors, palette, _ = bloom.interface(stops, want["tint"])
    black = "background" in want
    if black:
        colors["background"] = want["background"]
    if text:
        colors["foreground"] = palette[7] = palette[15] = bloom.hexa(text)
    if bloom.neutral(stops):
        return colors, palette
    first, middle, last = (rich(stops[i]) for i in (0, len(stops) // 2, -1))
    if want["tint"]:
        if not black:
            colors["background"] = bloom.hexa(shade(first, 0.17))
        colors["selection-background"] = bloom.hexa(shade(first, 0.42))
        palette[0] = bloom.hexa(shade(first, 0.22))
    background = bloom.rgb(colors["background"])
    white = (255, 255, 255)
    ink = bloom.rgb(colors["foreground"])
    colors.update({"selection-foreground": bloom.hexa(
        readable(blend(ink, white, 0.45), bloom.rgb(colors["selection-background"]), 4.5)),
        "cursor-color": bloom.hexa(readable(last, background, ACCENT_CONTRAST)),
        "cursor-text": colors["background"]})
    palette[8] = bloom.hexa(readable(blend(background, ink, 0.5), background, DIM_CONTRAST))
    # Red, green and yellow keep their meaning; blue, magenta and cyan are the theme's.
    for index in (1, 2, 3):
        strong = readable(rich(bloom.rgb(palette[index]), 1.25), background, ACCENT_CONTRAST)
        palette[index], palette[index + 8] = bloom.hexa(strong), bloom.hexa(blend(strong, white, 0.3))
    for index, color in ((4, middle), (5, first), (6, last)):
        strong = readable(color, background, ACCENT_CONTRAST)
        palette[index], palette[index + 8] = bloom.hexa(strong), bloom.hexa(blend(strong, white, 0.3))
    return colors, palette


def wanted():
    """The theme file's text, or None while the Bloom colors are off."""
    want = bloom.spec()
    if want is None:
        return None
    text = None
    if preferences.get(bloom.REX_TEXT.key) == "theme" and preferences.get(bloom.FOLLOW.key):
        text = label(preferences.get("usage.theme") or "brand")
    colors, palette = vivid(want, text)
    return bloom.ghostty_text(None, 0, False, colors, palette)


def apply(text):
    """Import and select the theme; None when Rex did, else its reason."""
    before = record()
    now = selected()
    path = folder() / NAME
    bloom.write_text(path, text)
    reason = perform("client.theme.import", f"path={path}")
    if reason is None:
        ours = selected()
        for _ in range(8):      # Rex saves its choice a moment later
            if now in (None, before.get("ours")) or ours != now:
                break
            time.sleep(0.25)
            ours = selected()
        # Keep the theme to go back to: whatever was selected that isn't ours.
        previous = before.get("previous") if now == before.get("ours") else now
        remember(text=text, previous=previous or before.get("previous"), ours=ours)
    else:
        remember(**{**before, "error": reason})
    return reason


def restore():
    before = record()
    previous, ours = before.get("previous"), before.get("ours")
    reason = None
    if previous and previous != ours and selected() in (ours, None):
        reason = perform("client.setting.themes.dark.palette", f"value={previous}")
    remember(**({**before, "error": reason} if reason else {}))
    return reason


def sync():
    """Make Rex match the settings; cheap when nothing changed. Screens call it
    every couple of seconds, so one at a time does the work. Returns True when
    Rex's theme was changed."""
    global _retry_at
    if not rex_status.inside_rex() or time.monotonic() < _retry_at:
        return False
    text = wanted()
    if text == record().get("text"):
        return False
    folder().mkdir(parents=True, exist_ok=True)
    with open(folder() / "lock", "a+") as lock:
        try:
            flock(lock, LOCK_EX | LOCK_NB)
        except OSError:
            return False        # another screen is on it
        if text == record().get("text"):
            return False
        reason = restore() if text is None else apply(text)
    _retry_at = time.monotonic() + RETRY if reason else 0.0
    return reason is None


def status():
    """Lines for `agent --picker-bloom status` and the doctor."""
    now = record()
    if now.get("error"):
        return [f"  Rex theme: not applied ({now['error']})"]
    return [f"  Rex theme: {NAME}"] if now.get("text") else []
