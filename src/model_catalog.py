"""Public model choices from provider catalogs, with a bundled offline fallback."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time

from platform_runtime import resolve_argv, state_dir

ROOT = Path(__file__).resolve().parents[1]
PATH = state_dir() / "models.json"
LOCK = threading.Lock()
PENDING = set()
_live = {}
SCHEMA_VERSION = 4
EFFORT = re.compile(r"-(minimal|none|low|medium|high|xhigh|max|ultra)(?=-fast$|$)")

# Models no longer offered, by provider, and what takes over for a saved choice.
# agy stopped listing everything but Gemini Helium and Hydrogen on December 18, 2026.
DEPRECATED = {"Antigravity": dict.fromkeys((
    "gemini-3.8-flash", "gemini-4-neon", "gemini-4-carbon", "gemini-4-argon",
    "gemini-pro-orchestrator-neon", "gemini-pro-orchestrator", "claude-opus-5-5",
    "claude-sonnet-5-5", "claude-sonnet-4-6", "claude-opus-4-6-thinking", "gpt-oss-120b"),
    "gemini-4-hydrogen")}


def replacement(provider, model, effort=""):
    """What a deprecated model becomes, with the effort kept in its id; else None."""
    base = EFFORT.sub("", str(model or ""))
    new = DEPRECATED.get(provider, {}).get(base)
    if not new:
        return None
    found = EFFORT.search(model)
    level = found.group(1) if found else effort
    return new + "-" + (level if level in ("low", "medium", "high", "xhigh") else "high")


def read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def cursor_models(output):
    # Grok Build lists base IDs, while the legacy Cursor CLI names effort variants.
    _, heading, listed = output.partition("Available models:")
    if heading:
        models = dict.fromkeys(re.findall(
            r"^[ \t]*[-*] ([a-z0-9][a-z0-9_.-]*)(?: \(default\))?[ \t]*$", listed, re.MULTILINE))
        if models:
            bundled = {row["id"]: row for row in read(ROOT / "models.json").get("Cursor", [])}
            rows = []
            for model in models:
                row = bundled.get(model, {})
                variants = dict(row.get("variants", {}))
                variants["provider default"] = model
                rows.append({"id": model, "name": row.get("name", model),
                             "efforts": row.get("efforts", []), "variants": variants})
            return rows
    grouped = {}
    for line in output.splitlines():
        match = re.match(r"^([a-z0-9][a-z0-9_.-]*) - (.+)$", line)
        if not match:
            continue
        model, label = match.groups()
        effort = EFFORT.search(model)
        base = EFFORT.sub("", model)
        display = re.sub(r"\s+\((?:Extra High|High|Medium|Low|Max|Ultra|Minimal|None)\)$", "", label)
        display = re.sub(r"\s+(?:Extra High|High|Medium|Low|Max|Ultra|Minimal|None)\b", "", display).replace(" (default)", "").strip()
        row = grouped.setdefault(base, {"id": base, "name": display, "efforts": [], "variants": {}})
        if effort:
            level = effort.group(1)
            row["efforts"].append(level)
            row["variants"][level] = model
        else:
            row["name"] = label.removesuffix(" (default)") if hasattr(label, "removesuffix") else label.replace(" (default)", "")
            row["variants"]["provider default"] = model
    order = ("minimal", "none", "low", "medium", "high", "xhigh", "max", "ultra")
    for row in grouped.values():
        row["efforts"] = sorted(set(row["efforts"]), key=lambda e: order.index(e))
    return list(grouped.values())


def claude_models(folder):
    """Prefer the per-account catalog Claude Code refreshes often, then the published document."""
    rows, best = [], (-1, 0)
    for path in folder.glob("*.json"):
        data = read(path)
        config = data.get("catalog", {}).get("config", {}) if isinstance(data.get("catalog"), dict) else {}
        models = config.get("models") if isinstance(config, dict) else None
        if not isinstance(models, list) or not models:
            continue
        rank = (config.get("id") == "cc", data.get("fetchedAt") or 0)
        if rank > best:
            best = rank
            rows = [{"id": m["id"], "name": m.get("name", m["id"]),
                     "efforts": [e["id"] for e in (m.get("thinking") or {}).get("effort_options", []) if e.get("id")]}
                    for m in models if isinstance(m, dict) and m.get("id")]
    if rows:
        return rows
    files = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for path in files:
        document = read(path).get("document", {})
        if not isinstance(document, dict):
            continue
        configs = document.get("surfaces", {}).get("cc", {}).get("model_selector_config", [])
        models = [m for config in configs for m in config.get("models", [])]
        if models:
            return [{"id": m["id"], "name": m.get("name", m["id"]),
                     "efforts": m.get("runtime", {}).get("effort_levels") or []}
                    for m in models if m.get("id")]
    return []


def fetch(agent):
    name = agent["name"]
    if name == "Claude":
        return claude_models(Path(os.environ.get("CLAUDE_CONFIG_DIR", str(Path.home() / ".claude"))) / "cache/model-catalog")
    argv = resolve_argv(agent)
    if name == "Codex":
        models = []
        if argv:
            try:
                result = list_models(argv[0], ["debug", "models"])
                if result.returncode == 0:
                    data = json.loads(result.stdout)
                    if isinstance(data, dict):
                        models = data.get("models")
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass
        if not isinstance(models, list) or not models:
            path = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))) / "models_cache.json"
            models = read(path).get("models", [])
        return [{"id": m["slug"], "name": m.get("display_name", m["slug"]),
                 "efforts": [e["effort"] for e in m.get("supported_reasoning_levels", [])]}
                for m in models if m.get("visibility") == "list" and m.get("slug")]
    if not argv:
        return []
    if name == "Kiro":
        import kiro_account
        return kiro_account.models() or kiro_cli_models(argv[0])
    commands = {"Cursor": ["--list-models"], "Antigravity": ["models"]}
    if name not in commands:
        return []
    result = list_models(argv[0], commands[name])
    if result.returncode:
        return []
    if name == "Cursor":
        return cursor_models(result.stdout)
    listed = [line.split("\t", 1) for line in result.stdout.splitlines() if "\t" in line]
    rows = cursor_models("\n".join(model + " - " + label for model, label in listed))
    # agy's session settings name a model by this exact label (agy_model).
    labels = {model.strip(): label.strip() for model, label in listed}
    for row in rows:
        ids = set(row["variants"].values()) | {row["id"]}
        row["labels"] = {model: labels[model] for model in sorted(ids) if model in labels}
        if not row["efforts"]:
            row["efforts"] = None
    return rows


def kiro_cli_models(executable):
    """Kiro's list from its own CLI, for when the saved account token has lapsed.
    The CLI names no efforts, so a known model keeps the bundled ones."""
    try:
        result = list_models(executable, ["chat", "--list-models", "--format", "json"])
        data = json.loads(result.stdout) if result.returncode == 0 else {}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []
    import kiro_account
    bundled = {row["id"]: row for row in read(ROOT / "models.json").get("Kiro", [])}
    rows, seen = [], set()
    for model in (data.get("models") or []) if isinstance(data, dict) else []:
        ident = model.get("model_id") if isinstance(model, dict) else None
        if not isinstance(ident, str) or not ident or ident in seen:
            continue
        seen.add(ident)
        efforts = bundled.get(ident, {}).get("efforts")
        if not isinstance(efforts, list):
            efforts = [] if ident == "auto" else list(kiro_account.EFFORTS)
        rows.append({"id": ident, "name": bundled.get(ident, {}).get("name") or model.get("model_name") or ident,
                     "efforts": efforts})
    return rows


def list_models(executable, args):
    # A separate session keeps Herdr from detecting the catalog query as an agent.
    apart = {"creationflags": 0x08000000} if sys.platform == "win32" else {"start_new_session": True}
    return subprocess.run([executable] + args, capture_output=True, text=True, timeout=12,
                          encoding="utf-8", stdin=subprocess.DEVNULL, **apart)


def cached_entry(name):
    """name's entry in the refresh cache, or {} when the cache is stale or malformed."""
    stored = read(PATH)
    cached = stored.get(name) if stored.get("schema_version") == SCHEMA_VERSION else None
    if not isinstance(cached, dict):
        return {}
    return {"models": cached["models"] if isinstance(cached.get("models"), list) else [],
            "fetched": cached["fetched"] if isinstance(cached.get("fetched"), (int, float)) else 0}


def load_rows(agent):
    name = agent["name"]
    rows = _live.get(name) or cached_entry(name).get("models") or read(ROOT / "models.json").get(name)
    if not isinstance(rows, list):
        rows = []
    gone = DEPRECATED.get(name, {})
    return [dict(row) for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str)
            and row["id"] not in gone]


_EFFORT_TITLE = {"minimal": "Minimal", "none": "None", "low": "Low", "medium": "Medium",
                 "high": "High", "xhigh": "Extra High", "max": "Max", "ultra": "Ultra"}


def expand_gemini(rows):
    """List each Gemini effort as its own model. The id already carries the level."""
    expanded = []
    for row in rows:
        variants = row.get("variants") if isinstance(row.get("variants"), dict) else {}
        efforts = row.get("efforts") if isinstance(row.get("efforts"), list) else []
        levels = [level for level in efforts if isinstance(level, str) and isinstance(variants.get(level), str)]
        if not str(row.get("id", "")).startswith("gemini") or not levels:
            expanded.append(row)
            continue
        base = re.sub(r"\s*\((?:Extra High|High|Medium|Low|Max|Ultra|Minimal|None)\)$", "",
                      row.get("name") or row["id"]).strip()
        seen = set()
        for level in levels:
            model_id = variants[level]
            if model_id in seen:
                continue
            seen.add(model_id)
            expanded.append({"id": model_id, "name": f"{base} ({_EFFORT_TITLE.get(level, level)})",
                             "efforts": [], "variants": {}})
        default = variants.get("provider default")
        if isinstance(default, str) and default not in seen:
            expanded.append({"id": default, "name": base, "efforts": [], "variants": {}})
    return expanded


def options(agent, current):
    rows = expand_gemini(load_rows(agent))
    if current and not any(row["id"] == current for row in rows):
        rows.insert(0, {"id": current, "name": current + " (current)",
                        "efforts": [] if str(current).startswith("gemini") else None})
    return rows


CATALOGS = ("Claude", "Codex", "Cursor", "Kiro", "Antigravity")   # the providers fetch() can list


def request_all(agents):
    """Refresh every listable provider's catalog in the background, so each models
    screen (the picker's and herdr-ai's) already offers newly released models."""
    for agent in agents:
        if agent.get("name") in CATALOGS:
            request(agent)


def request(agent):
    """Refresh off the UI thread, keeping startup and arrow input responsive."""
    if os.environ.get("AGENT_PICKER_NO_MODEL_REFRESH") == "1":
        return
    name = agent["name"]
    with LOCK:
        if name in PENDING or time.time() - cached_entry(name).get("fetched", 0) < 3600:
            return
        PENDING.add(name)
    def worker():
        try:
            models = fetch(agent)
            if not models:
                return
            with LOCK:
                _live[name] = models
                data = read(PATH)
                if data.get("schema_version") != SCHEMA_VERSION:
                    data = {"schema_version": SCHEMA_VERSION}
                data[name] = {"models": models, "fetched": time.time()}
                PATH.parent.mkdir(parents=True, exist_ok=True)
                fd, temp = tempfile.mkstemp(prefix=".models-", dir=PATH.parent)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as stream:
                        json.dump(data, stream, indent=2)
                    os.replace(temp, PATH)
                finally:
                    if os.path.exists(temp):
                        os.unlink(temp)
        except Exception:   # a malformed CLI cache must not print over the picker
            pass
        finally:
            with LOCK:
                PENDING.discard(name)
    threading.Thread(target=worker, daemon=True).start()
