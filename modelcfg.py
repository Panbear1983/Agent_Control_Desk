"""modelcfg: keep every Hermes agent's language model and backups in step with models.toml.

    .venv/bin/python -m modelcfg check                  # what differs (read-only); exit 1 on drift
    .venv/bin/python -m modelcfg sync --dry-run         # the exact line changes, nothing written
    .venv/bin/python -m modelcfg sync --apply           # back up, write, re-read with Hermes' own parser
    .venv/bin/python -m modelcfg status                 # each agent's mode and what it runs on
    .venv/bin/python -m modelcfg throttle claude        # record a throttled service / model family
    .venv/bin/python -m modelcfg unthrottle claude      # ...and that it is back (add --apply to sync at once)
    check / sync --throttle WORD                        # the same for this one run, nothing recorded

Two modes (models.toml explains every key):
  ladder   the standard tier-based fallback ladder: main model (rung 1), then Antigravity Claude (2a), Antigravity
           Gemini (2b), ChatGPT / Codex (3), NVIDIA Nemotron (4). Fixed: a throttle flag changes nothing.
  dynamic  Kylie's Brain-vs-Hands split: the main model talks, delegation (helpers) and auxiliary.vision run on their
           own models. When a service or model family is flagged throttled, the agent falls back to the ladder and
           main, fallback_providers, delegation and vision all move away from what is throttled.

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

MODES = ("ladder", "dynamic")
RUNGS = D.LADDER_KEYS                                   # ag_claude, ag_gemini, codex, nvidia (the standard order)
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")    # Hermes' VALID_REASONING_EFFORTS
FAMILIES = ("claude", "gemini", "gpt", "nemotron")
ALIASES = {"antigravity": D.AGY, "agy": D.AGY, "codex": "openai-codex", "chatgpt": "openai-codex",
           "openai": "openai-codex", "claude-sub": "anthropic"}
AGENT_KEYS = {"mode", "model", "effort", "order", "delegation", "vision", "delegation_spares", "vision_spares",
              "note", *RUNGS}
LIST_KEY = "fallback_providers"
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


@dataclass
class Blueprint:
    ladder: dict[str, Choice]
    agents: dict[str, Plan]

    def providers(self) -> set[str]:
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


def parse(data: dict) -> Blueprint:
    lad = data.get("ladder")
    if not isinstance(lad, dict):
        raise BlueprintError("models.toml has no [ladder] table")
    if set(lad) != set(RUNGS):
        raise BlueprintError(f"models.toml [ladder] must name exactly the rungs {', '.join(RUNGS)}")
    base = {k: _rung_choice(_choice(lad[k], f"[ladder] {k}"), k, f"[ladder] {k}") for k in RUNGS}
    plans: dict[str, Plan] = {}
    for prof, a in (data.get("agents") or {}).items():
        where = f"[agents.{prof}]"
        if not isinstance(a, dict):
            raise BlueprintError(f"models.toml {where} is not a table")
        if set(a) - AGENT_KEYS:
            raise BlueprintError(f"models.toml {where}: unknown key(s) {', '.join(sorted(set(a) - AGENT_KEYS))}")
        mode = a.get("mode", "ladder")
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
        if mode == "dynamic" and (deleg is None or vision is None):
            raise BlueprintError(f"models.toml {where}: a dynamic agent needs both delegation and vision (its Hands)")

        def spares(key: str, default: list[Choice]) -> list[Choice]:
            if key not in a:
                return default
            if not isinstance(a[key], list):
                raise BlueprintError(f"models.toml {where}: {key} must be a list")
            return [_choice(v, f"{where} {key}[{n}]") for n, v in enumerate(a[key])]

        plans[prof] = Plan(prof, mode, main, effort, ladder, deleg, vision,
                           spares("delegation_spares", [c for _, c in ladder]),
                           spares("vision_spares", [c for k, c in ladder if k != "nvidia"]))
    return Blueprint(base, plans)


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

    @property
    def state(self) -> str:
        if self.mode == "ladder":
            return "fixed ladder"
        return f"throttled ({', '.join(self.hits)})" if self.hits else "normal (Brain and Hands split)"


def effective(plan: Plan, throttled: set[str]) -> Want:
    """What the agent should run on, given what is throttled. A ladder agent is always its blueprint."""
    rungs = [c for _, c in plan.ladder]
    if plan.mode == "ladder" or not throttled:
        return Want(plan.profile, plan.mode, plan.main, plan.effort, [c for c in rungs if c != plan.main],
                    plan.delegation, plan.vision)
    hits: list[str] = []
    notes: list[str] = []

    def note_hit(c: Choice) -> None:
        w = hit(c, throttled)
        if w and w not in hits:
            hits.append(w)

    main = plan.main
    if hit(main, throttled):
        note_hit(main)
        free = [c for c in rungs if not hit(c, throttled)]
        if free:
            main = free[0]
            notes.append(f"main model: {plan.main.words()} is throttled, so {main.words()} (the ladder's first free rung)")
        else:
            notes.append(f"main model: every rung is throttled, so {plan.main.words()} stays")
    fallback = []
    for c in rungs:
        if hit(c, throttled):
            note_hit(c)
            notes.append(f"backup {c.words()} left out (throttled)")
        elif c != main:
            fallback.append(c)

    def reroute(c: Optional[Choice], spares: list[Choice], what: str) -> Optional[Choice]:
        if c is None or not hit(c, throttled):
            return c
        note_hit(c)
        free = [s for s in spares if not hit(s, throttled)]
        if not free:
            notes.append(f"{what}: {c.words()} is throttled and every spare is too, so it stays")
            return c
        notes.append(f"{what}: {c.words()} is throttled, so {free[0].words()}")
        return free[0]

    deleg = reroute(plan.delegation, plan.delegation_spares, "helpers (delegation)")
    vision = reroute(plan.vision, plan.vision_spares, "picture reading (auxiliary.vision)")
    return Want(plan.profile, plan.mode, main, plan.effort, fallback, deleg, vision, hits, notes)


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
    throttled = dict(throttled or {})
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
            inserts.append((i.insert_after, n, " " * i.insert_indent
                            + f"{i.key.rsplit('.', 1)[1]}: {voicecfg.format_value(i.want)}\n"))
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


def apply(report: Report, backup_dir: Optional[Path] = None, loader: Optional[Loader] = None,
          now: Optional[_dt.datetime] = None) -> tuple[list[str], list[str]]:
    """Back up then write every file that drifts. Returns (done, errors). A file Hermes cannot read as it stands is
    left alone; a file that does not read back right is put back exactly as it was at once."""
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
        try:
            voicecfg._atomic_write(path, new)
        except OSError as exc:
            errors.append(f"{path}: could not be written ({exc.strerror or exc})")
            continue
        bad = _read_back(path, its, loader)
        if bad:
            voicecfg._atomic_write(path, old)
            errors.append(f"{path}: put back from the backup, the written file did not read back right: "
                          f"{'; '.join(bad)}")
            continue
        done.append(f"{path}  (backup: {bak})")
    return done, errors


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


def status_lines(report: Report) -> list[str]:
    out = []
    if report.throttled:
        out.append("Throttled now: " + ", ".join(f"{w} (since {s})" if s else w
                                                  for w, s in sorted(report.throttled.items())))
    else:
        out.append("Throttled now: nothing")
    for prof, w in report.wants.items():
        out.append(f"{report.labels[prof]}: {w.state}")
        out.append(f"    main      {w.main.words()}" + (f", {w.effort} effort" if w.effort else ""))
        out.append(f"    backups   {E.pairs_words([c.pair() for c in w.fallback])}")
        if w.delegation:
            out.append(f"    helpers   {w.delegation.words()}")
        if w.vision:
            out.append(f"    vision    {w.vision.words()}")
        out += [f"    note      {n}" for n in w.notes]
    for prof in report.locked:
        out.append(f"{report.labels[prof]}: model locked in acd_rules.toml, never changed by modelcfg")
    return out


def _mode_notes(report: Report) -> None:
    for prof, w in report.wants.items():
        if w.hits:
            print(f"{report.labels[prof]} is in {w.state} mode:")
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
    args = ap.parse_args(argv)

    words: list[str] = []
    try:
        bp = load(args.models)
        known = bp.providers()
        state = read_throttled(args.throttle_file)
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
        for w in words:
            if args.command == "throttle":
                state.setdefault(w, now)
            else:
                state.pop(w, None)
        write_throttled(args.throttle_file, state)
        print(f"Recorded in {args.throttle_file}: " + (", ".join(sorted(state)) + " throttled." if state
                                                        else "nothing is throttled."))
        args.command = "sync"                           # then show (or, with --apply, make) what follows from it

    throttled = {**state, **extra}
    report = collect(bp, args.profiles, rules, throttled)
    files = sorted({str(i.path) for i in report.items})
    off = drift(report.items)

    if args.command == "status":
        print("\n".join(status_lines(report)))
        return 0

    if args.command == "check":
        if not off:
            print(f"No drift: {len(report.items)} model settings in {len(files)} files match models.toml"
                  + (f" (throttled: {', '.join(sorted(throttled))})." if throttled else "."))
            _mode_notes(report)
            return 0
        print("Differences between models.toml and the live settings:")
        for i in off:
            print(describe(i))
        _mode_notes(report)
        print(f"{len(off)} differences. `python -m modelcfg sync --dry-run` shows the fix.")
        return 1

    problems = [i for i in off if i.problem]
    if not args.apply:
        changes = plan(report)
        _mode_notes(report)
        if not changes and not problems:
            print(f"No changes: {len(report.items)} model settings in {len(files)} files already match models.toml.")
            return 0
        for path, (old, new) in changes.items():
            sys.stdout.writelines(difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                                       str(path), f"{path} (after sync)", n=1))
        for i in problems:
            print("cannot sync:" + describe(i))
        print(f"{len(changes)} files would change. Run `python -m modelcfg sync --apply` to write them (backups first).")
        return 0 if not problems else 1
    _mode_notes(report)
    done, errors = apply(report, args.backup_dir, default_loader())
    for d in done:
        print(f"wrote {d}")
    for e in errors:
        print(f"ERROR {e}")
    if not done and not errors:
        print("No changes: everything already matches models.toml.")
    if done:
        print(NEEDS)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
