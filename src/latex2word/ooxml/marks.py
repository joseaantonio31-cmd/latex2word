"""Private bookmarks of the filter that become direct formatting: partial table rules, text colours, float styles.

Each pass removes the bookmarks it reads, so none reaches the final document.
"""

from __future__ import annotations

import re

from lxml import etree

from latex2word.ooxml import style_ids
from latex2word.ooxml.namespaces import qn, w
from latex2word.ooxml.xmlutil import (
    PPR_ORDER, RPR_ORDER, STYLE_ORDER, TBLPR_ORDER, TCPR_ORDER, TRPR_ORDER, ensure_child, ppr, set_child,
)

_RULE = re.compile(r"^_l2wcmid_(.+)_n\d+$")
_COLOR = re.compile(r"^_l2wcolor_([tb])_([0-9A-F]{6})_\d+$")
_SUBFIGURE = re.compile(r"^_l2wsubfig_\d+$")
_RULE_LINE = {"val": "single", "sz": "4", "space": "0", "color": "auto"}
# styles the filter names for constructs without a profile role: (alignment, keep with next)
_FLOAT_STYLES = {"FloatCaption": ("left", True), "Algorithm": ("left", False), "Subfigure": ("center", True),
                 "SubfigureCaption": ("center", True)}


def _marks(document: etree._Element, pattern: re.Pattern[str]) -> list[tuple[etree._Element, re.Match[str]]]:
    return [(b, m) for b in document.iter(w("bookmarkStart")) if (m := pattern.match(b.get(w("name"), "")))]


def _drop(document_part: etree._Element, mark: etree._Element) -> None:
    ident = mark.get(w("id"))
    for end in document_part.iter(w("bookmarkEnd")):
        if end.get(w("id")) == ident:
            end.getparent().remove(end)
            break
    mark.getparent().remove(mark)


def _row_cells(row: etree._Element) -> list[tuple[int, int, etree._Element]]:
    """``(first column, last column, cell)`` of a row, columns counted from 1."""
    before = row.find(f"{w('trPr')}/{w('gridBefore')}")
    position = 1 + (int(before.get(w("val"), "0")) if before is not None else 0)
    cells = []
    for cell in row.findall(w("tc")):
        span = cell.find(f"{w('tcPr')}/{w('gridSpan')}")
        width = int(span.get(w("val"), "1")) if span is not None else 1
        cells.append((position, position + width - 1, cell))
        position += width
    return cells


def apply_partial_rules(document: etree._Element) -> int:
    """Draw ``\\cmidrule``/``\\cline`` under the row that carries their mark; returns the number of rules drawn.

    A rule is the bottom border of the cells it spans. Trimmed rules (``(lr)``) whose range is one cell each are drawn
    as the bottom border of the cell's last paragraph instead: the cell margins leave the gap that separates
    neighbouring rules, which a cell border cannot.
    """
    count = 0
    for mark, match in _marks(document, _RULE):
        row = next((a for a in mark.iterancestors() if a.tag == w("tr")), None)
        rules = [(int(m[1]), int(m[2]), bool(m[3])) for m in re.finditer(r"(\d+)x(\d+)(t?)", match.group(1))]
        if row is not None:
            cells = _row_cells(row)
            exact = {(a, b): cell for a, b, cell in cells}
            inset = all(trimmed and (a, b) in exact for a, b, trimmed in rules)
            for first, last, _ in rules:
                if inset:
                    cell = exact[(first, last)]
                    paragraph = cell.findall(w("p"))[-1]
                    borders = ensure_child(ppr(paragraph), "pBdr", PPR_ORDER)
                    set_child(borders, "bottom", ("top", "left", "bottom", "right"), **{**_RULE_LINE, "space": "1"})
                    set_child(ensure_child(cell, "tcPr", ("tcPr", "p", "tbl")), "vAlign", TCPR_ORDER, val="bottom")
                else:
                    for a, b, cell in cells:
                        if first <= a and b <= last:
                            borders = ensure_child(ensure_child(cell, "tcPr", ("tcPr", "p", "tbl")), "tcBorders", TCPR_ORDER)
                            set_child(borders, "bottom", ("top", "left", "bottom", "right"), **_RULE_LINE)
                count += 1
        _drop(row if row is not None else document, mark)
    return count


def apply_text_colors(document: etree._Element) -> int:
    """Colour the runs between each pair of colour bookmarks; an inner colour wins over the one around it."""
    marks = _marks(document, _COLOR)
    for mark, match in reversed(marks):
        ident, runs, node = mark.get(w("id")), [], mark.getnext()
        while node is not None and not (node.tag == w("bookmarkEnd") and node.get(w("id")) == ident):
            runs.extend(node.iter(w("r"), qn("m:r")))
            node = node.getnext()
        for run in runs:
            if run.tag == w("r"):
                properties = ensure_child(run, "rPr", ("rPr", "t"))
                if run.index(properties) != 0:
                    run.insert(0, properties)
            else:
                properties = run.find(w("rPr"))
                if properties is None:
                    properties = etree.Element(w("rPr"))
                    run.insert(1 if run.find(qn("m:rPr")) is not None else 0, properties)
            if match.group(1) == "t" and properties.find(w("color")) is None:
                set_child(properties, "color", RPR_ORDER, val=match.group(2))
            elif match.group(1) == "b" and properties.find(w("shd")) is None:
                set_child(properties, "shd", RPR_ORDER, val="clear", color="auto", fill=match.group(2))
        _drop(mark.getparent(), mark)
    return len(marks)


def apply_subfigure_grids(document: etree._Element) -> int:
    """The grid of a figure with subfigures becomes a borderless full-width table kept on one page with its caption."""
    marks = _marks(document, _SUBFIGURE)
    for mark, _ in marks:
        holder = mark.getparent()
        table = next((a for a in mark.iterancestors() if a.tag == w("tbl")), None)
        if table is None:
            _drop(document, mark)
            continue
        cell = holder.getparent()
        if holder.tag == w("p") and len(cell.findall(w("p"))) > 1:
            cell.remove(holder)
        else:
            _drop(table, mark)
        properties = ensure_child(table, "tblPr", ("tblPr", "tblGrid", "tr"))
        set_child(properties, "tblStyle", TBLPR_ORDER, val=style_ids.TABLE_IMAGE_LAYOUT)
        set_child(properties, "jc", TBLPR_ORDER, val="center")
        for row in table.findall(w("tr")):
            set_child(ensure_child(row, "trPr", ("tblPrEx", "trPr", "tc")), "cantSplit", TRPR_ORDER)
            for paragraph in row.iter(w("p")):
                set_child(ppr(paragraph), "keepNext", PPR_ORDER)
    return len(marks)


def style_float_blocks(styles: etree._Element) -> None:
    """Alignment and spacing of the styles of listings, algorithms and subfigures (Pandoc creates them empty)."""
    for style in styles.findall(w("style")):
        name = style.get(w("styleId"), "")
        if name not in _FLOAT_STYLES:
            continue
        alignment, keep = _FLOAT_STYLES[name]
        properties = ensure_child(style, "pPr", STYLE_ORDER)
        if keep:
            set_child(properties, "keepNext", PPR_ORDER)
        if name != "FloatCaption":
            set_child(properties, "spacing", PPR_ORDER, before="0", after="120" if name == "SubfigureCaption" else "0")
        set_child(properties, "ind", PPR_ORDER, left="0", firstLine="0")
        set_child(properties, "jc", PPR_ORDER, val=alignment)


__all__ = ["apply_partial_rules", "apply_subfigure_grids", "apply_text_colors", "style_float_blocks"]
