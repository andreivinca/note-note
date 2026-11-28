"""Markdown -> AST for the providers, on top of the vendored mistune.

Parses the dialect the notes are kept in, the one qthtml.reader writes:
GitHub task lists, tables (inside quotes and list items too, where GitHub
reads them), ~~strikethrough~~, ==highlight== (mark), and `_underline_`
(the reader writes underline as _x_, italic as *x*). Where no delimiter can
mark a selection — inside a word, around an underscore — the reader writes
the HTML tag that says the same (`<u>`, `<strong>`, `<em>`, `<s>`, `<mark>`),
read here as the token the delimiter would have made. Backslash escapes come
out resolved, soft wraps appear as `softbreak` and "two spaces + newline" (or
a backslash before the newline) as `linebreak`. Renderers live with the
providers.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mistune  # noqa: E402
from mistune.plugins.table import table_in_list, table_in_quote  # noqa: E402
import htmltables  # noqa: E402
import tagpairs  # noqa: E402
import textcolor  # noqa: E402
import audio  # noqa: E402

# A backslash takes the character after it, so `\_` is an underscore in the
# text and `\\_` a backslash before the closing marker.
UNDERLINE_PATTERN = r"(?<![\w_])_(?!\s)(?:\\[^\n]|[^\\_\n])+?(?<!\s)_(?![\w_])"

# A bare formatting tag, by the names a structured table cell accepts
# (htmltables.INLINE_TAGS). An attribute makes it some other HTML.
FORMAT_TAG_PATTERN = r"<(?i:%s)>" % "|".join(htmltables.INLINE_TAGS)


def _parse_underline(inline, m, state):
    # UNDERLINE_PATTERN has already matched both delimiters, so the body is
    # simply what lies between them; re-rendering it as inline content is what
    # keeps *bold*, `code` and links working inside an underline.
    text = m.group(0)[1:-1]
    new_state = state.copy()
    new_state.src = text
    children = inline.render(new_state)
    state.append_token({"type": "underline", "children": children})
    return m.end()


def _underline_plugin(md):
    md.inline.register("underline", UNDERLINE_PATTERN, _parse_underline, before="emphasis")


def _parse_format_tag(inline, m, state):
    # Up to the tag that closes this one, counting nested tags of the same
    # name (tagpairs). Unclosed, it is the HTML it would have been without
    # this rule.
    name = m.group(0)[1:-1].lower()
    closing = tagpairs.closing_tags(state, name, "<%s>" % name, "</%s>" % name).get(m.end())
    if closing is None:
        state.append_token({"type": "inline_html", "raw": m.group(0)})
        return m.end()
    child = state.copy()
    child.src = state.src[m.end():closing[0]]
    state.append_token({"type": htmltables.INLINE_TAGS[name], "children": inline.render(child)})
    return closing[1]


def _format_tag_plugin(md):
    md.inline.register("format_tag", FORMAT_TAG_PATTERN, _parse_format_tag, before="inline_html")


# A line break takes the spaces and tabs that start the next line with it,
# as CommonMark says, and nothing else. mistune's own rules take any white
# space, which would take out of the text the U+00A0 run that indents a
# line after a break (the dialect's indent, mdtext.escape_line_start).
def _parse_linebreak(inline, m, state):
    state.append_token({"type": "linebreak"})
    return m.end()


def _parse_softbreak(inline, m, state):
    state.append_token({"type": "softbreak"})
    return m.end()


def _breaks_plugin(md):
    md.inline.register("linebreak", r"(?:\\| {2,})\n[ \t]*", _parse_linebreak)
    md.inline.register("softbreak", r" *\n[ \t]*", _parse_softbreak)


_md = mistune.create_markdown(renderer=None, plugins=[
    "task_lists", "strikethrough", "table", table_in_quote, table_in_list, "mark",
    _underline_plugin, _format_tag_plugin, textcolor.plugin, audio.plugin, _breaks_plugin])

# A display width the author chose, written right after an image the way
# pandoc writes attributes: `![alt](pic.png){width=320}`. mistune leaves it
# as literal text after the image token; `parse` folds it into the token's
# attrs, so every renderer sees a width and no reader ever sees the marker
# as note text. Anything not exactly this shape stays what it is: text.
IMAGE_WIDTH = re.compile(r"^\{width=(\d{1,5})\}")


def _absorb_image_widths(tokens):
    for index, token in enumerate(tokens[:-1]):
        follower = tokens[index + 1]
        if token.get("type") != "image" or follower.get("type") != "text":
            continue
        m = IMAGE_WIDTH.match(follower.get("raw", ""))
        if not m:
            continue
        token.setdefault("attrs", {})["width"] = int(m.group(1))
        follower["raw"] = follower["raw"][m.end():]
    tokens[:] = [t for t in tokens if not (t.get("type") == "text" and t.get("raw") == "")]
    for token in tokens:
        if token.get("children"):
            _absorb_image_widths(token["children"])


def parse(markdown):
    """Markdown text -> list of mistune AST tokens."""
    tokens = _md(markdown.replace("\r", ""))
    _absorb_image_widths(tokens)
    _read_html_blocks(tokens)
    return tokens


def _read_html_blocks(tokens):
    result = []
    for token in tokens:
        if token["type"] == "block_html":
            result.extend(_html_block(token))
            continue
        if token.get("children"):
            _read_html_blocks(token["children"])
        result.append(token)
    tokens[:] = result


def _html_block(token):
    """The tokens an HTML block reads as: a table or a list in the dialect's
    semantic HTML, or a recording. Any other HTML stays HTML, which the
    editor shows read-only as its source (docs/decisions.md)."""
    raw = token.get("raw", "")
    try:
        if re.match(r"\s*<table(?:\s|>)", raw, re.I):
            return [htmltables.parse_table(raw)]
        if re.match(r"\s*<(?:ul|ol)(?:\s|>)", raw, re.I):
            return htmltables.parse_lists(raw)
    except ValueError:
        return [token]
    attrs = audio.from_markup(raw)
    return [token] if attrs is None else [{"type": "audio", "attrs": attrs}]


def walk_text(tokens):
    """Visible document text, excluding image alt labels and markup."""
    out = []
    for t in tokens or []:
        if t["type"] in ("text", "codespan", "block_code"):
            out.append(t.get("raw", ""))
        elif t["type"] in ("image", "audio"):
            continue
        elif t["type"] == "softbreak":
            out.append(" ")
        elif t["type"] == "linebreak":
            out.append("\n")
        else:
            out.append(walk_text(t.get("children")))
    return "".join(out)
