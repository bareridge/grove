"""A made-up logo for grove tui's header, in the shape a pack's logo has:
PIXELS, two pixels to a terminal cell (top and bottom half), each character a
colour in PALETTE at its index in CODES, a space the terminal's own background;
LINE the logo in one line. tests/pack/pack.json's "logo" names this file."""

LINE = [("▁", "#8a9099", False), ("▃", "#71b2c8", False), (" ACME", "#6098e2", True), (" TOOLS", "#e86246", True)]

CODES = "0123"

PALETTE = ["#083355", "#6098e2", "#71b2c8", "#e86246"]

PIXELS = [
    "  11  ",
    " 1221 ",
    "123321",
    " 3  3",
    "",
]
