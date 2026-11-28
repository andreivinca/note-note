"""The HTML Qt's rich text engine writes -> Markdown.

Qt's writer keeps appearance, not semantics, so this is where appearance is
read back as meaning: a font size becomes a heading, both margins become a
quote, a monospace run becomes code. What each appearance means is named in
`dialect`, which `writer` emits; how the meaning is written as Markdown —
which lines a list item, a break or a code block takes — is this module's.

The unit of work is a *chunk* — one or more Markdown lines plus the kind of
block that produced them — because two neighbouring monospace paragraphs are
one fenced code block, and that can only be seen once both have been read.

The result is then verified: it is re-parsed, and if the note's text would
read back different — a character added, lost or swallowed as a marker; white
space aside — the whole document is rendered again with strict escaping.
Under-escaping is the failure that silently edits someone's note, so it is
the one checked for; a change of structure that keeps the text is not seen
by the check, and is what the escapes themselves must get right.
"""
import re
from itertools import groupby

from . import dialect
from .siblings import parse, walk_text, audio, htmltree, htmltables, liststyles, mdtext, textcolor, UNDERLINE_PATTERN
from .imagesize import local_path, width_of

# Marks the inline reader as being inside a heading: there, the heading's own
# weight is not bold, and only the heavier weight the writer uses is.
IN_HEADING = frozenset({"heading"})

# Inline markers, applied outermost first: the style, its Markdown delimiter,
# and the HTML tag that says the same where the delimiter cannot — inside a
# word, or beside punctuation that keeps it from opening or closing (parse.py
# reads both). `code` is not here: a code span takes no formatting inside it.
INLINE_MARKERS = (
    ("highlight", "==", "mark"),
    ("bold", "**", "strong"),
    ("italic", "*", "em"),
    ("underline", "_", "u"),
    ("strike", "~~", "s"),
)
UNDERLINE = re.compile(UNDERLINE_PATTERN)


# A list can break into the paragraph above it only with an item that has
# text and, numbered, counts from 1 (CommonMark's rule, which the parser
# follows). Below any other, the paragraph's text reads on: a bare `-` as a
# setext underline that makes the paragraph a heading, `2. b` as words.
INTERRUPTING_ITEM = re.compile(r"[ \t]*(?:[-+*]|1[.)])[ \t]+\S")

# A line holding nothing but the break that ends it, written as a backslash
# break: a line of spaces is a blank line, which ends the block.
EMPTY_LINE = "\\"
# The two spaces that end a line before a break.
BREAK = "  "

NO_BLOCK = -1
CELL_BLOCK_TAGS = frozenset({"p", "pre", "div", "h1", "h2", "h3", "h4", "h5", "h6"})
LIST_BLOCK_TAGS = frozenset({"p", "div", "h1", "h2", "h3", "h4", "h5", "h6",
                             "ul", "ol", "blockquote", "table", "hr"})


def to_markdown(html, base=""):
    """HTML from a RichText `TextEdit` -> Markdown text, as it belongs on
    disk. It is `convert`'s `note`, the one answer the editor saves, so
    what the tests certify through this call is what ships."""
    return convert(html, base)["note"]


def as_note(markdown):
    """Markdown as it belongs on disk: trailing blank lines are the editor's
    (the line the caret parks on after leaving a block), not the note's, so
    they come off here — and only here. The caret map keeps them, because it
    must name every line the caret can be on; trimming there sent block
    tools to the line above whenever the caret sat on a trailing blank."""
    lines = markdown.rstrip("\n").split("\n") if markdown else []
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines) + "\n" if lines else ""


def convert(html, base="", as_text=None):
    """Markdown plus the line -> block map the editor needs for the caret.

        {"markdown": str, "note": str, "blocks": [int], "kinds": [str], "count": int}

    `markdown` names every line the caret can be on, for the block tools;
    `note` is the same text as it belongs on disk (`as_note`), for the save.
    `blocks[i]` is the index of the document paragraph line `i` came from,
    counted the way Qt counts them (docs/engine-notes.md): every paragraph,
    list item, table cell and rule is one, in document order. `kinds[i]`
    says what line `i` is — "text", "heading", "blank", "rule", "item",
    "code" (a fenced block, fences included), "table" (a row), "html" (a
    nested table, kept as HTML), "list_html" (a styled list) or "separator" (the blank between blocks)
    — so the editor never parses the Markdown it was just handed
    (ui/MarkdownBlocks.js). `base` is the
    note's own directory — how a relative image is measured, the same way
    `writer` measures it (see `_Reader.image_width`).

    `as_text` is a document block index: the code block holding it is read
    as the paragraphs its lines would be — the code block tool toggling off
    (ui/tools/CodeBlock.qml), which is a read with this one instruction
    and a re-render. Every other block reads as it always does.
    """
    tree = htmltree.parse(dialect.strip_fragment_markers(html))
    result = _Reader(strict=False, base=base, as_text=as_text).render(tree)
    if _loses_text(result["markdown"], tree):
        result = _Reader(strict=True, base=base, as_text=as_text).render(tree)
    if _loses_text(result["markdown"], tree):
        raise ValueError("the document cannot be saved without changing its text")
    result["note"] = as_note(result["markdown"])
    return result


class _Chunk:
    """Markdown lines, plus the document paragraph each line came from and
    what each line is.

    The toolbar works in Markdown lines but the caret lives at a document
    position, so every line remembers its block. `NO_BLOCK` marks a line that
    is not one — the blank line between two blocks, or a table's `---` row.
    `kinds` is the chunk's kind on every line unless said otherwise (a list
    holds items, blanks and fenced code, each line its own).
    """
    __slots__ = ("kind", "lines", "blocks", "kinds")

    def __init__(self, kind, lines, blocks=None, kinds=None):
        self.kind = kind
        self.lines = lines
        self.blocks = blocks if blocks is not None else [NO_BLOCK] * len(lines)
        self.kinds = kinds if kinds is not None else [kind] * len(lines)


class _Reader:
    def __init__(self, strict=False, base="", as_text=None):
        self.strict = strict
        self.base = base
        self.as_text = as_text
        self.next_block = 0
        self.table_depth = 0

    def render(self, body):
        chunks = self.prepare(_drop_leading_spacer(self.walk(body)))
        return _join(chunks, self.next_block)

    def prepare(self, chunks):
        chunks = _merge_code(chunks)
        if self.as_text is not None:
            chunks = self.unfence(chunks)
        return _fence(chunks)

    def unfence(self, chunks):
        """The code block holding block `as_text`, read as paragraphs. Each
        line keeps its block: its text escaped the way any paragraph's is,
        an empty line as the dialect's blank — so the document that comes
        back has the same blocks with the same characters in them, and the
        caret's position means what it did."""
        out = []
        for chunk in chunks:
            if chunk.kind != "code" or self.as_text not in chunk.blocks:
                out.append(chunk)
                continue
            for line, block in zip(chunk.lines, chunk.blocks):
                if line:
                    out.append(_Chunk("text", [self.text_line(line)], [block]))
                else:
                    out.append(_Chunk("blank", [dialect.BLANK_PARAGRAPH], [block]))
        return out

    def take(self, count=1):
        """Claim the next `count` document blocks and return the first."""
        first = self.next_block
        self.next_block += count
        return first

    # ---- blocks ---------------------------------------------------------

    def walk(self, node):
        out = []
        index = 0
        while index < len(node.children):
            child = node.children[index]
            index += 1
            if child.tag not in ("ul", "ol"):
                out.extend(self.block(child))
                continue
            # Qt closes the list after its final numbered/bulleted block.
            # Any remaining continuation paragraphs follow the closing tag
            # and carry their list membership only in -qt-block-indent.
            trailing = []
            while index < len(node.children):
                following = node.children[index]
                if following.tag is None and not (following.text or "").strip():
                    index += 1
                    continue
                style = dialect.style_map(following.style)
                if dialect.px(style.get("-qt-block-indent")) <= 0:
                    break
                trailing.append(following)
                index += 1
            out.append(self.list(child, trailing=trailing))
        return out

    def block(self, node):
        if node.tag is None:
            text = (node.text or "").strip()
            return [_Chunk("text", [self.text_line(text)])] if text else []
        if node.tag == "hr":
            return [_Chunk("rule", ["---"], [self.take()])]
        if node.tag in ("ul", "ol"):
            return [self.list(node)]
        if node.tag == "table":
            lines, blocks, kind = self.table(node)
            return [_Chunk("table", lines, blocks, [kind] * len(lines))]
        if node.tag == "blockquote":
            # Qt writes a quote as margins, never as a tag; this is for HTML
            # from elsewhere.
            inner = self.walk(node)
            return [_Chunk("text",
                           ["> " + line for chunk in inner for line in chunk.lines],
                           [block for chunk in inner for block in chunk.blocks])]
        if node.tag in ("p", "h1", "h2", "h3", "h4", "h5", "h6", "div"):
            return self.paragraph(node)
        if node.tag == "pre":
            # Not the dialect's code (a paragraph on the code marker, which
            # Qt never writes as <pre>), but a block pasted from a page: Qt
            # keeps it as one <pre> per line, and each is a code line.
            text = self.plain(node.children)
            lines = [_code_line(line) for line in text.split("\n")] if text.strip("\n") else [""]
            return [_Chunk("code", lines, [self.take()] * len(lines))]
        return self.walk(node)                         # a wrapper we don't model

    def paragraph(self, node):
        at = self.take()
        style = dialect.style_map(node.style)
        body = self.inline(node.children)

        if not body.strip():
            if dialect.is_quote(style):
                return [_Chunk("text", ["> " + dialect.BLANK_PARAGRAPH], [at])]
            # An empty block still carrying the code marker is an empty line
            # *inside* a code block — the one typing Enter there makes — not
            # a blank between blocks: read it as code or the fence splits.
            if dialect.has_block_background(style):
                return [_Chunk("code", [""], [at])]
            return [_Chunk("blank", [dialect.BLANK_PARAGRAPH], [at])]

        level = self.heading_level(node, style)
        # Bold off leaves Qt's heading tag and size behind. Saving those as
        # a Markdown heading would restore its default bold on reopening.
        # Read a block with any regular text as prose, keeping the remaining
        # inline formatting instead of discarding the author's weight edit.
        if level and not _has_regular_text(node.children, dialect.is_bold(style)):
            head = self.inline(node.children, IN_HEADING).strip()
            return [_Chunk("heading", ["#" * level + " " + mdtext.escape_heading_end(head)], [at])]

        if self.is_code(node, style):
            lines = [_code_line(line) for line in self.plain(node.children).split("\n")]
            return [_Chunk("code", lines, [at] * len(lines))]

        quote = dialect.is_quote(style)
        prefix = "> " if quote else dialect.INDENT_TEXT * dialect.indent_level(style)
        # A blank line's filler with text typed in front of it (the editor
        # keeps the caret ahead of the filler): the same leftover a code
        # line sheds, never the author's, so off it comes. Only the tail —
        # a *leading* U+00A0 run is an indent (dialect.INDENT_TEXT), not a filler.
        if body.endswith(dialect.BLANK_PARAGRAPH):
            body = body[:-1]
        lines = []
        for line in _break_lines(body):
            # An empty line takes no indent: there is nothing on it to indent.
            if line == EMPTY_LINE and not quote:
                lines.append(line)
            else:
                lines.append(prefix + mdtext.escape_line_start(line))
        return [_Chunk("text", lines, [at] * len(lines))]

    def heading_level(self, node, style):
        """A heading is a font size — on the block, or on a span covering it."""
        if node.tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            return int(node.tag[1])
        level = dialect.heading_level(style)
        if level:
            return level
        spans = [c for c in node.children if c.tag == "span"]
        loose = "".join(c.text or "" for c in node.children if c.tag is None)
        if len(spans) == 1 and not loose.strip():
            return dialect.heading_level(dialect.style_map(spans[0].style))
        return 0

    def is_code(self, node, style):
        """A code block is a paragraph of monospace runs on a block
        background, without a quote's margins: all-monospace with no slab is
        a paragraph of inline code (`` `x` `` alone on a line, or a run the
        code tool set), and on a quote's margins it is a quote of inline
        code, whatever background pasted HTML may have brought along."""
        if not dialect.has_block_background(style) or dialect.is_quote(style):
            return False
        runs = [c for c in node.children if c.tag == "span"]
        loose = "".join(c.text or "" for c in node.children if c.tag is None)
        return bool(runs) and not loose.strip() and all(
            dialect.is_mono(dialect.style_map(c.style)) for c in runs)

    # ---- lists ----------------------------------------------------------

    def list(self, node, prefix="", depth=1, indents=None, trailing=()):
        """Read both our nested HTML and Qt's flattened list continuations.

        Qt moves paragraphs out of <li>, sometimes out of a nested list as
        well. Their -qt-block-indent retains the owning list's depth. Keep
        each active item's Markdown indent so those blocks remain attached
        to the same item, even across ordered lists with wider markers.
        """
        if indents is None:
            indents = []
        first_block = self.next_block
        ordered = node.tag == "ol"
        index = dialect.px(node.attrs.get("start"), 1)
        parts = []
        for child in [*node.children, *trailing]:
            if child.tag != "li":
                parts.extend(self.list_continuation([child], depth, indents))
                continue
            header, continuation = self.list_item_parts(child)
            task = dialect.CLASS_CHECK.get(child.attrs.get("class", "")) is not None
            marker = self.marker(child, ordered, index)
            width = len("%d. " % index) if ordered else 2
            indents[depth - 1:] = [prefix + " " * width]
            body = self.inline(header).strip()
            body_lines = _break_lines(body)
            lines = [prefix + marker + mdtext.escape_item_start(body_lines[0], task)]
            lines.extend(indents[-1] + mdtext.escape_line_start(line) for line in body_lines[1:])
            kind = "item" if body else "empty_item"
            parts.append(("", _Chunk(kind, lines, [self.take()] * len(lines), ["item"] * len(lines))))
            parts.extend(self.list_continuation(continuation, depth, indents))
            index += 1

        lines, blocks, kinds = [], [], []
        previous = ""
        for indent, group in groupby(parts, key=lambda part: part[0]):
            for chunk in self.prepare([part[1] for part in group]):
                # A code-only item starts with "- ```". An empty marker
                # followed by a blank line would end the Markdown item and
                # put its code outside the list on the next parse.
                if previous == "empty_item" and chunk.kind == "fence":
                    lines[-1] += chunk.lines[0]
                    kinds[-1] = chunk.kinds[0]
                    lines.extend(indent + line if line else "" for line in chunk.lines[1:])
                    blocks.extend(chunk.blocks[1:])
                    kinds.extend(chunk.kinds[1:])
                    previous = chunk.kind
                    continue
                # A list right below an item's text, which it cannot break
                # into, is set off from it by a blank line (INTERRUPTING_ITEM).
                bare = (chunk.kind == "list" and previous in ("item", "list")
                        and not INTERRUPTING_ITEM.match(chunk.lines[0]))
                if lines and (chunk.kind not in ("item", "empty_item", "list") or previous == "list_html" or bare):
                    lines.append("")
                    blocks.append(NO_BLOCK)
                    kinds.append("separator")
                lines.extend(indent + line if line else "" for line in chunk.lines)
                blocks.extend(chunk.blocks)
                kinds.extend(chunk.kinds)
                previous = chunk.kind
        style = liststyles.from_attributes(node.attrs, liststyles.default(ordered))
        actual_indent = dialect.px(dialect.style_map(node.style).get("-qt-list-indent"), depth)
        if (style != liststyles.default(ordered) or actual_indent != depth
                or any(part.kind == "list_html" for _, part in parts)):
            markdown = "\n".join(line.removeprefix(prefix) for line in lines)
            markup = htmltables.list_markup(markdown, style, actual_indent if actual_indent != depth else 0)
            return _Chunk("list_html", [prefix + markup], [first_block])
        return _Chunk("list", lines, blocks, kinds)

    def list_item_parts(self, item):
        """The marker's inline text, followed by the item's block children."""
        header = []
        for index, child in enumerate(item.children):
            if child.tag in LIST_BLOCK_TAGS:
                if child.tag == "p" and not self.plain(header).strip(" \t\r\n"):
                    return child.children, item.children[index + 1:]
                return header, item.children[index:]
            header.append(child)
        return header, []

    def list_continuation(self, nodes, depth, indents):
        parts = []
        for node in nodes:
            if node.tag in ("ul", "ol"):
                prefix = indents[depth - 1] if len(indents) >= depth else ""
                parts.append(("", self.list(node, prefix, depth + 1, indents)))
                continue
            style = dialect.style_map(node.style)
            level = dialect.px(style.get("-qt-block-indent"), depth)
            prefix = indents[level - 1] if 0 < level <= len(indents) else ""
            parts.extend((prefix, chunk) for chunk in self.block(node))
        return parts

    def marker(self, item, ordered, index):
        checked = dialect.CLASS_CHECK.get(item.attrs.get("class", ""))
        if checked is not None:
            return "- [x] " if checked else "- [ ] "
        return "%d. " % index if ordered else "- "

    # ---- tables ---------------------------------------------------------

    def table(self, node):
        """A row is one Markdown line, owning every paragraph in its cells;
        a nested table is one line of HTML. The third answer is the kind of
        every line: "table" or "html"."""
        if self.table_depth or htmltables.structured(node):
            self.table_depth += 1
            try:
                lines, blocks = self.rich_table(node)
                return lines, blocks, "html"
            finally:
                self.table_depth -= 1
        rows, starts = [], []
        for row in _rows(node):
            cells = [cell for cell in row.children if cell.tag in ("td", "th")]
            if not cells:
                continue
            starts.append(self.next_block)
            for cell in cells:
                # Enter adds paragraphs inside a cell, and a paste may bring
                # code lines or a heading. They fold into one Markdown cell,
                # but still count toward later caret positions.
                self.take(max(1, len(_cell_blocks(cell))))
            rows.append([self.cell(cell) for cell in cells])
        if not rows:
            return [], [], "table"
        width = max(len(row) for row in rows)
        rows = [row + [""] * (width - len(row)) for row in rows]
        lines = [_row(rows[0]), "|" + "|".join(["---"] * width) + "|"]
        blocks = [starts[0], NO_BLOCK]
        for index, row in enumerate(rows[1:], start=1):
            lines.append(_row(row))
            blocks.append(starts[index])
        return lines, blocks, "table"

    def rich_table(self, node):
        """Tables with lists or nested tables keep their blocks in semantic HTML."""
        start = self.next_block
        rows = []
        for row in _rows(node):
            cells = []
            for cell in row.children:
                if cell.tag not in {"td", "th"}:
                    continue
                before = self.next_block
                chunks = self.prepare(_drop_leading_spacer(self.walk(cell)))
                if self.next_block == before:
                    self.take()
                # Qt creates empty paragraphs on both sides of an inner
                # table. They are caret positions, not additional content.
                if len(chunks) > 1 and chunks[-1].kind == "blank" and chunks[-2].kind == "table":
                    chunks.pop()
                markdown = _join(chunks, self.next_block)["markdown"].strip("\n")
                cells.append(markdown if markdown.strip() else "")
            if cells:
                rows.append(cells)
        return [htmltables.table_markup(rows)], [start]

    def cell(self, node):
        paragraphs = [self.inline(block.children).strip() for block in _cell_blocks(node)]
        text = " ".join(p for p in paragraphs if p) or self.inline(node.children).strip()
        return mdtext.escape_table_cell(text)

    # ---- inline ---------------------------------------------------------
    #
    # Qt does not nest formatting: `**bold with ==mark== inside**` comes back
    # as three sibling spans that each repeat `font-weight:700`. So the text is
    # read into a flat list of runs carrying their styles, and the markers are
    # placed afterwards, around the longest stretch of runs that shares one.

    def plain(self, nodes):
        """The visible text, with no Markdown at all — code and headings."""
        out = []
        for node in nodes or []:
            if node.tag is None:
                out.append(node.text or "")
            elif node.tag == "br":
                out.append("\n")
            elif node.tag == "a":
                out.append(self.plain(node.children).strip() or
                           ("" if _contains_image(node) else node.attrs.get("href", "")))
            else:
                out.append(self.plain(node.children))
        return "".join(out)

    def inline(self, nodes, active=frozenset()):
        return self.emit(self.runs(nodes, active), active)

    def emit(self, runs, active=frozenset(), before="\n", after="\n"):
        """Runs -> Markdown, wrapping each marker around as much as it covers.

        `before` and `after` are the characters either side of what this
        writes: a line's edge, a link's bracket, or the style around it.
        That style is taken to be written as a tag; where it is a delimiter
        instead, its character is punctuation just as `>` and `<` are, and
        a `*` inside `**` joins one run of three, which reads back as both
        styles."""
        return self.write(self.pieces(runs, active), before, after)

    def pieces(self, runs, active):
        """Each run with no style beyond `active` as it is, and each longest
        stretch sharing one more style as that style's pieces."""
        pieces = []
        index = 0
        while index < len(runs):
            extra = runs[index].styles - active
            if not extra:
                pieces.append(runs[index])
                index += 1
                continue
            colors = sorted(s for s in extra if s.startswith("color:"))
            name = colors[0] if colors else next(n for n, _, _ in INLINE_MARKERS if n in extra)
            end = index
            while end < len(runs) and name in (runs[end].styles - active):
                end += 1
            pieces.extend(self.styled(runs[index:end], active, name))
            index = end
        return pieces

    def write(self, pieces, before, after):
        """The pieces as Markdown, each written once the characters on both
        sides of it are known: text is escaped by them, and a marker is a
        delimiter or a tag by them."""
        followers = []
        following = after
        for piece in reversed(pieces):
            followers.append(following)
            following = _opening(piece) or following
        out = ""
        for piece, right in zip(pieces, reversed(followers)):
            left = out[-1:] or before
            if isinstance(piece, _Text):
                out += mdtext.escape_inline(piece.plain, self.strict, left, right)
            elif isinstance(piece, _Marked):
                out += piece.write(left, right)
            else:
                out += piece.text
        return out

    def styled(self, runs, active, name):
        """The pieces of a stretch carrying style `name`. A colour is a
        span; a marker goes inside the whitespace at either end, because
        `** bold **` is not bold."""
        if name.startswith("color:"):
            return [_Run(textcolor.span(name[6:], self.emit(runs, active | {name}, ">", "<")), active)]
        lead, runs, tail = _trim(runs)
        if not runs:
            return lead + tail
        marker, tag = next((m, t) for n, m, t in INLINE_MARKERS if n == name)
        return lead + [_Marked(marker, tag, self.emit(runs, active | {name}, ">", "<"))] + tail

    def runs(self, nodes, active=frozenset()):
        out = []
        for node in nodes or []:
            if node.tag is None:
                out.append(_Text(node.text or "", active))
            elif node.tag == "br" and "heading" in active:
                out.append(_Text(" ", active))     # a heading is one line: its break is a space
            elif node.tag == "br":
                out.append(_Run(BREAK + "\n", frozenset()))     # markers never span a break
            elif node.tag == "a" and "href" in node.attrs:
                out.append(self.anchor(node, active))
            elif node.tag == "img":
                source = node.attrs.get("src", "")
                recording = audio.from_display_source(source)
                if recording is not None:
                    out.append(_Run(audio.markup(recording["source"], recording["title"], recording.get("id", "")), active))
                else:
                    alt = mdtext.escape_image_alt(node.attrs.get("alt", ""))
                    out.append(_Run("![%s](%s)%s" % (
                        alt, mdtext.escape_link_destination(source), self.image_width(node)), active))
            elif node.tag == "span":
                style = dialect.style_map(node.style)
                color = textcolor.from_style(node.style)
                inherited = active
                if color:
                    inherited = frozenset(s for s in active if not s.startswith("color:")) | {"color:" + color}
                if dialect.is_mono(style):
                    out.append(_Run(mdtext.code_span(self.plain(node.children)), inherited))
                else:
                    out.extend(self.runs(node.children, inherited | self.styles_of(style, inherited)))
            else:
                out.extend(self.runs(node.children, active))
        return out

    def anchor(self, node, active):
        """A link Qt wrote inside bold text: the bold belongs outside the link,
        or `**see [docs](url)**` comes back as `**see** [**docs**](url)`."""
        href = node.attrs.get("href", "")
        inner = self.runs(node.children, active | {"link"})
        shared = frozenset.intersection(*[run.styles for run in inner]) if inner else frozenset()
        shared -= {"link"}
        text = self.emit(inner, active | shared | {"link"}, "[", "]").strip()
        return _Run("[%s](%s)" % (text or href, mdtext.escape_link_destination(href)), active | shared)

    def image_width(self, node):
        """A width the author gave the image, as `{width=N}` after it — the
        marker `parse` folds back into the token. The display cap the writer
        puts on a large image that names no width is not the author's and
        stays out of the note: a width equal to the cap, on an image the cap
        would have applied to, is the cap (dialect.MAX_IMAGE_DISPLAY)."""
        width = dialect.px(node.attrs.get("width"), 0)
        if width <= 0:
            return ""
        if width == dialect.MAX_IMAGE_DISPLAY:
            natural = width_of(local_path(node.attrs.get("src", ""), self.base))
            if natural > dialect.MAX_IMAGE_DISPLAY:
                return ""
        return "{width=%d}" % width

    def styles_of(self, style, active):
        decoration = style.get("text-decoration", "")
        found = set()
        if "background-color" in style:
            found.add("highlight")
        minimum = dialect.HEAVY_WEIGHT if "heading" in active else dialect.BOLD_WEIGHT
        if dialect.is_bold(style, minimum):
            found.add("bold")
        if style.get("font-style") == "italic":
            found.add("italic")
        # Qt paints a link's own underline; inside an anchor that is decoration.
        if "underline" in decoration and "link" not in active:
            found.add("underline")
        if "line-through" in decoration:
            found.add("strike")
        return frozenset(found) - active

    def text_line(self, text):
        return mdtext.escape_line_start(mdtext.escape_inline(text, self.strict))


def _cell_blocks(cell):
    """The blocks of a table cell Qt wrote: each a document block of its own."""
    return [child for child in cell.children if child.tag in CELL_BLOCK_TAGS]


def _break_lines(body):
    """A block's text as its Markdown lines, one per line break in it (each
    line before a break ends in the break's two spaces). A line the breaks
    leave empty is EMPTY_LINE. A break ending the block has no form in
    Markdown, which drops a break there, so it goes, and the block reads
    the same on every save."""
    lines = body.split("\n")
    while len(lines) > 1 and not lines[-1].strip(" \t"):
        lines.pop()
        lines[-1] = lines[-1].removesuffix(BREAK)
    if len(lines) == 1:
        return lines
    return [line if line.strip(" \t") else EMPTY_LINE for line in lines]


def _has_regular_text(nodes, bold=False):
    """Inspect effective weights, including code whose inline markers omit bold.

    Images and whitespace do not decide a heading's text weight. Nested
    spans inherit their parent's weight unless they declare their own.
    """
    for node in nodes:
        if node.tag is None:
            if (node.text or "").strip() and not bold:
                return True
            continue
        style = dialect.style_map(node.style)
        effective_bold = dialect.is_bold(style) if "font-weight" in style else bold
        if _has_regular_text(node.children, effective_bold):
            return True
    return False


class _Run:
    """A stretch of Markdown already written — a code span, a link, an
    image, a break — and the styles active over it."""
    __slots__ = ("text", "styles")

    def __init__(self, text, styles):
        self.text = text
        self.styles = frozenset(styles)


class _Text:
    """A stretch of plain text and the styles active over it, escaped only
    when it is written: whether a `*` or an `_` at its edge opens or closes
    something depends on the characters written beside it."""
    __slots__ = ("plain", "styles")

    def __init__(self, plain, styles):
        self.plain = plain
        self.styles = frozenset(styles)


class _Marked:
    """A stretch carrying one inline style, its body already written: the
    delimiter or the tag around it waits until both neighbours are known."""
    __slots__ = ("marker", "tag", "body")

    def __init__(self, marker, tag, body):
        self.marker = marker
        self.tag = tag
        self.body = body

    def write(self, before, after):
        """The delimiter where it reads back as this style around exactly
        this body; elsewhere the tag that says the same."""
        if _delimits(self.marker, before, self.body, after):
            return self.marker + self.body + self.marker
        return "<%s>%s</%s>" % (self.tag, self.body, self.tag)


def _trim(runs):
    """(lead, runs, tail): the whitespace at either end of a stretch of
    runs, split off the text it belongs to."""
    runs = list(runs)
    lead, tail = [], []
    while runs and isinstance(runs[0], _Text) and not runs[0].plain[:1].strip():
        first = runs.pop(0)
        rest = first.plain.lstrip()
        lead.append(_Text(first.plain[:len(first.plain) - len(rest)], first.styles))
        if rest:
            runs.insert(0, _Text(rest, first.styles))
    while runs and isinstance(runs[-1], _Text) and not runs[-1].plain[-1:].strip():
        last = runs.pop()
        rest = last.plain.rstrip()
        tail.insert(0, _Text(last.plain[len(rest):], last.styles))
        if rest:
            runs.append(_Text(rest, last.styles))
    return lead, runs, tail


def _opening(piece):
    """The first character a piece writes, as the parser sees it: plain
    text unescaped, a marked stretch by its delimiter. Empty if it writes
    nothing."""
    if isinstance(piece, _Text):
        return piece.plain[:1]
    if isinstance(piece, _Marked):
        return piece.marker[:1]
    return piece.text[:1]


def _delimits(marker, before, body, after):
    """Would `marker + body + marker`, between these two characters, read
    back as the style around exactly this body? The rules are the parser's
    own: CommonMark's flanking for `*` and `**`, parse.UNDERLINE_PATTERN for
    `_`, and mistune's formatting plugins for `==` and `~~`, which open and
    close anywhere except next to their own character. Beside a neighbour's
    `*`, a `*` delimiter would join that neighbour's run, which then opens
    or closes by characters this stretch cannot see."""
    if marker == "_":
        probe = before + marker + body + marker + after
        match = UNDERLINE.match(probe, len(before))
        return match is not None and match.end() == len(probe) - len(after)
    if marker[0] == "*":
        return ("*" not in (before, after) and _left_flanking(before, body[0])
                and _right_flanking(body[-1], after))
    return marker[0] not in (before, body[0], body[-1], after) and marker not in body


def _left_flanking(before, first):
    return not first.isspace() and not (
        _punctuation(first) and not before.isspace() and not _punctuation(before))


def _right_flanking(last, after):
    return not last.isspace() and not (
        _punctuation(last) and not after.isspace() and not _punctuation(after))


def _punctuation(char):
    """Punctuation as the parser's emphasis rules count it: anything that
    is neither a space nor a letter or digit."""
    return not char.isspace() and not char.isalnum()


def _code_line(line):
    """One filler (dialect.EMPTY_CODE_LINE) may sit at either end of a code
    line: the writer's empty-line filler, or the same character left where the
    user typed beside it. It is never the author's — the editor has no way to
    type one — so one comes off each end."""
    if line.startswith(dialect.EMPTY_CODE_LINE):
        line = line[1:]
    if line.endswith(dialect.EMPTY_CODE_LINE):
        line = line[:-1]
    return line


# ---- assembling -----------------------------------------------------------

def _rows(node):
    for child in node.children:
        if child.tag == "tr":
            yield child
        elif child.tag in ("thead", "tbody", "tfoot"):
            for row in child.children:
                if row.tag == "tr":
                    yield row


def _row(cells):
    return "| " + " | ".join(cell.strip() for cell in cells) + " |"


SPACER_NEEDED_BY = ("rule", "table")


def _drop_leading_spacer(chunks):
    """The blank block above a leading rule or table is Qt's, not the note's."""
    if len(chunks) > 1 and chunks[0].kind == "blank" and chunks[1].kind in SPACER_NEEDED_BY:
        return chunks[1:]
    return chunks


def _merge_code(chunks):
    """Neighbouring monospace paragraphs are one code block."""
    merged = []
    for chunk in chunks:
        if chunk.kind == "code" and merged and merged[-1].kind == "code":
            merged[-1].lines.extend(chunk.lines)
            merged[-1].blocks.extend(chunk.blocks)
            merged[-1].kinds.extend(chunk.kinds)
        else:
            merged.append(_Chunk(chunk.kind, list(chunk.lines), list(chunk.blocks), list(chunk.kinds)))
    return merged


def _fence(chunks):
    """A code block is written fenced. The fences are ours, not the
    document's: they belong to no block."""
    out = []
    for chunk in chunks:
        if chunk.kind == "code":
            fence = mdtext.code_fence("\n".join(chunk.lines))
            out.append(_Chunk("fence", [fence] + chunk.lines + [fence],
                              [NO_BLOCK] + chunk.blocks + [NO_BLOCK],
                              ["code"] * (len(chunk.lines) + 2)))
        else:
            out.append(chunk)
    return out


def _join(chunks, total):
    """Blocks are separated by a blank line; items and rows inside one are
    not. Trailing blanks stay: the caret map covers every line (see
    `as_note`, which is where they come off for the note on disk)."""
    lines, blocks, kinds = [], [], []
    for index, chunk in enumerate(chunks):
        if index:
            lines.append("")
            blocks.append(NO_BLOCK)
            kinds.append("separator")
        lines.extend(chunk.lines)
        blocks.extend(chunk.blocks)
        kinds.extend(chunk.kinds)
    return {"markdown": "\n".join(lines) + "\n" if lines else "", "blocks": blocks, "kinds": kinds, "count": total}


def _loses_text(markdown, tree):
    """Would reading this Markdown back give different text than the document?"""
    return _words(walk_text(parse(markdown))) != _words(_Reader().plain(tree.children))


def _words(text):
    return "".join((text or "").split())


def _contains_image(node):
    return node.tag == "img" or any(_contains_image(child) for child in node.children)
