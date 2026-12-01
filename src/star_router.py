"""StarCLI routing: what kind of task a prompt is, and which provider should run it.

Routing never calls a model, so it costs no tokens. A prompt is classified by
keywords and shape into a kind (debug, design, edit, ...) and a tier (light,
standard, heavy). Each tier needs a level of intelligence, on the Artificial
Analysis Intelligence Index. Every model and effort a provider offers (star.json)
is weighed on that index and on its price per task:

    value = chance - PRICE * log2(1 + price * reach) - RESERVE * reach

chance is the likelihood the model is strong enough, from its index against the
need. price is divided by the plan's capacity, since the same task takes more of
a small plan. reach is how strong the best model on the same quota is: quota that could
buy a top model is worth saving, so its price counts in full and light work
pays extra for using it, while a pool that only reaches weak models (Cursor's
included pool, with Grok) is nearly free to spend. Each provider's best value is
its model for the tier. Providers are then compared:

    score = value - MONTHLY * reach^2 + BALANCE * balance + context_bonus

The MONTHLY term applies to a fixed monthly allowance (Cursor, Kiro): what it
spends is gone until the month resets, while a subscription with 5-hour and
weekly limits (Antigravity, Claude, Codex) refills. Like price, it fades when the
allowance would go unused, and reach is squared so a pool with only weak models is not held back.

balance is how freely the provider's quota can be spent now: for its tightest
window, what is left divided by the share of the window still to run, plus a
bonus for quota that will go unused at this pace or resets within a few hours
(use it or lose it), which lowers its price here too. So grunt work goes to Grok 4.7 xhigh, and harder work to the
cheapest model likely to get it right whose quota still has room. A provider at
NEAR percent of any window is skipped. The context bonus depends on persistence
and available quota. It favors the provider that already holds the context,
saving the tokens a handoff would resend.
"""

import json
import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from star_model_intent import Intent

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "star.json"

KINDS = ("chat", "search", "mechanical", "edit", "build", "debug", "review", "design", "write", "web")
TIERS = ("light", "standard", "heavy")
NEAR = 90           # percent of a window: never route there
LAST_HOUR = 96      # ... unless it resets within the hour: spend it nearly to the end
EXPIRING = 0.45     # most a window about to reset unused can add to a provider's balance
EXPIRY_HORIZON = 3 * 3600   # "soon" for any window: within three hours of its reset
TIGHT = 75          # percent of a window: route there only when it is clearly best
DEFAULT_PERSISTENCE = 0.15
NEED = {"light": 22, "standard": 42, "heavy": 56}      # Intelligence Index a tier asks for
KIND_NEED = {"mechanical": -3, "search": -2, "debug": 2, "review": 2, "design": 2}
SPREAD = 6          # index points that move the chance of success noticeably
PRICE = {"light": 0.30, "standard": 0.18, "heavy": 0.07}     # how much price matters
RESERVE = {"light": 0.25, "standard": 0.05, "heavy": 0.0}    # ... and saving strong models' quota
BALANCE = {"light": 0.35, "standard": 0.40, "heavy": 0.35}   # ... and quota to spare
MONTHLY = 0.40      # what spending a monthly allowance costs next to limits that refill sooner
SURPLUS = 0.3       # most that quota left over at the current pace can add to a balance
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
UNKNOWN = (40.0, 1.0)       # index and price of a model with no benchmark
WINDOW = {"5h": 5 * 3600, "wk": 7 * 86400, "gb": 7 * 86400}   # other windows are monthly
MONTH = 30 * 86400
STALE = 86400       # meters older than a day count as unknown

# Weighted keyword patterns per kind. The highest total wins; ties go to the
# kind listed first in KINDS order reversed (heavier kinds win ties).
PATTERNS = {
    "debug": [(r"\b(error|exception|traceback|stack ?trace|segfault|panic)\b", 3),
              (r"\b(fails?|failing|failed|broken|crash(es|ing)?|bug(gy)?|regression)\b", 2),
              (r"(doesn'?t|does not|isn'?t|is not|not) (work|working|run|running|load|start)", 2),
              (r"\b(fix|debug|diagnose|why (does|is|did|do|won'?t|can'?t))\b", 2)],
    "review": [(r"\b(review|audit|critique|look over|sanity.check|second opinion)\b", 3),
               (r"\b(security|vulnerab\w*|code smell|best practices?)\b", 2)],
    "design": [(r"\b(architect\w*|design|brainstorm|trade-?offs?|strategy|roadmap)\b", 3),
               (r"\b(plan|approach|how should (i|we)|what'?s the best way|options for|spec)\b", 2)],
    "build": [(r"\b(implement|build|scaffold|prototype|create|set ?up)\b", 2),
              (r"\b(add|make|write) (a |an |the |some )?(new )?(feature|command|cli|app|endpoint|page|screen|"
               r"script|program|function|class|module|component|api|tool|server|tests?)\b", 3),
              (r"\bnew (feature|app|cli|project|service)\b", 2)],
    "edit": [(r"\b(change|update|modify|refactor|replace|tweak|adjust|edit|remove|delete|move|"
              r"convert|port|clean ?up|simplify)\b", 2),
             (r"\b(in|to) [\w./-]+\.(py|ts|tsx|js|jsx|go|rs|rb|java|kt|swift|c|cpp|h|css|html|json|toml|ya?ml|md|sh)\b", 1)],
    "mechanical": [(r"\b(format|lint|prettier|black|bump|sort|typo|boilerplate|rename|install|commit|"
                    r"run (the )?(tests?|build|linter))\b", 3)],
    "search": [(r"\b(find|locate|grep|where (is|are|do|does)|where'?s|which (file|files|module|function))\b", 3),
               (r"\b(list (all|the|every)|show me|search (the )?(code|repo|codebase|project))\b", 2)],
    "write": [(r"\b(readme|docs?|documentation|changelog|email|blog|essay|announcement|write-?up|"
               r"release notes|copy(writing)?|draft|summari[sz]e|summary|explain)\b", 2)],
    "web": [(r"\b(latest|news|search the web|online|on the internet|google|current version|"
             r"newest|this week|today'?s|pricing)\b", 2)],
}
HEAVY = (r"\b(whole|entire|across|codebase|architecture|from scratch|end.to.end|complex|thorough(ly)?|"
         r"deep(ly)?|carefully|production|migrat\w+|overhaul|rewrite|comprehensive|robust|tricky|subtle|"
         r"race condition|concurren\w+|performance|scal\w+)\b")
HARD = (r"\b(prove|proof|derive|theorem|optimi[sz]\w*|algorithm\w*|complexity|deadlock|memory leak|"
        r"undefined behaviou?r|cryptograph\w*|exploit|invariants?|formal(ly)?)\b")
LIGHT = r"\b(quick(ly)?|simple|just|tiny|small|typo|one.liner|brief(ly)?|short|real quick|tl;?dr)\b"
MCP = (r"\b(mcp|browser|calendar|email|gmail|outlook|slack|notion|linear|jira|figma|"
       r"supabase|vercel|meshy|higgsfield|lovable|google[- ]?(docs?|sheets?|slides?|drive|flow))\b|"
       r"docs\.google\.com|\b(generate|create|make)\b.{0,30}\b(image|video|3d model)\b")


def local_only(text):
    """Omit MCP only for clear local work or self-contained small talk.

    Unknown service names must keep their tools. A short prompt is not evidence
    that it needs only filesystem and shell access.
    """
    if re.search(MCP, text, re.S) or re.search(r"https?://", text):
        return False
    if re.fullmatch(r"\s*(hi|hello|hey|thanks|thank you|ok|okay)[.!? ]*", text):
        return True
    if re.fullmatch(r"\s*(?:what is |calculate )?[\d\s.+*/()%=-]+\??\s*", text):
        return True
    if re.fullmatch(r"\s*(?:please )?run (?:the )?(?:tests?|linter|build)\s*[.!]?", text):
        return True
    return bool(re.search(r"\b(this (?:repo|repository|codebase)|local (?:file|files|code|tests?)|"
                          r"without (?:external |mcp )?tools)\b", text))


@dataclass
class Task:
    kind: str
    tier: str
    reasons: list = field(default_factory=list)
    needs_mcp: bool = False
    intent: Optional[Intent] = None


@dataclass
class Choice:
    provider: str
    tier: str
    model: str
    effort: str
    score: float
    quality: float
    balance: float
    why: str
    meter: str = ""
    pool: str = ""
    ultracode: bool = False


_benchmarks = {}


def benchmarks(path=CONFIG):
    if path not in _benchmarks:
        try:
            _benchmarks[path] = json.loads(Path(path).read_text(encoding="utf-8")).get("benchmarks", {})
        except (OSError, ValueError):
            _benchmarks[path] = {}
    return _benchmarks[path]


def strength(model, effort=""):
    """(Intelligence Index, dollars per task) of a model at an effort, however the
    provider spells it: claude-opus-5.5, grok-4.7-xhigh, gemini-4-neon-high."""
    name = re.sub(r"[._\s]+", "-", str(model or "").lower())
    name = re.sub(r"-(fast|thinking)$", "", name)
    match = re.search(r"-(" + "|".join(EFFORTS) + r")$", name)
    if match:
        name, effort = name[:match.start()], match.group(1)
    row = benchmarks().get(name)
    if not row:
        return UNKNOWN
    index, tokens = row["index"], row.get("tokens", {})
    level = effort if effort in EFFORTS else "high"

    def nearest(table):
        if level in table:
            return table[level]
        at = EFFORTS.index(level)
        return table[min(table, key=lambda e: (abs(EFFORTS.index(e) - at), EFFORTS.index(e)))]
    price = row["cost"]
    if tokens.get(row["cost_at"]):     # cost follows the tokens an effort spends
        price *= nearest(tokens) / tokens[row["cost_at"]]
    return float(nearest(index)), price


def chance(index, need):
    """How likely a model this intelligent is to be strong enough: 0 to 1."""
    return 1 / (1 + math.exp((need - index) / SPREAD))


def value(index, price, reach, tier, need=None):
    """What a model is worth to a tier, weighing intelligence against price."""
    return (chance(index, NEED[tier] if need is None else need)
            - PRICE[tier] * math.log2(1 + price * reach) - RESERVE[tier] * reach)


def candidates(spec):
    """Every model and effort a provider may route to, as tier entries with their
    quota's reach: the chance its best model would handle heavy work."""
    found, size = [], float(spec.get("capacity") or 1.0)
    for row in spec.get("models", ()):
        for effort in row["efforts"]:
            entry = {"model": row["model"] + ("-" + effort if row.get("encoded") else ""),
                     "effort": "" if row.get("encoded") else effort, "base": row["model"]}
            if row.get("pool"):
                entry["pool"] = row["pool"]
            index, price = strength(row["model"], effort)
            found.append((entry, index, price / size))
    reach = {}
    for entry, index, _ in found:
        pool = entry.get("pool", "")
        reach[pool] = max(reach.get(pool, 0.0), chance(index, NEED["heavy"]))
    return [(dict(entry, reach=round(reach[entry.get("pool", "")], 4)), index, price)
            for entry, index, price in found]


def with_tiers(config):
    """config with each provider's best-value model and effort for every tier."""
    result = {}
    for name, spec in config.items():
        options = candidates(spec)
        tiers = dict(spec.get("tiers", {}))
        for tier in TIERS if options else ():
            best = max(options, key=lambda o: value(o[1], o[2], o[0]["reach"], tier))[0]
            tiers[tier] = {k: v for k, v in best.items() if k != "base" and v != ""}
        result[name] = dict(spec, tiers=tiers)
    return result


def restrict(config, listed):
    """config without models the account no longer lists. listed(provider) gives its
    catalog rows; a provider with no catalog, or none of its models in it, is kept."""
    result = {}
    for name, spec in config.items():
        rows = listed(name) if spec.get("models") else []
        ids = {str(row.get("id")) for row in rows}
        kept = [row for row in spec.get("models", ()) if row["model"] in ids]
        result[name] = dict(spec, models=kept) if kept else spec
    return with_tiers(result)


def load_config(path=CONFIG):
    return with_tiers(json.loads(Path(path).read_text(encoding="utf-8"))["providers"])


def parse_persistence(value):
    value = float(value)
    if not 0.0 <= value <= 1.0:
        raise ValueError("persistence must be between 0 and 1")
    return value


def classify(prompt, tier=None):
    """Kind and tier of a prompt, by keyword weight and length. Free: no model call."""
    text = prompt.lower()
    needs_mcp = not local_only(text)
    scores = {k: 0 for k in KINDS}
    for kind, patterns in PATTERNS.items():
        for pattern, weight in patterns:
            if re.search(pattern, text):
                scores[kind] += weight
    if "\n" in prompt.strip() and re.search(r"(traceback|error:|exception|at .+:\d+|line \d+)", text):
        scores["debug"] += 3   # a pasted stack trace
    kind = max(reversed(KINDS), key=lambda k: scores[k])
    reasons = []
    if scores[kind] == 0:
        kind = "chat"
        reasons.append("no task keywords: a question")
    else:
        reasons.append(f"{kind} keywords")
    if needs_mcp:
        reasons.append("keep MCP available unless the task is clearly local")

    if tier in TIERS:
        return Task(kind, tier, reasons + [f"tier pinned to {tier}"], needs_mcp=needs_mcp)
    words = len(prompt.split())
    heavy = len(re.findall(HEAVY, text))
    light = bool(re.search(LIGHT, text))
    if heavy >= 2 or words > 220 or (heavy and kind in ("design", "build", "debug", "review")):
        tier = "heavy"
        reasons.append("large or subtle work" if heavy else "long brief")
    elif kind == "design" and words > 25:
        tier = "heavy"
        reasons.append("design deserves the strongest model")
    elif (light and words < 40) or (kind in ("chat", "search", "mechanical") and words <= 14):
        if re.search(HARD, text) and not light:
            tier = "standard"
            reasons.append("short but hard")
        else:
            tier = "light"
            reasons.append("small and self-contained")
    else:
        tier = "standard"
    return Task(kind, tier, reasons, needs_mcp=needs_mcp)


def windows(entry, now, pool=None):
    """[(label, used%, resets, length)] for a provider's meter, or None when unknown or stale."""
    if not isinstance(entry, dict) or now - float(entry.get("fetched", 0) or 0) > STALE:
        return None
    found = []
    for w in entry.get("windows") or []:
        try:
            label, pct = str(w.get("label", "")), float(w["pct"])
            resets = float(w["resets"]) if w.get("resets") else None
        except (KeyError, TypeError, ValueError):
            continue
        if pool and label != pool:
            continue
        if resets and resets <= now:
            pct = 0.0   # rolled over since it was read
        found.append((label, pct, resets, WINDOW.get(label, MONTH)))
    return found or None


def spare(found, now):
    """How freely a provider's quota can be spent now: 0..1, plus up to EXPIRING
    for quota that will reset unused.

    Capacity comes from the tightest window. Per window, the burn rate it can
    sustain is what is left over the share of the window still to run: 46%
    left with a fifth of the window to go can be spent at more than twice an
    even pace. Little absolute headroom still counts against it, since one
    large task can use several percent.

    On top of that, a window that resets soon with quota left is use it or lose
    it: Codex with 40% of its 5-hour window left and an hour to go should be
    run close to empty, as long as its weekly window is not the tight one. That
    quota earns a bonus in proportion to how much is left and the square of how
    close the reset is (within EXPIRY_HORIZON), scaled down when another window
    is tight."""
    if not found:
        return 0.4, "usage unknown"
    worst, note, values, slack = None, "", {}, None
    for label, pct, resets, length in found:
        left = max(0.0, 100 - pct) / 100
        remaining = 1.0 if not resets else min(1.0, max(0.02, (resets - now) / length))
        rate = left / remaining
        value = min(1.0, rate / 0.9) ** 0.7 * (0.4 + 0.6 * min(1.0, left / 0.3))   # on pace or under: 1
        if pct >= TIGHT and remaining > 0.25:
            value *= 0.6
        values[label] = value
        slack = rate if slack is None else min(slack, rate)
        if worst is None or value < worst:
            worst = value
            pace = "under pace" if rate > 1.1 else "over pace" if rate < 0.9 else "on pace"
            note = f"{100 - pct:.0f}% of {label} left, {pace}"
    bonus, expiring = 0.0, None
    for label, pct, resets, length in found:
        if not resets:
            continue
        left = max(0.0, 100 - pct) / 100
        # squared, so the bonus gathers in the last hour or two rather than
        # rewarding any window that is merely half run
        soon = (1 - min(1.0, max(0.0, (resets - now) / min(length, EXPIRY_HORIZON)))) ** 2
        others = min([v for k, v in values.items() if k != label] or [1.0])
        gain = left * soon * min(1.0, others / 0.8)
        if gain > bonus:
            bonus, expiring = gain, (label, left, resets)
    bonus = min(EXPIRING, bonus)
    if expiring and bonus >= 0.05:
        label, left, resets = expiring
        note = f"{left:.0%} of {label} expires in {until_text(resets - now)}, spend it"
    # Quota that would go unused at this pace in every window is worth spending too.
    surplus = min(SURPLUS, 0.15 * math.log2(slack)) if slack > 1 and worst >= 1 else 0.0
    return worst + max(bonus, surplus), note


def until_text(seconds):
    m = max(1, int(seconds // 60))
    if m < 60:
        return f"{m}m"
    h, m = divmod(m, 60)
    return f"{h}h {m:02d}m" if h < 24 else f"{h // 24}d {h % 24}h"


def limit_for(resets, now):
    """The percent at which a window is off limits: NEAR, or LAST_HOUR when it
    resets within the hour, so quota about to expire can be spent nearly to the end."""
    return LAST_HOUR if resets and 0 < resets - now <= 3600 else NEAR


def blocked(found, now=None):
    """The window that rules a provider out, as text, or None."""
    now = time.time() if now is None else now
    for label, pct, resets, _ in found or []:
        if pct >= limit_for(resets, now):
            return f"{pct:.0f}% of its {label} limit used"
    return None


def quota_error(text):
    """Recognize quota reports in provider errors, plus limits from the meter."""
    return bool(re.search(r"\b(?:(?:insufficient|exceeded|exhausted) (?:your current )?quota|"
                          r"quota (?:limit|(?:has been )?(?:reached|exceeded|exhausted))|"
                          r"(?:rate|usage)[ _-]?limit(?:[ _-](?:reached|exceeded|error))?|"
                          r"limit (?:reached|exceeded)|(?:hit|reached|exceeded) (?:your|the) "
                          r"(?:(?:session|weekly|daily|hourly|monthly) )?limit|"
                          r"too many requests|resource[ _-]exhausted|http(?: status)?[ :]+429|"
                          r"(?:out of|exhausted) credits|(?:no credits remaining|credits exhausted)|"
                          r"\d+(?:\.\d+)?% of its [\w-]+ limit used)\b", text, re.I))


def rank(task, usage, installed, config=None, now=None, current=None, pinned=None, down=(), images=False,
         models=None, preferred=None, quota_failures=None, persistence=DEFAULT_PERSISTENCE):
    """Every usable provider for the task, best first, and why each was skipped.

    usage: the agent-picker usage cache ({name: {"windows": [...], "fetched": t}}).
    current: the provider holding this conversation's context. pinned: route
    only there. down: providers that failed this session. images: the turn has
    attached images, so only providers marked "images" in star.json take it.
    models restricts explicit selection to the supplied per-provider routes.
    quota_failures is keyed by (provider, usage pool).
    persistence is the maximum bonus for reusing current context (0 to 1)."""
    config = config or load_config()
    now = time.time() if now is None else now
    choices, skipped = [], {}
    for name, spec in config.items():
        if name not in installed:
            continue
        if pinned and name != pinned:
            continue
        if spec.get("explicit_only") and not pinned and models is None:
            continue
        if models is not None and name not in models:
            continue
        if name in down:
            skipped[name] = "failed earlier this session"
            continue
        if images and not spec.get("images"):
            skipped[name] = "can't look at attached images"
            continue
        only = spec.get("only")
        if only and task.kind not in only and not pinned and models is None:
            skipped[name] = f"kept for {', '.join(only)} work"
            continue
        tiers = spec["tiers"]
        tier = task.tier if task.tier in tiers or models is not None else None
        if tier is None:
            if pinned:
                tier = max(tiers, key=TIERS.index)
            else:
                skipped[name] = f"no {task.tier} model"
                continue
        model = tiers[tier] if models is None else models[name]
        pool = model.get("pool", "")
        found = windows(usage.get(spec.get("usage_provider", name)), now, pool)
        stop = blocked(found, now)
        if not stop and quota_failures:
            # A report without a separate pool is provider-wide.
            if (name, "") in quota_failures or (name, pool) in quota_failures:
                stop = "usage limit reported by provider"
        if stop:
            skipped[name] = stop
            continue
        index, price = strength(model["model"], model.get("effort", ""))
        need = NEED[task.tier] + KIND_NEED.get(task.kind, 0)
        quality = chance(index, need)
        balance, meter = spare(found, now)
        # Quota that will go unused or is about to reset costs little to spend.
        kept = 1 - min(1.0, max(0.0, balance - 1) / EXPIRING)
        owed, reach = price / float(spec.get("capacity") or 1.0) * kept, model.get("reach", 1.0)
        score = value(index, owed, reach, task.tier, need) + BALANCE[task.tier] * balance
        monthly = spec.get("renews") == "month"
        if monthly:
            score -= MONTHLY * reach ** 2 * kept
        bits = [f"intelligence {index:.0f} for {need}", f"~${price:.2f}/task" + (", monthly allowance" if monthly else ""), meter]
        if preferred == name:
            bits.append("preferred provider")
        if current == name and persistence:
            # Keep the context advantage, but reduce it as usable quota shrinks.
            context_bonus = persistence * min(1.0, balance / 0.7) if found else persistence
            score += context_bonus
            bits.append("holds this conversation")
        choices.append(Choice(name, tier, model["model"], model.get("effort", ""), round(score, 4),
                              quality, balance, " · ".join(bits), meter, pool, model.get("ultracode", False)))
    choices.sort(key=lambda c: (c.provider != preferred, -c.score))
    return choices, skipped
