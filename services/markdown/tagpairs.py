"""Which closing tag ends each opening tag in an inline source.

The inline rules that read an HTML element as formatting (a bare `<b>`, a
coloured `<span>`) need the tag that closes the one they start at,
counting nested tags of the same name. Searching forwards from every
opening tag reads a note holding many unclosed ones in quadratic time, so
the pairs are found in one pass over the source and kept for the rest of
the parse, the way mistune keeps its bracket map
(mistune/_inline/links.get_closing_bracket_map).

A tag inside a code span is the code's text (`` `</span>` ``), and an
escaped `\\<` is a character, not a tag: the pass steps over both, as the
parser itself does.
"""
import re

# A backslash escape, a backtick run, an opening tag, a closing tag.
TOKEN = r"(\\.)|(`+)|(%s)|(%s)"


def closing_tags(state, name, opening, closing):
    """{end of an opening tag: (start, end) of the tag that closes it} for
    this state's source. `opening` and `closing` are the two tags' patterns;
    `name` keys the pairs kept on the parse's environment."""
    kept = state.env.setdefault("tag_pairs", {})
    key = (id(state.src), name)
    cached = kept.get(key)
    if cached is not None and cached[0] is state.src:
        return cached[1]
    pairs = _pairs(state.src, re.compile(TOKEN % (opening, closing), re.I | re.S))
    kept[key] = (state.src, pairs)
    return pairs


def _pairs(src, token):
    pairs, open_ends = {}, []
    position = 0
    while True:
        match = token.search(src, position)
        if match is None:
            return pairs
        position = match.end()
        if match.group(2):
            position = _code_span_end(src, match)
        elif match.group(3):
            open_ends.append(match.end())
        elif match.group(4) and open_ends:
            pairs[open_ends.pop()] = (match.start(), match.end())


def _code_span_end(src, run):
    """Past the code span a backtick run opens: the next run of the same
    length closes it. With none, the run is literal backticks."""
    width = len(run.group(2))
    close = re.compile(r"(?<!`)`{%d}(?!`)" % width).search(src, run.end())
    return close.end() if close else run.end()
