"""Markdown -> the HTML Qt's rich text engine reads.

The Markdown is parsed once by the vendored mistune (`services/markdown/parse.py`);
this module is only the renderer. It emits the *minimal* form of the dialect —
Qt normalises it into the verbose form on the way in, and `reader` recognises
that form on the way out. What the dialect has no form for — raw HTML, a
heading inside a quote — it still shows, and names (`unkept`), because the
editor would not write it back as it is.
"""
import html as _html
import re

from . import dialect
from .siblings import parse, audio, textcolor
from .imagesize import local_path, width_of

RULE = "<hr />"
# Stated on every block: Qt keeps the value per block and hands it back
# untouched, so the form is a fixpoint.
LINE_HEIGHT = "line-height:%d%%;" % dialect.LINE_HEIGHT_PCT
IMAGE_LINE_HEIGHT = ("line-height:%d; -qt-line-height-type:line-distance;"
                     % dialect.IMAGE_LINE_GAP_PX)
# Stated on every block that holds text, and on a blank line so that every
# paragraph has one form: each space of the text is the note's. Without it
# Qt's HTML reader collapses a run of spaces to one and turns a tab, an
# ideographic space or a narrow no-break space into a plain space. Qt's
# export does not repeat it per block (its header keeps white space for the
# whole document), so the reader never sees it.
KEEP_SPACES = "white-space:pre-wrap;"

# An empty block, drawn one line high. It cannot be `<p></p>` (Qt drops a
# block with nothing in it) and it must not be `<p><br /></p>`: the break
# opens a *second* line inside the block, so every deliberate blank line
# would be drawn twice as tall as one. A single non-breaking space is one
# line, one character — the same length as the break, so the caret map is
# unchanged — and `reader` reads it back as a blank line either way.
# Margins zeroed like every paragraph's (block_style): a blank line is one
# line of air, not one line plus Qt's default 12px above and below it.
BLANK = '<p style="margin-top:0px; margin-bottom:0px; %s %s">%s</p>' % (
    KEEP_SPACES, LINE_HEIGHT, dialect.BLANK_PARAGRAPH)

# An image opening a list item is mispainted whether or not a link wraps it
# (measured on 6.11), so the guard below must see through the anchor.
OPENS_WITH_IMAGE = re.compile(r"(?:<a [^>]*>)?<img")

# Inline spans, by AST token type. `mark` and `codespan` are the odd ones
# out: their colours are the caller's, so they are built in `_Renderer.inline`.
INLINE_SPAN = {
    "strong": "font-weight:%d;" % dialect.BOLD_WEIGHT,
    "emphasis": "font-style:italic;",
    "underline": "text-decoration: underline;",
    "strikethrough": "text-decoration: line-through;",
}

# The editor's quote is a paragraph's margins (dialect.is_quote), one level
# deep. A quote of paragraphs is kept; any other block inside one would come
# back unquoted, and a quote inside a quote one level deep. Named as the
# reason for a read-only note names them (see `unkept`).
QUOTED_BLOCK = {
    "heading": "a quoted heading",
    "block_code": "a quoted code block",
    "list": "a quoted list",
    "table": "a quoted table",
    "thematic_break": "a quoted rule",
    "block_quote": "a nested quote",
}
# An item's first block goes on its marker's line. These are drawn below an
# empty marker instead, and read back so they end the list: an item opening
# with code is the one the reader joins back (`- ```), and one opening with
# a list is the same item either way.
ITEM_OPENING = {
    "heading": "a list item opening with a heading",
    "block_quote": "a list item opening with a quote",
    "thematic_break": "a list item opening with a rule",
    "table": "a list item opening with a table",
}
# Named as the reason for a read-only note (see `unkept`).
RESERVED = "a reserved character (U+FFFC, U+FDD0 or U+FDD1)"
# A GitHub alert or an Obsidian callout: a quote opening with `[!NOTE]`.
CALLOUT = re.compile(r"\[![A-Za-z]+\]")


def to_html(markdown, highlight=dialect.DEFAULT_HIGHLIGHT,
            code_background=dialect.DEFAULT_CODE_BACKGROUND,
            code_chip=dialect.DEFAULT_CODE_CHIP, base=""):
    """Markdown text -> HTML for a RichText `TextEdit`. The three colours are
    the ones the document itself carries (a highlight's marker, a code
    block's slab, an inline code chip); theme ink is the display
    highlighter's and never comes here. `base` is the note's own directory,
    for measuring images the note names by a relative path."""
    return render(markdown, highlight, code_background, code_chip, base)[0]


def render(markdown, highlight=dialect.DEFAULT_HIGHLIGHT,
           code_background=dialect.DEFAULT_CODE_BACKGROUND,
           code_chip=dialect.DEFAULT_CODE_CHIP, base=""):
    """(html, unkept): the note's HTML (to_html) and what in it the editor
    cannot write back (unkept), from the one rendering."""
    renderer = _Renderer(highlight, code_background, code_chip, base)
    html = renderer.document(parse(markdown or ""))
    return html, renderer.unkept


def unkept(markdown):
    """What in this Markdown the editor cannot write back as it is, named
    for the reason a read-only note gives — in document order, without
    repeats, and empty when the note can be edited without losing any of
    it. It is the renderer's own account, taken as it renders, so what the
    editor shows and what this reports cannot drift apart. A note holding
    any of it opens read-only, whichever provider it comes from
    (unkept_reason), because the first save would write the editor's
    version over it."""
    return render(markdown)[1]


def unkept_reason(lost):
    """Why a note holding what `unkept` named opens read-only, in the words
    the status line says; "" for a note the editor can write back."""
    if not lost:
        return ""
    named = lost[0] if len(lost) == 1 else ", ".join(lost[:-1]) + " and " + lost[-1]
    return "This note holds %s, which Note Note cannot write back, so it opened read-only" % named


def first_block_kind(tokens):
    """The kind of the first block the document draws: blank lines draw
    nothing, and a quote draws whatever it opens with."""
    for token in tokens or []:
        if token["type"] == "blank_line":
            continue
        if token["type"] == "block_quote":
            return first_block_kind(token.get("children"))
        return token["type"]
    return ""


def _is_callout(tokens):
    """Does this quote open with a callout's `[!TYPE]` marker and go on past
    its line? The editor's quote paragraph would join that line to the
    next, and a quote's second paragraph would become a quote of its own.
    A callout of one line is written back as it is."""
    blocks = [token for token in tokens if token["type"] != "blank_line"]
    if not blocks or blocks[0]["type"] != "paragraph":
        return False
    words = blocks[0].get("children") or []
    if not words or words[0]["type"] != "text" or not CALLOUT.match(words[0]["raw"]):
        return False
    return len(blocks) > 1 or any(word["type"] in ("softbreak", "linebreak") for word in words)


def contains_media(tokens):
    for token in tokens or []:
        if token["type"] in ("image", "audio") or contains_media(token.get("children")):
            return True
    return False


def line_height(tokens):
    """Add a fixed distance to a media line, including when a link or
    another inline style wraps it. Proportional prose height would add 30%
    of a large image's height below the image."""
    return IMAGE_LINE_HEIGHT if contains_media(tokens) else LINE_HEIGHT


class _Renderer:
    def __init__(self, highlight, code_background=dialect.DEFAULT_CODE_BACKGROUND,
                 code_chip=dialect.DEFAULT_CODE_CHIP, base=""):
        self.highlight = highlight
        self.code_background = code_background
        self.code_chip = code_chip
        self.base = base
        self.unkept = []

    def cannot_keep(self, name):
        """Note a construct the editor would not write back as it is."""
        if name not in self.unkept:
            self.unkept.append(name)

    # ---- documents and blocks ------------------------------------------

    def document(self, tokens):
        blocks = self.blocks(tokens)
        # A rule or a table cannot open the document: Qt drops the rule, and
        # puts an empty block above the table on its own. Writing that block
        # ourselves keeps our idea of the document and Qt's identical — which
        # is what the caret map depends on. `reader` takes it away again.
        if blocks and first_block_kind(tokens) in ("thematic_break", "table"):
            blocks.insert(0, BLANK)
        return "\n".join(blocks)

    def blocks(self, tokens, quote=False):
        out = []
        for token in tokens or []:
            out.extend(self.block(token, quote))
        return out

    def block(self, token, quote):
        kind = token["type"]
        if kind == "blank_line":
            return []
        if kind == "heading":
            return [self.heading(token)]
        if kind in ("paragraph", "block_text"):
            return [self.paragraph(token, quote)]
        if kind == "audio":
            return [self.paragraph({"children": [token]}, quote)]
        if kind == "block_quote":
            return self.quote(token)
        if kind == "block_code":
            return self.code(token)
        if kind == "thematic_break":
            return [RULE]
        if kind == "list":
            return [self.list(token, quote)]
        if kind == "table":
            return [self.table(token)]
        if kind == "block_html":
            # The editor cannot hold raw HTML. It is shown as the source it
            # is, so a note held read-only for it still shows all of itself.
            self.cannot_keep("HTML")
            return self.code(token)
        raise ValueError("the editor has no form for a %s block" % kind)

    def quote(self, token):
        """Each paragraph of a quote is a quote paragraph. Whatever else a
        quote holds is drawn without the quote, and reported."""
        children = token.get("children") or []
        for child in children:
            if child["type"] in QUOTED_BLOCK:
                self.cannot_keep(QUOTED_BLOCK[child["type"]])
        if _is_callout(children):
            self.cannot_keep("a callout")
        blocks = self.blocks(children, quote=True)
        return blocks or [self.paragraph({}, True)]

    def heading(self, token):
        level = min(max(token.get("attrs", {}).get("level", 1), 1), 6)
        children = token.get("children")
        span = 'font-size:%s; font-weight:%d;' % (dialect.HEADING_FONT_SIZE[level], dialect.BOLD_WEIGHT)
        if level in dialect.HEADING_VARIANT:
            span += ' font-variant:%s;' % dialect.HEADING_VARIANT[level]
        # Inside a heading the author's bold is written heavier, so that it
        # survives a document where the heading itself is already bold.
        return '<h%d style="%s %s"><span style="%s">%s</span></h%d>' % (
            level, KEEP_SPACES, line_height(children), span, self.inline(children, heavy=True), level)

    def paragraph(self, token, quote):
        children = token.get("children")
        body = self.inline(children)
        # The filler keeps an empty paragraph alive in Qt, with its block
        # format intact: an empty quote is still a place to type a quote.
        if body.strip() in ("", dialect.BLANK_PARAGRAPH):
            body = dialect.BLANK_PARAGRAPH
        return "<p%s>%s</p>" % (self.block_style(quote, children), body)

    def code(self, token):
        """Qt has no <pre>: a code block is consecutive monospace paragraphs
        on the block background that marks them as one (dialect). The visible
        slab is the editor's (NoteEditor, code slabs) — the background here
        is the marker, passed in near-invisible by the app.

        Only the first and last lines get vertical margins: room for the
        slab's padding and a gap to surrounding text, without separating
        the lines inside the code block. The left margin is the text's
        padding inside the slab, which the editor draws reaching CODE_PAD_PX
        back over it; `reader` ignores a code line's margins, so it never
        reads back as an indent.

        The paragraph carries the monospace family itself, not only its
        span: Qt gives text typed into a block whose characters have all
        been deleted the block's own character format, and that format is
        the paragraph's at import (docs/engine-notes.md). Without the family
        there, deleting a line's text and retyping it left a body-font run,
        and the line stopped being code (`reader.is_code`)."""
        # The parser includes one terminating newline. Earlier newlines are
        # empty code lines, including a selected empty paragraph at the end.
        lines = token.get("raw", "").removesuffix("\n").split("\n")
        out = []
        for index, line in enumerate(lines):
            top = dialect.CODE_MARGIN_PX if index == 0 else 0
            bottom = dialect.CODE_MARGIN_PX if index == len(lines) - 1 else 0
            style = ("white-space:pre-wrap; margin-top:%dpx; margin-bottom:%dpx;"
                     " margin-left:%dpx; background-color:%s; font-family:'%s'; %s") % (
                top, bottom, dialect.CODE_PAD_PX, self.code_background, dialect.MONO_FAMILY, LINE_HEIGHT)
            out.append('<p style="%s"><span style="font-family:\'%s\';">%s</span></p>'
                       % (style, dialect.MONO_FAMILY,
                          self.text(line) or dialect.EMPTY_CODE_LINE))
        return out

    def block_style(self, quote, children):
        # Vertical margins are stated on every paragraph, and stated as zero:
        # a block typed into a fresh note carries none, and a bare <p> takes
        # Qt's default 12px, which would re-space the whole note on the first
        # block tool's rebuild (Enter-made lines at the line-height's rhythm,
        # the rewrite a third wider). One line is one Enter; the air between
        # thoughts is the author's own blank line, which the dialect already
        # keeps (BLANK_PARAGRAPH). Same rule the line-height follows: state
        # the form, or Qt's default drifts the typed and the re-rendered note
        # apart.
        height = KEEP_SPACES + " " + line_height(children)
        if quote:
            # Zeroed also so neighbouring quote paragraphs read as one
            # quote — the bar the editor draws over them (NoteEditor, quote
            # bars) spans the run without a gap.
            return (' style="margin-top:0px; margin-bottom:0px;'
                    ' margin-left:%dpx; margin-right:%dpx; %s"'
                    % (dialect.QUOTE_PX, dialect.QUOTE_PX, height))
        return ' style="margin-top:0px; margin-bottom:0px; %s"' % height

    # ---- lists ----------------------------------------------------------

    def list(self, token, quote):
        tag = "ol" if token.get("attrs", {}).get("ordered") else "ul"
        start = token.get("attrs", {}).get("start", 1)
        attrs = ' start="%d"' % start if tag == "ol" and start != 1 else ""
        style = token.get("attrs", {}).get("list_style", "")
        list_indent = token.get("attrs", {}).get("list_indent", 0)
        css = "list-style-type:%s;" % style if style else ""
        if list_indent:
            css += "-qt-list-indent:%d;" % list_indent
        # A list sits flush with the paragraphs around it, as OneNote's do;
        # Qt would give an outer one 12px above and below.
        css += "margin-top:0px;margin-bottom:0px;"
        attrs += ' style="%s"' % css
        return "<%s%s>%s</%s>" % (
            tag, attrs, "".join(self.item(i, quote) for i in token.get("children") or []), tag)

    def item(self, token, quote):
        checked = token.get("attrs", {}).get("checked")
        is_task = token["type"] == "task_list_item"
        children = list(token.get("children") or [])
        body = ""
        body_children = []
        if children and children[0]["type"] in ("block_text", "paragraph"):
            body_children = children.pop(0).get("children") or []
            body = self.inline(body_children).strip()
        elif children and children[0]["type"] in ITEM_OPENING:
            self.cannot_keep(ITEM_OPENING[children[0]["type"]])
        if not body:
            body = dialect.EMPTY_ITEM        # Qt drops an item with no content
        if OPENS_WITH_IMAGE.match(body):
            body = dialect.IMAGE_LEAD + body  # Qt paints a leading image in the wrong place
        # Only the first paragraph belongs on the marker's line. All later
        # blocks stay in source order, including code and further paragraphs.
        continuation = "".join(self.blocks(children, quote))
        css = ' class="%s"' % dialect.CHECK_CLASS[bool(checked)] if is_task else ""
        return '<li%s style="%s %s">%s%s</li>' % (css, KEEP_SPACES, line_height(body_children), body, continuation)

    # ---- tables ---------------------------------------------------------

    def table(self, token):
        rows = []
        for part in token.get("children") or []:
            if part["type"] == "table_head":
                rows.append([self.table_cell(c) for c in part.get("children") or []])
            elif part["type"] == "table_body":
                rows.extend([self.table_cell(c) for c in row.get("children") or []]
                            for row in part.get("children") or [])
        # Qt preserves empty cells without filler text or a line break.
        cells = "".join("<tr>%s</tr>" % "".join('<td style="padding-top:6px;padding-bottom:6px">%s</td>' % c for c in row)
                        for row in rows)
        # cellspacing 0 or every cell's border sits beside the table's own and
        # the grid reads doubled; the padding is what keeps text off the rules.
        # Horizontal padding keeps empty cells at least 20px wide while
        # columns grow with content. Cells retain the original 6px vertically.
        style = "margin-top:%dpx; margin-bottom:%dpx;" % (dialect.TABLE_MARGIN_PX, dialect.TABLE_MARGIN_PX)
        return '<table border="1" cellspacing="0" cellpadding="10" style="%s">%s</table>' % (style, cells)

    # An empty cell still states the line height on its (empty) paragraph.
    # Qt writes it back as a bare cell, so the note is unchanged; without it
    # the editor's normalizeLineHeights gives the cell 130% on the first edit
    # and a row of empty cells grows taller under the reader's eyes.
    def table_cell(self, cell):
        if cell.get("attrs", {}).get("block"):
            body = self.document(cell.get("children"))
            if body != BLANK:
                return body
            return '<p style="%s"></p>' % LINE_HEIGHT
        children = cell.get("children")
        body = self.inline(children)
        if not body:
            return '<p style="%s"></p>' % LINE_HEIGHT
        return '<p style="%s %s">%s</p>' % (KEEP_SPACES, line_height(children), body)

    # ---- inline ---------------------------------------------------------

    def inline(self, tokens, heavy=False, foreground=""):
        out = []
        for token in tokens or []:
            kind = token["type"]
            if kind == "text":
                out.append(self.text(token.get("raw", "")))
            elif kind == "codespan":
                # The mono family is the dialect — a mono span IS a code span
                # (`reader`); the chip beside it is only for the eye, and the
                # reader answers the backticks before it looks at any colour.
                style = "font-family:'%s';" % dialect.MONO_FAMILY
                if self.code_chip != "transparent":
                    style += " background-color:%s;" % self.code_chip
                out.append(self.span(style, self.text(token.get("raw", ""))))
            elif kind == "strong":
                weight = dialect.HEAVY_WEIGHT if heavy else dialect.BOLD_WEIGHT
                out.append(self.span("font-weight:%d;" % weight, self.inline(token.get("children"), heavy, foreground)))
            elif kind in INLINE_SPAN:
                out.append(self.span(INLINE_SPAN[kind], self.inline(token.get("children"), heavy, foreground)))
            elif kind == "text_color":
                out.append(textcolor.span(token["attrs"]["color"], self.inline(token.get("children"), heavy, token["attrs"]["color"])))
            elif kind == "mark":
                out.append(self.span("background-color:%s;" % self.highlight,
                                     self.inline(token.get("children"), heavy, foreground)))
            elif kind == "link":
                url = token.get("attrs", {}).get("url", "")
                # Disable Qt's default blue brush; theme ink belongs to the
                # display highlighter. An enclosing authored color still wins.
                style = "color:%s;" % foreground if foreground else "-qt-foreground:none;"
                out.append('<a href="%s" style="%s">%s</a>'
                           % (_html.escape(url, quote=True), style,
                              self.inline(token.get("children"), heavy, foreground)))
            elif kind == "image":
                # mistune keeps an image's alt text in its children, the way a
                # link keeps its label — not in attrs. The width is in attrs:
                # `parse` folds a `{width=N}` marker into the token.
                attrs = token.get("attrs", {})
                url = attrs.get("url", "")
                alt = "".join(c.get("raw", "") for c in token.get("children") or [] if c["type"] == "text")
                out.append('<img src="%s" alt="%s"%s />' % (_html.escape(url, quote=True),
                                                            _html.escape(alt, quote=True),
                                                            self.image_width(url, attrs.get("width", 0))))
            elif kind == "audio":
                attrs = token["attrs"]
                source = audio.display_source(attrs["url"], attrs["title"], attrs.get("id", ""))
                out.append('<img src="%s" width="%d" height="%d" />' % (
                    _html.escape(source, quote=True), audio.DISPLAY_WIDTH, audio.DISPLAY_HEIGHT))
            elif kind == "linebreak":
                out.append("<br />")
            elif kind == "softbreak":
                out.append(" ")
            elif kind == "inline_html":
                # Shown as the source it is, like raw HTML on a block of its own.
                self.cannot_keep("HTML")
                out.append(self.text(token.get("raw", "")))
            else:
                raise ValueError("the editor has no form for %s" % kind)
        return "".join(out)

    def image_width(self, url, width):
        """A width the note states is the author's and is honoured as given;
        without one, a local image wider than the pane gets the display cap
        (dialect.MAX_IMAGE_DISPLAY — display only, `reader` drops it)."""
        if width:
            return ' width="%d"' % width
        natural = width_of(local_path(url, self.base))
        return (' width="%d"' % dialect.MAX_IMAGE_DISPLAY) if natural > dialect.MAX_IMAGE_DISPLAY else ""

    def text(self, raw):
        """Note text as the HTML that shows it. A character Qt keeps for
        its own structure is shown too, and reported (dialect)."""
        if dialect.RESERVED_CHARACTERS.search(raw):
            self.cannot_keep(RESERVED)
        return _html.escape(raw, quote=False)

    def span(self, style, body):
        return '<span style="%s">%s</span>' % (style, body)
