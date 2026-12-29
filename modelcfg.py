"""modelcfg: keep every Hermes agent's language model and backups in step with models.toml.

    .venv/bin/python -m modelcfg check                  # what differs (read-only); exit 1 on drift
    .venv/bin/python -m modelcfg sync --dry-run         # the exact line changes, nothing written
    .venv/bin/python -m modelcfg sync --apply           # back up, write, re-read with Hermes' own parser
    .venv/bin/python -m modelcfg status                 # each agent's mode and what it runs on
    .venv/bin/python -m modelcfg throttle claude        # record a throttled service / model family
    .venv/bin/python -m modelcfg unthrottle claude      # ...and that it is back (add --apply to sync at once)
    check / sync --throttle WORD                        # the same for this one run, nothing recorded

Two fallback types (models.toml explains every key):
  linear   "Linear fallback": the standard tier-based ladder, main model (rung 1), then Antigravity Claude (2a),
           Antigravity Gemini (2b), ChatGPT / Codex (3), NVIDIA Nemotron (4). Fixed: a throttle flag changes nothing.
  split    "Split fallback" (Kylie): the main model (the Brain) talks, delegation (helpers) and auxiliary.vision (the
           Hands) run on their own models. When a service or model family is marked out (throttled), main,
           fallback_providers, delegation and vision all move away from it: main to the ladder's first free rung,
           helpers and vision to their first free spare. The model is NOT picked per message: it changes only when
           a service is marked out or back.

The desk (acd.py, key o) calls desk_view() to show each agent's type and the marks, preview_mark() for the dry run
and apply_mark() to record the mark and write the profiles through apply() below.

model_aliases (card t_bdf57900, 2026-12-29): the short names a chat switches to (/model agy-pro) are owned here too.
models.toml [aliases] is the standard set and [agents.x] aliases overrides one or leaves it out (false). check reports
an alias whose provider or model differs; sync rewrites just those two lines (or adds an alias that is missing). An
alias a profile has that models.toml does not name is left as it is. A mark never moves an alias, and the desk's
watcher does not follow aliases, so a sync that changes only aliases records nothing in its history.

The same safety as voicecfg (and acd_edit, whose backups-list writer is reused): only the managed lines change and
every comment stays; the file must read through Hermes' own parser before it is touched; a dated backup goes to
~/.hermes/profile-backups/<date>-modelcfg/; the write is atomic; the file is read back with Hermes' own parser and
put back exactly as it was if any value did not land. A profile that is model_locked in acd_rules.toml (Simba) is
never written. Nothing is restarted. No key, token or secret is read into the output.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import difflib
import json
import os
import re
import shutil
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

import acd_data as D
import acd_edit as E
import agents as A
import settings as S
import voicecfg

REPO = Path(__file__).resolve().parent
BLUEPRINT = Path(os.environ.get("ACD_MODELS", REPO / "models.toml"))
RULES = Path(os.environ.get("ACD_RULES", REPO / "acd_rules.toml"))
PROFILES = voicecfg.PROFILES
BACKUPS = voicecfg.BACKUPS
THROTTLE_FILE = Path(os.environ.get("ACD_THROTTLE_FILE",
                                    Path(os.environ.get("ACD_STATE", S.STATE_DIR / "acd")) / "throttled.json"))

MODES = ("linear", "split")
MODE_WORDS = {"linear": "Linear fallback", "split": "Split fallback"}       # how the desk and status say them
MODE_SHORT = {"linear": "Linear", "split": "Split"}
RUNGS = D.LADDER_KEYS                                   # ag_claude, ag_gemini, codex, nvidia (the standard order)
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")    # Hermes' VALID_REASONING_EFFORTS
FAMILIES = ("claude", "gemini", "gpt", "nemotron")
ALIASES = {"antigravity": D.AGY, "agy": D.AGY, "codex": "openai-codex", "chatgpt": "openai-codex",
           "openai": "openai-codex", "claude-sub": "anthropic"}
AGENT_KEYS = {"mode", "model", "effort", "order", "delegation", "vision", "delegation_spares", "vision_spares",
              "aliases", "note", *RUNGS}
LIST_KEY = "fallback_providers"
ALIAS_KEY = "model_aliases"                             # the short names a chat switches to (/model agy-pro)
ALIAS_NAME = re.compile(r"[A-Za-z0-9_-]+")              # no dots: one alias must stay one step of a dotted key path
NOTE_WORDS = "backups set from models.toml (modelcfg)"
NEEDS = ("Nothing was restarted. Hermes reads the model and backups for each new chat: new chats and job cards use "
         "them at once, Telegram on its next message; open terminal chats keep the old model until a fresh chat is "
         "started.")

Loader = Callable[[Path], Any]


class BlueprintError(ValueError):
    """models.toml (or a throttle word) is not something modelcfg understands. Nothing was written."""


# ---- the blueprint -------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Choice:
    provider: str
    model: str

    def pair(self) -> tuple[str, str]:
        return (self.provider, self.model)

    def words(self) -> str:
        return f"{D.model_name(self.model)} via {D.service_name(self.provider, short=True)}"


@dataclass
class Plan:
    """One agent's blueprint, as written in models.toml."""
    profile: str
    mode: str
    main: Choice
    effort: Optional[str]
    ladder: list[tuple[str, Choice]]                    # (rung, choice) in this agent's order; rungs that are off left out
    delegation: Optional[Choice] = None
    vision: Optional[Choice] = None
    delegation_spares: list[Choice] = field(default_factory=list)
    vision_spares: list[Choice] = field(default_factory=list)
    aliases: dict[str, Choice] = field(default_factory=dict)    # model_aliases name -> target ([aliases] + its own)


@dataclass
class Blueprint:
    ladder: dict[str, Choice]
    agents: dict[str, Plan]
    aliases: dict[str, Choice] = field(default_factory=dict)    # the standard [aliases] table

    def providers(self) -> set[str]:
        """The services the agents run on (what a mark can name). Alias targets are left out: an alias is only a
        name a chat can switch to, nothing a mark moves."""
        out = {c.provider for c in self.ladder.values()}
        for p in self.agents.values():
            out |= {p.main.provider} | {c.provider for _, c in p.ladder}
            out |= {c.provider for c in (p.delegation, p.vision, *p.delegation_spares, *p.vision_spares) if c}
        return out


def _choice(v: Any, where: str, provider: Optional[str] = None) -> Choice:
    if isinstance(v, str) and v and provider:
        return Choice(provider, v)
    if isinstance(v, dict) and set(v) == {"provider", "model"} and all(isinstance(v[k], str) and v[k] for k in v):
        return Choice(v["provider"], v["model"])
    raise BlueprintError(f"models.toml {where}: expected {{ provider = \"...\", model = \"...\" }}"
                         + (" or a model name" if provider else "") + f", found {v!r}")


def _rung_choice(c: Choice, rung: str, where: str) -> Choice:
    if D.rung_of(c.provider, c.model) != rung:
        raise BlueprintError(f"models.toml {where}: {c.model} via {c.provider} does not belong on {E.RUNG_NAME[rung]}")
    return c


def _aliases(v: Any, where: str, allow_off: bool) -> dict[str, Optional[Choice]]:
    """An aliases table: name -> { provider, model }, or (an agent's own table only) false = not managed for it."""
    if not isinstance(v, dict):
        raise BlueprintError(f"models.toml {where} must be a table of aliases")
    out: dict[str, Optional[Choice]] = {}
    for name, c in v.items():
        if not ALIAS_NAME.fullmatch(name):
            raise BlueprintError(f"models.toml {where}: alias name {name!r} may hold only letters, digits, - and _")
        out[name] = None if (c is False and allow_off) else _choice(c, f"{where} {name}")
    return out


def parse(data: dict) -> Blueprint:
    lad = data.get("ladder")
    if not isinstance(lad, dict):
        raise BlueprintError("models.toml has no [ladder] table")
    if set(lad) != set(RUNGS):
        raise BlueprintError(f"models.toml [ladder] must name exactly the rungs {', '.join(RUNGS)}")
    base = {k: _rung_choice(_choice(lad[k], f"[ladder] {k}"), k, f"[ladder] {k}") for k in RUNGS}
    std = {k: c for k, c in _aliases(data.get("aliases", {}), "[aliases]", False).items() if c is not None}
    plans: dict[str, Plan] = {}
    for prof, a in (data.get("agents") or {}).items():
        where = f"[agents.{prof}]"
        if not isinstance(a, dict):
            raise BlueprintError(f"models.toml {where} is not a table")
        if set(a) - AGENT_KEYS:
            raise BlueprintError(f"models.toml {where}: unknown key(s) {', '.join(sorted(set(a) - AGENT_KEYS))}")
        mode = a.get("mode", "linear")
        if mode not in MODES:
            raise BlueprintError(f"models.toml {where}: mode must be one of {', '.join(MODES)}, found {mode!r}")
        main = _choice(a.get("model"), f"{where} model")
        effort = a.get("effort")
        if effort is not None and effort not in EFFORTS:
            raise BlueprintError(f"models.toml {where}: effort must be one of {', '.join(EFFORTS)}, found {effort!r}")
        order = a.get("order", list(RUNGS))
        if not isinstance(order, list) or len(set(order)) != len(order) or set(order) - set(RUNGS):
            raise BlueprintError(f"models.toml {where}: order must list rungs from {', '.join(RUNGS)}, each once")
        ladder = []
        for k in order:
            v = a.get(k, True)
            if v is False:
                continue
            c = base[k] if v is True else _choice(v, f"{where} {k}", base[k].provider)
            ladder.append((k, _rung_choice(c, k, f"{where} {k}")))
        deleg = _choice(a["delegation"], f"{where} delegation") if "delegation" in a else None
        vision = _choice(a["vision"], f"{where} vision") if "vision" in a else None
        if mode == "split" and (deleg is None or vision is None):
            raise BlueprintError(f"models.toml {where}: a split agent needs both delegation and vision (its Hands)")

        def spares(key: str, default: list[Choice]) -> list[Choice]:
            if key not in a:
                return default
            if not isinstance(a[key], list):
                raise BlueprintError(f"models.toml {where}: {key} must be a list")
            return [_choice(v, f"{where} {key}[{n}]") for n, v in enumerate(a[key])]

        own = _aliases(a.get("aliases", {}), f"{where} aliases", True)
        one = Plan(prof, mode, main, effort, ladder, deleg, vision,
                   spares("delegation_spares", [c for _, c in ladder]),
                   spares("vision_spares", [c for k, c in ladder if k != "nvidia"]),
                   {k: c for k, c in {**std, **own}.items() if c is not None})
        if mode == "split":
            # one service marked out must never leave the helpers or picture reading with nothing: each of them needs
            # a spare on a service other than its own (Kylie 2026-11-27, review round 1)
            for what, c, sp in (("delegation", one.delegation, one.delegation_spares),
                                ("vision", one.vision, one.vision_spares)):
                if c is not None and not any(s.provider != c.provider for s in sp):
                    raise BlueprintError(f"models.toml {where}: {what}_spares needs at least one model on a service "
                                         f"other than {c.provider}, so one service marked out never leaves "
                                         f"{what} with nothing")
        plans[prof] = one
    return Blueprint(base, plans, std)


def load(path: Optional[Path] = None) -> Blueprint:
    path = Path(path or BLUEPRINT)
    try:
        with open(path, "rb") as fh:
            return parse(tomllib.load(fh))
    except tomllib.TOMLDecodeError as exc:
        raise BlueprintError(f"{path} is not valid TOML: {exc}") from exc


# ---- throttling ----------------------------------------------------------------------------------------------
def family(model: str) -> str:
    """claude / gemini / gpt / nemotron, or "" for anything else."""
    low = (model or "").lower().rsplit("/", 1)[-1]
    return next((f for f in FAMILIES if low.startswith(f)), "")


def canon(word: str, known_providers: Optional[set[str]] = None) -> str:
    """A throttle word in its one written form. Raises BlueprintError for a word that names nothing."""
    w = (word or "").strip().lower()
    if ":" in w:
        prov, fam = w.split(":", 1)
        prov = ALIASES.get(prov, prov)
        if fam not in FAMILIES or (known_providers is not None and prov not in known_providers):
            raise BlueprintError(f"{word!r} is not <service>:<family> (families: {', '.join(FAMILIES)})")
        return f"{prov}:{fam}"
    w = ALIASES.get(w, w)
    if w in FAMILIES or known_providers is None or w in known_providers:
        if w:
            return w
    raise BlueprintError(f"{word!r} is not a service or model family named in models.toml "
                         f"(families: {', '.join(FAMILIES)}; services: {', '.join(sorted(known_providers or ()))})")


def hit(c: Optional[Choice], throttled: set[str]) -> str:
    """The throttle word that covers this choice, or ""."""
    if c is None:
        return ""
    fam = family(c.model)
    for w in sorted(throttled):
        if w == c.provider or (fam and w in (fam, f"{c.provider}:{fam}")):
            return w
    return ""


def normalise(throttled: dict[str, str], known: set[str]) -> dict[str, str]:
    """Every mark in its one written form (canon), so effective() never sees an alias it would not match
    ("Antigravity" -> the full service name). A word that names nothing raises BlueprintError: never ignored."""
    out: dict[str, str] = {}
    for w, since in throttled.items():
        out.setdefault(canon(w, known), since)
    return out


def read_throttled(path: Path = THROTTLE_FILE) -> dict[str, str]:
    """word -> since (ISO time), from the desk's own state file. Missing or unreadable = nothing throttled."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    rows = data.get("throttled") if isinstance(data, dict) else None
    return {str(r["what"]): str(r.get("since", "")) for r in rows or () if isinstance(r, dict) and r.get("what")}


def write_throttled(path: Path, state: dict[str, str]) -> None:
    rows = [{"what": w, "since": s} for w, s in sorted(state.items())]
    E._atomic_write_new(Path(path), json.dumps({"throttled": rows}, indent=1) + "\n")


# ---- what each agent should run on now -----------------------------------------------------------------------
@dataclass
class Want:
    profile: str
    mode: str
    main: Choice
    effort: Optional[str]
    fallback: list[Choice]
    delegation: Optional[Choice] = None
    vision: Optional[Choice] = None
    hits: list[str] = field(default_factory=list)       # throttle words that changed something for this agent
    notes: list[str] = field(default_factory=list)
    stranded: list[str] = field(default_factory=list)   # split: "helpers" / "picture reading" with no live model left
    main_dead: bool = False                             # split: the main model is marked out and so is every rung
    aliases: dict[str, Choice] = field(default_factory=dict)    # model_aliases as models.toml has them (no mark moves)

    @property
    def kind(self) -> str:
        return MODE_WORDS[self.mode]

    @property
    def dangers(self) -> list[str]:
        """Why this state must not be written (validator round 0, 2026-11-27): no live main model, no live helpers or
        picture reading, or no backup at all. A linear agent never changes, so it has none."""
        if self.mode != "split" or not self.hits:
            return []
        out = []
        if self.main_dead:
            out.append(f"no live main model: {self.main.words()} is marked out and so is every rung of the ladder")
        out += [f"no live model for {what}: it and every spare are marked out" for what in self.stranded]
        if not self.fallback:
            if self.main.provider == "nvidia":
                out.append(f"the main model falls to {self.main.words()} with NO backup behind it")
            else:
                out.append("no backup at all: every other rung is marked out")
        return out

    @property
    def state(self) -> str:
        if self.mode == "linear":
            return f"{self.kind} (fixed order: a mark-out changes nothing)"
        if self.dangers:
            return f"{self.kind}, UNSAFE: {'; '.join(self.dangers)} (marked out: {', '.join(self.hits)})"
        if self.hits:
            return f"{self.kind}, rerouted (marked out: {', '.join(self.hits)})"
        return f"{self.kind}, normal (Brain and Hands split)"


def effective(plan: Plan, throttled: set[str]) -> Want:
    """What the agent should run on, given what is throttled (marked out). A linear agent is always its blueprint."""
    rungs = [c for _, c in plan.ladder]
    throttled = {canon(w) for w in throttled}           # aliases ("Antigravity", "codex") in their one written form
    if plan.mode == "linear" or not throttled:
        return Want(plan.profile, plan.mode, plan.main, plan.effort, [c for c in rungs if c != plan.main],
                    plan.delegation, plan.vision, aliases=dict(plan.aliases))
    hits: list[str] = []
    notes: list[str] = []
    stranded: list[str] = []

    def note_hit(c: Choice) -> None:
        w = hit(c, throttled)
        if w and w not in hits:
            hits.append(w)

    main = plan.main
    main_dead = False
    if hit(main, throttled):
        note_hit(main)
        free = [c for c in rungs if not hit(c, throttled)]
        if free:
            main = free[0]
            notes.append(f"main model: {plan.main.words()} is marked out, so {main.words()} (the ladder's first free "
                         "rung)")
        else:
            main_dead = True
            notes.append(f"main model: every rung is marked out, so {plan.main.words()} stays")
    fallback = []
    for c in rungs:
        if hit(c, throttled):
            note_hit(c)
            notes.append(f"backup {c.words()} left out (marked out)")
        elif c != main:
            fallback.append(c)

    def reroute(c: Optional[Choice], spares: list[Choice], what: str) -> Optional[Choice]:
        if c is None or not hit(c, throttled):
            return c
        note_hit(c)
        free = [s for s in spares if not hit(s, throttled)]
        if not free:
            stranded.append(what.split(" (")[0])
            notes.append(f"{what}: {c.words()} is marked out and so is every spare: NO LIVE MODEL LEFT, it stays "
                         "on the marked-out one")
            return c
        notes.append(f"{what}: {c.words()} is marked out, so {free[0].words()}")
        return free[0]

    deleg = reroute(plan.delegation, plan.delegation_spares, "helpers (delegation)")
    vision = reroute(plan.vision, plan.vision_spares, "picture reading (auxiliary.vision)")
    return Want(plan.profile, plan.mode, main, plan.effort, fallback, deleg, vision, hits, notes, stranded, main_dead,
                dict(plan.aliases))


def wants(w: Want) -> list[tuple[str, Any]]:
    """(dotted key, value) for every setting modelcfg manages in this agent's config.yaml."""
    out: list[tuple[str, Any]] = [("model.provider", w.main.provider), ("model.default", w.main.model)]
    if w.effort is not None:
        out.append(("agent.reasoning_effort", w.effort))
    out.append((LIST_KEY, [c.pair() for c in w.fallback]))
    if w.delegation:
        out += [("delegation.provider", w.delegation.provider), ("delegation.model", w.delegation.model)]
    if w.vision:
        out += [("auxiliary.vision.provider", w.vision.provider), ("auxiliary.vision.model", w.vision.model)]
    for name, c in w.aliases.items():
        out += [(f"{ALIAS_KEY}.{name}.provider", c.provider), (f"{ALIAS_KEY}.{name}.model", c.model)]
    return out


# ---- reading the live profiles -------------------------------------------------------------------------------
@dataclass
class Item:
    profile: str
    label: str                       # "Kylie (assistant)"
    path: Path
    key: str                         # dotted YAML path, or fallback_providers
    have: Any
    want: Any
    line: Optional[int] = None       # 0-based line holding it (None = missing)
    insert_after: Optional[int] = None
    insert_indent: int = 0
    block: str = ""                  # a whole new alias (model_aliases.<name>: and both its lines), put at insert_after
    problem: str = ""                # set when the key can be neither read nor placed


@dataclass
class Report:
    items: list[Item]
    wants: dict[str, Want]
    labels: dict[str, str]
    locked: list[str]                # listed in models.toml but model_locked in acd_rules.toml: never touched
    throttled: dict[str, str]


def _same(have: Any, want: Any) -> bool:
    if isinstance(want, list):
        return isinstance(have, list) and [tuple(x) for x in have] == [tuple(x) for x in want]
    return have == want


def _pairs(rows: Any) -> Optional[list[tuple[str, str]]]:
    if not isinstance(rows, list):
        return None
    return [(str(d.get("provider") or ""), str(d.get("model") or "")) for d in rows if isinstance(d, dict)]


def _items(profile: str, label: str, path: Path, w: Want) -> list[Item]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return [Item(profile, label, path, "(file)", None, None, problem=f"cannot read: {exc.strerror or exc}")]
    e = voicecfg.scan(text)
    out = []
    for key, value in wants(w):
        if key == LIST_KEY:
            try:
                blk = E.read_block(text)
                out.append(Item(profile, label, path, key, [(i.provider, i.model) for i in blk.items], value,
                                line=blk.entry.line))
            except E.EditError as exc:
                out.append(Item(profile, label, path, key, None, value,
                                problem=str(exc).replace("; nothing changed", "")))
            continue
        if key in e:
            if e[key].value == "":
                out.append(Item(profile, label, path, key, None, value, line=e[key].line,
                                problem="is a block here, not a single value"))
            else:
                out.append(Item(profile, label, path, key, voicecfg.parse_value(e[key].value), value, line=e[key].line))
            continue
        parent = key.rsplit(".", 1)[0]
        it = Item(profile, label, path, key, None, value)
        if parent in e and e[parent].value == "":
            kids = [x for k, x in e.items() if k.startswith(parent + ".") and k.count(".") == key.count(".")]
            it.insert_after = e[parent].line
            it.insert_indent = kids[0].indent if kids else e[parent].indent + 2
        elif key.startswith(ALIAS_KEY + ".") and parent not in e and ALIAS_KEY in e and e[ALIAS_KEY].value == "":
            # an alias this profile does not have yet: its first line writes the whole alias, the second rides along
            if not any(o.key.startswith(parent + ".") for o in out):
                name = parent.split(".", 1)[1]
                c = w.aliases[name]
                kids = [x for k, x in e.items() if k.startswith(ALIAS_KEY + ".") and k.count(".") == 1]
                leaves = [x for k, x in e.items() if k.startswith(ALIAS_KEY + ".") and k.count(".") == 2]
                ind = kids[0].indent if kids else e[ALIAS_KEY].indent + 2
                leaf = leaves[0].indent if leaves else ind + 2
                it.insert_after = e[ALIAS_KEY].line
                it.block = (f"{' ' * ind}{name}:\n{' ' * leaf}provider: {voicecfg.format_value(c.provider)}\n"
                            f"{' ' * leaf}model: {voicecfg.format_value(c.model)}\n")
        elif key.startswith(ALIAS_KEY + ".") and ALIAS_KEY not in e:
            it.problem = f"no `{ALIAS_KEY}:` block to put it in"
        else:
            it.problem = f"no `{parent}:` block to put it in"
        out.append(it)
    prov = next(i for i in out if i.key == "model.provider")
    base = voicecfg.parse_value(e["model.base_url"].value) if "model.base_url" in e else None
    if not prov.problem and prov.have != prov.want and base not in (None, ""):
        prov.problem = "model.base_url is set to a custom address; a change of service needs a hand check"
    return out


def collect(bp: Blueprint, profiles: Path = PROFILES, rules: Optional[dict] = None,
            throttled: Optional[dict[str, str]] = None, agents_cfg: Optional[dict] = None) -> Report:
    """Every managed setting: where it lives, what it is now, what models.toml (plus any throttle) says."""
    if rules is None:
        try:
            rules = D.load_rules(RULES)
        except (OSError, ValueError):
            rules = {}
    if agents_cfg is None:
        try:
            agents_cfg = A.load()
        except (OSError, ValueError):
            agents_cfg = None
    throttled = normalise(dict(throttled or {}), bp.providers())
    report = Report([], {}, {}, [], throttled)
    for prof, plan in bp.agents.items():
        label = f"{D.display_name(prof, agents_cfg, None)} ({prof})"
        report.labels[prof] = label
        if D.rules_for(rules, prof).get("model_locked"):
            report.locked.append(prof)
            continue
        w = effective(plan, set(throttled))
        report.wants[prof] = w
        report.items += _items(prof, label, Path(profiles) / prof / "config.yaml", w)
    return report


def drift(items: list[Item]) -> list[Item]:
    return [i for i in items if i.problem or not _same(i.have, i.want)]


# ---- writing -------------------------------------------------------------------------------------------------
def _new_text(old: str, items: list[Item], words: str, date: str) -> str:
    """The file with every drifted item fixed: scalar lines replaced (or inserted under their parent), then the
    backups list rewritten by acd_edit's own writer (an entry that stays keeps its lines; comments stay)."""
    lines = old.splitlines(keepends=True)
    e = voicecfg.scan(old)
    inserts: list[tuple[int, int, str]] = []
    listed = None
    for n, i in enumerate(items):
        if i.key == LIST_KEY:
            listed = i
        elif i.key in e:
            x = e[i.key]
            lines[x.line] = x.head + voicecfg.format_value(i.want) + x.tail
        elif i.insert_after is not None:
            inserts.append((i.insert_after, n, i.block or " " * i.insert_indent
                            + f"{i.key.rsplit('.', 1)[1]}: {voicecfg.format_value(i.want)}\n"))
        # (an item with neither is the second line of a new alias: written by its first line's block)
    for after, _, text in sorted(inserts, reverse=True):
        lines.insert(after + 1, text)
    new = "".join(lines)
    if listed is not None:
        new = E.rewrite_backups(new, [tuple(p) for p in listed.want], date, words)
    return new


def note_words(throttled: dict[str, str]) -> str:
    return NOTE_WORDS[:-1] + (f"; throttled: {', '.join(sorted(throttled))})" if throttled else ")")


def plan(report: Report, now: Optional[_dt.datetime] = None) -> dict[Path, tuple[str, str]]:
    """path -> (old text, new text) for every file that drifts (problems left out)."""
    now = now or _dt.datetime.now()
    by_file: dict[Path, list[Item]] = {}
    for i in drift(report.items):
        if not i.problem:
            by_file.setdefault(i.path, []).append(i)
    out = {}
    for path, its in by_file.items():
        old = path.read_text(encoding="utf-8")
        out[path] = (old, _new_text(old, its, note_words(report.throttled), f"{now:%Y-%m-%d}"))
    return out


def default_loader() -> Optional[Loader]:
    """Hermes' own YAML loader (hermes_yaml in ~/.hermes/hermes-agent), when Hermes is on this machine."""
    return E.default_loader()


def _read_back(path: Path, items: list[Item], loader: Optional[Loader]) -> list[str]:
    """Re-read the written file with Hermes' own loader and by lines; [] = every managed value landed."""
    bad = []
    if loader is not None:
        try:
            data = loader(path)
        except Exception as exc:                        # noqa: BLE001  any doubt at all = put it back
            return [f"Hermes cannot read it ({str(exc)[:160]})"]
        for i in items:
            got = _pairs(data.get(LIST_KEY) if isinstance(data, dict) else None) if i.key == LIST_KEY \
                else voicecfg.dig(data, i.key)
            if not _same(got, i.want):
                bad.append(f"Hermes reads {i.key} as {got!r}, wanted {i.want!r}")
    text = path.read_text(encoding="utf-8")
    e = voicecfg.scan(text)
    for i in items:
        if i.key == LIST_KEY:
            try:
                got = [(x.provider, x.model) for x in E.read_block(text).items]
            except E.EditError:
                got = None
        else:
            got = voicecfg.parse_value(e[i.key].value) if i.key in e else None
        if not _same(got, i.want):
            bad.append(f"{i.key} did not land")
    return bad


def dangers(report: Report) -> list[str]:
    """Every agent's unsafe state in words ("Kylie (assistant): no live model for picture reading ..."): sync refuses
    to write while there is any, unless forced."""
    return [f"{report.labels[p]}: {d}" for p, w in report.wants.items() for d in w.dangers]


REFUSED = "REFUSED, nothing written"


def apply(report: Report, backup_dir: Optional[Path] = None, loader: Optional[Loader] = None,
          now: Optional[_dt.datetime] = None, force: bool = False) -> tuple[list[str], list[str]]:
    """Back up then write every file that drifts. Returns (done, errors). A file Hermes cannot read as it stands is
    left alone; a file that does not read back right is put back exactly as it was at once. Nothing at all is written
    while a split agent would be left with no live main model, helpers or picture reading, or no backup (force=True,
    the command line's --force, overrides)."""
    unsafe = dangers(report)
    if unsafe and not force:
        return [], [f"{REFUSED}: {d}" for d in unsafe]
    now = now or _dt.datetime.now()
    backup_dir = Path(backup_dir or BACKUPS / f"{now:%Y-%m-%d}-modelcfg")
    done: list[str] = []
    errors: list[str] = []
    wanted: dict[Path, list[Item]] = {}
    for i in drift(report.items):
        if i.problem:
            errors.append(f"{i.label} {i.key}: {i.problem}")
        else:
            wanted.setdefault(i.path, []).append(i)
    for path, (old, new) in plan(report, now).items():
        its = wanted[path]
        try:
            E.readable(path, loader)                    # Hermes must be able to read it as it stands
        except E.EditError as exc:
            errors.append(f"{path}: left alone, {exc}")
            continue
        if path.read_text(encoding="utf-8") != old:
            errors.append(f"{path}: changed while syncing, left alone (run sync again)")
            continue
        backup_dir.mkdir(parents=True, exist_ok=True)
        bak = backup_dir / f"{path.parent.name}-config.yaml"
        if bak.exists():
            bak = bak.with_name(f"{path.parent.name}-config.{now:%H%M%S}.yaml")
            n = 1
            while bak.exists():
                n += 1
                bak = bak.with_name(f"{path.parent.name}-config.{now:%H%M%S}.{n}.yaml")
        shutil.copy2(path.resolve(), bak)
        if path.read_text(encoding="utf-8") != old:     # once more, between the backup and the write
            errors.append(f"{path}: changed while syncing, left alone (run sync again)")
            continue
        try:
            voicecfg._atomic_write(path, new)
        except OSError as exc:
            errors.append(f"{path}: could not be written ({exc.strerror or exc})")
            continue
        bad = _read_back(path, its, loader)
        if bad:
            try:
                voicecfg._atomic_write(path, old)
            except OSError as exc:
                errors.append(f"{path}: did NOT read back right ({'; '.join(bad)}) and could NOT be put back "
                              f"({exc.strerror or exc}). Copy the backup over it by hand: {bak}")
                continue
            errors.append(f"{path}: put back from the backup, the written file did not read back right: "
                          f"{'; '.join(bad)}")
            continue
        done.append(f"{path}  (backup: {bak})")
    return done, errors


# ---- the desk: what it shows, and its mark-out / mark-back control (acd.py, key o) ------------------------------
SERVICE_ORDER = ("anthropic", D.AGY, "openai-codex", "nvidia")      # the order the desk offers services in


def word_words(word: str) -> str:
    """A mark word in plain words: "Antigravity", "every Claude model", "Claude on Antigravity"."""
    family_name = {"claude": "Claude", "gemini": "Gemini", "gpt": "GPT", "nemotron": "Nemotron"}
    if ":" in word:
        prov, fam = word.split(":", 1)
        return f"{family_name.get(fam, fam)} on {D.service_name(prov, short=True)}"
    if word in FAMILIES:
        return f"every {family_name[word]} model (on any service)"
    return D.service_name(word)


@dataclass(frozen=True)
class AgentFallback:
    """One agent's fallback as the desk shows it. Read from models.toml and the marks only: no profile is read."""
    profile: str
    mode: str                                   # linear / split
    kind: str                                   # "Linear fallback" / "Split fallback"
    state: str                                  # Want.state, in words
    main: str
    backups: str
    helpers: str = ""
    vision: str = ""
    notes: tuple = ()
    hits: tuple = ()                            # marks that move something for this agent right now
    stranded: tuple = ()                        # "helpers" / "picture reading" with no live model left
    dangers: tuple = ()                         # why this state must not be written (Want.dangers)
    locked: bool = False                        # listed here but model_locked in acd_rules.toml: never written

    @property
    def short(self) -> str:
        return MODE_SHORT[self.mode]


@dataclass(frozen=True)
class DeskView:
    agents: dict                                # profile -> AgentFallback
    throttled: dict                             # word -> since: the marks, as recorded
    services: tuple = ()                        # (word, words): what the desk offers to mark out or back
    error: str = ""                             # models.toml could not be read: said, nothing else shown


def desk_view(models: Optional[Path] = None, rules_path: Path = RULES, throttle_file: Optional[Path] = None,
              rules: Optional[dict] = None) -> DeskView:
    """Each agent's fallback type and what it runs on under today's marks. Read-only; never reads a profile."""
    throttle_file = Path(throttle_file or THROTTLE_FILE)
    marks = read_throttled(throttle_file)
    try:
        bp = load(models)
    except (OSError, BlueprintError) as exc:
        return DeskView({}, marks, (), f"models.toml could not be read ({str(exc)[:160]})")
    if rules is None:
        try:
            rules = D.load_rules(rules_path)
        except (OSError, ValueError):
            rules = {}
    known, good, bad = bp.providers(), {}, []
    for word, since in marks.items():
        try:
            good.setdefault(canon(word, known), since)
        except BlueprintError:
            bad.append(word)
    marks = good
    out = {}
    for prof, one in bp.agents.items():
        w = effective(one, set(marks))
        out[prof] = AgentFallback(
            prof, one.mode, w.kind, w.state, w.main.words() + (f", {w.effort} effort" if w.effort else ""),
            E.pairs_words([c.pair() for c in w.fallback]), w.delegation.words() if w.delegation else "",
            w.vision.words() if w.vision else "", tuple(w.notes), tuple(w.hits), tuple(w.stranded),
            tuple(w.dangers),
            bool(D.rules_for(rules, prof).get("model_locked")))
    provs = bp.providers()
    order = [p for p in SERVICE_ORDER if p in provs] + sorted(provs - set(SERVICE_ORDER))
    return DeskView(out, marks, tuple((p, word_words(p)) for p in order),
                    f"the marks file names something models.toml does not know ({', '.join(bad)}); it is left out"
                    if bad else "")


@dataclass
class MarkPlan:
    """What marking one service (or model family) out or back would do. Made by preview_mark: nothing written."""
    word: str
    out: bool                                   # True = mark out, False = mark back
    before: dict                                # the marks now
    after: dict                                 # the marks after
    at: _dt.datetime                            # when the preview was made (apply writes the same texts)
    report: Report                              # every managed setting under `after`
    before_report: Report                       # ... and under `before`
    changes: dict                               # path -> (old, new): what apply would write
    problems: list                              # settings that cannot be synced, in words
    lines: list                                 # per agent, in plain words: what moves
    already: list                               # settings that differ from models.toml already, before this mark
    dangers: list = field(default_factory=list)     # why apply would refuse (dangers(report))

    @property
    def verb(self) -> str:
        return "out" if self.out else "back"

    @property
    def words(self) -> str:
        return word_words(self.word)

    @property
    def nothing(self) -> bool:
        return self.before == self.after and not self.changes

    def diff(self) -> list[str]:
        out: list[str] = []
        for path, (old, new) in self.changes.items():
            out.append(f"{path.parent.name}/config.yaml:")
            out += ["  " + ln for ln in E.diff_lines(old, new)]
        return out


def _moves(label: str, b: Want, a: Want) -> list[str]:
    moved = []
    if b.main != a.main:
        moved.append(f"main model {b.main.words()} -> {a.main.words()}")
    if b.fallback != a.fallback:
        moved.append(f"backups {E.pairs_words([c.pair() for c in b.fallback])} -> "
                     f"{E.pairs_words([c.pair() for c in a.fallback])}")
    if b.delegation != a.delegation and b.delegation and a.delegation:
        moved.append(f"helpers {b.delegation.words()} -> {a.delegation.words()}")
    if b.vision != a.vision and b.vision and a.vision:
        moved.append(f"picture reading {b.vision.words()} -> {a.vision.words()}")
    return [f"{label}: " + "; ".join(moved)] if moved else []


def preview_mark(word: str, out: bool, *, models: Optional[Path] = None, profiles: Path = PROFILES,
                 rules_path: Path = RULES, throttle_file: Optional[Path] = None, now: Optional[_dt.datetime] = None,
                 agents_cfg: Optional[dict] = None) -> MarkPlan:
    """The dry run of marking `word` out (or back): what each agent would run on, and every line that would change.
    Reads models.toml, the marks and the profiles; writes nothing. Raises BlueprintError for a word or a
    models.toml it cannot use."""
    throttle_file = Path(throttle_file or THROTTLE_FILE)
    now = now or _dt.datetime.now()
    bp = load(models)
    w = canon(word, bp.providers())
    try:
        rules = D.load_rules(rules_path)
    except (OSError, ValueError) as exc:
        raise BlueprintError(f"the talk rules ({rules_path}) cannot be read for model_locked: {exc}") from exc
    before = normalise(read_throttled(throttle_file), bp.providers())
    after = dict(before)
    if out:
        after.setdefault(w, now.isoformat(timespec="seconds"))
    else:
        after.pop(w, None)
    rep_before = collect(bp, profiles, rules, before, agents_cfg)
    rep = collect(bp, profiles, rules, after, agents_cfg)
    lines: list[str] = []
    for prof, a in rep.wants.items():
        lines += _moves(rep.labels[prof], rep_before.wants[prof], a)
    linear = [rep.labels[p].split(" (")[0] for p, a in rep.wants.items() if a.mode == "linear"]
    if linear:
        lines.append(f"{', '.join(linear)}: {MODE_WORDS['linear']}, nothing moves (a fixed order; Hermes itself "
                     "steps past a rung that fails)")
    return MarkPlan(w, out, before, after, now, rep, rep_before, plan(rep, now),
                    [describe(i).strip() for i in drift(rep.items) if i.problem], lines,
                    [describe(i).strip() for i in drift(rep_before.items)], dangers(rep))


@dataclass
class MarkResult:
    ok: bool
    said: list                                  # plain lines: what was done, or why nothing was
    done: list = field(default_factory=list)    # files written, each with its backup
    errors: list = field(default_factory=list)
    recorded: bool = False                      # the marks file now says `after`
    written: list = field(default_factory=list)     # profiles whose settings file was written and read back


def apply_mark(mp: MarkPlan, *, models: Optional[Path] = None, profiles: Path = PROFILES, rules_path: Path = RULES,
               throttle_file: Optional[Path] = None, backup_dir: Optional[Path] = None,
               loader: Optional[Loader] = None, agents_cfg: Optional[dict] = None) -> MarkResult:
    """Do what the dry run showed, and nothing else: record the mark, then write the profiles through apply() (backup
    first, atomic write, read back with Hermes' own parser, put back if anything did not land). Refuses if the marks
    or any settings file changed since the dry run. If not a single file could be written, the mark is put back too,
    so the marks never say something the profiles do not."""
    throttle_file = Path(throttle_file or THROTTLE_FILE)
    said = [f"{mp.words} marked {mp.verb}."]
    try:
        bp = load(models)
        rules = D.load_rules(rules_path)
        marks = normalise(read_throttled(throttle_file), bp.providers())
    except (OSError, ValueError) as exc:                # BlueprintError is a ValueError
        return MarkResult(False, [f"Nothing written: {exc}"])
    if marks != mp.before:
        return MarkResult(False, ["Nothing written: the marks changed since the dry run "
                                  f"(now: {throttled_words(marks)}). Look again."])
    rep = collect(bp, profiles, rules, mp.after, agents_cfg)
    unsafe = dangers(rep)
    if unsafe:                                          # the desk has no force: it only ever shows these
        return MarkResult(False, [f"{REFUSED}: {d}" for d in unsafe])
    fresh = plan(rep, mp.at)
    if {p: n for p, (_, n) in fresh.items()} != {p: n for p, (_, n) in mp.changes.items()}:
        return MarkResult(False, ["Nothing written: a settings file or models.toml changed since the dry run. "
                                  "Look again."])
    recorded = False
    if mp.after != mp.before:
        write_throttled(throttle_file, mp.after)
        recorded = True
        said.append(f"Recorded in {throttle_file}: {throttled_words(mp.after)} marked out.")
    done, errors = apply(rep, backup_dir, loader, mp.at)
    if errors and not done and recorded:
        write_throttled(throttle_file, mp.before)
        recorded = False
        said = [f"{mp.words} was NOT marked {mp.verb}: no settings file could be written, so the mark was put back "
                "as well."]
    written = sorted({Path(d.split("  (backup:")[0]).parent.name for d in done})
    if done:
        said.append(NEEDS)
    elif not errors:
        said.append("No settings file needed a change.")
    return MarkResult(not errors, said, done, errors, recorded, written)


def watcher_entries(mp: MarkPlan, written: list, who: str, now: Optional[_dt.datetime] = None) -> list[dict]:
    """The desk's own watcher (acd_watch) expects each model and backup to stay as the desk last saved it. After the
    desk writes a mark through modelcfg, these "accept" lines (the watcher's own kind, never undone by u) tell it the
    new values are the desk's, so it neither paints them red nor puts the old ones back."""
    return accept_entries(mp.report, written, who, f"(Agent Control Desk: {mp.words} marked {mp.verb}, through "
                                                   "modelcfg)", now)


def accept_entries(report: Report, written: list, who: str, why: str,
                   now: Optional[_dt.datetime] = None) -> list[dict]:
    """The watcher's "accept" lines for every model, effort and backup that a write of `report` changed in the
    profiles `written` (a mark from the desk, or `sync --apply` on the command line)."""
    now = now or _dt.datetime.now()
    out = []
    for prof in written:
        items = {i.key: i for i in report.items if i.profile == prof}
        label = report.labels.get(prof, prof)

        def add(key: str, before: Any, after: Any, what: str) -> None:
            out.append({"id": f"{now:%Y%m%d-%H%M%S}-{prof}-modelcfg-{len(out)}", "ts": now.timestamp(), "who": who,
                        "kind": "accept", "profile": prof, "key": key, "what": f"{label}: {what} {why}",
                        "before": before, "after": after, "ok": True})
        m = items.get("model.default")
        if m is not None and not _same(m.have, m.want):
            add("model", m.have, m.want, f"language model is {m.want}")
        e = items.get("agent.reasoning_effort")
        if e is not None and not _same(e.have, e.want):
            add("effort", e.have, e.want, f"thinking effort is {e.want}")
        lst = items.get(LIST_KEY)
        if lst is not None and not _same(lst.have, lst.want):
            have = [tuple(p) for p in lst.have or ()]
            want = [tuple(p) for p in lst.want]
            for p in have:
                if p not in want:
                    add(f"backup|{p[0]}|{p[1]}", True, False, f"backup {E.pair_words(p)} is off")
            for p in want:
                if p not in have:
                    add(f"backup|{p[0]}|{p[1]}", False, True, f"backup {E.pair_words(p)} is on")
    return out


# ---- the command ---------------------------------------------------------------------------------------------
def _show(key: str, v: Any) -> str:
    if key == LIST_KEY:
        return "missing" if v is None else E.pairs_words(list(v))
    return "missing" if v is None else repr(v)


def describe(i: Item) -> str:
    if i.problem:
        return f"  {i.label}  {i.key}: {i.problem}"
    where = f"line {i.line + 1}" if i.line is not None else "not set"
    return f"  {i.label}  {i.key} ({where}): is {_show(i.key, i.have)}, models.toml says {_show(i.key, i.want)}"


def throttled_words(throttled: dict[str, str]) -> str:
    if not throttled:
        return "nothing"
    return ", ".join(f"{w} (since {s})" if s else w for w, s in sorted(throttled.items()))


def status_lines(report: Report) -> list[str]:
    out = [f"Marked out (throttled) now: {throttled_words(report.throttled)}"]
    for prof, w in report.wants.items():
        out.append(f"{report.labels[prof]}: {w.state}")
        out.append(f"    main      {w.main.words()}" + (f", {w.effort} effort" if w.effort else ""))
        out.append(f"    backups   {E.pairs_words([c.pair() for c in w.fallback])}")
        if w.delegation:
            out.append(f"    helpers   {w.delegation.words()}")
        if w.vision:
            out.append(f"    vision    {w.vision.words()}")
        if w.aliases:
            groups: dict[Choice, list[str]] = {}
            for name, c in w.aliases.items():
                groups.setdefault(c, []).append(name)
            out.append("    aliases   " + "; ".join(f"{', '.join(n)}: {c.words()}" for c, n in groups.items()))
        out += [f"    note      {n}" for n in w.notes]
    for prof in report.locked:
        out.append(f"{report.labels[prof]}: model locked in acd_rules.toml, never changed by modelcfg")
    return out


def _mode_notes(report: Report) -> None:
    for prof, w in report.wants.items():
        if w.hits:
            print(f"{report.labels[prof]}: {w.state}")
            for n in w.notes:
                print(f"    {n}")
    for prof in report.locked:
        print(f"  {report.labels[prof]}: model locked in acd_rules.toml, left alone")


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m modelcfg",
                                 description="Keep every Hermes agent's model and backups in step with models.toml.")
    ap.add_argument("command", choices=("check", "sync", "status", "throttle", "unthrottle"))
    ap.add_argument("words", nargs="*", help="throttle / unthrottle: services or model families (claude, anthropic, "
                                             "antigravity:claude, ...)")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="sync: print the line changes only (default)")
    mode.add_argument("--apply", action="store_true", help="sync (or throttle / unthrottle): back up, then write")
    ap.add_argument("--throttle", action="append", default=[], metavar="WORD",
                    help="check / sync / status: treat WORD as throttled for this run only (nothing recorded)")
    ap.add_argument("--models", type=Path, default=None, help="models.toml to use (default: the repo's)")
    ap.add_argument("--profiles", type=Path, default=PROFILES, help="Hermes profiles folder")
    ap.add_argument("--rules", type=Path, default=RULES, help="acd_rules.toml (for model_locked)")
    ap.add_argument("--throttle-file", type=Path, default=THROTTLE_FILE, help="where throttle flags are recorded")
    ap.add_argument("--backup-dir", type=Path, default=None, help="sync --apply: where backups go")
    ap.add_argument("--force", action="store_true",
                    help="sync --apply / throttle --apply: write even when a split agent would be left with no live "
                         "main model, helpers or picture reading, or no backup (refused without it)")
    args = ap.parse_args(argv)

    words: list[str] = []
    try:
        bp = load(args.models)
        known = bp.providers()
        state = normalise(read_throttled(args.throttle_file), known)
        if args.command in ("throttle", "unthrottle"):
            if not args.words:
                print(f"Say what is {'throttled' if args.command == 'throttle' else 'back'}, e.g. "
                      f"`python -m modelcfg {args.command} claude`.")
                return 2
            words = [canon(w, known) for w in args.words]
        elif args.words:
            print(f"`{args.command}` takes no words (did you mean --throttle {args.words[0]}?)")
            return 2
        extra = {canon(w, known): "this run only" for w in args.throttle}
    except BlueprintError as exc:
        print(f"ERROR {exc}")
        return 2
    try:
        rules = D.load_rules(args.rules)
    except (OSError, ValueError) as exc:
        print(f"ERROR cannot read the talk rules ({args.rules}) for model_locked: {exc}")
        return 2

    if args.command in ("throttle", "unthrottle"):
        now = _dt.datetime.now().isoformat(timespec="seconds")
        new_state = dict(state)
        for w in words:
            if args.command == "throttle":
                new_state.setdefault(w, now)
            else:
                new_state.pop(w, None)
        if args.apply and not args.force:
            unsafe = dangers(collect(bp, args.profiles, rules, {**new_state, **extra}))
            if unsafe:
                for d in unsafe:
                    print(f"{REFUSED}: {d}")
                print("Nothing recorded and no settings file written. --force overrides.")
                return 1
        state = new_state
        write_throttled(args.throttle_file, state)
        print(f"Recorded in {args.throttle_file}: " + (", ".join(sorted(state)) + " throttled (marked out)."
                                                        if state else "nothing is throttled."))
        args.command = "sync"                           # then show (or, with --apply, make) what follows from it

    throttled = {**state, **extra}
    report = collect(bp, args.profiles, rules, throttled)
    files = sorted({str(i.path) for i in report.items})
    off = drift(report.items)
    unsafe = dangers(report)

    def loud() -> None:
        for d in unsafe:
            print(f"DANGER {d}")
        if unsafe:
            print("sync --apply refuses to write this (--force overrides).")

    if args.command == "status":
        print("\n".join(status_lines(report)))
        loud()
        return 0

    if args.command == "check":
        if not off:
            print(f"No drift: {len(report.items)} model settings in {len(files)} files match models.toml"
                  + (f" (throttled: {', '.join(sorted(throttled))})." if throttled else "."))
            _mode_notes(report)
            loud()
            return 1 if unsafe else 0
        print("Differences between models.toml and the live settings:")
        for i in off:
            print(describe(i))
        _mode_notes(report)
        loud()
        print(f"{len(off)} differences. `python -m modelcfg sync --dry-run` shows the fix.")
        return 1

    problems = [i for i in off if i.problem]
    if not args.apply:
        changes = plan(report)
        _mode_notes(report)
        loud()
        if not changes and not problems:
            print(f"No changes: {len(report.items)} model settings in {len(files)} files already match models.toml.")
            return 1 if unsafe else 0
        for path, (old, new) in changes.items():
            sys.stdout.writelines(difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                                       str(path), f"{path} (after sync)", n=1))
        for i in problems:
            print("cannot sync:" + describe(i))
        print(f"{len(changes)} files would change. Run `python -m modelcfg sync --apply` to write them (backups first).")
        return 0 if not problems and not unsafe else 1
    _mode_notes(report)
    done, errors = apply(report, args.backup_dir, default_loader(), force=args.force)
    for d in done:
        print(f"wrote {d}")
    for e in errors:
        print(f"ERROR {e}")
    if not done and not errors:
        print("No changes: everything already matches models.toml.")
    if done:
        # tell the desk's watcher (acd_watch) that these values are the desk's now, as a mark from the desk does;
        # otherwise it paints every changed backup red and offers to put the old one back
        written = sorted({Path(d.split("  (backup:")[0]).parent.name for d in done})
        edit = E.EditPaths.default()
        entries = accept_entries(report, written, f"{E.WHO} (modelcfg sync)", "(models.toml, `modelcfg sync --apply`)")
        for entry in entries:
            E._append_history(edit, entry)
        if entries:
            print(f"Recorded in the desk's history ({edit.history}) so its watcher expects the new values.")
        else:                                           # e.g. only model_aliases changed: the watcher does not follow
            print("Nothing the desk's watcher follows (model, effort, backups) changed, so its history is left "
                  "as it is.")
        print(NEEDS)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
