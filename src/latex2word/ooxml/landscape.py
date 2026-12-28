"""Landscape pages (``lscape``/``pdflscape`` and sideways floats).

The filter brackets the content with two empty paragraphs that carry the bookmarks ``_l2wland_on_<n>`` and
``_l2wland_off_<n>``. Each becomes a next-page section break; the section between them is the surrounding one with its
page turned: width and height swapped and the margins turned with the page, as ``pdflscape`` does. Page numbering
continues: only the first piece of a split section keeps its start number and its first-page header.
"""

from __future__ import annotations

import copy
import re

from lxml import etree

from latex2word.ooxml.namespaces import w
from latex2word.ooxml.pagination import _has_visible, _next_paragraph
from latex2word.ooxml.xmlutil import PPR_ORDER, SECTPR_ORDER, ensure_child, ppr, set_child

_MARK = re.compile(r"^_l2wland_(on|off)_(\d+)$")


def _kind(element: etree._Element) -> str | None:
    if element.tag != w("p"):
        return None
    for mark in element.findall(w("bookmarkStart")):
        match = _MARK.match(mark.get(w("name"), ""))
        if match:
            return match.group(1)
    return None


def landscape_elements(body: etree._Element) -> set[etree._Element]:
    """Body-level elements between an ``on`` and its ``off`` mark."""
    inside, active = set(), False
    for child in body:
        kind = _kind(child)
        if kind is not None:
            active = kind == "on"
        elif active:
            inside.add(child)
    return inside


def _governing(body: etree._Element, mark: etree._Element) -> etree._Element | None:
    """The ``w:sectPr`` of the section that ``mark`` is in: the next one in document order."""
    node = mark.getnext()
    while node is not None:
        if node.tag == w("sectPr"):
            return node
        found = node.find(f"{w('pPr')}/{w('sectPr')}") if node.tag == w("p") else None
        if found is not None:
            return found
        node = node.getnext()
    return None


def _visible_until_break(mark: etree._Element, *, forward: bool) -> bool:
    node = mark.getnext() if forward else mark.getprevious()
    while node is not None and node.tag != w("sectPr"):
        carrier = node.tag == w("p") and node.find(f"{w('pPr')}/{w('sectPr')}") is not None
        if carrier and not forward:
            return False
        if _has_visible(node):
            return True
        if carrier or _kind(node) is not None:
            return False
        node = node.getnext() if forward else node.getprevious()
    return False


def _turn(sect: etree._Element) -> None:
    size, margin = sect.find(w("pgSz")), sect.find(w("pgMar"))
    if size is not None:
        width, height = size.get(w("w")), size.get(w("h"))
        size.set(w("w"), height)
        size.set(w("h"), width)
        size.set(w("orient"), "landscape" if int(height) >= int(width) else "portrait")
    if margin is not None:
        top, right, bottom, left = (margin.get(w(side)) for side in ("top", "right", "bottom", "left"))
        for side, value in (("top", left), ("right", top), ("bottom", right), ("left", bottom)):
            margin.set(w(side), value)


def _continue_section(sect: etree._Element) -> None:
    """``sect`` now describes the rest of a split section: no numbering restart, no first-page parts, a new page."""
    number = sect.find(w("pgNumType"))
    if number is not None and w("start") in number.attrib:
        del number.attrib[w("start")]
    for name in ("titlePg", "type"):
        for node in sect.findall(w(name)):
            sect.remove(node)
    for name in ("headerReference", "footerReference"):
        for node in sect.findall(w(name)):
            if node.get(w("type")) == "first":
                sect.remove(node)


def apply_landscape(body: etree._Element) -> int:
    """Turn the landscape marks of ``body`` into sections; returns the number of landscape sections."""
    count = 0
    marks = [(p, kind) for p in list(body) if (kind := _kind(p)) is not None]
    for index, (mark, kind) in enumerate(marks):
        if mark.getparent() is None:
            continue
        sect = _governing(body, mark)
        adjacent = kind == "off" and index + 1 < len(marks) and not _visible_until_break(mark, forward=True) \
            and _governing(body, marks[index + 1][0]) is sect
        if sect is None or adjacent:  # the next landscape block follows directly: one section for both
            body.remove(mark)
            if adjacent:
                body.remove(marks[index + 1][0])
            continue
        if kind == "on" and not _visible_until_break(mark, forward=False):
            body.remove(mark)  # nothing before it: the section starts turned
            continue
        if kind == "off" and not _visible_until_break(mark, forward=True):
            _turn(sect)  # nothing after it: the section ends turned
            body.remove(mark)
            continue
        piece = copy.deepcopy(sect)
        if kind == "off":
            _turn(piece)
            count += 1
        for node in mark.findall(w("bookmarkStart")) + mark.findall(w("bookmarkEnd")):
            mark.remove(node)
        ensure_child(piece, "pgNumType", SECTPR_ORDER)  # tells it from the front-matter/body break
        ensure_child(ppr(mark), "sectPr", PPR_ORDER).extend(list(piece))
        _continue_section(sect)
        following = _next_paragraph(mark)
        if following is not None:
            set_child(ppr(following), "pageBreakBefore", PPR_ORDER, val="0")
    for node in list(body.iter(w("bookmarkStart"))):  # marks that are not at body level cannot end a section
        if _MARK.match(node.get(w("name"), "")):
            paragraph = node.getparent()
            paragraph.getparent().remove(paragraph)
    return count


__all__ = ["apply_landscape", "landscape_elements"]
