#!/usr/bin/env python3
"""Export individual card SVGs from a KDE card-deck SVG (svgz).

The KDE "standard" deck (and others) stores every card as an element with an
id of the form ``<rank>_<suit>`` where rank is one of
1 (ace), 2..10, jack, queen, king and suit is spade, heart, club, diamond.
The card back has the id ``card_back``.

This script uses Inkscape in headless mode to cut every card into its own SVG
file.  By default the output goes to ``tools/cards_src/standard`` -- that is
the spare KDE deck kept as source material; the cards the game actually shows
live in ``static/cards`` and are cut by ``tools/export_atlas.py``.  Naming of
outputs: ``<suit-letter><rank>.svg`` with suit letters s/h/c/d and ranks
A,2..10,J,Q,K, plus ``back.svg``.

Usage:
    python3 tools/export_cards.py [deck.svgz] [outdir]
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile

RANK_TO_CODE = {
    "1": "A",
    "2": "2",
    "3": "3",
    "4": "4",
    "5": "5",
    "6": "6",
    "7": "7",
    "8": "8",
    "9": "9",
    "10": "10",
    "jack": "J",
    "queen": "Q",
    "king": "K",
}
SUIT_TO_CODE = {
    "spade": "s",
    "heart": "h",
    "club": "c",
    "diamond": "d",
}

INKSCAPE = shutil.which("inkscape")


def svgz_to_svg(path: str) -> str:
    """Return a path to a plain .svg for *path* (which may be .svgz)."""
    if path.endswith(".svgz"):
        tmp = tempfile.NamedTemporaryFile(suffix=".svg", delete=False)
        tmp.close()
        with open(path, "rb") as src, open(tmp.name, "wb") as dst:
            import gzip

            dst.write(gzip.decompress(src.read()))
        return tmp.name
    return path


def export(svg: str, element_id: str, out: str) -> None:
    subprocess.run(
        [
            INKSCAPE,
            svg,
            f"--export-id={element_id}",
            "--export-id-only",
            "--export-type=svg",
            f"--export-filename={out}",
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def main() -> int:
    if INKSCAPE is None:
        print("inkscape not found in PATH", file=sys.stderr)
        return 1
    src = sys.argv[1] if len(sys.argv) > 1 else "/usr/share/carddecks/svg-standard/standard.svgz"
    here = os.path.dirname(os.path.abspath(__file__))
    outdir = sys.argv[2] if len(sys.argv) > 2 else os.path.join(here, "cards_src", "standard")
    os.makedirs(outdir, exist_ok=True)
    svg = svgz_to_svg(src)

    count = 0
    for suit, scode in SUIT_TO_CODE.items():
        for rank, rcode in RANK_TO_CODE.items():
            element = f"{rank}_{suit}"
            name = f"{scode}{rcode}.svg"
            export(svg, element, os.path.join(outdir, name))
            count += 1
    export(svg, "card_back", os.path.join(outdir, "back.svg"))
    count += 1
    print(f"exported {count} cards to {outdir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
