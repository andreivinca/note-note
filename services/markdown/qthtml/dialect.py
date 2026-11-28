"""The HTML dialect Qt's rich text engine round-trips.

A `TextEdit` with `textFormat: RichText` holds a QTextDocument: assigning
`text` runs Qt's HTML reader, `getFormattedText()` runs its writer. The
writer emits **appearance, not semantics** — a heading comes back as a font
size, a quote as paragraph margins, a code block as a font family. This
module is the one place that vocabulary is written down: `writer` emits it,
`reader` recognises it, and nothing else needs to know it.

Measured on Qt 6.11 (docs/engine-notes.md). The document reaches a fixpoint
after one pass, so these are the values that come *back*, not merely the ones
we send.
"""
import re

# Headings survive as a font size on a span; the tag does not survive at all
# for the document's first block, so size is the only reliable signal. Qt
# keeps exactly these five size keywords (measured on 6.11: `x-small` and
# below, `smaller`, `larger` and `em` sizes all come back as no size), so the
# sixth level shares the fifth's size and is told apart by small capitals,
# which Qt keeps as well and nothing else in the dialect writes.
HEADING_FONT_SIZE = {1: "xx-large", 2: "x-large", 3: "large", 4: "medium", 5: "small", 6: "small"}
FONT_SIZE_HEADING = {"xx-large": 1, "x-large": 2, "large": 3, "medium": 4, "small": 5}
HEADING_VARIANT = {6: "small-caps"}

BOLD_WEIGHT = 700
# A heading is drawn bold, so bold *inside* one has to be heavier or it cannot
# be told from the heading itself: 700 there is the heading, 900 is the author.
HEAVY_WEIGHT = 900
MONO_FAMILY = "monospace"

# One "increase indent" step, and the margins Qt gives a <blockquote>. A quote
# is the pair (both margins set); an indent sets the left one only.
INDENT_PX = 36
QUOTE_PX = 40

# Checkbox state rides on the list item's class attribute.
CHECK_CLASS = {False: "unchecked", True: "checked"}
CLASS_CHECK = {name: state for state, name in CHECK_CLASS.items()}

# Qt drops a list item with no content — and takes the whole list's checkbox
# markers with it — so an empty checkbox carries one non-breaking space.
EMPTY_ITEM = "\u00a0"

# An empty line inside a code block carries one non-breaking space *inside*
# the monospace span. A `<br />` there is not enough: Qt drops the span around
# a bare break, the line stops being monospace, and the block reads back as
# two blocks with a blank between them. `reader` strips the filler from a code
# line's ends, so it never reaches the note — and neither does one left over
# from typing beside it.
EMPTY_CODE_LINE = "\u00a0"

# Markdown has no empty paragraph, so a deliberate blank line is stored on
# disk as a paragraph holding this character, and shown as an empty one.
BLANK_PARAGRAPH = "\u00a0"

# Nor a paragraph indent: an indented paragraph starts with this per level,
# the form the providers already translate into a real indent
# (docs/decisions.md, "Indent on plain text is non-breaking spaces").
INDENT_TEXT = BLANK_PARAGRAPH * 4

# An image that is the very first thing in a list item is painted ~200px too
# high by Qt's text engine (measured on 6.11; a paragraph is fine, and so is
# the same item once anything precedes the image). One non-breaking space in
# front of it is invisible and enough; `reader` strips it again.
IMAGE_LEAD = "\u00a0"

# Qt renders an image at natural size and clips at the pane, so an image that
# names no width of its own gets this display width when it is larger. The cap
# is display only and must never reach the note: a width the *author* chose
# (the corner handle, `![x](y){width=N}` in a note) rides the same `width`
# attribute, so the two are told apart by this number — `writer` applies the
# cap only to a large image with no stated width, and `reader` drops a width
# that equals the cap on an image the cap would have applied to. The one
# ambiguity — an author dragging a large image to exactly this width — reads
# as the cap and stays out of the note, which displays identically here and
# merely leaves the backend's own size unchanged.
# Mirrored by `maxImageDisplay` in ui/NoteEditor.qml, which fits a fresh
# paste to the same number.
MAX_IMAGE_DISPLAY = 640

DEFAULT_HIGHLIGHT = "#f9e2af"
# Theme ink — the text over a highlight, a link's colour, a quote's — is
# painted by the display highlighter, outside the saved QTextDocument; the
# writer is never told it. Every real foreground brush can therefore be an
# author's text colour, even when it happens to equal a theme colour.

# The marker behind a code block. This one is dialect, not decoration: an
# all-monospace paragraph WITH a block background — and without a quote's
# margins — is a code block; all-monospace without one is a paragraph of
# inline code (before the marker, `x` alone on a line came back as a fenced
# block), and on a quote's margins it is a quote of inline code. Qt keeps
# the background on the paragraph and copies it onto no existing span
# (measured on 6.11), so it never collides with the highlight, whose
# background sits on spans. Only its *presence* means anything: the marker
# is transparent (a transparent background is still a brush, and Qt round-
# trips `background-color:transparent`), and the editor draws the visible
# slab itself, over the document (NoteEditor, code slabs). Even a faint
# real colour here would show: Qt Quick paints a block background for the
# first block of a run but not for blocks split from it (measured on 6.11).
DEFAULT_CODE_BACKGROUND = "transparent"

# The chip behind an inline code span — the tinted patch that makes `code`
# read as code in prose. Display only, like the link's colour: `writer`
# states it beside the mono family, and `reader` answers backticks for any
# mono span before it ever looks at a background (runs()), so the chip is
# never mistaken for a highlight and never reaches the note. The app passes
# the code slab's own recipe made opaque (Workspace.qml, codeChipColour — Qt's
# HTML writer keeps a colour but drops its alpha); this default writes no
# background at all, so a bare conversion stays as it always was.
DEFAULT_CODE_CHIP = "transparent"

# The text's padding inside that slab: code lines carry it as a left margin
# (readers ignore a code line's margins), and the editor draws the slab
# reaching the same distance back over it.
CODE_PAD_PX = 14

# The slab extends 8px above and below its text. A 20px outer margin leaves
# 12px of clear space between the slab and neighbouring paragraphs. Only
# the first and last code lines carry it; lines inside the block stay tight.
# Mirrored in cpp/dialect.h, for normalizeCodeMargins.
CODE_MARGIN_PX = 20

# Match the code slab's visible clearance: its 20px margin minus the 8px
# background padding. A table's border already bounds its visible surface.
TABLE_MARGIN_PX = 12

# How tall a line is drawn: prose gets a little air over the font's natural
# line. A line holding an image gets a fixed 8px beyond its natural height;
# proportional 130% would add 30% of the image's height below it. Qt's
# LineDistanceHeight expresses that fixed distance directly. Display only,
# like the quote's ink: `writer` states it on every block because Qt keeps the
# value per block (one stated on <body> does not reach list items), and
# `reader` never reads it.
# `normalizeLineHeights` in cpp/textblocks.h applies the same rule to blocks
# born outside `writer` (typing into an empty note or pasting from outside).
LINE_HEIGHT_PCT = 130
IMAGE_LINE_GAP_PX = 8


# Characters Qt's document keeps for its own structure: U+FFFC stands for an
# embedded object, U+FDD0 and U+FDD1 for a frame's edges (measured on 6.12:
# text holding U+FFFC is shown, but Qt's HTML writer drops the run around
# it, and it splits the block at the other two). A note holding one cannot
# be written back as it is, which is how `writer` reports it.
RESERVED_CHARACTERS = re.compile("[\ufffc\ufdd0\ufdd1]")


# Qt's writer brackets its output with these; on the way back *in* they make
# Qt treat the HTML as a pasted fragment, which merges the first block into the
# cursor's block and silently drops its format (a heading becomes a paragraph,
# a list stops being a list). Strip them from anything handed back to Qt.
FRAGMENT_MARKERS = re.compile(r"<!--(?:Start|End)Fragment-->")


def strip_fragment_markers(html):
    return FRAGMENT_MARKERS.sub("", html or "")


def style_map(value):
    """A `style` attribute as a dict: `font-size:large; font-weight:700`."""
    out = {}
    for part in (value or "").split(";"):
        name, sep, val = part.partition(":")
        if sep:
            out[name.strip().lower()] = val.strip().lower()
    return out


def px(value, default=0):
    """`36px` -> 36. Qt writes px everywhere; anything else is not ours."""
    try:
        return int(float(str(value).strip().rstrip("px").strip()))
    except (TypeError, ValueError):
        return default


def indent_level(style):
    """Indent steps on a block, ignoring the margins that mean "quote"."""
    if is_quote(style):
        return 0
    return max(0, px(style.get("margin-left")) // INDENT_PX)


def is_quote(style):
    """Qt has no blockquote: it is a paragraph inset from *both* sides."""
    return px(style.get("margin-left")) >= QUOTE_PX and px(style.get("margin-right")) >= QUOTE_PX


def heading_level(style):
    """The heading level a span's font size stands for, or 0."""
    level = FONT_SIZE_HEADING.get(style.get("font-size", ""), 0)
    if level == 5 and style.get("font-variant") == HEADING_VARIANT[6]:
        return 6
    return level


def is_bold(style, minimum=BOLD_WEIGHT):
    """Bold, at or above the weight that counts as bold in this context."""
    weight = style.get("font-weight", "")
    if weight in ("bold", "bolder"):
        return minimum <= BOLD_WEIGHT
    try:
        return int(weight) >= minimum
    except ValueError:
        return False


def font_families(style):
    """The families a style names, unquoted, in order."""
    return [name.strip().strip("'\"") for name in style.get("font-family", "").split(",") if name.strip()]


def is_mono(style):
    """A run is code when the generic family is among the families it names,
    exactly — a note face whose name holds "mono" is prose (ui/Dialect.js,
    hasMonoFamily, applies the same rule to the live document)."""
    return MONO_FAMILY in font_families(style)


def has_block_background(style):
    """The slab behind a code block, whatever colour the theme gave it."""
    return "background-color" in style
