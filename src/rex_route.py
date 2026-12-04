"""Move a Rex tab's agents to another directory: rexai's --refresh and --assign-panel.

herdr-ai decides what may move and how (route, refresh_line, stop_panes); this
module answers those rules' questions for Rex. Herdr reports each pane's process
group, agent state and conversation. In Rex they come from the block's process
and program_status calls, the process table, and the files the live agent
process itself owns, so a conversation is only ever resumed when it is known to
be that process's own.
"""

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import herdr_ai
import session_refresh

NO_LAYOUT = "rexai: this tab has no rexai agents"
SHELLS = {"zsh", "bash", "fish", "sh", "dash", "ksh", "tcsh", "nu", "pwsh"}
SELECTOR = ["--picker-return"]
PANELS = 5
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"


# ---- processes ---------------------------------------------------------------

def exact_argv(pid):
    """A process's argument list, with spaces inside arguments intact; None when unreadable."""
    if sys.platform != "darwin":
        try:
            raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            return None
        return [os.fsdecode(word) for word in raw.split(b"\0")[:-1]] or None
    import ctypes
    import struct
    libc = ctypes.CDLL(None)
    mib = (ctypes.c_int * 3)(1, 49, pid)   # CTL_KERN, KERN_PROCARGS2
    size = ctypes.c_size_t(1 << 20)        # ARG_MAX
    buffer = ctypes.create_string_buffer(size.value)
    if libc.sysctl(mib, 3, buffer, ctypes.byref(size), None, ctypes.c_size_t(0)) or size.value < 5:
        return None
    count, = struct.unpack("i", buffer.raw[:4])
    _, _, rest = buffer.raw[4:size.value].partition(b"\0")   # the executable's path
    words = rest.lstrip(b"\0").split(b"\0")[:count]
    return [os.fsdecode(word) for word in words] or None


def group_members(pgid):
    """[(pid, ppid, name)] of a process group."""
    out = subprocess.run(["ps", "-axo", "pid=,ppid=,pgid=,ucomm="], capture_output=True, text=True,
                         errors="replace", timeout=5)
    rows = []
    for line in out.stdout.splitlines():
        parts = line.split(None, 3)
        if len(parts) >= 3 and all(p.isdigit() for p in parts[:3]) and int(parts[2]) == pgid:
            rows.append((int(parts[0]), int(parts[1]), parts[3].strip() if len(parts) > 3 else ""))
    return rows


def foreground_processes(pgid):
    """The group's leader and what it runs, down to each provider's own process.
    What a provider runs in turn, such as its MCP servers, is left out."""
    rows = group_members(pgid)
    found, stack = [], [pid for pid, ppid, _ in rows if pid == pgid]
    while stack:
        pid = stack.pop()
        name = next(n for p, _, n in rows if p == pid)
        process = {"pid": pid, "name": name, "argv": exact_argv(pid) or []}
        found.append(process)
        if not any(session_refresh.native_process({"foreground_processes": [process]}, provider)
                   for provider in session_refresh.RESUME):
            stack += [p for p, parent, _ in rows if parent == pid and p != pid]
    return found


def idle_shell(info):
    """Whether a block's process reply shows only its shell, at its prompt."""
    front = info.get("foreground") or {}
    name = str(front.get("name") or "").lower().removesuffix(".exe")
    return name in SHELLS and all(p.get("name") == "login" for p in info.get("ancestors") or [])


# ---- conversations -------------------------------------------------------------

def open_files(pid):
    out = subprocess.run(["lsof", "-p", str(pid), "-Fn"], capture_output=True, text=True, errors="replace",
                         timeout=10)
    return [line[1:] for line in out.stdout.splitlines() if line.startswith("n")]


def only(values):
    values = set(values)
    return values.pop() if len(values) == 1 else None


def conversation(name, pid):
    """The conversation this exact live process holds, or None. Never a guess
    from recency: each provider's own record names the process or is open in it."""
    home = Path.home()
    try:
        if name == "Claude":
            base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude")
            data = json.loads((base / "sessions" / f"{pid}.json").read_text(encoding="utf-8"))
            return data.get("sessionId") if data.get("pid") == pid else None
        if name == "Kiro":
            found = []
            for lock in (home / ".kiro" / "sessions" / "cli").glob("*.lock"):
                try:
                    if json.loads(lock.read_text(encoding="utf-8")).get("pid") == pid:
                        found.append(lock.stem)
                except (OSError, ValueError, AttributeError):
                    continue
            return only(found)
        if name == "Codex":
            # It holds its subagents' rollouts open too; only the user's own thread counts.
            found = []
            for path in set(open_files(pid)):
                match = re.search(rf"/rollout-[^/]*-({UUID})\.jsonl$", path)
                if match:
                    with open(path, encoding="utf-8") as rollout:
                        meta = json.loads(rollout.readline())["payload"]
                    if meta.get("id") == match[1] and isinstance(meta.get("source"), str):
                        found.append(match[1])
            return only(found)
        if name == "Antigravity":
            return only(m[1] for path in open_files(pid)
                        for m in [re.search(rf"/antigravity-cli/conversations/({UUID})\.db$", path)] if m)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError):
        pass
    return None


# ---- the tab -------------------------------------------------------------------

class Panes:
    """Rex blocks, answering what herdr-ai's routing asks of Herdr panes."""

    def __init__(self, rex, session, blocks, sleep=time.sleep):
        self.rex, self.session, self.blocks, self.sleep = rex, session, list(blocks), sleep
        # --assign-panel names one panel on purpose, so its agent's background
        # tasks, such as a dev server it started, stop with it instead of keeping it.
        self.assigning = False

    def __call__(self, *args):
        if args[:2] != ("pane", "send-text"):
            raise RuntimeError(f"rex: unsupported {' '.join(args[:2])}")
        self.rex("send", "-s", self.session, "-b", args[2], args[3], json_out=False)
        return {}

    def call(self, block, method):
        return self.rex("block", "call", "-s", self.session, "-b", block, method, json_out=False, parse=True)

    def capture(self, block):
        return self.rex.text("capture", "-s", self.session, "-b", block, "--trim")

    def process_info(self, block):
        info = self.call(block, "process")
        front = info.get("foreground") or {}
        if not front.get("pid"):
            # Unknown counts as busy with our own group, which stop_panes refuses to touch.
            return {"foreground_process_group_id": os.getpgrp(), "shell_pid": -1, "foreground_processes": [],
                    "cwd": None}
        if idle_shell(info):
            return {"foreground_process_group_id": front["pid"], "shell_pid": front["pid"],
                    "foreground_processes": [], "cwd": front.get("cwd")}
        # -1: a pane that runs a command without a shell is never at a prompt.
        shell = next((p.get("pid") for p in info.get("ancestors") or [] if p.get("name") in SHELLS), -1)
        try:
            pgid = os.getpgid(front["pid"])
        except OSError:   # exited since
            pgid = front["pid"]
        return {"foreground_process_group_id": pgid, "shell_pid": shell, "cwd": front.get("cwd"),
                "foreground_processes": foreground_processes(pgid)}

    def status(self, block, name):
        """working, blocked or idle. Most agents report it to Rex; for one that
        does not, its screen must match no working or approval rule and hold still."""
        import usage_panel
        found = self.call(block, "program_status").get("records") or []
        records = [r.get("state") for r in found]
        if "blocked" in records:
            return "blocked"
        # A record with an id is one of the agent's background tasks; the agent's own has none.
        own = [r.get("state") for r in found if not r.get("id")]
        if "working" in (own if self.assigning and own else records):
            return "working"
        if records and name not in usage_panel.SCREEN_WORKING:
            return "idle"
        screen = self.capture(block)
        if name in usage_panel.SCREEN_WORKING:
            if any(hint in line for line in usage_panel.bottom(screen, 12) for hint in usage_panel.BLOCKED_HINTS):
                return "blocked"
            if usage_panel.SCREEN_WORKING[name](screen, self.call(block, "title").get("title", "")):
                return "working"
        if records:
            return "idle"
        self.sleep(0.8)
        return "idle" if self.capture(block) == screen else "working"

    def details(self, block):
        info = self.process_info(block)
        found = [(n, p) for n in session_refresh.RESUME
                 for p in [session_refresh.native_process(info, n)] if p]
        out = {"terminal_id": block, "cwd": info.get("cwd")}
        if len(found) != 1:
            return out
        name, process = found[0]
        out.update(agent=name, agent_status=self.status(block, name))
        session = conversation(name, process["pid"])
        if session:
            out["agent_session"] = {"agent": name, "kind": "id", "value": session}
        return out

    def tab_panes(self, workspace, tab):
        return {block: self.details(block) for block in self.blocks}


def tab_panels(rex, session, me):
    """The tab's panels in reading order: every tiled terminal but the caller's
    and the usage panel. In rexai's workbench these are agents 1 to 5."""
    import rex_ai
    for window in rex("session", "inspect", session).get("windows", []):
        tiled = [layer for layer in window.get("layers", []) if layer.get("kind", "tiled") == "tiled"]
        blocks = [b for layer in tiled for b in layer.get("blocks", [])]
        if me not in [b["block_id"] for b in blocks]:
            continue
        rects = {}

        def walk(node):
            if node.get("block_id"):
                rects[node["block_id"]] = node.get("rect") or [0, 0, 1, 1]
            for side in ("before", "after"):
                if side in (node.get("split") or {}):
                    walk(node["split"][side])

        for layer in tiled:
            walk(layer.get("layout") or {})
        panels = [b["block_id"] for b in blocks
                  if b["block_id"] != me and b.get("label") != "usage" and b["block_id"] in rects and b.get("flavor", rex_ai.SHELL) == rex_ai.SHELL]
        return sorted(panels, key=lambda b: (round(rects[b][1], 3), round(rects[b][0], 3)))
    return []


def picker_pane(info):
    """'usage', 'agent' (a provider or selector) or None for anything else."""
    words = [w for p in info["foreground_processes"] for w in p["argv"]]
    if "--picker-usage" in words:
        return "usage"
    if str(herdr_ai.ENTRY) in words or any(session_refresh.native_process(info, n) for n in session_refresh.RESUME):
        return "agent"
    return None


def agent_panels(panes):
    """{'panel 1': block, ...} in reading order, and whether any runs an agent."""
    kinds = {block: picker_pane(panes.process_info(block)) for block in panes.blocks}
    kept = [block for block in panes.blocks if kinds[block] != "usage"]
    if len(kept) != PANELS:   # not rexai's five: leave other people's shells and programs alone
        kept = [block for block in kept if kinds[block] == "agent"]
    return {f"panel {n}": block for n, block in enumerate(kept, 1)}, any(kinds[b] == "agent" for b in kept)


def route(panes, cwd, recorded):
    """herdr-ai's route over recorded, its messages under rexai's name. An idle
    shell gets the selector; an agent keeps its provider."""
    messages = io.StringIO()
    panes.blocks = list(recorded.values())
    try:
        with contextlib.redirect_stdout(messages):
            return herdr_ai.route(panes, cwd, recorded, everything=False,
                                  commands={role: SELECTOR for role in recorded}, preserve_context=True,
                                  where=(os.environ["REX_BLOCK"], panes.session, None))
    except SystemExit as exc:
        raise RuntimeError(str(exc.code).replace("herdr-ai: ", "", 1))
    finally:
        print(messages.getvalue().replace("herdr-ai: ", "rexai: "), end="")


def here(rex):
    session, me = os.environ.get("REX_SESSION"), os.environ.get("REX_BLOCK")
    if not session or not me:
        print("rexai: run this from a pane inside Rex", file=sys.stderr)
        return None
    if sys.platform == "win32":
        print("rexai: moving agents between folders needs macOS or Linux", file=sys.stderr)
        return None
    return Panes(rex, session, tab_panels(rex, session, me))


def refresh_main(rex, cwd):
    """Restart the tab's idle agents in cwd. 3 when the tab has none."""
    panes = here(rex)
    if panes is None:
        return 2
    recorded, agents = agent_panels(panes)
    if not agents:
        print(NO_LAYOUT, file=sys.stderr)
        return 3
    routed = route(panes, cwd, recorded)
    print(f"rexai: refreshed {', '.join(routed)} in {cwd}" if routed else "rexai: no agents were safe to move")
    return 0


def assign_main(rex, argv, cwd):
    """Restart one numbered panel in cwd, leaving the others alone."""
    if len(argv) != 1 or argv[0] not in ("1", "2", "3", "4", "5"):
        print("Usage: rexai --assign-panel 1..5", file=sys.stderr)
        return 2
    panes = here(rex)
    if panes is None:
        return 2
    recorded, agents = agent_panels(panes)
    if not agents or len(recorded) != PANELS:
        print("rexai: assigning a panel needs rexai's five agent panes in this tab", file=sys.stderr)
        return 3
    role = f"panel {argv[0]}"
    panes.assigning = True
    if not route(panes, cwd, {role: recorded[role]}):
        print(f"rexai: {role} was not moved; it may be working, blocked, or unsafe to restart", file=sys.stderr)
        return 1
    print(f"rexai: {role} restarted in {cwd}")
    return 0
