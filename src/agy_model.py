"""Pick agy's model through session settings instead of --model.

agy checks --model before it has fetched the account's model list. When that
fetch is slow, it shows "model gemini-4-hydrogen-high is not recognized as a
known model or custom model in settings. Ignoring the flag." and then applies
the model a second later anyway. A settings model is resolved only once the list
is loaded, so `--settings '{"model": LABEL}'` (session only, never saved) picks
the same model without the false warning.

Settings take agy's display label ("Gemini 4 Hydrogen (High)"), not the id; an
unknown label silently falls back to another model. So only labels agy itself
listed in `agy models` are used, and any other model keeps --model.
"""

import json

import model_catalog
import provider_defaults

FLAG = "--settings"


def label(model):
    """agy's exact display label for a model id, or None when agy never listed it."""
    agent = {"name": "Antigravity"}
    for rows in (model_catalog.load_rows(agent),
                 model_catalog.read(model_catalog.ROOT / "models.json").get("Antigravity") or []):
        for row in rows:
            labels = row.get("labels") if isinstance(row, dict) else None
            if isinstance(labels, dict) and isinstance(labels.get(model), str) and labels[model].strip():
                return labels[model].strip()
    return None


def prepare(agent, argv):
    """argv with agy's --model moved into session settings when its label is known."""
    argv = list(argv)
    if agent.get("name") != "Antigravity" or agent.get("native_gemini") or len(argv) < 2:
        return argv
    words = argv[1:]
    if any(word == "-p" or word.split("=", 1)[0] in (FLAG, "--print", "--prompt") for word in words):
        return argv   # print runs show no warning; user settings stay untouched
    model = provider_defaults.option(argv, ("--model",))
    name = label(model) if model else None
    if not name:
        return argv
    kept, i = [], 0
    while i < len(words):
        word = words[i]
        if word == "--model" and i + 1 < len(words):
            i += 2
            continue
        if word.startswith("--model="):
            i += 1
            continue
        kept.append(word)
        i += 1
    return [argv[0], FLAG, json.dumps({"model": name}), *kept]
