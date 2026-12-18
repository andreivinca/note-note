"""OneNote page HTML <-> Markdown, in the dialect Qt's TextEdit reads and
writes (GitHub-style task lists, tables, `*italic*`, `_underline_`).

Reading, only what round-trips is converted; anything else marks the page
as not editable (html_to_markdown()["editable"], with a "reason" where one
is given) so the UI opens it read-only.
Writing, four Markdown constructs are rendered as looks the reader has no
reading for — a quote, a code block, inline code, a rule (UNKEPT_KINDS) —
so the provider does not offer their tools, and a save holding one is
refused rather than flattened (unkept_formatting, onenote.py).
"""
import html as _html
import re
from html.parser import HTMLParser

# All renderers share escaping and code delimiters.
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "services", "markdown"))
from mdtext import escape_text, escape_line_start, escape_table_cell  # noqa: E402
from mdtext import escape_image_alt, escape_link_destination  # noqa: E402
from parse import parse as _parse  # noqa: E402
# A blank line is a paragraph holding this character in every backend's
# Markdown; OneNote's is a bare <br /> (Converter.block).
from qthtml.dialect import BLANK_PARAGRAPH  # noqa: E402
import htmltables  # noqa: E402
import liststyles  # noqa: E402
import textcolor  # noqa: E402
import audio  # noqa: E402

# OneNote note tags -> a prefix we can recognise again on save.
TAG_PREFIX = {
    "important": "⭐ ", "question": "❓ ", "idea": "💡 ", "critical": "❗ ",
    "remember-for-later": "📌 ", "contact": "👤 ", "address": "🏠 ", "phone-number": "📞 ",
    "web-site-to-visit": "🔗 ", "definition": "📖 ",
}
PREFIX_TAG = {v.strip(): k for k, v in TAG_PREFIX.items()}
# The data-tag values the editor shows and a save writes back as the very
# same tag: a checkbox, ticked or not, and one prefixed tag. Any other —
# several tags on one element, a priority to-do, a tag this list does not
# know, or a tag on an element that cannot carry one here — would be written
# as another or dropped by the first edit of its text.
KEPT_TAGS = {"to-do", "to-do:completed"} | set(TAG_PREFIX)
TAG_REASON = "This page has a note tag that an edit here would change or lose, so it is read-only."
# The inline elements whose note tag the reader shows (Converter.inline).
TAGGED_INLINE = ("span", "p", "code", "font", "s", "strike", "del", "cite")
LOSSY_TAGS = {"object", "iframe", "video", "audio", "math", "svg"}
SHIFTED_REASON = "This page has superscript or subscript text, which cannot be edited here, so it is read-only."
# OneNote's own paragraphs are written with zero margins; without a style it
# applies 5.5pt above and below, which reads as extra spacing on every line.
P_STYLE = ' style="margin-top:0pt;margin-bottom:0pt"'
NBSP4 = "\u00a0" * 4
INDENT_PX = 36        # one indent level, as OneNote's own "increase indent"


class Node:
    __slots__ = ("tag", "attrs", "children", "text")

    def __init__(self, tag, attrs=None, text=None):
        self.tag, self.attrs, self.children, self.text = tag, dict(attrs or []), [], text


class TreeBuilder(HTMLParser):
    VOID = {"br", "img", "meta", "link", "hr", "input", "source"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("root")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs)
        self.stack[-1].children.append(node)
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].children.append(Node(tag, attrs))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        self.stack[-1].children.append(Node(None, text=data))



# ---------------------------------------------------------------- HTML -> Markdown

def cell_blocks(cell):
    """Keep adjacent inline runs together beside lists and nested tables."""
    paragraph = Node("p")
    for child in cell.children:
        if child.tag not in htmltables.BLOCK_TAGS and child.tag != "br":
            if paragraph.children or child.tag is not None or child.text.strip():
                paragraph.children.append(child)
            continue
        if paragraph.children:
            yield paragraph
            paragraph = Node("p")
        yield child
    if paragraph.children:
        yield paragraph


def cell_lines(text):
    """Keep breaks in one paragraph, including consecutive hard breaks."""
    lines = text.split("\n")
    for index, line in enumerate(lines):
        if not line.strip() and len(lines) > 1:
            lines[index] = "\\"
        else:
            lines[index] = escape_line_start(line) + ("  " if index + 1 < len(lines) else "")
    return "\n".join(lines)


class Converter:
    def __init__(self, image_path_for=None, audio_path_for=None, audio_identity_for=None):
        self.lines = []
        # What the previous emitted block was: consecutive plain paragraphs
        # are joined with hard line breaks, because OneNote writes one <p>
        # per visual line and Markdown would otherwise flow them together.
        self.last = None
        self.editable = True
        # Why the page is not editable, in the user's words, when it says.
        self.reason = ""
        self.table_depth = 0
        # [{"src", "alt", "width", "local"}] — what the page's images are and
        # where each one was cached, so a save can hand the same resource back.
        self.images = []
        # (src, declared width or 0) -> url/path to show
        self.image_path_for = image_path_for or (lambda src, width: None)
        self.audio_path_for = audio_path_for or (lambda src, title: None)
        self.audio_identity_for = audio_identity_for
        self.recordings = []

    def read_only(self, reason=""):
        """The page holds something a save could not write back."""
        self.editable = False
        self.reason = self.reason or reason

    def note_tag(self, node):
        """The note tag `node` carries, as the editor shows it — the first of
        several — or "" for none. A tag a save would not write back as it is
        makes the page read-only."""
        tag = node.attrs.get("data-tag", "")
        if tag and tag not in KEPT_TAGS:
            self.read_only(TAG_REASON)
        return tag.split(",")[0].strip()

    def untagged(self, node):
        """`node` is shown without its note tag: one it carries makes the page read-only."""
        if node.attrs.get("data-tag"):
            self.read_only(TAG_REASON)

    def recording(self, node):
        """Phone recordings are often 3GP objects with a video MIME type."""
        mime = node.attrs.get("type", "").lower().split(";", 1)[0].strip()
        title = node.attrs.get("data-attachment") or node.attrs.get("title") or "Audio recording"
        is_audio = node.tag == "audio" or mime.startswith("audio/")
        is_phone_audio = mime == "video/3gpp" and title.lower().endswith((".3gp", ".3gpp"))
        if not (is_audio or is_phone_audio):
            return None
        source = node.attrs.get("data") if node.tag == "object" else node.attrs.get("src")
        if not source and node.tag == "audio":
            child = next((child for child in node.children if child.tag == "source"), None)
            if child is not None:
                source = child.attrs.get("src", "")
                mime = child.attrs.get("type", mime).lower().split(";", 1)[0].strip()
        local = self.audio_path_for(source or "", title) or ""
        identifier = node.attrs.get("data-id", "")
        if not audio.valid_identifier(identifier):
            identifier = ""
        if self.audio_identity_for and local:
            local, identifier = self.audio_identity_for(source or "", local, title, identifier)
        self.recordings.append({"src": source or "", "title": title, "local": local, "mime": mime, "id": identifier})
        if not local:
            self.read_only()
        return audio.markup(local, title, identifier)

    # -- inline --------------------------------------------------------
    def inline(self, node):
        out = []
        for c in node.children:
            if c.tag is not None and c.tag not in TAGGED_INLINE:
                self.untagged(c)
            if c.tag is None:
                out.append(escape_text(re.sub(r"\s+", " ", c.text)))
            elif _shifted(c):
                # The editor has no superscript or subscript to write back:
                # the text is shown, and the page is left as it is.
                self.read_only(SHIFTED_REASON)
                out.append(self.inline(c))
            elif c.tag in ("b", "strong"):
                inner = self.inline(c).strip()
                out.append("**%s**" % inner if inner else "")
            elif c.tag in ("i", "em"):
                inner = self.inline(c).strip()
                out.append("*%s*" % inner if inner else "")
            elif c.tag == "u":
                inner = self.inline(c).strip()
                out.append("_%s_" % inner if inner else "")
            elif c.tag == "a":
                # A link without text of its own shows its destination.
                href = c.attrs.get("href", "")
                label = self.inline(c).strip() or escape_text(re.sub(r"\s+", " ", href))
                out.append("[%s](%s)" % (label, escape_link_destination(href)) if href else label)
            elif c.tag == "br":
                out.append("\n")
            elif c.tag == "table":
                # Inside a list item: Markdown keeps no table there, and the
                # cells would run into the item's text.
                self.read_only()
                out.append(self.inline(c))
            elif c.tag == "img":
                # The display-size rendition, not data-fullres-src: the editor
                # shows images at their natural size.
                src = c.attrs.get("src") or c.attrs.get("data-fullres-src", "")
                alt = c.attrs.get("alt", "")
                try:
                    width = int(float(c.attrs.get("width", "0") or 0))
                except ValueError:
                    width = 0
                local = self.image_path_for(src, width)
                if local:
                    # The page can be written back: the save hands this same
                    # resource to OneNote again, by the src it came from. The
                    # page's own display width rides along as the `{width=N}`
                    # marker (services/markdown/parse.py), so the editor shows
                    # it, the corner handle can change it, and a save writes
                    # back what the note says.
                    self.images.append({"src": src, "alt": alt, "width": width, "local": local})
                    size = "{width=%d}" % width if width > 0 else ""
                    out.append("![%s](%s)%s" % (escape_image_alt(alt), escape_link_destination(local), size))
                else:
                    # Not shown means not held: editing could only lose it.
                    self.read_only()
                    out.append("[image: %s]" % (alt or "not shown"))
            elif c.tag in LOSSY_TAGS:
                recording = self.recording(c) if c.tag in ("object", "audio") else None
                if recording is not None:
                    out.append(recording)
                else:
                    self.read_only()
                    out.append("[unsupported: %s]" % c.tag)
            elif c.tag in TAGGED_INLINE:
                tag = self.note_tag(c)
                inner = self.inline(c)
                # OneNote writes formatting as styled spans, not <b>/<i>/<u>.
                style = c.attrs.get("style", "").replace(" ", "").lower()
                core = inner.strip()
                if core:
                    lead = inner[:len(inner) - len(inner.lstrip())]
                    trail = inner[len(inner.rstrip()):]
                    if "font-weight:bold" in style or re.search(r"font-weight:[6-9]00", style):
                        core = "**%s**" % core
                    if "font-style:italic" in style:
                        core = "*%s*" % core
                    if "text-decoration:underline" in style:
                        core = "_%s_" % core
                    if "text-decoration:line-through" in style or c.tag in ("s", "strike", "del"):
                        core = "~~%s~~" % core
                    if "background-color:" in style and "background-color:transparent" not in style:
                        core = "==%s==" % core           # highlight
                    color = textcolor.from_style(c.attrs.get("style", "")) or textcolor.normalize(c.attrs.get("color", ""))
                    inner = lead + textcolor.span(color, core) + trail
                if tag.startswith("to-do"):
                    inner = ("[x] " if tag.endswith("completed") else "[ ] ") + inner.lstrip()
                elif tag in TAG_PREFIX:
                    inner = TAG_PREFIX[tag] + inner.lstrip()
                out.append(inner)
            else:
                out.append(self.inline(c))
        return _joined(out)

    # -- blocks --------------------------------------------------------
    def para_prefix(self, node):
        tag = self.note_tag(node)
        if tag.startswith("to-do"):
            return "- [x] " if tag.endswith("completed") else "- [ ] "
        return TAG_PREFIX.get(tag, "")

    def block(self, node, indent=""):
        """Write a block. `indent` is where list lines start: the column of
        the text of the item a sublist hangs under, as Markdown reads it."""
        t = node.tag
        if t not in ("p", "cite", None):
            self.last = None
        if t not in ("p", "li", None):
            self.untagged(node)
        if t is None:
            txt = node.text.strip()
            if txt:
                self.lines.append(escape_line_start(escape_text(re.sub(r"\s+", " ", txt))))
            return
        if t in ("head", "title", "style", "script", "meta"):
            return
        if t in ("html", "body", "div", "root"):
            if t == "div" and self.lines and self.lines[-1] != "":
                self.lines.append("")
            for c in node.children:
                self.block(c, indent)
            return
        if t == "img":
            # OneNote keeps an image as a sibling of the paragraphs, not
            # inside one. Writing it as its own Markdown block is what lets a
            # save rewrite the text around it and leave the image alone.
            text = self.inline(_wrap(node)).strip()
            if text:
                if self.lines and self.lines[-1] != "":
                    self.lines.append("")
                self.lines.append(text)
                self.lines.append("")
            self.last = None
            return
        if t == "p" or t == "cite":
            text = self.inline(node).strip()
            prefix = self.para_prefix(node) if t == "p" else "*"
            if t == "p" and not text and not prefix:
                # A paragraph holding no text is an empty line in OneNote, as
                # a bare <br/> is: read as nothing, the paragraphs around it
                # would run together, and an edit would write them as one.
                self.block(Node("br"), indent)
                return
            if t == "p":
                m = re.search(r"margin-left:\s*([\d.]+)(px|pt)", node.attrs.get("style", ""))
                if m:
                    val = float(m.group(1)) * (1.333 if m.group(2) == "pt" else 1.0)
                    text = NBSP4 * max(0, int(round(val / INDENT_PX))) + text
            if t == "cite":
                text = "*%s*" % text if text else ""
                prefix = ""
            if text and not prefix and not self.table_depth and node.children and node.children[0].tag is None:
                text = escape_line_start(text)
            if text or prefix.startswith("- ["):
                plain = not prefix
                if plain and self.last == "p" and self.lines and self.lines[-1] != "":
                    self.lines[-1] = self.lines[-1] + "  "        # hard break
                elif self.last is not None and self.last != ("p" if plain else "item") and self.lines and self.lines[-1] != "":
                    self.lines.append("")                          # text <-> list boundary
                if self.table_depth and plain:
                    self.lines.append(cell_lines(text))
                else:
                    self.lines.append(prefix + text.replace("\n", "  \n"))
                self.last = "p" if plain else "item"
            return
        if t in ("h1", "h2", "h3", "h4", "h5", "h6"):
            text = self.inline(node).strip()
            if not text:
                # An empty heading is an empty line, as an empty paragraph is.
                self.block(Node("br"), indent)
                return
            if "\n" in text:
                # A Markdown heading is one line: the rest would be written
                # back as a paragraph below it.
                self.read_only()
                text = text.replace("\n", " ")
            if self.lines and self.lines[-1] != "":
                self.lines.append("")
            self.lines.append("#" * int(t[1]) + " " + text)
            self.lines.append("")
            return
        if t in ("ul", "ol"):
            if self.has_list_styles(node):
                if self.lines and self.lines[-1] != "":
                    self.lines.append("")
                self.lines.extend([htmltables.markup(htmltables.lists(node, self.styled_item)), ""])
                self.last = None
                return
            n = htmltables.list_start(node) - 1 if t == "ol" else 0
            item = indent
            for c in node.children:
                if c.tag == "li":
                    n += 1
                    item = self.list_item(c, t, n, indent)
                elif c.tag == "br":
                    pass
                elif c.tag in ("ul", "ol"):
                    # Graph places a sublist beside its item; it hangs under that item's text.
                    self.block(c, item)
                else:
                    self.block(c, indent)
            if not indent:
                self.lines.append("")
            return
        if t == "li":
            style = liststyles.from_attributes(node.attrs, "")
            if style:
                container = Node("ol" if style in liststyles.NUMBERS else "ul")
                container.children = [node]
                self.block(container, indent)
                return
            self.list_item(node, "ul", 1, indent)
            return
        if t == "table":
            self.table(node)
            return
        if t == "br":
            # A bare <br/> between blocks is a visual empty line in OneNote.
            # Markdown has no such thing, so it becomes a paragraph holding a
            # single non-breaking space, which the editor draws as a blank line.
            # Only a page that *opens* with one loses it: every other block
            # ends with a "" separator, so testing the last line for emptiness
            # would swallow the blank line after an image, heading, list or
            # table — which is how a picture ended up glued to the text below.
            if self.lines:
                if self.lines[-1] != "":
                    self.lines.append("")
                self.lines.append(BLANK_PARAGRAPH)
                self.lines.append("")
            self.last = None
            return
        if t in LOSSY_TAGS:
            recording = self.recording(node) if t in ("object", "audio") else None
            if recording is None:
                self.read_only()
            if self.lines and self.lines[-1] != "":
                self.lines.append("")
            self.lines.append(recording if recording is not None else "[unsupported: %s]" % t)
            self.lines.append("")
            return
        # unknown container: descend
        for c in node.children:
            self.block(c, indent)

    def list_item(self, node, kind, n, indent):
        """Write an item at `indent`. Returns where its sublists start: under its text."""
        inline_nodes, sublists = [], []
        for c in node.children:
            (sublists if c.tag in ("ul", "ol") else inline_nodes).append(c)
        text = self.list_inline(node)
        marker = ("%d. " % n) if kind == "ol" else "- "
        checkbox = text.startswith(("[ ] ", "[x] "))
        if not checkbox and inline_nodes and inline_nodes[0].tag is None:
            text = escape_line_start(text)
        content = indent + " " * len(marker)
        # A line break in the item is a hard break, the next line under its text.
        self.lines.append(indent + marker + text.replace("\n", "  \n" + content))
        for s in sublists:
            self.block(s, content)
        return content

    def list_inline(self, node):
        # Native list items can carry tags and formatting on the li itself;
        # Graph-created items also put them on an inner span or paragraph.
        content = Node("span", node.attrs)
        for child in node.children:
            if child.tag in ("ul", "ol"):
                continue
            if child.tag == "p" and content.children:
                # A paragraph in the item starts a line of its own.
                content.children.append(Node("br"))
            content.children.append(child)
        holder = Node("span")
        holder.children = [content]
        return self.inline(holder).strip()

    def has_list_styles(self, node):
        if node.tag in ("ul", "ol"):
            default = liststyles.default(node.tag == "ol")
            inherited = liststyles.from_attributes(node.attrs, default)
            if inherited != default or any(child.tag == "li" and
                    liststyles.from_attributes(child.attrs, inherited) != default for child in node.children):
                return True
            first = next((child for child in node.children if child.tag in ("li", "ul", "ol")), None)
            if first is not None and first.tag != "li":
                return True
        return any(self.has_list_styles(child) for child in node.children)

    def styled_item(self, node, depth):
        """A Graph list item, for htmltables.lists: Graph puts marker styles
        and note tags on items, and its sublists inside or beside them."""
        text = self.list_inline(node)
        item = {"type": "list_item"}
        if text.startswith(("[ ] ", "[x] ")):
            item.update(type="task_list_item", attrs={"checked": text.startswith("[x]")})
            text = text[4:]
        item["children"] = _parse(escape_line_start(text.replace("\n", " ")))
        for nested in node.children:
            if nested.tag in ("ul", "ol"):
                item["children"].extend(htmltables.lists(nested, self.styled_item, depth + 1))
        return item

    def table(self, node):
        for row in htmltables.rows(node):
            self.untagged(row)
            for cell in row.children:
                if cell.tag in ("td", "th"):
                    self.untagged(cell)
        tasks = any("to-do" in child.attrs.get("data-tag", "") for child in _find_all(node, "p"))
        if self.table_depth or htmltables.structured(node) or tasks:
            rows = [[self.rich_cell(cell) for cell in row.children if cell.tag in {"td", "th"}]
                    for row in htmltables.rows(node)]
            if self.lines and self.lines[-1] != "":
                self.lines.append("")
            self.lines.extend([htmltables.table_markup(rows), ""])
            return
        rows = []
        for tr in htmltables.rows(node):
            cells = []
            for td in tr.children:
                if td.tag in ("td", "th"):
                    cells.append(escape_table_cell(self.inline(td)).strip())
            rows.append(cells)
        if not rows:
            return
        width = max(len(r) for r in rows)
        rows = [r + [""] * (width - len(r)) for r in rows]
        if self.lines and self.lines[-1] != "":
            self.lines.append("")
        self.lines.append("| " + " | ".join(rows[0]) + " |")
        self.lines.append("|" + "|".join(["---"] * width) + "|")
        for r in rows[1:]:
            self.lines.append("| " + " | ".join(r) + " |")
        self.lines.append("")

    def rich_cell(self, node):
        """Keep paragraph and nested table boundaries within a cell."""
        if not any(child.tag in htmltables.BLOCK_TAGS for child in node.children):
            return cell_lines(self.inline(node).strip())
        converter = Converter(self.image_path_for, self.audio_path_for, self.audio_identity_for)
        converter.table_depth = self.table_depth + 1
        for child in cell_blocks(node):
            task = child.tag == "p" and converter.para_prefix(child).startswith("- [")
            if not (task and converter.last == "item"):
                if converter.lines and converter.lines[-1] != "":
                    converter.lines.append("")
                converter.last = None
            converter.block(child)
        if not converter.editable:
            self.read_only(converter.reason)
        self.images.extend(converter.images)
        self.recordings.extend(converter.recordings)
        return converter.result()

    def result(self):
        out, blank = [], True
        for l in self.lines:
            if l.strip() or l == BLANK_PARAGRAPH:
                out.append(l if l == BLANK_PARAGRAPH else l[:len(l.rstrip()) + (2 if l.endswith("  ") else 0)]); blank = False
            elif not blank:
                out.append(""); blank = True
        while out and out[-1] in ("", BLANK_PARAGRAPH):
            out.pop()
        return "\n".join(out)


def _joined(pieces):
    """Inline pieces as one run of Markdown. A `!` ending one piece and a `[`
    opening the next read together as an image, which neither piece is — a
    link after an exclamation mark would become a picture of the file it
    names — so that `!` is escaped."""
    text = ""
    for piece in pieces:
        if piece.startswith("[") and _ends_with_bang(text):
            text = text[:-1] + "\\!"
        text += piece
    return text


def _ends_with_bang(text):
    """Does `text` end with a `!` no backslash escapes?"""
    if not text.endswith("!"):
        return False
    backslashes = len(text) - 1 - len(text[:-1].rstrip("\\"))
    return backslashes % 2 == 0


def _shifted(node):
    """Superscript or subscript, as a tag or as the CSS pasted text carries."""
    style = node.attrs.get("style", "").replace(" ", "").lower()
    return node.tag in ("sup", "sub") or re.search(r"vertical-align:(super|sub)\b", style) is not None


def _wrap(node):
    holder = Node("span")
    holder.children = [node]
    return holder


def _find_all(node, tag):
    found = []
    for c in node.children:
        if c.tag == tag:
            found.append(c)
        else:
            found.extend(_find_all(c, tag))
    return found




def html_to_markdown(html, image_path_for=None, audio_path_for=None, audio_identity_for=None):
    tb = TreeBuilder()
    tb.feed(html)
    title = ""
    for t in _find_all(tb.root, "title"):
        title = "".join(c.text for c in t.children if c.tag is None).strip()
    conv = Converter(image_path_for, audio_path_for, audio_identity_for)
    for body in (_find_all(tb.root, "body") or [tb.root]):
        conv.block(body)
    return {"title": title, "body": conv.result(), "editable": conv.editable, "reason": conv.reason,
            "images": conv.images, "recordings": conv.recordings}


# ---------------------------------------------------------------- Markdown -> OneNote HTML
#
# Markdown is parsed by the vendored mistune (services/markdown/parse.py);
# this is only the renderer into the HTML OneNote accepts.


_QUOTE_STYLE = ' style="margin-left:20pt;color:#595959"'


def _inline_html(tokens, image_ref=None, audio_ref=None):
    out = []
    for t in tokens or []:
        ty = t["type"]
        if ty == "text":
            out.append(_html.escape(t.get("raw", ""), quote=False))
        elif ty == "audio":
            out.append(_audio_html(t, audio_ref))
        elif ty == "softbreak":
            out.append(" ")
        elif ty == "linebreak":
            out.append("\n")                    # paragraph split, see _paragraphs()
        elif ty == "strong":
            out.append("<b>%s</b>" % _inline_html(t.get("children"), image_ref, audio_ref))
        elif ty == "emphasis":
            out.append("<i>%s</i>" % _inline_html(t.get("children"), image_ref, audio_ref))
        elif ty == "underline":
            out.append("<u>%s</u>" % _inline_html(t.get("children"), image_ref, audio_ref))
        elif ty == "strikethrough":
            out.append("<s>%s</s>" % _inline_html(t.get("children"), image_ref, audio_ref))
        elif ty == "text_color":
            out.append(textcolor.span(t["attrs"]["color"], _inline_html(t.get("children"), image_ref, audio_ref)))
        elif ty == "mark":
            out.append('<span style="background-color:#FFFF00">%s</span>' % _inline_html(t.get("children"), image_ref, audio_ref))
        elif ty == "codespan":
            out.append('<span style="font-family:Consolas">%s</span>' % _html.escape(t.get("raw", ""), quote=False))
        elif ty == "link":
            out.append('<a href="%s">%s</a>' % (_html.escape(t.get("attrs", {}).get("url", ""), quote=True), _inline_html(t.get("children"), image_ref, audio_ref)))
        elif ty == "image":
            out.append(_img_html(t, image_ref))
        elif ty == "inline_html":
            out.append(_html.escape(t.get("raw", ""), quote=False))
        else:
            out.append(_inline_html(t.get("children"), image_ref, audio_ref) if t.get("children")
                       else _html.escape(t.get("raw", ""), quote=False))
    return "".join(out)


def _lone_media(token):
    """A media-only paragraph becomes its own independently editable object."""
    kids = [c for c in token.get("children") or [] if not (c["type"] == "text" and not c.get("raw", "").strip())]
    return kids[0] if len(kids) == 1 and kids[0]["type"] in {"image", "audio"} else None


def _img_html(token, image_ref):
    """An image token -> the <img> OneNote accepts, through the caller's
    resolver: an existing page resource keeps its own src, a local file is
    uploaded as a part of the request, and anything the resolver refuses is
    written as its alt text rather than silently dropped. A width the note
    states (`{width=N}`, folded into attrs by the parser) is the author's —
    the editor's resize handle — and wins over the width the image index
    remembered from the page."""
    attrs = token.get("attrs", {})
    url, alt = attrs.get("url", ""), _alt_of(token)
    width = 0
    src = url
    if image_ref:
        src, width = image_ref(url, alt)
    if not src:
        return _html.escape("[image: %s]" % (alt or "not shown"), quote=False)
    width = attrs.get("width", 0) or width
    size = ' width="%d"' % width if width else ""
    return '<img src="%s" alt="%s"%s/>' % (_html.escape(src, quote=True), _html.escape(alt, quote=True), size)


def _audio_html(token, audio_ref):
    attrs = token["attrs"]
    if audio_ref:
        return audio_ref(attrs["url"], attrs["title"], attrs.get("id", ""))
    return audio.markup(attrs["url"], attrs["title"], attrs.get("id", ""))


def _alt_of(token):
    kids = token.get("children") or []
    return "".join(c.get("raw", "") for c in kids if c["type"] == "text") or token.get("attrs", {}).get("alt", "")


def _tagged(text):
    """Split a leading checkbox / note-tag prefix off plain text -> (tag, rest)."""
    m = re.match(r"\[( |x|X)\] ?(.*)$", text)
    if m:
        return ("to-do:completed" if m.group(1).lower() == "x" else "to-do"), m.group(2)
    for prefix, tag in PREFIX_TAG.items():
        if text.startswith(prefix + " ") or text == prefix:
            return tag, text[len(prefix):].lstrip()
    return None, text


def _tag_prefix(tokens):
    """A leading note-tag prefix (⭐ …) or checkbox in plain text -> (tag, tokens)."""
    if tokens and tokens[0]["type"] == "text":
        raw = tokens[0].get("raw", "")
        tag, rest = _tagged(raw)
        if tag:
            rest_tok = dict(tokens[0]); rest_tok["raw"] = rest
            return tag, [rest_tok] + list(tokens[1:])
    return None, tokens


def _paragraphs(tokens, image_ref=None, audio_ref=None):
    """A paragraph's inline tokens -> list of (tag, html) per visual line:
    a hard line break starts a new OneNote paragraph."""
    out, cur = [], []
    for t in tokens or []:
        if t["type"] == "linebreak":
            out.append(cur); cur = []
        else:
            cur.append(t)
    out.append(cur)
    result = []
    for line in out:
        tag, line = _tag_prefix(line)
        result.append((tag, _inline_html(line, image_ref, audio_ref)))
    return result


def _p(tag, html):
    level = 0
    while html.startswith("\u00a0" * 4):
        html = html[4:]
        level += 1
    style = P_STYLE if not level else ' style="margin-top:0pt;margin-bottom:0pt;margin-left:%dpx"' % (level * INDENT_PX)
    if tag:
        return '<p data-tag="%s"%s>%s</p>' % (tag, style, html)
    return "<p%s>%s</p>" % (style, html)


def _render_blocks(tokens, out, depth=0, image_ref=None, audio_ref=None, in_cell=False):
    for t in tokens or []:
        ty = t["type"]
        if ty == "blank_line":
            continue
        if ty == "paragraph":
            text = walk_text_local(t.get("children"))
            if text.strip() == "" and BLANK_PARAGRAPH in text:
                out.append("<br/>")               # an explicit empty line
                continue
            media = _lone_media(t)
            if media is not None:
                out.append(_img_html(media, image_ref) if media["type"] == "image" else _audio_html(media, audio_ref))
                continue
            if in_cell:
                # Cells keep separate paragraphs and breaks within a paragraph.
                tag, line = _tag_prefix(t.get("children") or [])
                out.append(_p(tag, _inline_html(line, image_ref, audio_ref).replace("\n", "<br/>")))
                continue
            for tag, html in _paragraphs(t.get("children"), image_ref, audio_ref):
                out.append(_p(tag, html))
        elif ty == "audio":
            out.append(_audio_html(t, audio_ref))
        elif ty == "heading":
            lvl = min(max(t.get("attrs", {}).get("level", 1), 1), 6)
            out.append("<h%d>%s</h%d>" % (lvl, _inline_html(t.get("children"), image_ref, audio_ref), lvl))
        elif ty == "thematic_break":
            out.append("<p%s>———</p>" % P_STYLE)
        elif ty == "block_code":
            code = _html.escape(t.get("raw", "").rstrip("\n"), quote=False).replace("\n", "<br/>")
            out.append('<p%s><span style="font-family:Consolas">%s</span></p>' % (P_STYLE, code))
        elif ty == "block_quote":
            inner = []
            _render_blocks(t.get("children"), inner, depth, image_ref, audio_ref)
            out.extend(i.replace("<p" + P_STYLE, "<p" + _QUOTE_STYLE, 1) if i.startswith("<p") else i for i in inner)
        elif ty == "list":
            _render_list(t, out, depth, image_ref, audio_ref)
        elif ty == "table":
            _render_table(t, out, image_ref, audio_ref)
        elif ty in ("block_text",):
            for tag, html in _paragraphs(t.get("children"), image_ref, audio_ref):
                out.append(_p(tag, html))
        else:
            if t.get("children"):
                _render_blocks(t["children"], out, depth, image_ref, audio_ref)


def _render_list(t, out, depth, image_ref=None, audio_ref=None):
    items = t.get("children") or []
    ordered = t.get("attrs", {}).get("ordered", False)
    # A top-level list made only of checkboxes is how OneNote's own to-do
    # paragraphs come back from the editor; write them as such.
    if (depth == 0 and not ordered and t.get("attrs", {}).get("list_indent", 0) <= 1
            and items and all(i["type"] == "task_list_item" for i in items) and not any(_has_sublist(i) for i in items)):
        for i in items:
            tag = "to-do:completed" if i.get("attrs", {}).get("checked") else "to-do"
            out.append(_p(tag, _item_inline(i, image_ref, audio_ref)))
        return
    start = t.get("attrs", {}).get("start", 1)
    attrs = ' start="%d"' % start if ordered and start != 1 else ""
    style = t.get("attrs", {}).get("list_style", "")
    extra_indent = max(0, t.get("attrs", {}).get("list_indent", 0) - depth - 1)
    list_tag = "ol" if ordered else "ul"
    out.extend(["<%s>" % list_tag] * extra_indent)
    out.append("<%s%s>" % (list_tag, attrs))
    for i in items:
        item_style = i.get("attrs", {}).get("list_style", style)
        item_attrs = liststyles.attributes(item_style) if item_style != liststyles.default(ordered) else ""
        li = ["<li%s>" % item_attrs]
        if i["type"] == "task_list_item":
            tag = "to-do:completed" if i.get("attrs", {}).get("checked") else "to-do"
            li.append('<span data-tag="%s">%s</span>' % (tag, _item_inline(i, image_ref, audio_ref)))
        else:
            li.append(_item_inline(i, image_ref, audio_ref))
        if not li[-1]:
            li[-1] = "<br/>"
        li.append("</li>")
        out.append("".join(li))
        # Graph places a sublist beside its parent item. Use that same
        # structure so a leaf edit can retain the containing list's IDs.
        for c in _nested_lists(i.get("children") or []):
            if c["type"] == "list":
                _render_list(c, out, depth + extra_indent + 1, image_ref, audio_ref)
    out.append("</ol>" if ordered else "</ul>")
    out.extend(["</%s>" % list_tag] * extra_indent)


def _nested_lists(children):
    """Qt separates adjacent marker styles; Graph stores them on each item."""
    result = []
    for token in children:
        if token["type"] != "list":
            continue
        attrs = token.get("attrs", {})
        items = [dict(item, attrs=dict(item.get("attrs", {}), list_style=attrs.get("list_style", "")))
                 for item in token.get("children", [])]
        previous = result[-1] if result else None
        if (previous and previous["children"] and previous["attrs"].get("ordered") == attrs.get("ordered")
                and attrs.get("start", 1) == 1 and not attrs.get("list_indent")
                and not previous["attrs"].get("list_indent")
                and previous["children"][-1].get("attrs", {}).get("list_style", "") != attrs.get("list_style", "")):
            previous["children"].extend(items)
        else:
            result.append(dict(token, children=items))
    return result


def _has_sublist(item):
    return any(c["type"] == "list" for c in item.get("children") or [])


def _item_inline(item, image_ref=None, audio_ref=None):
    parts = []
    for c in item.get("children") or []:
        if c["type"] in ("block_text", "paragraph"):
            fragments = []
            for tag, content in _paragraphs(c.get("children"), image_ref, audio_ref):
                fragments.append('<span data-tag="%s">%s</span>' % (tag, content) if tag else content)
            # A hard break in an item is a line break in OneNote's item.
            parts.append("<br/>".join(fragments))
    return " ".join(parts)


def _render_table(t, out, image_ref=None, audio_ref=None):
    rows = []
    for part in t.get("children") or []:
        if part["type"] == "table_head":
            rows.append([_render_cell(c, image_ref, audio_ref) for c in part.get("children") or []])
        elif part["type"] == "table_body":
            for r in part.get("children") or []:
                rows.append([_render_cell(c, image_ref, audio_ref) for c in r.get("children") or []])
    # Graph emits CSS borders on reads, but accepts only the HTML border
    # attribute on writes. Reusing its output style creates borderless tables.
    out.append('<table border="1">')
    for r in rows:
        out.append("<tr>" + "".join('<td>%s</td>' % (c or "<br/>") for c in r) + "</tr>")
    out.append("</table>")


def _render_cell(cell, image_ref, audio_ref=None):
    if cell.get("attrs", {}).get("block"):
        parts = []
        _render_blocks(cell.get("children"), parts, image_ref=image_ref, audio_ref=audio_ref, in_cell=True)
        return "".join(parts) or "<p><br/></p>"
    return _inline_html(cell.get("children"), image_ref, audio_ref)


def walk_text_local(tokens):
    out = []
    for t in tokens or []:
        if t["type"] in ("text", "codespan"):
            out.append(t.get("raw", ""))
        elif t["type"] == "softbreak":
            out.append(" ")
        elif t["type"] == "linebreak":
            out.append("\n")
        else:
            out.append(walk_text_local(t.get("children")))
    return "".join(out)


# ---------------------------------------------------------------- hoisting images
#
# OneNote keeps every image as a sibling of the paragraphs, and the save can
# only leave an image untouched when it is a top-level run of its own. An
# image the editor left inside a list item, a quote, a heading or a table
# cell is lifted out before rendering: the block is split around it, and the
# image becomes a paragraph between the halves.

def hoist_images(tokens):
    """Block tokens -> the same content with every image as a top-level
    paragraph of its own."""
    out = []
    for token in tokens or []:
        kind = token["type"]
        if kind == "list":
            out.extend(_hoist_list(token))
        elif kind in ("paragraph", "heading"):
            out.extend(_split_block(token))
        elif kind == "block_quote":
            inner = hoist_images(token.get("children"))
            out.extend(_regroup(inner, lambda kids: dict(token, children=kids)))
        elif kind == "table":
            hoisted = []
            out.append(_table_without_images(token, hoisted))
            out.extend(hoisted)
        else:
            out.append(token)
    return out


def _image_para(token):
    return {"type": "paragraph", "children": [token]}


def _has_content(run):
    """The run holds something visible — anything but whitespace-only text."""
    return any(not (t["type"] == "text" and not t.get("raw", "").strip()) for t in run)


def _segments(children):
    """Inline tokens -> [("inline", tokens)] and [("image", token)] in order."""
    parts, run = [], []
    for c in children or []:
        if c["type"] == "image":
            if _has_content(run):
                parts.append(("inline", run))
            run = []
            parts.append(("image", c))
        else:
            run.append(c)
    if _has_content(run):
        parts.append(("inline", run))
    return parts


def _split_block(token):
    """A paragraph or heading -> itself, or its text halves around each image."""
    parts = _segments(token.get("children"))
    if not any(kind == "image" for kind, _ in parts):
        return [token]
    return [_image_para(t) if kind == "image" else dict(token, children=t) for kind, t in parts]


def _regroup(tokens, wrap):
    """Wrap consecutive non-image tokens back into their container (a quote),
    leaving hoisted image paragraphs between the wrapped groups."""
    out, group = [], []
    for t in tokens:
        if _is_image_para(t):
            if group:
                out.append(wrap(group))
                group = []
            out.append(t)
        else:
            group.append(t)
    if group:
        out.append(wrap(group))
    return out


def _is_image_para(token):
    kids = token.get("children") or []
    return token["type"] == "paragraph" and len(kids) == 1 and kids[0]["type"] == "image"


def _hoist_list(token):
    """A list -> [list, image, list, …]: split at every item holding an image,
    each text run keeping its place between the images around it, and a
    nested sublist's own images following the item that held it."""
    out, items = [], []

    def flush():
        if items:
            out.append(dict(token, children=list(items)))
            items.clear()

    for item in token.get("children") or []:
        text = [c for c in item.get("children") or [] if c["type"] in ("block_text", "paragraph")]
        nested = [c for c in item.get("children") or [] if c["type"] == "list"]
        parts = _segments(text[0].get("children")) if text else []
        nested_out = [t for n in nested for t in _hoist_list(n)]
        if not any(kind == "image" for kind, _ in parts) and not any(_is_image_para(t) for t in nested_out):
            items.append(item)
            continue
        # Text before the first image keeps the item (and its non-image
        # sublists); every image closes the list so far; every later run
        # opens a fresh half-item, so nothing between two images is lost.
        head = parts[0][1] if parts and parts[0][0] == "inline" else None
        first = dict(item, children=([dict(text[0], children=head)] if head else [])
                     + [t for t in nested_out if not _is_image_para(t)])
        if first["children"]:
            items.append(first)
        for kind, content in parts[1 if head else 0:]:
            if kind == "image":
                flush()
                out.append(_image_para(content))
            else:
                items.append(dict(item, children=[dict(text[0], children=content)]))
        if any(_is_image_para(t) for t in nested_out):
            flush()
            out.extend(t for t in nested_out if _is_image_para(t))
    flush()
    return [t for t in out if t["type"] != "list" or t.get("children")]


def _table_without_images(token, out):
    """Images cannot live in a cell: the cell keeps the alt text and the image
    is placed after the table."""
    hoisted = []

    def strip(cell):
        kept = []
        for c in cell.get("children") or []:
            if c["type"] == "image":
                hoisted.append(c)
                kept.append({"type": "text", "raw": _alt_of(c)})
            else:
                kept.append(c)
        return dict(cell, children=kept)

    def walk(node):
        if node["type"] == "table_cell":
            return strip(node)
        if node.get("children"):
            return dict(node, children=[walk(c) for c in node["children"]])
        return node

    table = walk(token)
    out.extend(_image_para(i) for i in hoisted)   # appended by the caller after the table
    return table


def markdown_to_runs(md, image_ref=None, audio_ref=None):
    """Markdown -> the page as OneNote sees it: a list of runs.

        [{"kind": "text", "html": "<p>…</p><p>…</p>"},
         {"kind": "image", "html": "<img …/>", "url": "file:///…"}]

    The element planner updates individual changed blocks and media objects.
    Unchanged media stay outside every replacement; sending one back would
    copy its resource.
    """
    blocks = []
    _render_blocks(hoist_images(_parse(md or "")), blocks, 0, image_ref, audio_ref)
    runs, text = [], []
    for html in blocks:
        if html.startswith(("<img", "<object", "<audio")):
            if text:
                runs.append({"kind": "text", "html": "".join(text)})
                text = []
            kind = "image" if html.startswith("<img") else "audio"
            ref = re.search(r'(?:src|data)="([^"]*)"', html)
            runs.append({"kind": kind, "html": html, "ref": _html.unescape(ref.group(1)) if ref else ""})
        else:
            text.append(html)
    if text:
        runs.append({"kind": "text", "html": "".join(text)})
    return runs


# What the HTML below writes as a look its reader (Converter) has no reading
# for: each comes back from OneNote as plain text. The provider does not
# offer their tools, and a save holding one is refused rather than flattened
# (onenote.py). Named by the parser's token types, as the user knows them.
UNKEPT_KINDS = {"block_quote": "a quote", "block_code": "a code block",
                "codespan": "inline code", "thematic_break": "a rule"}


def unkept_formatting(md):
    """The names of every construct in this Markdown that a save would
    flatten, in document order and without repeats — empty when the page
    can hold all of it."""
    found = []

    def walk(tokens):
        for token in tokens or []:
            name = UNKEPT_KINDS.get(token["type"])
            if name and name not in found:
                found.append(name)
            walk(token.get("children"))

    walk(_parse(md))
    return found


def markdown_to_onenote_html(md, image_ref=None, audio_ref=None):
    out = []
    _render_blocks(hoist_images(_parse(md)), out, 0, image_ref, audio_ref)
    return "\n".join(out) or "<p%s></p>" % P_STYLE
