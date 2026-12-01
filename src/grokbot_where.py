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
    "Use an already connected Grok Bot app or MCP connector for hosted services, such as Google Calendar or GitHub. "
    "Use the calendar or account the user specified. If ambiguous, identify the intended calendar before writing. "
    "Use the connector's normal approvals and read back any changes."
)

LOCAL_TOOLS = (
    CLOUD_TOOLS + " For Apple Calendar, use the Mac's native Calendar tools when available; iMCP on this Mac is the fallback. "
    "For other Mac-only tools, prefer Grok Bot's native tools and machine-targeted Shell. If a required MCP tool is only "
    "configured in a local CLI, run that CLI on the selected machine using its existing permissions. If no CLI was named, "
    "use the installed gbot Codex bridge when available. Run `gbot codex status --json` in the Mac's login shell, "
    "create a fresh scoped thread with `gbot codex new --cwd <workspace> --json`, and use `gbot codex send --wait "
    "--expected-cwd <workspace> --json <thread-id> -- <task>` for only the work that needs that MCP. Honor all approval "
    "requests and denials, and verify the actual result. If the receipt is uncertain or the turn is pending, use `gbot codex wait` "
    "with the returned thread and turn IDs or inspect the existing thread before attempting another action. "
    "If local tools are unavailable, report which tool and machine were blocked. "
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
    return ("Choose where to do this request, then say in one short line which you chose and why. "
            "You can work on the user's registered machine " + json.dumps(machine) + " with the native machine-targeted Shell tool, "
            "in " + json.dumps(cwd) + ", or on your own cloud computer. " + repo_facts(cwd) + " "
            "Use the cloud computer for computation, research, and changes to a project that lives entirely in its GitHub repository: "
            "clone or pull the remote there, follow the repository's AGENTS.md, and verify the work. "
            "Commit and push when authorized and report the resulting commit. Keep that work in the cloud checkout. "
            "Use the local machine when the request needs anything only that machine has: uncommitted or unpushed changes, "
            "files outside the repository, installed apps, browsers, devices, local services or credentials, "
            "or a result that must appear on that machine. "
            "If the cloud computer cannot reach the repository, the local machine can work in its existing checkout when available. "
            "On the local machine, read the project's AGENTS.md, preserve existing changes, and use Grok Bot's native local "
            "execution policy and approval cards. " + LOCAL_TOOLS)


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
