"""SEQ/REF/PAGEREF fields: the numbers Word will compute must be the numbers of the LaTeX document.

The semantic filter writes the number of every caption and equation as a ``SEQ`` field whose cached result is the
LaTeX number. When Word updates the fields it counts by itself: one up per field of the same identifier, restarting
at a heading of level ``n`` or higher for the switch ``\\s n``. :func:`pin_sequence_numbers` runs that count and, where
it would differ from the cached number, adds ``\\r <number>``, so an update never changes a correct number.
:func:`format_field_codes` gives the field code the formatting of its result, which Word applies to the updated text.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass

from lxml import etree

from latex2word.numerals import NumeralError, parse_numeral
from latex2word.ooxml import style_ids
from latex2word.ooxml.namespaces import w
from latex2word.ooxml.xmlutil import paragraph_style

_FORMATS = {"ARABIC": "arabic", "ROMAN": "Roman", "roman": "roman", "ALPHABETIC": "Alpha", "alphabetic": "alpha"}
_TARGET = re.compile(r"^\s*(?:REF|PAGEREF)\s+(\S+)")


@dataclass(frozen=True)
class FieldNumbers:
    sequences: dict[str, int]  # identifier -> number of SEQ fields
    pinned: int  # fields that needed \r

    def to_dict(self) -> dict[str, object]:
        return {"sequences": self.sequences, "pinned": self.pinned}


def _simple_fields(paragraph: etree._Element) -> list[tuple[etree._Element, str]]:
    """``(instrText element, cached result)`` of every non-nested complex field of ``paragraph``."""
    fields: list[tuple[etree._Element, str]] = []
    instruction, result, separated = None, "", False
    for node in paragraph.iter(w("fldChar"), w("instrText"), w("t")):
        if node.tag == w("fldChar"):
            kind = node.get(w("fldCharType"))
            if kind == "begin":
                instruction, result, separated = None, "", False
            elif kind == "separate":
                separated = True
            elif instruction is not None:
                fields.append((instruction, result))
                instruction, separated = None, False
        elif node.tag == w("instrText"):
            instruction = node
        elif separated:
            result += node.text or ""
    return fields


def pin_sequence_numbers(document: etree._Element) -> FieldNumbers:
    counters: dict[str, int] = {}
    totals: dict[str, int] = {}
    stale: dict[str, int] = {}  # identifier -> highest (smallest) heading level seen since its last field
    pinned = 0
    for paragraph in document.iter(w("p")):
        style = paragraph_style(paragraph)
        if style in style_ids.HEADING:
            level = style_ids.HEADING.index(style) + 1
            for name in list(counters):
                stale[name] = min(stale.get(name, 9), level)
        for node, cached in _simple_fields(paragraph):
            words = (node.text or "").split()
            if words[:1] != ["SEQ"]:
                continue
            name = words[1]
            totals[name] = totals.get(name, 0) + 1
            restart = int(words[words.index("\\s") + 1]) if "\\s" in words else 0
            if stale.pop(name, 9) <= restart:
                counters[name] = 0
            counters[name] = counters.get(name, 0) + (0 if "\\c" in words else 1)
            try:
                wanted = parse_numeral(cached.strip(), _FORMATS[words[words.index("\\*") + 1]])
            except (NumeralError, KeyError, ValueError):
                continue
            if wanted != counters[name] and "\\c" not in words:
                node.text = f" {' '.join(words)} \\r {wanted} "
                counters[name] = wanted
                pinned += 1
    return FieldNumbers(totals, pinned)


def format_field_codes(document: etree._Element) -> None:
    """Copy the run properties of each number field's result to its code runs: Word drops the style on update otherwise."""
    for paragraph in document.iter(w("p")):
        code: list[etree._Element] = []
        separated = False
        for run in paragraph.iter(w("r")):
            mark = run.find(w("fldChar"))
            kind = mark.get(w("fldCharType")) if mark is not None else None
            if kind == "begin":
                code, separated = [run], False
            elif kind == "separate":
                code.append(run)
                separated = True
            elif kind == "end":
                code = []
            elif code and not separated:
                code.append(run)
            elif code and separated:
                properties = run.find(w("rPr"))
                instruction = "".join(n.text or "" for r in code for n in r.iter(w("instrText"))).split()
                if properties is not None and instruction[:1] and instruction[0] in ("SEQ", "REF", "PAGEREF"):
                    for target in code:
                        if target.find(w("rPr")) is None:
                            target.insert(0, copy.deepcopy(properties))
                code = []


def field_targets(document: etree._Element) -> set[str]:
    """Bookmarks named by the REF and PAGEREF fields of ``document``."""
    return {m.group(1) for node in document.iter(w("instrText")) if (m := _TARGET.match(node.text or ""))}


__all__ = ["FieldNumbers", "field_targets", "format_field_codes", "pin_sequence_numbers"]
