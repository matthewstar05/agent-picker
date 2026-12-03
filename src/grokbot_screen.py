"""What an interactive grokbot session has printed, kept so a resize can redraw it.

Text wrapped for one width breaks up when the pane changes size: the terminal
reflows it, and the input box below loses track of where it was drawn, which
leaves stray copies of the box behind. So, as Claude Code does, every width
change clears the screen and scrollback and prints the conversation again at
the new width. Items that wrap themselves (the header card, replies, history)
are kept as functions of the width; anything else printed is kept as text and
left for the terminal to wrap.
"""

from contextlib import contextmanager
import re
import shutil
import sys
import threading

# Cursor movement, erasing, terminal modes and window titles are not content:
# only text and colors are kept from a plain print.
NOT_CONTENT = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-ln-~]|\x1b[=>78]")
CLEAR = "\x1b[2J\x1b[3J\x1b[H"
LIMIT = 5000        # items kept; older ones scroll away for good


def crlf(text):
    """Line ends that also return the carriage, as raw mode needs."""
    return re.sub(r"\r?\n", "\r\n", text)


def render(item, width):
    return item(width) if callable(item) else item


class Screen:
    def __init__(self):
        self.items, self.active, self.reading, self.quiet = [], False, False, 0
        self.lock = threading.RLock()

    @staticmethod
    def columns():
        return shutil.get_terminal_size((100, 30)).columns

    def start(self):
        self.active, self.items = True, []

    def stop(self):
        self.active, self.items = False, []

    def clear(self):
        """The screen was cleared (a new header): nothing above it is redrawn."""
        with self.lock:
            self.items = []

    def record(self, item):
        if self.active:
            with self.lock:
                self.items.append(item)
                del self.items[:-LIMIT]

    @contextmanager
    def muted(self):
        """Writes that are recorded some other way, or are not content."""
        self.quiet += 1
        try:
            yield
        finally:
            self.quiet -= 1

    def write(self, item, out=None, raw=False):
        """Write item (text, or a function of the width) and keep it for a redraw."""
        out = out or sys.stdout
        text = render(item, self.columns())
        with self.muted():
            out.write(crlf(text) if raw else text)
            out.flush()
        self.record(item)

    def replay(self, out=None):
        """Clear the screen and scrollback, then print everything again at the current width."""
        out = out or sys.stdout
        width = self.columns()
        with self.lock:
            text = "".join(render(item, width) for item in self.items)
        with self.muted():
            out.write(CLEAR + crlf(text))
            out.flush()


class Recorder:
    """stdout or stderr, also keeping what plain prints show, for a redraw. What the
    input box draws while it reads is never kept: it draws itself again."""

    def __init__(self, stream, screen):
        self._stream, self._screen = stream, screen

    def write(self, text):
        screen = self._screen
        if screen.active and not screen.quiet and not screen.reading:
            kept = NOT_CONTENT.sub("", text)
            if kept:
                screen.record(kept)
        return self._stream.write(text)

    def __getattr__(self, name):
        return getattr(self._stream, name)


SCREEN = Screen()
