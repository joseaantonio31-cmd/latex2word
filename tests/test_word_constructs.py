"""OOXML of fields, partial table rules, colours, landscape sections and scaled/rotated graphics."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from lxml import etree
from pandockit import requires_pandoc
from test_build import build

from latex2word.ooxml.namespaces import NS, qn, w
from latex2word.ooxml.number_fields import pin_sequence_numbers

pytestmark = requires_pandoc


def document(tmp_path: Path, body: str, packages: str = "graphicx,booktabs,xcolor,pdflscape") -> etree._Element:
    main = f"\\documentclass{{article}}\\usepackage{{{packages}}}\\begin{{document}}\n\\section{{One}}\n{body}\n\\end{{document}}\n"
    _, result = build(tmp_path, "generic_article", edit={"main.tex": main})
    assert result.ok, [str(f) for f in result.findings]
    root = etree.fromstring(zipfile.ZipFile(result.output).read("word/document.xml"))
    assert not [b for b in root.iter(w("bookmarkStart")) if b.get(w("name")).startswith("_l2w")]
    return root


def codes(root: etree._Element) -> list[str]:
    return [" ".join(n.text.split()) for n in root.iter(w("instrText"))]


def test_numbers_are_seq_fields_and_references_ref_fields_to_them(tmp_path: Path):
    root = document(tmp_path, "\\begin{table}\\caption{T}\\label{t}\\begin{tabular}{l}a\\end{tabular}\\end{table}\n"
                              "\\begin{equation}a=b\\label{e}\\end{equation}\nSee \\ref{t} and \\eqref{e}.")
    found = codes(root)
    assert found[:2] == ["SEQ Table \\* ARABIC", "SEQ Equation \\* ARABIC"]
    names = [c.split()[1] for c in found[2:]]
    assert [c.split()[0] for c in found[2:]] == ["REF", "REF"]
    for name, number in zip(names, "11", strict=True):  # the bookmark holds the number alone
        (start,) = root.xpath(f"//w:bookmarkStart[@w:name='{name}']", namespaces=NS)
        text, node = "", start.getnext()
        while node.tag != w("bookmarkEnd"):
            text += "".join(t.text for t in node.iter(w("t")))
            node = node.getnext()
        assert text == number
    instruction = next(n for n in root.iter(w("instrText")) if " REF " in n.text)
    assert "MERGEFORMAT" in instruction.text  # with the style on the code run, Word keeps the link colour on update
    assert instruction.getparent().find(f"{w('rPr')}/{w('rStyle')}").get(w("val")) == "Hyperlink"


def _sequence(*items: tuple[str, str]) -> etree._Element:
    """Paragraphs ``(style, cached number)``; a number makes the paragraph a SEQ caption restarting per chapter."""
    body = ""
    for style, number in items:
        field = (
            '<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText> SEQ F \\* ARABIC \\s 1 </w:instrText></w:r>'
            f'<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>{number}</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>'
        ) if number else ""
        body += f'<w:p><w:pPr><w:pStyle w:val="{style}"/></w:pPr>{field}</w:p>'
    return etree.fromstring(f'<w:body xmlns:w="{NS["w"]}">{body}</w:body>')


def test_a_number_word_would_count_differently_is_pinned():
    regular = _sequence(("Heading1", ""), ("C", "1"), ("C", "2"), ("Heading2", ""), ("C", "3"), ("Heading1", ""), ("C", "1"))
    assert pin_sequence_numbers(regular).pinned == 0
    skipped = _sequence(("Heading1", ""), ("C", "1"), ("Heading1", ""), ("C", "2"), ("C", "3"))
    assert pin_sequence_numbers(skipped).pinned == 1 and codes(skipped)[1].endswith("\\r 2") and "\\r" not in codes(skipped)[2]


def test_partial_rules_are_drawn_under_the_row_above(tmp_path: Path):
    root = document(tmp_path, "\\begin{tabular}{lll}\nA & \\multicolumn{2}{c}{BB} \\\\\n\\cmidrule(lr){2-3}\nc & d & e \\\\\n"
                              "\\cline{1-2}\nf & g & h \\\\\n\\end{tabular}")
    rows = [r.findall(w("tc")) for r in root.iter(w("tr"))]
    inset = [[c.find(f"{w('p')}/{w('pPr')}/{w('pBdr')}/{w('bottom')}") is not None for c in r] for r in rows]
    border = [[c.find(f"{w('tcPr')}/{w('tcBorders')}/{w('bottom')}") is not None for c in r] for r in rows]
    assert inset == [[False, True], [False] * 3, [False] * 3]  # trimmed rule over one cell: paragraph border, with a gap
    assert border == [[False, False], [True, True, False], [False] * 3]


def test_colours_reach_the_runs_and_the_inner_one_wins(tmp_path: Path):
    root = document(tmp_path, "\\definecolor{mine}{HTML}{1177AA}\\textcolor{mine}{out \\textcolor{red}{in}} \\colorbox{yellow}{box}")
    seen = {}
    for run in root.iter(w("r")):
        properties = run.find(w("rPr"))
        for name, key in (("color", "val"), ("shd", "fill")):
            node = properties.find(w(name)) if properties is not None else None
            if node is not None and run.findtext(w("t"), "").strip():
                seen[run.findtext(w("t"))] = node.get(w(key))
    assert seen == {"out": "1177AA", "in": "FF0000", "box": "FFFF00"}


@pytest.mark.parametrize("numbered", [False, True])
def test_landscape_becomes_a_turned_section(tmp_path: Path, numbered: bool):
    start = "\\pagenumbering{arabic}\n" if numbered else ""
    root = document(tmp_path, f"{start}Before.\n\\begin{{landscape}}Wide.\\end{{landscape}}\nAfter.")
    sizes = [(s.find(w("pgSz")).get(w("w")), s.find(w("pgSz")).get(w("h"))) for s in root.iter(w("sectPr"))][-3:]
    assert sizes[0] == sizes[2] and sizes[1] == sizes[0][::-1]
    starts = [s.find(w("pgNumType")) for s in root.iter(w("sectPr"))]
    assert sum(1 for s in starts[-2:] if s is not None and s.get(w("start"))) == 0  # page numbers continue


def test_scale_and_quarter_turns_are_applied(tmp_path: Path):
    figure = "\\begin{figure}\\includegraphics[%s]{figures/one.svg}\\caption{C}\\end{figure}\n"
    root = document(tmp_path, figure % "scale=0.5" + figure % "scale=0.25" + figure % "angle=90,width=2in" + figure % "width=2in,angle=90")
    extents = [(int(e.get("cx")), int(e.get("cy"))) for e in root.iter(qn("wp:extent"))]
    rotations = [t.get("rot") for t in root.xpath("//pic:spPr/a:xfrm", namespaces=NS)]
    assert extents[0][0] == pytest.approx(2 * extents[1][0], rel=0.01)
    assert rotations == [None, None, "16200000", "16200000"]
    assert extents[2][1] == pytest.approx(2 * 914400, rel=0.01)  # width after the rotation measures the turned picture
    assert extents[3][0] == pytest.approx(2 * 914400, rel=0.01)
