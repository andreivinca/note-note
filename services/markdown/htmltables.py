"""Rich tables and styled lists stored as semantic HTML inside Markdown.

Pipe tables cannot hold multiple paragraphs, lists or another table. Only those
richer tables use this representation. Ordinary tables keep their Markdown syntax.
HTML is parsed into the same AST as Markdown, never passed through to the editor.
"""
import html
import re

import audio
import htmltree
import textcolor
import liststyles
from mistune import HTMLRenderer
from mistune.core import BlockState


def rows(node):
    """Rows belonging to this table, excluding rows of nested tables."""
    for child in node.children:
        if child.tag == "tr":
            yield child
        elif child.tag in {"thead", "tbody", "tfoot"}:
            yield from rows(child)


def structured(node):
    """A pipe cell holds one line, possibly wrapped in a single paragraph."""
    for row in rows(node):
        for cell in row.children:
            if cell.tag not in {"td", "th"}:
                continue
            content = [part for part in cell.children if part.tag != "br"
                       and (part.tag is not None or (part.text or "").strip())]
            blocks = [part for part in content if part.tag in BLOCK_TAGS]
            if blocks and (len(content) > 1 or blocks[0].tag != "p"):
                return True
            if _has_line_break(cell):
                return True
    return False


def _has_line_break(node):
    """Only breaks between runs of content belong to the cell's text."""
    def leaves(part):
        if not part.children:
            yield part
        for child in part.children:
            yield from leaves(child)

    content = False
    after_break = False
    for leaf in leaves(node):
        if leaf.tag == "br":
            after_break = content
        elif leaf.tag in {"img", "audio", "object"} or (leaf.text or "").strip():
            if after_break:
                return True
            content = True
    return False


def parse_table(source):
    nodes = [node for node in htmltree.parse(source).children
             if node.tag is not None or (node.text or "").strip()]
    if len(nodes) != 1 or nodes[0].tag != "table":
        raise ValueError("An HTML table must be a complete table block")
    return _table(nodes[0])


def parse_lists(source):
    nodes = [node for node in htmltree.parse(source).children
             if node.tag is not None or (node.text or "").strip()]
    if not nodes or any(node.tag not in {"ul", "ol"} for node in nodes):
        raise ValueError("An HTML list must contain complete list blocks")
    return _blocks(nodes)


# What an HTML table or list holds besides its cells and items: its own
# structure, and white space between tags. Anything else is content the
# reading below has no place for, so it is refused rather than dropped, and
# the block stays the HTML it is (parse._html_block).
TABLE_PARTS = {"tr", "thead", "tbody", "tfoot", "colgroup", "col"}
SECTION_PARTS = {"tr"}
ROW_PARTS = {"td", "th"}
LIST_PARTS = {"li", "ul", "ol"}


def _only(node, parts):
    for child in node.children:
        if child.tag is None:
            if (child.text or "").strip():
                raise ValueError("Text outside the cells or items of an HTML table or list")
        elif child.tag not in parts:
            raise ValueError("Unsupported content in an HTML table or list: " + str(child.tag))


def _check_list(node):
    _only(node, LIST_PARTS)
    for child in node.children:
        if child.tag in {"ul", "ol"}:
            _check_list(child)


def _table(node):
    _only(node, TABLE_PARTS)
    for section in node.children:
        if section.tag in {"thead", "tbody", "tfoot"}:
            _only(section, SECTION_PARTS)
    records = []
    for row in rows(node):
        _only(row, ROW_PARTS)
        cells = []
        for cell in row.children:
            if cell.tag not in {"td", "th"}:
                continue
            if any(cell.attrs.get(key, "1") != "1" for key in ("rowspan", "colspan")):
                raise ValueError("Merged table cells are not supported")
            cells.append({"type": "table_cell", "attrs": {"block": True},
                          "children": _blocks(cell.children)})
        if cells:
            records.append({"type": "table_row", "children": cells})
    if not records or any(len(row["children"]) != len(records[0]["children"]) for row in records):
        raise ValueError("A table must have equally sized rows")
    return {"type": "table", "children": [
        {"type": "table_head", "children": records[0]["children"]},
        {"type": "table_body", "children": records[1:]}
    ]}


BLOCK_TAGS = {"p", "div", "table", "ul", "ol", "blockquote", "pre", "hr",
              "h1", "h2", "h3", "h4", "h5", "h6"}
INLINE_TAGS = {"b": "strong", "strong": "strong", "i": "emphasis", "em": "emphasis",
               "u": "underline", "s": "strikethrough", "del": "strikethrough", "mark": "mark"}


def _plain(node):
    if node.tag is None:
        return node.text or ""
    return "".join(_plain(child) for child in node.children)


def _inline(nodes):
    out = []
    for node in nodes:
        tag = node.tag
        if tag is None:
            out.append({"type": "text", "raw": node.text or ""})
        elif tag in INLINE_TAGS:
            out.append({"type": INLINE_TAGS[tag], "children": _inline(node.children)})
        elif tag == "code":
            out.append({"type": "codespan", "raw": _plain(node)})
        elif tag == "br":
            out.append({"type": "linebreak"})
        elif tag == "a":
            out.append({"type": "link", "attrs": {"url": node.attrs.get("href", "")},
                        "children": _inline(node.children)})
        elif tag == "img":
            attrs = {"url": node.attrs.get("src", "")}
            if node.attrs.get("width", "").isdigit():
                attrs["width"] = int(node.attrs["width"])
            out.append({"type": "image", "attrs": attrs,
                        "children": [{"type": "text", "raw": node.attrs.get("alt", "")}]})
        elif tag == "audio":
            attrs = audio.from_attributes(node.attrs)
            if attrs is None:
                raise ValueError("Unsupported audio in an HTML table or list")
            out.append({"type": "audio", "attrs": attrs})
        elif tag == "span":
            children = _inline(node.children)
            color = textcolor.from_style(node.attrs.get("style", ""))
            if color:
                out.append({"type": "text_color", "attrs": {"color": color}, "children": children})
            else:
                out.extend(children)
        elif tag != "input":
            raise ValueError("Unsupported content in an HTML table or list: " + str(tag))
    return out


def _blocks(nodes):
    out, inline = [], []

    def flush():
        if inline and any(node.tag is not None or (node.text or "").strip() for node in inline):
            out.append({"type": "paragraph", "children": _inline(inline)})
        inline.clear()

    for node in nodes:
        tag = node.tag
        if tag not in BLOCK_TAGS:
            inline.append(node)
            continue
        flush()
        if tag == "table":
            out.append(_table(node))
        elif tag in {"p", "div"}:
            if any(child.tag in BLOCK_TAGS for child in node.children):
                out.extend(_blocks(node.children))
            else:
                out.append({"type": "paragraph", "children": _inline(node.children)})
        elif tag in {"ul", "ol"}:
            _check_list(node)
            out.extend(lists(node, _item))
        elif tag == "blockquote":
            out.append({"type": "block_quote", "children": _blocks(node.children)})
        elif tag == "pre":
            out.append({"type": "block_code", "raw": _plain(node)})
        elif tag == "hr":
            out.append({"type": "thematic_break"})
        else:
            out.append({"type": "heading", "attrs": {"level": int(tag[1])},
                        "children": _inline(node.children)})
    flush()
    return out


def list_start(node):
    """The number a list's first item shows: the list's `start`, or the first
    item's own `value`, which is how OneNote exports a list it restarted
    (`<li value="2">`). 1 when neither holds a number."""
    first = next((child for child in node.children if child.tag == "li"), None)
    start = (first.attrs.get("value") if first is not None else None) or node.attrs.get("start", "1")
    return int(start) if re.fullmatch(r"-?\d+", start) else 1


def lists(node, read_item, depth=1):
    """The list tokens of an HTML list, its items read by `read_item(li, depth)`.

    An item takes the list's marker style unless it names its own, and a
    change of style starts another list, which counts from 1. A sublist
    beside an item belongs to that item; one before any item lifts its own
    level instead (list_indent).
    """
    ordered = node.tag == "ol"
    inherited = liststyles.from_attributes(node.attrs, liststyles.default(ordered))
    indent = int(node.attrs.get("data-list-indent", "0"))
    groups = []
    for child in node.children:
        if child.tag in {"ul", "ol"}:
            nested = lists(child, read_item, depth + 1)
            if groups and groups[-1]["children"]:
                groups[-1]["children"][-1]["children"].extend(nested)
            else:
                for token in nested:
                    token["attrs"]["list_indent"] = max(depth + 1, indent + 1, token["attrs"].get("list_indent", 0))
                groups.extend(nested)
            continue
        if child.tag != "li":
            continue
        style = liststyles.from_attributes(child.attrs, inherited)
        if not groups or groups[-1]["attrs"]["list_style"] != style:
            start = list_start(node) if not groups else 1
            groups.append({"type": "list", "tight": True, "children": [],
                           "attrs": {"ordered": ordered, "start": start, "list_style": style, "list_indent": indent}})
        groups[-1]["children"].append(read_item(child, depth))
    return groups


def _item(node, depth):
    """A list item of the semantic HTML: its blocks, and its checkbox."""
    item = {"type": "list_item", "children": _blocks(node.children)}
    checks = list(_item_checkboxes(node))
    if checks:
        item.update(type="task_list_item", attrs={"checked": "checked" in checks[0].attrs})
    return item


def _item_checkboxes(node):
    for child in node.children:
        if child.tag == "input":
            yield child
        elif child.tag not in {"ul", "ol", "table"}:
            yield from _item_checkboxes(child)


class _Renderer(HTMLRenderer):
    def list(self, text, ordered, start=None, depth=0, list_style="", list_indent=0):
        tag = "ol" if ordered else "ul"
        attrs = ' start="%d"' % start if ordered and start not in (None, 1) else ""
        if list_style == liststyles.default(ordered):
            list_style = ""
        attrs += liststyles.attributes(list_style, list_indent)
        return "<%s%s>%s</%s>" % (tag, attrs, text, tag)

    def table(self, text):
        return "<table>" + text + "</table>"

    def table_head(self, text):
        return "<tr>" + text + "</tr>"

    def table_body(self, text):
        return text

    def table_row(self, text):
        return "<tr>" + text + "</tr>"

    def table_cell(self, text, align=None, head=False, block=False):
        return "<td>" + (text if block else "<p>" + text + "</p>") + "</td>"

    def underline(self, text):
        return "<u>" + text + "</u>"

    def strikethrough(self, text):
        return "<s>" + text + "</s>"

    def text_color(self, text, color):
        return textcolor.span(color, text)

    def mark(self, text):
        return "<mark>" + text + "</mark>"

    def task_list_item(self, text, checked=False):
        from mistune.plugins.task_lists import render_task_list_item
        return render_task_list_item(self, text, checked)

    def block_code(self, code, info=None):
        return "<pre><code>" + html.escape(code.rstrip("\n"), quote=False).replace("\n", "&#10;") + "</code></pre>"

    def image(self, text, url, title=None, width=0):
        result = super().image(text, url, title)
        return result.replace(" />", ' width="%d" />' % width) if width else result

    # mistune names the renderer's arguments after the token's attrs, and an
    # audio token's identity is its `id`.
    def audio(self, url, title, id=""):  # noqa: A002
        return audio.markup(url, title, id)

    def softbreak(self):
        return " "


def table_markup(cells):
    """Rows of Markdown cell contents -> one canonical HTML table block."""
    from parse import parse
    renderer = _Renderer(allow_harmful_protocols=True)
    rows_html = []
    for row in cells:
        contents = [renderer.render_tokens(parse(cell), BlockState()).replace("\n", "") or "<p></p>" for cell in row]
        rows_html.append("<tr>" + "".join("<td>" + text + "</td>" for text in contents) + "</tr>")
    return "<table>" + "".join(rows_html) + "</table>"


def list_markup(markdown, style, indent=0):
    """A list whose marker cannot be expressed in Markdown uses semantic HTML."""
    from parse import parse
    tokens = parse(markdown)
    lists = [token for token in tokens if token["type"] == "list"]
    if not lists:
        raise ValueError("A styled list must contain list items")
    for token in lists:
        token["attrs"].update(list_style=style, list_indent=indent)
    return markup(tokens)


def markup(tokens):
    """Canonical semantic HTML for already parsed document blocks."""
    return _Renderer(allow_harmful_protocols=True).render_tokens(tokens, BlockState()).replace("\n", "")
