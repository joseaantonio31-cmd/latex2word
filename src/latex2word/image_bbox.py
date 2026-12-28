"""Natural bounding boxes of graphics, as ``extractbb`` reports them, without running it.

A TikZ drawing is rendered in DVI mode, where ``graphicx`` (``dvisvgm.def``) gets the size of an included
PDF, PNG or JPEG from ``extractbb`` through a pipe. latex2word never enables shell escape, so the pipe fails
("Cannot run pipe command"). ``graphicx`` reads ``<base>.xbb`` first and uses the pipe only when that file
is missing, so the figure pipeline writes the ``.xbb`` next to the staged graphic (:func:`xbb_text`), with the
box computed here from the file itself:

* PNG and JPEG: pixel size at the image's own resolution (PNG ``pHYs``, JPEG JFIF density), 72 dpi when it
  has none — the natural size pdfTeX and ``extractbb`` use;
* PDF: the page box (``/CropBox``, else ``/MediaBox``) when the file states one box for all its pages;
  otherwise ``None`` (the render then fails loudly instead of guessing).

Boxes are ``(llx, lly, urx, ury)`` in big points.
"""

from __future__ import annotations

import math
import re
import struct
from pathlib import Path

BBox = tuple[float, float, float, float]

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_JPEG_SOF = frozenset({0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF})
_PDF_BOX = re.compile(rb"/(CropBox|MediaBox)\s*\[\s*([-+0-9.\s]+?)\s*\]")


def _pixels_box(width: int, height: int, dpi_x: float, dpi_y: float) -> BBox | None:
    if width <= 0 or height <= 0:
        return None
    return (0.0, 0.0, round(width * 72.0 / dpi_x, 4), round(height * 72.0 / dpi_y, 4))


def png_bbox(data: bytes) -> BBox | None:
    if not data.startswith(_PNG_SIGNATURE) or data[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", data[16:24])
    dpi_x = dpi_y = 72.0
    pos = 8
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos : pos + 8])
        if kind == b"pHYs" and length == 9:
            ppu_x, ppu_y, unit = struct.unpack(">IIB", data[pos + 8 : pos + 17])
            if unit == 1 and ppu_x and ppu_y:  # pixels per metre
                dpi_x, dpi_y = ppu_x * 0.0254, ppu_y * 0.0254
            break
        if kind in (b"IDAT", b"IEND"):
            break
        pos += 12 + length
    return _pixels_box(width, height, dpi_x, dpi_y)


def jpeg_bbox(data: bytes) -> BBox | None:
    if not data.startswith(b"\xff\xd8"):
        return None
    dpi_x = dpi_y = 72.0
    pos = 2
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            return None
        marker = data[pos + 1]
        if marker == 0xFF:  # fill byte
            pos += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:  # markers without a length
            pos += 2
            continue
        (length,) = struct.unpack(">H", data[pos + 2 : pos + 4])
        segment = data[pos + 4 : pos + 2 + length]
        if marker == 0xE0 and segment.startswith(b"JFIF\x00") and len(segment) >= 12:
            units, density_x, density_y = struct.unpack(">BHH", segment[7:12])
            if units in (1, 2) and density_x and density_y:
                factor = 1.0 if units == 1 else 2.54  # dots per inch / per centimetre
                dpi_x, dpi_y = density_x * factor, density_y * factor
        elif marker in _JPEG_SOF and len(segment) >= 5:
            height, width = struct.unpack(">HH", segment[1:5])
            return _pixels_box(width, height, dpi_x, dpi_y)
        pos += 2 + length
    return None


def pdf_bbox(data: bytes) -> BBox | None:
    """The page box when the file states a single one (all ``/CropBox`` equal, else all ``/MediaBox`` equal)."""
    boxes: dict[bytes, set[BBox]] = {b"CropBox": set(), b"MediaBox": set()}
    for match in _PDF_BOX.finditer(data):
        numbers = match.group(2).split()
        if len(numbers) != 4:
            return None
        try:
            values = tuple(float(n) for n in numbers)
        except ValueError:
            return None
        llx, lly, urx, ury = values
        boxes[match.group(1)].add((min(llx, urx), min(lly, ury), max(llx, urx), max(lly, ury)))
    for kind in (b"CropBox", b"MediaBox"):
        if len(boxes[kind]) == 1:
            return next(iter(boxes[kind]))
        if boxes[kind]:
            return None  # pages of different sizes: the box of the requested page is not known
    return None


def natural_bbox(path: Path) -> BBox | None:
    """Natural bounding box of the PDF, PNG or JPEG file at ``path``; None when it cannot be determined."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if data.startswith(_PNG_SIGNATURE):
        return png_bbox(data)
    if data.startswith(b"\xff\xd8"):
        return jpeg_bbox(data)
    if data.startswith(b"%PDF"):
        return pdf_bbox(data)
    return None


def xbb_text(name: str, box: BBox) -> str:
    """``extractbb -O`` output for ``box``: integer ``%%BoundingBox`` (rounded outwards) and exact
    ``%%HiResBoundingBox``, which ``graphicx`` reads with its ``hiresbb`` option."""
    llx, lly, urx, ury = box
    return (
        f"%%Title: {name}\n%%Creator: latex2word\n"
        f"%%BoundingBox: {math.floor(llx)} {math.floor(lly)} {math.ceil(urx)} {math.ceil(ury)}\n"
        f"%%HiResBoundingBox: {llx:.6f} {lly:.6f} {urx:.6f} {ury:.6f}\n"
    )
