"""Staged-copy markers for constructs that Pandoc's reader would lose or misread.

* ``algorithm`` (and ``\\newfloat`` types): the caption and every ``\\If``/``\\For`` condition vanish in Pandoc. The
  float becomes ``l2wfloat-<name>`` with an ``l2wfloatcaption``; the pseudocode becomes one paragraph per line;
* ``sidewaystable``/``sidewaysfigure``: Pandoc drops the caption. They become an ordinary float in ``landscape``;
* ``wrapfigure``/``wraptable``/``SCfigure``/``SCtable``: likewise; they become an ordinary float (no text beside it);
* ``subequations``: replaced by a begin and an end marker, so the filter can letter the equations in between;
* ``\\textcolor``, ``{\\color..}`` and ``\\colorbox``: the colour is resolved to RGB (names, ``\\definecolor``, xcolor mixes);
* a ``\\caption`` in an environment where Pandoc drops it is an error (``L2W-E-CAP-001``), never a silent loss.

Every rewrite is made of small edits around the content, so other rewrites inside it are kept.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from latex2word.diagnostics import Severity
from latex2word.latex_scan import Command, iter_commands, read_group, read_optional, scan_environments, skip_ws, split_top_level
from latex2word.rewrite import Edit
from latex2word.source_graph import EdgeKind, Finding, SourceGraph, SourceLocation


@dataclass
class ConstructPlan:
    edits: list[Edit] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    floats: dict[str, dict[str, Any]] = field(default_factory=dict)  # filter config: float name -> title, within
    theorems: dict[str, dict[str, Any]] = field(default_factory=dict)  # environment -> title, counter, within


# Environments whose \caption reaches the document (as a figure, a table, a subfigure or one of the markers here).
CAPTION_ENVIRONMENTS = frozenset({
    "figure", "figure*", "table", "table*", "wrapfigure", "wraptable", "SCfigure", "SCtable", "SCfigure*", "SCtable*", "longtable", "xltabular", "subfigure", "subfigure*",
    "sidewaystable", "sidewaystable*", "sidewaysfigure", "sidewaysfigure*",
})
_DRAWINGS = ("tikzpicture", "circuitikz")
_SIDEWAYS = {"sidewaystable": "table", "sidewaystable*": "table", "sidewaysfigure": "figure", "sidewaysfigure*": "figure"}
_BESIDE_TEXT = {"wrapfigure": "figure", "wraptable": "table", "SCfigure": "figure", "SCfigure*": "figure", "SCtable": "table", "SCtable*": "table"}


def _edit(rel: str, start: int, end: int, text: str, kind: str, reason: str, subject: str) -> Edit:
    return Edit(rel, start, end, text, kind, reason, subject)


def _groups(masked: str, pos: int, count: int) -> list[tuple[int, int, int]]:
    """The next ``count`` consecutive ``{..}`` groups (fewer when missing)."""
    found: list[tuple[int, int, int]] = []
    for _ in range(count):
        group = read_group(masked, skip_ws(masked, pos))
        if group is None:
            break
        found.append(group)
        pos = group[2]
    return found


def _live_files(graph: SourceGraph) -> list[tuple[str, Any]]:
    return [(rel, graph.files[rel]) for rel in graph.tex_order if graph.files.get(rel) is not None]


# --------------------------------------------------------------------------- names and counters


def _levels(graph: SourceGraph) -> dict[str, int]:
    commands = {c.name for _, f in _live_files(graph) for c in iter_commands(f.masked)}
    units = ("chapter", "section", "subsection", "subsubsection")
    return {unit: level for level, unit in enumerate(units if "chapter" in commands else units[1:], start=1)}


def _definitions(graph: SourceGraph, plan: ConstructPlan) -> None:
    """Float names/counters and theorem environments declared by the document."""
    levels = _levels(graph)
    chapter = levels.get("chapter")
    plan.floats = {"listing": {"title": "Listing", "within": chapter}}
    used = {name for _, f in _live_files(graph) for name in re.findall(r"\\begin\s*\{([^{}]+)\}", f.masked)}
    if used & {"algorithm", "algorithm*"}:
        plan.floats["algorithm"] = {"title": "Algorithm", "within": None}
    for _, scanned in _live_files(graph):
        masked, text = scanned.masked, scanned.text
        for command in iter_commands(masked):
            pos = skip_ws(masked, command.end)
            if command.name == "usepackage":
                options = read_optional(masked, pos)
                group = read_group(masked, skip_ws(masked, options[2])) if options else None
                if group and "algorithm" in split_top_level(masked[group[0] : group[1]]) and "algorithm" in plan.floats:
                    for option in split_top_level(masked[options[0] : options[1]]):
                        if option in levels:
                            plan.floats["algorithm"]["within"] = levels[option]
            elif command.name == "newfloat":  # float package: \newfloat{type}{placement}{ext}[within]
                groups = _groups(masked, pos, 3)
                if len(groups) == 3:
                    name = masked[groups[0][0] : groups[0][1]].strip()
                    within = read_optional(masked, skip_ws(masked, groups[2][2]))
                    unit = masked[within[0] : within[1]].strip() if within else ""
                    if re.fullmatch(r"[A-Za-z]+", name):
                        plan.floats.setdefault(name, {"title": name, "within": levels.get(unit)})
            elif command.name == "newtheorem":
                _theorem(masked, text, command, levels, plan)
    for _, scanned in _live_files(graph):  # names given anywhere win over the defaults
        masked, text = scanned.masked, scanned.text
        for command in iter_commands(masked):
            if command.name == "floatname":
                groups = _groups(masked, command.end, 2)
                if len(groups) == 2:
                    name = masked[groups[0][0] : groups[0][1]].strip()
                    if name in plan.floats:
                        plan.floats[name]["title"] = " ".join(text[groups[1][0] : groups[1][1]].split())
            elif command.name in ("renewcommand", "def"):
                match = re.compile(r"\s*\{?\s*\\lstlistingname\s*\}?\s*").match(masked, command.end)
                group = read_group(masked, match.end()) if match else None
                if group is not None:
                    plan.floats["listing"]["title"] = " ".join(text[group[0] : group[1]].split())


def _theorem(masked: str, text: str, command: Command, levels: dict[str, int], plan: ConstructPlan) -> None:
    first = read_group(masked, skip_ws(masked, command.end))
    if first is None:
        return
    env = masked[first[0] : first[1]].strip()
    shared = read_optional(masked, skip_ws(masked, first[2]))
    title = read_group(masked, skip_ws(masked, shared[2] if shared else first[2]))
    if title is None:
        return
    entry: dict[str, Any] = {"title": " ".join(text[title[0] : title[1]].split()), "counter": env, "within": None}
    if command.starred:
        entry["counter"] = None
    elif shared is not None:
        parent = plan.theorems.get(masked[shared[0] : shared[1]].strip())
        if parent is not None:
            entry["counter"], entry["within"] = parent["counter"], parent["within"]
    else:
        within = read_optional(masked, skip_ws(masked, title[2]))
        if within is not None:
            entry["within"] = levels.get(masked[within[0] : within[1]].strip())
    if entry["counter"] is None:
        del entry["counter"]
    plan.theorems[env] = entry


# --------------------------------------------------------------------------- algorithms

# algpseudocode / algorithmic commands, lower-cased: (text before, text after the argument, arguments, indentation
# change before the line, change after it)
_LINES: dict[str, tuple[str, str, int, int, int]] = {
    "state": ("", "", 0, 0, 0), "statex": ("", "", 0, 0, 0), "print": ("\\textbf{print} ", "", 0, 0, 0),
    "return": ("\\textbf{return} ", "", 0, 0, 0),
    "require": ("\\textbf{Require:} ", "", 0, 0, 0), "ensure": ("\\textbf{Ensure:} ", "", 0, 0, 0),
    "if": ("\\textbf{if} ", " \\textbf{then}", 1, 0, 1), "elsif": ("\\textbf{else if} ", " \\textbf{then}", 1, -1, 1),
    "else": ("\\textbf{else}", "", 0, -1, 1), "endif": ("\\textbf{end if}", "", 0, -1, 0),
    "for": ("\\textbf{for} ", " \\textbf{do}", 1, 0, 1), "forall": ("\\textbf{for all} ", " \\textbf{do}", 1, 0, 1),
    "endfor": ("\\textbf{end for}", "", 0, -1, 0), "while": ("\\textbf{while} ", " \\textbf{do}", 1, 0, 1),
    "endwhile": ("\\textbf{end while}", "", 0, -1, 0), "repeat": ("\\textbf{repeat}", "", 0, 0, 1),
    "until": ("\\textbf{until} ", "", 1, -1, 0), "loop": ("\\textbf{loop}", "", 0, 0, 1),
    "endloop": ("\\textbf{end loop}", "", 0, -1, 0), "function": ("\\textbf{function} ", "", 2, 0, 1),
    "endfunction": ("\\textbf{end function}", "", 0, -1, 0), "procedure": ("\\textbf{procedure} ", "", 2, 0, 1),
    "endprocedure": ("\\textbf{end procedure}", "", 0, -1, 0),
}
_UNNUMBERED_LINES = frozenset({"statex", "require", "ensure"})
_INDENT = "~~~~"


def _spelling(name: str, uppercase: bool) -> str | None:
    """Lower-case key of an algorithm command: ``\\If`` (algpseudocode) or ``\\IF`` (algorithmic), never ``\\if``."""
    if name.isupper() if uppercase else (name[:1].isupper() and not name.isupper()):
        return name.lower()
    return None


def _plan_algorithmic(rel: str, masked: str, env: Any, plan: ConstructPlan) -> None:
    def add(start: int, end: int, text: str) -> None:
        plan.edits.append(_edit(rel, start, end, text, "algorithm", "pseudocode line written as text", "algorithmic"))

    pos = env.content_start
    optional = read_optional(masked, skip_ws(masked, pos))
    step = 0
    if optional is not None:
        digits = masked[optional[0] : optional[1]].strip()
        step, pos = int(digits) if digits.isdigit() else 0, optional[2]
    add(env.begin, pos, "\n\n")
    add(env.content_end, env.end, "\n\n")
    body = [c for c in iter_commands(masked[: env.content_end], pos)]
    uppercase = any(c.name in ("STATE", "IF", "FOR", "WHILE", "REQUIRE", "RETURN") for c in body)
    depth, line = 0, 0
    for command in body:
        key = _spelling(command.name, uppercase)
        if key is None:
            continue
        if key == "comment":
            add(command.start, command.end, " $\\triangleright$ ")
        elif key == "return" and not uppercase:  # algpseudocode writes it inside a \\State; algorithmic on its own line
            add(command.start, command.end, "\\textbf{return} ")
        elif key == "call":
            groups = _groups(masked, command.end, 2)
            if len(groups) == 2:
                add(command.start, groups[0][0], "\\textsc{")
                add(groups[1][0] - 1, groups[1][0], "(")
                add(groups[1][1], groups[1][2], ")")
        elif key in _LINES:
            before, after, arguments, pre, post = _LINES[key]
            groups = _groups(masked, command.end, arguments)
            if len(groups) != arguments:
                continue
            depth = max(0, depth + pre)
            number = ""
            if key not in _UNNUMBERED_LINES:
                line += 1
                if step and line % step == 0:
                    number = f"{line}:~"
            head = f"\n\n{number}{_INDENT * depth}{before}"
            if arguments == 0:
                optional = read_optional(masked, command.end) if key == "state" else None
                add(command.start, optional[2] if optional else command.end, head + ("{}" if not before else ""))
            elif arguments == 1:
                add(command.start, groups[0][0], head)
                add(groups[0][1], groups[0][2], after + " ")
            else:
                add(command.start, groups[0][0], head + "\\textsc{")
                add(groups[1][0] - 1, groups[1][0], "(")
                add(groups[1][1], groups[1][2], ")")
            depth += post


def _plan_floats(rel: str, scanned: Any, plan: ConstructPlan) -> None:
    masked = scanned.masked
    names = list(plan.floats)
    floats, _ = scan_environments(masked, [n for name in names for n in (name, f"{name}*")])
    algorithmic, _ = scan_environments(masked, ("algorithmic", "algorithmic*"))
    for env in algorithmic:
        _plan_algorithmic(rel, masked, env, plan)
    for env in floats:
        name = env.name.rstrip("*")
        inner = [c for c in iter_commands(masked[: env.content_end], env.content_start)]
        if name == "algorithm" and not any(env.begin < a.begin < env.end for a in algorithmic) and any(
            c.name in ("KwIn", "KwOut", "KwData", "KwResult", "eIf", "uIf", "lIf", "ForEach", "SetAlgoLined", ";") or c.name == "tcp"
            for c in inner
        ):
            plan.findings.append(Finding(
                "L2W-E-ALG-001", Severity.ERROR,
                "algorithm2e pseudocode is not supported: its conditions would be lost; write it with algpseudocode",
                SourceLocation(rel, scanned.lines.line(env.begin)),
            ))
            continue
        placement = read_optional(masked, skip_ws(masked, env.content_start))
        start = placement[2] if placement else env.content_start
        reason = f"{name} float marked for the filter (Pandoc drops its caption)"
        plan.edits.append(_edit(rel, env.begin, start, f"\\begin{{l2wfloat-{name}}}\n", "float", reason, name))
        plan.edits.append(_edit(rel, env.content_end, env.end, f"\n\\end{{l2wfloat-{name}}}", "float", reason, name))
        for command in inner:
            if command.name != "caption":
                continue
            short = read_optional(masked, skip_ws(masked, command.end))
            group = read_group(masked, skip_ws(masked, short[2] if short else command.end))
            if group is not None:
                plan.edits.append(_edit(rel, command.start, group[0], "\n\n\\begin{l2wfloatcaption}", "float", reason, name))
                plan.edits.append(_edit(rel, group[1], group[2], "\\end{l2wfloatcaption}\n\n", "float", reason, name))


# --------------------------------------------------------------------------- sideways floats, subequations, captions


def _plan_sideways(rel: str, masked: str, plan: ConstructPlan) -> None:
    for env in scan_environments(masked, tuple(_SIDEWAYS))[0]:
        plain = _SIDEWAYS[env.name]
        reason = f"{env.name} becomes a {plain} on a landscape page (Pandoc drops its caption)"
        plan.edits.append(_edit(rel, env.begin, env.content_start, f"\\begin{{landscape}}\n\\begin{{{plain}}}", "sideways", reason, env.name))
        plan.edits.append(_edit(rel, env.content_end, env.end, f"\\end{{{plain}}}\n\\end{{landscape}}", "sideways", reason, env.name))


def _plan_beside_text(rel: str, scanned: Any, plan: ConstructPlan) -> None:
    masked = scanned.masked
    for env in scan_environments(masked, tuple(_BESIDE_TEXT))[0]:
        plain = _BESIDE_TEXT[env.name]
        start = env.content_start
        for _ in range(2):  # wrapfig: [lines]{placement}[overhang]{width}; sidecap: [relwidth][placement]
            optional = read_optional(masked, skip_ws(masked, start))
            start = optional[2] if optional else start
            if env.name.startswith("wrap"):
                group = read_group(masked, skip_ws(masked, start))
                start = group[2] if group else start
        reason = f"{env.name} becomes a plain {plain} (Pandoc drops its caption)"
        plan.edits.append(_edit(rel, env.begin, start, f"\n\n\\begin{{{plain}}}", "beside-text", reason, env.name))
        plan.edits.append(_edit(rel, env.content_end, env.end, f"\\end{{{plain}}}\n\n", "beside-text", reason, env.name))
    for env in scan_environments(masked, ("subtable", "subtable*"))[0]:
        plan.findings.append(Finding(
            "L2W-E-CAP-001", Severity.ERROR,
            "subtable is not supported: its caption would be lost; use one table environment per table",
            SourceLocation(rel, scanned.lines.line(env.begin)),
        ))


def _plan_subequations(rel: str, masked: str, plan: ConstructPlan) -> None:
    for env in scan_environments(masked, ("subequations",))[0]:
        start, label = env.content_start, ""
        command = next(iter_commands(masked, skip_ws(masked, start)), None)
        if command is not None and command.name == "label" and command.start == skip_ws(masked, start):
            group = read_group(masked, skip_ws(masked, command.end))
            if group is not None:
                label, start = f"\\hypertarget{{{masked[group[0]:group[1]].strip()}}}{{}}", group[2]
        reason = "subequations marked for the filter, which numbers the equations inside a, b, ..."
        plan.edits.append(_edit(rel, env.begin, start, f"\n\n\\begin{{l2wsubeqbegin}}{label}\\end{{l2wsubeqbegin}}\n\n",
                                "subequations", reason, "subequations"))
        plan.edits.append(_edit(rel, env.content_end, env.end, "\n\n\\begin{l2wsubeqend}\\end{l2wsubeqend}\n\n",
                                "subequations", reason, "subequations"))


def _check_captions(rel: str, scanned: Any, plan: ConstructPlan, defined: set[str], graph: SourceGraph) -> None:
    """A live ``\\caption`` outside every environment that keeps it: Pandoc would drop the text without a trace.

    Environments the document defines are trusted (the reader expands them), and so is a file input by another one
    inside an environment.
    """
    masked = scanned.masked
    known = CAPTION_ENVIRONMENTS | defined | {n for name in plan.floats for n in (name, f"{name}*")}
    if rel != graph.main and any(
        e.target == rel and (source := graph.files.get(e.source)) is not None
        and source.masked[: e.offset].count("\\begin{") > source.masked[: e.offset].count("\\end{") + (e.source == graph.main)
        for e in graph.edges_of(EdgeKind.INPUT, EdgeKind.INCLUDE)
    ):
        return
    stack: list[str] = []
    for command in iter_commands(masked):
        if command.name in ("begin", "end"):
            group = read_group(masked, skip_ws(masked, command.end))
            name = masked[group[0] : group[1]].strip() if group else ""
            if command.name == "begin":
                stack.append(name)
            elif name in stack:
                while stack.pop() != name:
                    pass
        elif command.name == "caption" and set(stack) - {"document"} and not known & set(stack):
            if read_group(masked, skip_ws(masked, command.end)) is not None:
                plan.findings.append(Finding(
                    "L2W-E-CAP-001", Severity.ERROR,
                    f"\\caption inside environment {stack[-1]!r} is not supported: its text would be lost",
                    SourceLocation(rel, scanned.lines.line(command.start)),
                ))


# --------------------------------------------------------------------------- colours

_BASE_COLORS = {
    "black": "000000", "white": "FFFFFF", "red": "FF0000", "green": "00FF00", "blue": "0000FF", "cyan": "00FFFF",
    "magenta": "FF00FF", "yellow": "FFFF00", "gray": "808080", "grey": "808080", "darkgray": "404040",
    "lightgray": "BFBFBF", "brown": "BF8040", "lime": "BFFF00", "olive": "808000", "orange": "FF8000",
    "pink": "FFBFBF", "purple": "BF0040", "teal": "008080", "violet": "800080",
}
RGB = tuple[float, float, float]


def _rgb(hex_text: str) -> RGB:
    return tuple(int(hex_text[i : i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def _model_color(model: str, spec: str) -> RGB | None:
    try:
        if model == "HTML":
            return _rgb(spec.strip()) if re.fullmatch(r"[0-9A-Fa-f]{6}", spec.strip()) else None
        values = [float(v) for v in spec.split(",")]
    except ValueError:
        return None
    if model == "rgb" and len(values) == 3:
        color = values
    elif model == "RGB" and len(values) == 3:
        color = [v / 255 for v in values]
    elif model == "gray" and len(values) == 1:
        color = values * 3
    elif model == "cmyk" and len(values) == 4:
        color = [1 - min(1.0, v + values[3]) for v in values[:3]]
    else:
        return None
    return tuple(min(1.0, max(0.0, v)) for v in color)  # type: ignore[return-value]


def _named_color(spec: str, names: dict[str, RGB]) -> RGB | None:
    """An xcolor expression ``name!percent!name!...`` (white when the last name is missing)."""
    parts = [p.strip() for p in spec.split("!")]
    color = names.get(parts[0])
    if color is None:
        return None
    rest = parts[1:]
    while rest:
        try:
            share = float(rest[0]) / 100
        except ValueError:
            return None
        other = names.get(rest[1]) if len(rest) > 1 else (1.0, 1.0, 1.0)
        if other is None or not 0 <= share <= 1:
            return None
        color = tuple(share * a + (1 - share) * b for a, b in zip(color, other, strict=True))  # type: ignore[assignment]
        rest = rest[2:]
    return color


def _color_names(graph: SourceGraph) -> dict[str, RGB]:
    names = {name: _rgb(value) for name, value in _BASE_COLORS.items()}
    for _, scanned in _live_files(graph):
        for command in iter_commands(scanned.masked):
            if command.name in ("definecolor", "colorlet"):
                count = 3 if command.name == "definecolor" else 2
                groups = _groups(scanned.masked, command.end, count)
                if len(groups) == count:
                    values = [scanned.masked[a:b].strip() for a, b, _ in groups]
                    color = _model_color(values[1], values[2]) if count == 3 else _named_color(values[1], names)
                    if color is not None:
                        names[values[0]] = color
    return names


def _plan_colors(rel: str, scanned: Any, names: dict[str, RGB], plan: ConstructPlan, ignored: Counter) -> None:
    from latex2word.texprobe import mask_math  # local import: texprobe imports the Pandoc adapter

    masked = scanned.masked
    drawings = [(e.begin, e.end) for e in scan_environments(masked, _DRAWINGS)[0]]
    live = mask_math(masked)
    for command in iter_commands(live):
        if command.name in ("cellcolor", "rowcolor", "rowcolors", "columncolor"):
            if not any(a <= command.start < b for a, b in drawings):
                ignored[f"\\{command.name}"] += 1
            continue
        if command.name not in ("textcolor", "color", "colorbox") or any(a <= command.start < b for a, b in drawings):
            continue
        model = read_optional(live, skip_ws(live, command.end))
        group = read_group(live, skip_ws(live, model[2] if model else command.end))
        if group is None or "#" in live[group[0] : group[1]]:
            continue
        spec = live[group[0] : group[1]].strip()
        color = _model_color(live[model[0] : model[1]].strip(), spec) if model else _named_color(spec, names)
        if color is None:
            ignored[f"colour {spec!r}"] += 1
            continue
        value = "l2w" + "".join(f"{int(v * 255 + 0.5):02X}" for v in color)
        reason = "colour resolved to RGB for Word"
        if command.name != "color":
            plan.edits.append(_edit(rel, command.end, group[2], f"{{{value}}}", "color", reason, spec))
            continue
        # {\color{x} text}: the rest of the group takes the colour
        brace = command.start - 1
        while brace >= 0 and live[brace].isspace():
            brace -= 1
        outer = read_group(live, brace) if brace >= 0 and live[brace] == "{" else None
        before = live[:brace].rstrip() if outer else ""
        is_argument = bool(re.search(r"(\\[A-Za-z]+\*?|[\]}])$", before)) and not re.search(r"\\(par|item|noindent)$", before)
        if outer is None or is_argument or re.search(r"\n\s*\n|\\par\b|\\begin\b", live[outer[0] : outer[1]]):
            ignored["\\color without a group of its own"] += 1
            continue
        plan.edits.append(_edit(rel, brace, group[2], f"\\textcolor{{{value}}}{{", "color", reason, spec))


def plan_construct_rewrites(graph: SourceGraph) -> ConstructPlan:
    """All the rewrites of this module (see its docstring) plus the counters the filter needs."""
    from latex2word.texprobe import defined_names  # local import: texprobe imports the Pandoc adapter

    plan = ConstructPlan()
    _definitions(graph, plan)
    defined = defined_names(graph)
    names = _color_names(graph)
    ignored: Counter = Counter()
    for rel, scanned in _live_files(graph):
        _plan_floats(rel, scanned, plan)
        _plan_sideways(rel, scanned.masked, plan)
        _plan_beside_text(rel, scanned, plan)
        _plan_subequations(rel, scanned.masked, plan)
        _check_captions(rel, scanned, plan, defined, graph)
        _plan_colors(rel, scanned, names, plan, ignored)
    if ignored:
        detail = ", ".join(f"{name} ({count})" for name, count in sorted(ignored.items()))
        plan.findings.append(Finding("L2W-W-COLOR-001", Severity.WARNING, f"colours not carried to Word: {detail}"))
    return plan


__all__ = ["ConstructPlan", "plan_construct_rewrites"]
