"""The EpicStaff octopus the terminal UI opens with, as pixel art drawn in half blocks.

`PIXELS` is the logo (`frontend/public/logo.svg`) hand-drawn on a grid: `#` is the accent purple,
`.` the background, `L` and `R` the left and right eye (as the viewer sees them). Two pixel rows
make one line of text: a cell is `█` (both purple), `▀` (top), `▄` (bottom) or a space. Each eye
fills whole cells of one text line, so it can blink alone: a closed eye is the lower half of its
cells, a lid.

No Textual and no Rich here: the screen colours the lines.
"""

PIXELS = (
    "..........######..........",
    "........##......##........",
    ".......#..........#.......",
    "......#............#......",
    "......#............#......",
    "......#............#......",
    "......#.LL......RR.#......",
    "......#..LLL..RRR..#......",
    ".......#..........#.......",
    "..####..##......##..####..",
    ".#....#...######...#....#.",
    "#..##..#..#....#..#..##..#",
    "#.#..#..#..#..#..#..#..#.#",
    "#.#..#..#..#..#..#..#..#.#",
    ".#..#..#...#..#...#..#..#.",
    "....#..#...#..#...#..#....",
    "...#..#...#....#...#..#...",
    "...#..#...#....#...#..#...",
    "....##...#......#...##....",
    ".........#......#.........",
    "..........##..##..........",
    "..........................",
)
WIDTH = len(PIXELS[0])
HEIGHT = len(PIXELS) // 2
"""In text cells."""
ACCENT = "#685fff"
BACKGROUND = "#212325"
LEFT_EYE = "L"
_FILLED = frozenset("#LR")


def lines(*, left_eye_closed: bool = False) -> list[str]:
    """The octopus as lines of text, the left eye shut when `left_eye_closed`."""
    drawn = []
    for row in range(HEIGHT):
        top, bottom = PIXELS[2 * row], PIXELS[2 * row + 1]
        cells = []
        for column in range(WIDTH):
            upper, lower = top[column], bottom[column]
            if left_eye_closed and LEFT_EYE in (upper, lower):
                cells.append("▄")
                continue
            cells.append(_cell(upper in _FILLED, lower in _FILLED))
        drawn.append("".join(cells))
    return drawn


def _cell(upper: bool, lower: bool) -> str:
    if upper and lower:
        return "█"
    if upper:
        return "▀"
    return "▄" if lower else " "
