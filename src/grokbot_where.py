"""Where Grok Bot works: this Mac, its cloud computer, or chosen per request.

One preference, shown in every settings screen (agent selector, usage panel,
herdr-ai --settings) and read by every Grok Bot launch, since they all run the
grokbot CLI. --where or --cloud overrides it for one run; a saved conversation
keeps the mode it started with.
"""

import json
import re
import subprocess

import preferences

LOCAL, AUTO, CLOUD = "local", "auto", "cloud"
WHERE = preferences.Setting(
    "grokbot.where", "Grok Bot", "Works on", [LOCAL, AUTO, CLOUD], LOCAL,
    hint="Auto lets Grok Bot pick per request: its cloud computer for compute and GitHub repository work, this Mac for anything only this Mac has.",
    names={LOCAL: "this Mac", AUTO: "auto · by request", CLOUD: "cloud computer"})
DETAIL = {LOCAL: "local machine tools", AUTO: "local or cloud by request", CLOUD: "cloud computer"}

CLOUD_TOOLS = (
    "For Google Calendar, GitHub, and other hosted services, use an already connected Grok Bot app or MCP connector. "
    "Confirm the intended calendar or account before writing, follow approvals, and read back changes."
)

LOCAL_TOOLS = (
    CLOUD_TOOLS + " For Apple Calendar, use the Mac's native Calendar tools when available. iMCP on this Mac is the fallback. "
    "Prefer Grok Bot's native tools for other Mac tasks. "
    "If a required MCP tool is only configured in a local CLI, use that CLI with its existing permissions. Otherwise, "
    "for a local MCP task without a named CLI, use the gbot Codex bridge if available: in the Mac's login shell run "
    "`gbot codex status --json`, `gbot codex new --cwd <workspace> --json`, then "
    "`gbot codex send --wait --expected-cwd <workspace> --json <thread-id> -- <task>`. "
    "For uncertain or pending receipt, use `gbot codex wait` on the existing thread and turn before acting again. "
    "Honor all approval requests and denials. Report blocked tools and machines."
)


def detail(agent):
    """Grok Bot's picker line, which names the current mode."""
    text = agent.get("detail", "")
    if agent.get("name") != "Grok Bot":
        return text
    return text.split(" · ")[0] + " · " + DETAIL[preferred()]


def preferred():
    preferences.register(WHERE)
    return preferences.get(WHERE.key)


def git(cwd, *args):
    try:
        out = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=5)
        return out.stdout.strip() if out.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def repo_facts(cwd):
    """What the bot needs to decide: the remote it could clone, and local work the cloud would not see."""
    if git(cwd, "rev-parse", "--is-inside-work-tree") != "true":
        return "The project directory is not a Git repository, so its files exist only on this machine."
    remote = git(cwd, "remote", "get-url", "origin")
    # Never pass credentials embedded in a remote URL into the conversation.
    remote = re.sub(r"(https?://)[^/@]+@", r"\1", remote) if remote else None
    branch = git(cwd, "rev-parse", "--abbrev-ref", "HEAD") or "unknown"
    changes = git(cwd, "status", "--porcelain")
    ahead = git(cwd, "rev-list", "--count", "@{upstream}..HEAD") if remote else None
    facts = ["The project is a Git checkout on branch " + json.dumps(branch) + "."]
    facts.append("Its origin remote is " + json.dumps(remote) + "." if remote else "It has no origin remote.")
    facts.append(("It has uncommitted local changes (" + str(len(changes.splitlines())) + " paths).") if changes
                 else "Its working tree is clean.")
    if ahead and ahead != "0":
        facts.append(ahead + " local commits are not pushed yet.")
    elif ahead is None and remote:
        facts.append("The branch has no upstream, so the remote may not have this work.")
    return " ".join(facts)


def auto_location(machine, cwd):
    return ("Choose where to do this request and briefly say why. Use native machine-targeted Shell on " + json.dumps(machine) + " in "
            + json.dumps(cwd) + " for local changes, apps, devices, files, services, credentials or deliverables. "
            + repo_facts(cwd) + " Use the cloud for compute, research or self-contained GitHub work. Keep GitHub work in its "
            "cloud checkout. Commit and push when authorized, and report the commit. Use the existing local checkout if the cloud "
            "cannot reach the repo. Follow AGENTS.md, preserve existing changes and honor local approval cards. " + LOCAL_TOOLS)


class Menu:
    """Grok Bot's defaults screen (→ on its row in the picker or the herdr-ai setup).

    Grok Bot manages its own model, so the screen holds this setting. It saves on
    each change, the same preference as the settings screens, so there is nothing
    to review on the way out."""

    LABELS = {"where": "Works on"}
    browsing, error, index = False, "", 0

    def __init__(self, agent):
        self.agent = agent
        self.values = {"where": preferred()}
        self.original = dict(self.values)

    changed = False

    def fields(self):
        return ("where",)

    @staticmethod
    def shown(key, value):
        return WHERE.show(value)

    def note(self):
        return WHERE.hint

    def handle(self, key):
        if key in ("esc", "q"):
            return "save"
        if key in ("left", "right", "\r", "\n", " "):
            preferences.cycle(WHERE.key, -1 if key == "left" else 1)
            self.values = {"where": preferred()}
            self.original = dict(self.values)
        return None
