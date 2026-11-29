#!/usr/bin/env python3
"""Cut individual card SVGs out of the classic Russian "Атласные" sheets.

Unlike the KDE decks, the ``Атласные`` sheets have no per-card object ids, but
every card *is* a self-contained top-level ``<g>`` whose single white
``359x539`` rectangle pins it to a slot on the grid.  We locate each card by
that rectangle, then emit a small standalone SVG whose ``viewBox`` is exactly
the card slot and whose body is the card group itself -- true vector output,
no rasterisation.

Grid: columns ``30 + 390*col``, rows ``30 + 570*row``; the first sheet has 13
columns (A..K) and the second has 14 (13 cards + a 14th column holding the
card back, red joker, black joker and a second back).  Rows are hearts,
diamonds, clubs, spades.  The diamond ace of the second sheet is the
decorative "АТЛАСНЫЕ" title card, so we take the plain diamond ace from the
first sheet.

Output naming matches the rest of the app: ``<suit><rank>.svg`` (suits
s/h/c/d, ranks A,2..10,J,Q,K) plus ``back.svg``, ``back2.svg``,
``joker_red.svg`` and ``joker_black.svg``.

Usage:
    python3 tools/export_atlas.py [outdir]      # default static/cards
"""
from __future__ import annotations

import copy
import os
import re
import sys
import xml.etree.ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
ET.register_namespace("inkscape", "http://www.inkscape.org/namespaces/inkscape")
ET.register_namespace("sodipodi", "http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd")

CARD_W = 359
CARD_H = 539
COL_PITCH = 390
ROW_PITCH = 570
X0 = 30
Y0 = 30

ROW_SUIT = {0: "h", 1: "d", 2: "c", 3: "s"}
COL_RANK = {
    0: "A", 1: "2", 2: "3", 3: "4", 4: "5", 5: "6", 6: "7",
    7: "8", 8: "9", 9: "10", 10: "J", 11: "Q", 12: "K",
}

SRC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cards_src", "atlas")
DECK1 = os.path.join(SRC_DIR, "Atlasnye_playing_cards_deck.svg")
DECK2 = os.path.join(SRC_DIR, "Atlasnye_playing_cards_deck_2.svg")


def _tag(el) -> str:
    return el.tag.split("}")[-1]


def _parse_transform(t: str | None) -> tuple[float, float, float, float]:
    tx = ty = 0.0
    sx = sy = 1.0
    if not t:
        return tx, ty, sx, sy
    for m in re.finditer(r"(translate|scale|matrix)\(([^)]*)\)", t):
        op, raw = m.group(1), m.group(2)
        vals = [float(v) for v in re.split(r"[ ,]+", raw.strip()) if v]
        if op == "translate":
            tx += vals[0]
            ty += vals[1] if len(vals) > 1 else 0.0
        elif op == "scale":
            sx *= vals[0]
            sy *= vals[1] if len(vals) > 1 else vals[0]
        elif op == "matrix":
            a, b, c, d, e, f = vals
            tx += e
            ty += f
            sx *= a
            sy *= d
    return tx, ty, sx, sy


def card_slots(sheet: str) -> dict[tuple[int, int], ET.Element]:
    """Return ``{(abs_x, abs_y): top-level <g>}`` for every card in *sheet*."""
    root = ET.parse(sheet).getroot()
    found: dict[tuple[int, int], ET.Element] = {}

    def walk(el, tf, top):
        tx, ty, sx, sy = tf
        if el.get("transform"):
            dx, dy, dsx, dsy = _parse_transform(el.get("transform"))
            tx, ty = tx + dx * sx, ty + dy * sy
            sx, sy = sx * dsx, sy * dsy
        if _tag(el) == "rect":
            try:
                w = float(el.get("width"))
                h = float(el.get("height"))
            except (TypeError, ValueError):
                w = h = 0.0
            if abs(w - CARD_W) < 2 and abs(h - CARD_H) < 2:
                x = tx + float(el.get("x", 0)) * sx
                y = ty + float(el.get("y", 0)) * sy
                found[(round(x), round(y))] = top
        for child in el:
            walk(child, (tx, ty, sx, sy), top)

    for child in root:
        if _tag(child) == "g":
            walk(child, (0.0, 0.0, 1.0, 1.0), child)
    return found


def slot_xy(col: int, row: int) -> tuple[int, int]:
    return X0 + COL_PITCH * col, Y0 + ROW_PITCH * row


def write_card(group: ET.Element, x: int, y: int, out: str) -> None:
    svg = ET.Element(
        f"{{{SVG_NS}}}svg",
        {
            "version": "1.1",
            "width": str(CARD_W),
            "height": str(CARD_H),
            "viewBox": f"{x} {y} {CARD_W} {CARD_H}",
        },
    )
    body = copy.deepcopy(group)
    # the card group is already placed absolutely on the sheet, so an absolute
    # viewBox alone crops the slot out of the sheet -- no extra transform.
    svg.append(body)
    ET.ElementTree(svg).write(out, encoding="UTF-8", xml_declaration=True)


def main() -> int:
    outdir = sys.argv[1] if len(sys.argv) > 1 else "static/cards"
    os.makedirs(outdir, exist_ok=True)

    slots2 = card_slots(DECK2)
    slots1 = card_slots(DECK1)

    count = 0
    for row, suit in ROW_SUIT.items():
        for col, rank in COL_RANK.items():
            x, y = slot_xy(col, row)
            if suit == "d" and rank == "A":
                group = slots1.get((x, y))
            else:
                group = slots2.get((x, y))
            if group is None:
                print(f"!! card {suit}{rank} not found at {x},{y}", file=sys.stderr)
                continue
            write_card(group, x, y, os.path.join(outdir, f"{suit}{rank}.svg"))
            count += 1

    extras = [
        ("back.svg", 13, 0),
        ("back2.svg", 13, 3),
        ("joker_red.svg", 13, 1),
        ("joker_black.svg", 13, 2),
    ]
    for name, col, row in extras:
        x, y = slot_xy(col, row)
        group = slots2.get((x, y))
        if group is None:
            print(f"!! extra {name} not found", file=sys.stderr)
            continue
        write_card(group, x, y, os.path.join(outdir, name))
        count += 1

    print(f"exported {count} cards to {outdir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
