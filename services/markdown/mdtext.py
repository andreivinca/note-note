"""Writing text back out as Markdown, without it being read as Markdown again.

Escaping is deliberately *minimal*: a note that says `2 * 3 = 6` must not grow
a backslash on every save, which is exactly the complaint that Qt's own
Markdown writer earned. A marker is escaped only where it could actually
open or close something — and `reader` verifies the result by re-parsing it,
falling back to `strict` escaping if a single character would have changed
the meaning.

The lenient rules have to know every construct `parse.py` enables, because
the fallback is blunt: it escapes every marker in the whole note, which is
the complaint above all over again, and it cannot repair a line start at
all — a two-dash line under text, the shape of an e-mail signature, was a
setext underline the strict pass could not undo, and the note could not be
saved. Add a rule here for a construct before enabling it there.
"""
import re

ALWAYS = set("\\`")
# `*` and `~` only mean something next to a non-space character; a lone one
# between spaces is literal in every dialect we care about.
ADJACENT = set("*~")
# What can start a heading (one to six `#` before a space or the line's
# end), a quote, a bullet (a marker before a space, or alone: an empty
# item), a rule, a table row — and a line made of nothing but dashes or
# nothing but equals signs, however few: under a line of text it is a setext
# underline, which turns that line into a heading and is itself consumed. An
# e-mail signature's `--` is exactly that. `#tag` and `==-==` start nothing.
# Only spaces and tabs indent a block: a line opening with the dialect's
# U+00A0 indent is text, whatever follows it.
LINE_START = re.compile(r"^([ \t]*)(#{1,6}(?=[ \t]|$)|>|[-+*](?=[ \t]|$)|(?:=+|-+)[ \t]*$|\|)")
# An ordered item: up to nine digits and `.` or `)`, before a space or the
# line's end. `3.5 hours` and `2026.11.28` are text.
LINE_NUMBER = re.compile(r"^([ \t]*\d{1,9})([.)])(?=[ \t]|$)")
# A table's delimiter row without a leading pipe (`---|---`): with a line of
# text above it, the two become a table and the row disappears.
TABLE_DELIMITER = re.compile(r"^(\s*:?)(-)(?=-*:?\s*(?:\|\s*:?-+:?\s*)+\|?\s*$)")
# A link reference definition (`[name]: url`) is consumed whole by the parser.
LINK_DEFINITION = re.compile(r"^(\s*)(\[)(?=[^\]\n]*\]:)")
# A checkbox at the start of a list item's text, as the parser finds one
# (mistune/plugins/task_lists.py): it makes the item a task.
TASK_MARKER = re.compile(r"^(\[)(?=[ xX]\](?:\s|$))")
# A heading's closing sequence, as the parser drops it (mistune's
# _ATX_HEADING_TRIM): a run of `#` ending the line, after white space or as
# all of it. `## Notes on C #` would lose its `#`.
HEADING_CLOSE = re.compile(r"(^|\s)(#+\s*)$")
STRICT = re.compile(r"([\\*_`~=\[\]<>|])")
UNESCAPED_PIPE = re.compile(r"(?<!\\)((?:\\\\)*)\|")
LINK_DESTINATION_MARKERS = re.compile(r"([\\()]|^<)")
# What ends a bare destination or breaks its line: ASCII whitespace and
# control characters.
LINK_DESTINATION_BREAKS = re.compile(r"[\x00-\x20\x7f]")
# An entity reference the parser would decode in a destination (`&copy;`),
# exactly as its own pattern (mistune.util._charref_re) finds one.
LINK_DESTINATION_ENTITY = re.compile(r"&(?=#[0-9]{1,7};|#[xX][0-9a-fA-F]+;|[^\t\n\f <&#;]{1,32};)")
LEADING_WHITESPACE = re.compile(r"^[ \t]+")


def escape_inline(text, strict=False, before=" ", after=" "):
    """Escape what would otherwise be read as inline Markdown. `before` and
    `after` are the characters the text is written between: whether a
    marker at its edge opens or closes something depends on them, as it
    does inside the text. A space, by default, as at a line's edges."""
    if not text:
        return ""
    if strict:
        return STRICT.sub(r"\\\1", text)
    link_ahead = "](" in text
    out = []
    for index, char in enumerate(text):
        previous = text[index - 1] if index else before
        following = text[index + 1] if index + 1 < len(text) else after
        escape = (char in ALWAYS
                  or (char in ADJACENT and not (previous.isspace() and following.isspace()))
                  or (char == "_" and _emphasises(previous, following))
                  # `==` opens or closes a highlight; a lone `=` is arithmetic.
                  or (char == "=" and (previous == "=" or following == "="))
                  # A tag, a closing tag, a comment or a processing instruction.
                  or (char == "<" and (following.isalpha() or following in "/!?"))
                  or (char in "[]" and link_ahead)
                  # A `!` right before a link written after this text would
                  # make the link an image.
                  or (char == "!" and index == len(text) - 1 and after == "["))
        out.append("\\" + char if escape else char)
    return "".join(out)


def _emphasises(before, after):
    """Could this underscore open or close emphasis?

    Markdown does not read `user_name_field` as emphasis: an underscore only
    counts next to a word boundary, which is why `*` and `_` need different
    rules and why the naive one put a backslash in every identifier.
    """
    opens = not (before.isalnum() or before == "_") and not after.isspace()
    closes = not (after.isalnum() or after == "_") and not before.isspace()
    return opens or closes


def escape_line_start(line):
    """A line start that would become a heading, list, quote, rule or table.

    Escaped is exactly what the parser would read as one, so the escape is
    never visible text the author did not write: `**bold**` is not a bullet
    (only a marker before a space or alone on its line is), `#tag` is not a
    heading and `3.5 hours` is not a list.
    """
    line = line or ""
    leading = LEADING_WHITESPACE.match(line)
    if leading:
        indent = leading.group(0).expandtabs(4)
        if len(indent) >= 4:
            # Prose uses non-breaking indentation in our Markdown dialect.
            # Literal tabs/four spaces would turn its inline markup into code.
            line = "\u00a0" * len(indent) + line[leading.end():]
    line = LINE_START.sub(r"\1\\\2", line)
    line = TABLE_DELIMITER.sub(r"\1\\\2", line)
    line = LINK_DEFINITION.sub(r"\1\\\2", line)
    return LINE_NUMBER.sub(r"\1\\\2", line)


def escape_item_start(line, task=False):
    """The first line of a list item's text, written after its marker. Its
    start is a line start like any other (`- # of guests` would open a
    heading, `- - cons` a list), and a checkbox there makes an item that has
    none of its own a task (`- [ ] x`)."""
    line = escape_line_start(line)
    return line if task else TASK_MARKER.sub(r"\\\1", line)


def escape_heading_end(text):
    """A heading's text, a `#` run at its end kept as text rather than read
    as the heading's closing sequence."""
    return HEADING_CLOSE.sub(r"\1\\\2", text)


def escape_text(text):
    """Conservative escaping for plain text supplied by a remote backend."""
    return escape_inline(text, strict=True)


def escape_image_alt(text):
    """Keep a plain image description inside one Markdown label.

    Generated descriptions can contain blank lines or Markdown delimiters.
    Whitespace belongs to the label, not the surrounding document structure.
    """
    return escape_text(" ".join(text.split()))


def escape_table_cell(text):
    """Protect pipes in serialized inline Markdown without escaping them twice.

    An odd number of backslashes already protects the pipe. An even number
    represents literal backslashes and still needs an escape for the pipe.
    """
    return UNESCAPED_PIPE.sub(r"\1\\|", text).replace("\n", " ")


def escape_link_destination(url):
    """Protect Markdown delimiters while preserving the URL after parsing.

    Escaping only a closing parenthesis leaves an unmatched opening one,
    so Markdown reads the entire link as text. Backslashes must be escaped
    too, or they can consume the escape intended for a following delimiter.
    A leading `<` would open the bracketed form, and an entity reference
    would be decoded. A space or a control character would end the
    destination, so it is written percent-encoded, which is what the parser
    turns it into anyway: the bracketed form (`<a b>`) is no alternative,
    since the parser refuses a backslash or bracket inside one.
    """
    url = LINK_DESTINATION_ENTITY.sub("&amp;", url)
    url = LINK_DESTINATION_MARKERS.sub(r"\\\1", url)
    return LINK_DESTINATION_BREAKS.sub(lambda match: "%%%02X" % ord(match.group(0)), url)


def code_span(text):
    """Choose a delimiter that cannot be closed by the code's own backticks."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    delimiter = "`" * (longest + 1)
    pad = text.startswith("`") or text.endswith("`") or (
        text.startswith(" ") and text.endswith(" ") and bool(text.strip()))
    body = " " + text + " " if pad else text
    return delimiter + body + delimiter


def code_fence(text):
    """A backtick fence longer than every backtick run in its body."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)
