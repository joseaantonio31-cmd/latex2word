"""Natural bounding boxes of graphics included in drawings (``.xbb`` written instead of running ``extractbb``)."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest
from conftest import fake_which
from projectkit import ScriptedRunner, make_project, write_project_config
from test_figure_pipeline import ALL, tool_handler

from latex2word.config import load_config
from latex2word.figure_pipeline import run_figures
from latex2word.image_bbox import jpeg_bbox, natural_bbox, pdf_bbox, png_bbox, xbb_text


def png(width: int, height: int, ppm: int | None = None) -> bytes:
    """A valid RGB PNG of ``width`` x ``height`` pixels; ``ppm``: pHYs pixels per metre (both axes)."""

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))

    header = chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    phys = chunk(b"pHYs", struct.pack(">IIB", ppm, ppm, 1)) if ppm else b""
    rows = b"".join(b"\x00" + b"\x00\x00\xff" * width for _ in range(height))
    return b"\x89PNG\r\n\x1a\n" + header + phys + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def jpeg(width: int, height: int, units: int = 0, density: int = 1) -> bytes:
    """JPEG markers only (SOI, JFIF APP0, SOF0, EOI): enough for the box, not a decodable image."""
    app0 = b"JFIF\x00\x01\x01" + struct.pack(">BHHBB", units, density, density, 0, 0)
    sof0 = struct.pack(">BHHB", 8, height, width, 3) + b"\x01\x22\x00\x02\x11\x01\x03\x11\x01"
    return (b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", len(app0) + 2) + app0
            + b"\xff\xc0" + struct.pack(">H", len(sof0) + 2) + sof0 + b"\xff\xd9")


def test_png_box_uses_its_resolution_or_72_dpi():
    assert png_bbox(png(144, 72)) == (0.0, 0.0, 144.0, 72.0)
    # 300 dpi = 11811 px/m: 300 px are one inch
    assert png_bbox(png(300, 150, ppm=11811)) == pytest.approx((0.0, 0.0, 72.0, 36.0), abs=0.01)


@pytest.mark.parametrize(
    ("units", "density", "expected"),
    [(0, 1, (0, 0, 2400, 1573)), (1, 300, (0, 0, 576.0, 377.52)), (2, 100, (0, 0, 680.3150, 445.8898))],
)
def test_jpeg_box_follows_the_jfif_density(units: int, density: int, expected: tuple[float, ...]):
    assert jpeg_bbox(jpeg(2400, 1573, units, density)) == pytest.approx(expected, abs=1e-3)


def test_pdf_box_is_the_single_page_box_cropbox_first():
    page = b"<< /Type /Page /MediaBox [0 0 612 792] >>"
    assert pdf_bbox(b"%PDF-1.4\n" + page * 3) == (0.0, 0.0, 612.0, 792.0)
    assert pdf_bbox(b"%PDF-1.4\n" + page + b"<< /CropBox [ 10 20 300 400 ] >>") == (10.0, 20.0, 300.0, 400.0)
    # pages of different sizes: which one is meant is unknown, so no box (the render then fails loudly)
    assert pdf_bbox(b"%PDF-1.4\n" + page + b"<< /MediaBox [0 0 100 100] >>") is None
    assert pdf_bbox(b"%PDF-1.4\nno box at all") is None


def test_natural_bbox_reads_by_content_and_xbb_text_matches_extractbb(tmp_path: Path):
    (tmp_path / "a.png").write_bytes(png(10, 20))
    (tmp_path / "b.txt").write_text("not an image", encoding="utf-8")
    assert natural_bbox(tmp_path / "a.png") == (0.0, 0.0, 10.0, 20.0)
    assert natural_bbox(tmp_path / "b.txt") is None and natural_bbox(tmp_path / "missing.png") is None
    text = xbb_text("photo.jpg", (0.0, 0.0, 576.0, 377.52))
    assert "%%BoundingBox: 0 0 576 378\n" in text  # integers rounded outwards, as extractbb does
    assert "%%HiResBoundingBox: 0.000000 0.000000 576.000000 377.520000\n" in text


def test_figure_run_writes_a_box_file_next_to_each_staged_graphic_of_a_drawing(tmp_path: Path):
    root = make_project(
        tmp_path,
        {
            "main.tex": (
                "\\documentclass{article}\\usepackage{tikz}\\begin{document}\n"
                "\\begin{tikzpicture}\\node {\\includegraphics[width=3cm]{img/photo.png}};"
                "\\node {\\includegraphics{img/own.png}};\\end{tikzpicture}\n"
                "\\includegraphics{img/alone.png}\n\\end{document}\n"
            ),
            "img/photo.png": png(300, 150, ppm=11811),
            "img/own.png": png(8, 8),
            "img/own.xbb": "%%BoundingBox: 0 0 1 1\n",
            "img/alone.png": png(4, 4),
        },
    )
    # the project's own box file reaches the staged copy as an extra file
    config = load_config(write_project_config(tmp_path, root, extra={"staging": {"extra_files": ["img/own.xbb"]}}))
    run = run_figures(config, which=fake_which(ALL), runner=ScriptedRunner(tool_handler()))
    assert run.ok, run.problems
    staged = run.workspace / "staging" / "img"
    # 11811 px/m is 299.9994 dpi: 300 px are 72.0001 bp
    assert "%%HiResBoundingBox: 0.000000 0.000000 72.000100 36.000100" in (staged / "photo.xbb").read_text()
    assert (staged / "own.xbb").read_text() == "%%BoundingBox: 0 0 1 1\n"  # an existing box file is never replaced
    assert not (staged / "alone.xbb").exists()  # only graphics inside drawings need one
    assert not (root / "img" / "photo.xbb").exists()  # written in the staged copy, never in the project
