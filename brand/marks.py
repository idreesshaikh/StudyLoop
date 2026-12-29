"""The study framework's marks: one tile, one line style, one accent per tool (brand/README.md).

Usage: python3 marks.py OUTPUT_FOLDER
"""

import math
import sys
from pathlib import Path

INK = "#f5f5f7"
ACCENT = {
    "studyloop": "#0A84FF",
    "studygaze": "#63E6E2",
    "studytrace": "#FF9F0A",
    "studycode": "#BF5AF2",
    "studybrowser": "#FF453A",
    "studyagent": "#30D158",
}
NAME = {
    "studyloop": "StudyLoop",
    "studygaze": "StudyGaze",
    "studytrace": "StudyTrace",
    "studycode": "StudyCode",
    "studybrowser": "StudyBrowser",
    "studyagent": "StudyAgent",
}


def _arc(cx, cy, r, a0, a1):
    p = lambda a: (
        cx + r * math.cos(math.radians(a)),
        cy + r * math.sin(math.radians(a)),
    )
    (x0, y0), (x1, y1) = p(a0), p(a1)
    return f"M{x0:.2f} {y0:.2f}A{r} {r} 0 1 1 {x1:.2f} {y1:.2f}"


_DOT = (16 + 8 * math.cos(math.radians(-45)), 16 + 8 * math.sin(math.radians(-45)))
# (white line glyph, accent element). The accent is a dot (fill) or a line (stroke).
GLYPH = {
    "studyloop": (
        f'<path d="{_arc(16, 16, 8, -18, 288)}"/>',
        ("dot", f'cx="{_DOT[0]:.2f}" cy="{_DOT[1]:.2f}" r="2.6"'),
    ),
    "studygaze": (
        '<path d="M5.5 16C9 10.2 12.4 8.6 16 8.6S23 10.2 26.5 16C23 21.8 19.6 23.4 16 23.4S9 21.8 5.5 16Z"/>',
        ("dot", 'cx="16" cy="16" r="3.6"'),
    ),
    "studytrace": (
        '<path d="M5.5 17.5H10L13 10.5L17.5 22L20.5 15H23"/>',
        ("dot", 'cx="24.6" cy="15" r="2.4"'),
    ),
    "studycode": (
        '<path d="M11.5 10L6 16L11.5 22M20.5 10L26 16L20.5 22"/>',
        ("line", 'd="M16 10.5V21.5"'),
    ),
    "studybrowser": (
        '<rect x="5.5" y="7.5" width="21" height="17" rx="3.2"/><path d="M5.5 12.3H26.5"/>',
        ("dot", 'cx="16" cy="18.4" r="3"'),
    ),
    "studyagent": (
        '<path d="M7.5 10.5L13 16L7.5 21.5"/>',
        ("line", 'd="M16.5 21.5H24.5"'),
    ),
}


def _accent(tool, colour):
    kind, attrs = GLYPH[tool][1]
    return (
        f'<circle {attrs} fill="{colour}" stroke="none"/>'
        if kind == "dot"
        else f'<path {attrs} stroke="{colour}"/>'
    )


def _lines(tool, ink, accent):
    return (
        f'<g fill="none" stroke="{ink}" stroke-width="2.25" stroke-linecap="round" stroke-linejoin="round">'
        f"{GLYPH[tool][0]}{_accent(tool, accent)}</g>"
    )


TILE = (
    '<defs><linearGradient id="{id}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2e2e31"/>'
    '<stop offset="1" stop-color="#18181a"/></linearGradient></defs>'
    '<rect width="32" height="32" rx="7.2" fill="url(#{id})"/>'
)
# A hairline keeps small icons apart from dark tab bars and docks; the macOS icon has its shadow instead.
EDGE = '<rect x=".25" y=".25" width="31.5" height="31.5" rx="6.95" fill="none" stroke="#fff" stroke-opacity=".12" stroke-width=".5"/>'


def tile(tool):
    """The icon: the glyph on the tile. For favicons, extension and app icons."""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" role="img" aria-label="{NAME[tool]}">'
        f"{TILE.format(id=tool + '-tile')}{EDGE}{_lines(tool, INK, ACCENT[tool])}</svg>\n"
    )


def glyph(tool, mono=False):
    """The glyph alone, in the text colour; the accent keeps its colour unless ``mono`` (VS Code's activity bar)."""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" aria-hidden="true">'
        f"{_lines(tool, 'currentColor', 'currentColor' if mono else ACCENT[tool])}</svg>\n"
    )


def macos(tool):
    """Apple's macOS icon grid: a 824-point tile on a 1024 canvas, with its shadow."""
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024">'
        '<defs><filter id="s" color-interpolation-filters="sRGB" x="-8%" y="-8%" width="116%" height="120%">'
        '<feDropShadow dx="0" dy=".4" stdDeviation=".45" flood-color="#000" flood-opacity=".3"/></filter></defs>'
        f'<g transform="translate(100 100) scale(25.75)" filter="url(#s)">{TILE.format(id="mac")}</g>'
        f'<g transform="translate(100 100) scale(25.75)">{_lines(tool, INK, ACCENT[tool])}</g></svg>\n'
    )


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    for tool in GLYPH:
        (out / f"{tool}.svg").write_text(tile(tool))
        (out / f"{tool}-glyph.svg").write_text(glyph(tool))
        (out / f"{tool}-mono.svg").write_text(glyph(tool, mono=True))
        (out / f"{tool}-macos.svg").write_text(macos(tool))
