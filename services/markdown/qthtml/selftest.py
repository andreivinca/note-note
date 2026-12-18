"""Round-trip tests for the editor's document format.

The property that matters is not that a conversion looks right, but that the
loop closes:

    markdown -> to_html -> [Qt's document] -> to_markdown -> markdown

Anything Qt rewrites on the way through shows up here as a diff. The Qt leg
runs the offscreen QML runtime, so this needs no shell and no display; it is
requires `qml6`; a missing runtime fails the suite.

    python3 services/markdown/qthtml/selftest.py [--verbose]
"""
import argparse
import html as _html
import itertools
import json
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from qthtml import convert, dialect, to_html, to_markdown, unkept  # noqa: E402
from qthtml.writer import RESERVED  # noqa: E402
from parse import parse  # noqa: E402

# Each case is a note as it would sit on disk. The awkward ones are here
# because Qt's *Markdown* writer used to corrupt them (docs/engine-notes.md);
# they are the reason the editor moved to rich text.
CASES = {
    "audio recording": '<audio src="file:///tmp/recording.3gp" title="Audio Recording.3gp"></audio>\n',
    "audio instance identity": '<audio src="file:///tmp/recording.3gp" title="Audio Recording.3gp" data-id="nn-audio-original"></audio>\n',
    "copied audio instances": '<audio src="file:///tmp/recording.3gp" title="Recording" data-id="nn-audio-original"></audio>\n\n<audio src="file:///tmp/recording.3gp" title="Recording" data-id="nn-audio-copy"></audio>\n',
    "audio title escaping": '<audio src="file:///tmp/Audio%20Recording.3gp" title="A &amp; B &quot;recording&quot;"></audio>\n',
    "unavailable recording": '<audio src="" title="Audio recording"></audio>\n',
    "text around audio": 'Before\n\n<audio src="file:///tmp/recording.3gp" title="Audio recording"></audio>\n\nAfter\n',
    "two recordings": '<audio src="file:///tmp/one.wav" title="One"></audio>\n\n<audio src="file:///tmp/two.wav" title="Two"></audio>\n',
    "audio in table": '| Recording |\n|---|\n| <audio src="file:///tmp/recording.3gp" title="Audio recording"></audio> |\n',
    # A list beside a recording makes the table structured HTML, which had
    # no audio: saving raised, and such a note could not be displayed.
    "audio beside a list in a table": (
        '<table><tr><td><p><audio src="file:///tmp/recording.3gp" title="Audio recording" data-id="nn-audio-cell">'
        '</audio></p></td><td><ul><li>one</li><li>two</li></ul></td></tr></table>\n'),
    "audio in a nested table": (
        '<table><tr><td><p>Outer</p></td></tr><tr><td><table><tr><td><p>'
        '<audio src="file:///tmp/recording.3gp" title="Inner recording"></audio></p></td></tr>'
        '<tr><td><p>after</p></td></tr></table></td></tr></table>\n'),
    "text color": '<span style="color:#0070c0;">Mushrooms</span>\n',
    "color in checklist": '- [x] <span style="color:#0070c0;">Mushrooms</span>\n- [ ] Milk\n',
    "color with formatting": '<span style="color:#ff0000;">**bold** and *italic* and ==mark==</span>\n',
    "color in heading": '# <span style="color:#0070c0;">Heading</span>\n',
    "color in quote": '> <span style="color:#0070c0;">Quote</span>\n',
    "color in table": '| A | B |\n|---|---|\n| <span style="color:#0070c0;">Blue</span> | plain |\n',
    "color in link": '<span style="color:#0070c0;">[link](https://example.com)</span>\n',
    "color in code span": '<span style="color:#0070c0;">`code`</span>\n',
    "adjacent colors": '<span style="color:#ff0000;">red</span><span style="color:#0070c0;">blue</span>\n',
    "color equal to link decoration": '<span style="color:#4282d7;">[link](https://example.com)</span>\n',
    "color equal to quote decoration": '> <span style="color:#9399b2;">Quote</span>\n',
    "color equal to highlight ink": '<span style="color:#1e1e2e;">==mark==</span>\n',
    "literal color HTML in code": '`<span style="color:red;">long</span>`\n',

    "headings": "# One\n\n## Two\n\n### Three\n",
    "deep headings": "#### Four\n\n##### Five\n\n###### Six\n\nbody\n",
    "sixth heading opens the note": "###### Six\n\nbody\n",
    "sixth heading with bold": "###### Six with **bold** inside\n",
    "inline": "para **b** *i* _u_ ~~s~~ ==hi== `c` [l](http://x)\n",
    # Where no delimiter can open and close, the tag that says the same.
    "underline inside a word": "a<u>b</u>c\n",
    "underline opening a word": "<u>un</u>do\n",
    "underline over an underscore": "x <u>a_b</u> y\n",
    "bold underscore inside a word": "a<strong>\\_</strong>b\n",
    "bold punctuation after a word": "example<strong>.com</strong>\n",
    "italic punctuation inside a word": "a<em>.</em>b\n",
    "highlight after an equals sign": "x\\=<mark>y</mark>\n",
    "strikethrough after a tilde": "a\\~<s>b</s>\n",
    "underline after a backslash": "\\\\<u>\\_</u>x\n",
    "italic beside bold": "<em>a</em>**b**\n",
    "bold link inside a word": "a<strong>[link](https://example.com)</strong>b\n",
    "underline inside a word in a heading": "## a<u>b</u>c\n",
    "underline inside a word in a checklist": "- [ ] a<u>b</u>c\n",
    "underline inside a word in a cell": "| a<u>b</u>c | x |\n|---|---|\n| 1 | 2 |\n",
    "heading with formatting": "## Head with ==mark== and *italic*\n",
    "heading with bold": "## Head with **bold** inside\n",
    "heading with a link": "### See [the docs](https://example.com)\n",
    "heading with inline code": "### Notes and `code`\n",
    "heading with an image": "### ![a picture](file:///tmp/note-note-test.png)\n",
    "quote with formatting": "> quoted **bold** and ==mark==\n",
    "item with a link": "- [ ] read [the docs](https://example.com) **today**\n",
    "long paragraph": (
        "This is a fairly long paragraph of ordinary prose that runs well past eighty "
        "columns, because Qt's Markdown writer used to fold it into two.\n"),
    "escapes": "a - b # c 1. d * e\n",
    "lists": "- bullet\n  - nested\n- second\n",
    "circle bullets": '<ul style="list-style-type:circle"><li>One</li><li>Two</li></ul>\n',
    "square bullets": '<ul style="list-style-type:square"><li>One</li><li>Two</li></ul>\n',
    "lowercase numbering": '<ol style="list-style-type:lower-alpha"><li>One</li><li>Two</li></ol>\n',
    "uppercase numbering": '<ol style="list-style-type:upper-alpha"><li>One</li><li>Two</li></ol>\n',
    "Roman numbering": '<ol style="list-style-type:upper-roman"><li>One</li><li>Two</li></ol>\n',
    "lowercase Roman numbering": '<ol style="list-style-type:lower-roman"><li>One</li><li>Two</li></ol>\n',
    "Roman numbering starts at four": '<ol start="4" style="list-style-type:upper-roman"><li>Four</li><li>Five</li></ol>\n',
    "indented first item": '<ul style="list-style-type:circle" data-list-indent="2"><li>First</li></ul>\n',
    "nested marker styles": ('<ul><li><p>Parent</p><ul style="list-style-type:circle"><li><p>Child</p>'
                             '<ul style="list-style-type:square"><li><p>Grandchild</p></li></ul></li></ul></li>'
                             '<li><p>Last</p></li></ul>\n'),
    "styled list inside a table": ('<table><tr><td><ol style="list-style-type:upper-roman"><li><p>One</p></li>'
                                   '<li><p>Two</p></li></ol></td><td><p>Keep</p></td></tr></table>\n'),
    "checkbox inside a styled list": ('<ul style="list-style-type:circle"><li>Parent'
                                     '<ul><li class="task-list-item"><input class="task-list-item-checkbox" '
                                     'type="checkbox" disabled checked/>Child</li></ul></li></ul>\n'),

    "shopping with nested item": (
        "Before\n\n- Coffee beans\n- Oat milk\n  - the barista one\n- Bread\n\nAfter\n"),
    "list ending with nested items": "Before\n\n- parent\n  - child\n    - grandchild\n\nAfter\n",
    "nested lists under siblings": "- first\n  - [ ] child\n- last\n  1. other\n",
    "ordered": "1. first\n2. second\n",
    "code in ordered items": (
        "1. **Install driver:**\n\n"
        "   ```\n   install-driver --needed\n   enable-service\n   ```\n"
        "2. **Configure token:**\n\n"
        "   ```\n   name=Token\n\n   slotListIndex=0\n   ```\n"
        "3. **Sign:**\n\n   Open the PDF.\n\n   Press **Sign**.\n"),
    "code in bullet item": "- Run:\n\n  ```\n  echo one\n  echo two\n  ```\n- Done\n",
    "code in checkbox item": "- [x] Run:\n\n  ```\n  echo done\n  ```\n- [ ] Next\n",
    "nested code continuation": (
        "- outer\n  - inner\n\n    ```\n    echo inner\n    ```\n\n"
        "    inner after\n\n  outer after\n- last\n"),
    "ordered nested code": (
        "9. outer\n   - inner\n\n     ```\n     echo inner\n     ```\n"
        "10. next\n\n    ```\n    echo next\n    ```\n"),
    "paragraphs around nested list": (
        "- first\n\n  before\n  - child\n\n  after\n- second\n"),
    "list item hard break": "- first  \n  second\n- next\n",
    "code with literal fence in item": "- Run:\n\n  ````\n  before\n  ```\n  after\n  ````\n",
    "indented code in item": "- Run:\n\n  ```\n  if ready:\n      run()\n  ```\n",
    "code opening item": "- ```\n  echo hello\n  ```\n",
    "nested code at end": "- parent\n  - child\n\n    ```\n    echo child\n    ```\n",
    "quote and heading in item": "- Title\n\n  > quote\n\n  ## Heading\n- end\n",
    "table in item": "- Title\n\n  | a | b |\n  |---|---|\n  | 1 | 2 |\n- end\n",
    "checkboxes": "- [ ] todo\n- [x] done\n",
    "empty checkbox": "- [ ] \n- [x] done\n",
    "quote": "> quoted line\n",
    "empty quote": "> \u00a0\n",
    "callout of one line": "> [!NOTE] Remember this\n",
    "empty quote after text": "before\n\n> \u00a0\n",
    "empty line inside quote": "> first\n\n> \u00a0\n\n> last\n",
    "empty quote before table": "> \u00a0\n\n| a | b |\n|---|---|\n| 1 | 2 |\n",
    "quote then table": "> quoted\n\n| a | b |\n|---|---|\n| 1 | 2 |\n",
    "code block": "```\ncode = 1\ncode = 2\n```\n",
    "code with a blank line": "```\na = 1\n\nb = 2\n```\n",
    "code ending in a blank line": "```\na = 1\n\n```\n",
    "code with multiple empty lines": "```\n\n\n```\n",
    "empty code block": "```\n\n```\n",
    "inline code alone": "`x`\n",
    "quote of inline code": "> `x = 1`\n",
    "code after quote": "> quoted\n\n```\nx = 1\n```\n",
    "table": "| a | b |\n|---|---|\n| 1 | 2 |\n",
    "table with empty cells": "| a |  |\n|---|---|\n|  | 2 |\n",
    "cell paragraphs, blank line and hard break": (
        "<table><tr><td><p>one</p><p>\u00a0</p><p>two</p></td>"
        "<td><p>left<br />right</p></td></tr></table>\n"),
    "table with bullet list": (
        "<table><tr><td><ul><li><strong>One</strong></li><li>Two</li></ul><p>After</p></td>"
        "<td><p>Neighbour</p></td></tr></table>\n"),
    "table with numbered list": (
        '<table><tr><td><ol start="3"><li>One</li><li>Two</li></ol></td>'
        '<td><p>Neighbour</p></td></tr></table>\n'),
    "literal pipes in table headers and cells": (
        r"| \| | left\|right |" "\n|---|---|\n" r"| \| | \| |" "\n"),
    "backslashes before table pipes": (
        r"| \\\| | \\\\\| |" "\n|---|---|\n" r"| one\\\|two | \\\| |" "\n"),
    "formatted table pipes": (
        r"| **\|** | *left\|right* |" "\n|---|---|\n" r"| _\|_ | ==\|== |" "\n"),
    "table pipes with strict escaping": (
        r"\=\=literal\=\=" "\n\n|  |  |\n|---|---|\n" r"| \| | \| |" "\n"),
    "nested table": (
        "<table><tr><td><p>Outer</p></td><td><p>Neighbour</p></td></tr><tr><td><p>before</p>"
        "<table><tr><td><p>Inner</p></td><td><p>Value</p></td></tr>"
        "<tr><td><p></p></td><td><p>2</p></td></tr></table><p>after</p>"
        "</td><td><p>untouched</p></td></tr></table>\n"),
    "nested table in empty cell": (
        "<table><tr><td><p>Outer</p></td></tr><tr><td>"
        "<table><tr><td><p>Inner</p></td></tr><tr><td><p></p></td></tr></table>"
        "</td></tr></table>\n"),
    "three table levels": (
        "<table><tr><td><p>One</p></td></tr><tr><td>"
        "<table><tr><td><p>Two</p></td></tr><tr><td>"
        "<table><tr><td><p>Three</p></td></tr><tr><td><p>deep</p></td></tr></table>"
        "</td></tr></table></td></tr></table>\n"),
    "nested table inline formatting": (
        "<table><tr><td><p><strong>Outer</strong></p></td></tr><tr><td>"
        '<p><em>before</em> <u>underlined</u> <a href="https://example.com/?a=1&amp;b=2">link</a></p>'
        "<table><tr><td><p><code>a|b</code></p></td></tr><tr><td><p><mark>marked</mark></p></td></tr></table>"
        "<p>after &lt;literal&gt; &amp; text</p></td></tr></table>\n"),
    "rule": "---\n",
    "blank line": "one\n\n \n\ntwo\n",
    "indent": "plain\n\n    indented once\n",
    "highlight in bold": "**bold with ==highlight== inside**\n",
    "link with text": "see [the docs](https://example.com/a%29b)\n",
    "link with parentheses": r"see [the docs](https://example.com/a\(b\))" "\n",
    "link with nested parentheses": r"[nested](https://example.com/a\(b\(c\)\))" "\n",
    "link with unmatched opening parenthesis": r"[open](https://example.com/a\(b)" "\n",
    "link with unmatched closing parenthesis": r"[close](https://example.com/a\)b)" "\n",
    "link with encoded parentheses": "[encoded](https://example.com/a%28b%29)\n",
    "OneNote link with notebook parentheses": (
        r"See [Household](onenote:Household.one#Receipts&section-id=%7B123%7D"
        r"&base-path=https://example.com/Notebooks/Family%20Notebook%20\(Design\)) today." "\n"),
    "link in bold": "**see [the docs](https://example.com)**\n",
    "link in a list": "- see [docs](https://example.com)\n- plain\n",
    "bare URL after a linked item": "- [First](https://example.com/first)\n- https://example.org/second?q=one&n=2\n",
    "bare URL punctuation": "See (https://example.com/a(b)). Next\n",
    "formatting in a cell": "| a | b |\n|---|---|\n| **bold** | ==hi== |\n",
    "formatting in an item": "- **bold** item\n- [x] ==done== well\n",
    "highlight in an unchecked item": "- [ ] Build an ==Omarchy== plugin\n- [ ] Ship it\n",
    "nested emphasis": "**bold with *italic* inside**\n",
    "two indents": "plain\n\n\u00a0\u00a0\u00a0\u00a0one\n\n\u00a0\u00a0\u00a0\u00a0\u00a0\u00a0\u00a0\u00a0two\n",
    "arithmetic": "2 * 3 = 6 and 4 _ 5\n",
    "snake case": "call user_name_field and other_thing\n",
    "hash and dash": "a #tag and a - dash mid sentence\n",
    "html-ish text": "a \\<div> tag & an ampersand\n",
    "unicode": "caf\u00e9 \u2014 \u4e2d\u6587 \u2713 \U0001f600\n",
    "deep list": "- one\n  - two\n    - three\n",
    "mixed list": "1. first\n2. second\n\n- bullet\n",
    "hard break": "line one  \nline two\n",
    "image": "![a picture](file:///tmp/note-note-test.png)\n",
    "image with literal description markers": (
        r"![Scan \[page\] and \] \*\*bold\*\* \_text\_ \`code\` \<tag\> \| C:\\scan]"
        "(file:///tmp/note-note-test.png){width=624}\n"),
    "image with literal description entities": "![Literal &copy; and &#10;](file:///tmp/note-note-test.png)\n",
    "image with parentheses": r"![a picture](file:///tmp/note-note-\(test\).png)" "\n",
    "image with unmatched parenthesis": r"![a picture](file:///tmp/note-note-\(test.png)" "\n",
    "image between text": "before\n\n![](file:///tmp/note-note-test.png)\n\nafter\n",
    "image with a width": "![a picture](file:///tmp/note-note-test.png){width=320}\n",
    "sized image between text": "before\n\n![](file:///tmp/note-note-test.png){width=200}\n\nafter\n",
    "sized image in a list": "- item\n- ![pic](file:///tmp/note-note-test.png){width=120} after\n- last\n",
    "sized relative image": "![shot](.assets/paste-1.png){width=240}\n",
    "image with a remote url": "![shot](https://graph.microsoft.com/v1.0/me/onenote/resources/abc/$value)\n",
    "image opening a list item": "- item\n- ![pic](file:///tmp/note-note-test.png) after\n- last\n",
    "linked image opening a list item": "- item\n- [![pic](file:///tmp/note-note-test.png)](https://example.com) after\n- last\n",
    # A list item's text that starts like a block, escaped exactly as a
    # paragraph's is: unescaped, the save could not keep the note's text.
    "item opening like a heading": "- \\# of guests: 5\n",
    "item opening like a bullet": "- \\- cons\n- \\+ pros\n",
    "item opening like a number": "- 1\\. first\n",
    "item opening like a rule": "- \\---\n",
    "item opening like a checkbox": "- \\[ ] not a task\n- [ ] [x] stays text\n",
    "item line after a break opening like a heading": "- a  \n  \\# b\n",
    # A list that cannot break into the item's text above it: an empty first
    # sub-bullet read as a setext underline, turning the item into a heading.
    "empty first sub-bullet": "- Shopping\n\n  - \n",
    "empty sub-bullet above another": "- a\n\n  - \n  - b\n",
    "sublist counting from two": "- a\n\n  2. b\n",
    "sublist counting from one": "- a\n  1. b\n",
    "a lone plus": "\\+\n",
    "heading ending in a hash": "## Notes on C \\#\n",
    "heading that is a hash": "## \\#\n",
    # Escaped only where the parser would read structure.
    "decimal at line start": "3.5 hours\n\n2026.11.28 meeting\n\n192.168.1.1 router\n",
    "tags at line start": "#tag one\n\n#1 priority\n",
    "dash after an indent": "\u00a0\u00a0\u00a0\u00a0- b\n",
    "highlighted dash": "==-==\n",
    # Every space is the note's: none collapses, none turns into another.
    "white space kept": "\u65e5\u672c\u3000\u8a9e Bonjour\u202f! a\tb  c `x  y`\n\n- i  j\n\n## h  i\n\n| p  q |\n|---|\n| r\ts |\n",
    # An empty line inside a block, and an indent after a break.
    "empty line in a paragraph": "line one  \n\\\nline three\n",
    "empty line in an item": "- a  \n  \\\n  b\n",
    "empty line in a quote": "> a  \n> \\\n> b\n",
    "indent on both lines": "\u00a0\u00a0\u00a0\u00a0a  \n\u00a0\u00a0\u00a0\u00a0b\n",
    "colour around code holding its closing tag": '<span style="color:#ff0000;">a `</span>` b</span>\n',
    "long note": (
        "# Shopping\n\nBuy these **today**:\n\n- [ ] milk\n- [x] eggs\n- [ ] bread\n\n"
        "> remember the ==coupon==\n\n| item | qty |\n|---|---|\n| apples | 3 |\n\n"
        "```\ntotal = 12\n```\n\nSee [the list](https://example.com/list).\n"),
}

# Notes the editor cannot write back as they are: raw HTML, and a quoted
# heading, list or code block, which the writer cannot draw quoted. `unkept`
# names each — the reason the local provider opens such a note read-only
# with — and the editor still shows all of it.
#   (name, markdown, what `unkept` names, what the editor's HTML still shows)
UNKEPT = [
    ("HTML block", "<div>Keep me</div>\n", ["HTML"], "Keep me"),
    ("HTML between paragraphs", "Before\n\n<div>Keep me</div>\n\nAfter\n", ["HTML"], "Keep me"),
    ("HTML comment", "Before\n\n<!-- TODO: keep this -->\n\nAfter\n", ["HTML"], "TODO: keep this"),
    ("image tag", '<img src="pic.png" width="200">\n\nText\n', ["HTML"], "pic.png"),
    ("centred image", '<p align="center"><img src="logo.png"></p>\n\nText\n', ["HTML"], "logo.png"),
    ("line break alone", "Line\n\n<br>\n\nMore\n", ["HTML"], "&lt;br&gt;"),
    ("centre tag", "<center>Title</center>\n\nText\n", ["HTML"], "Title"),
    ("details", "Intro\n\n<details>\n<summary>More</summary>\n\nHidden body\n</details>\n\nOutro\n",
     ["HTML"], "&lt;summary&gt;More"),
    ("HTML in a list item", "- item\n\n  <div>inside</div>\n- next\n", ["HTML"], "inside"),
    ("HTML list holding other HTML", "<ul><li><details>kept</details></li></ul>\n", ["HTML"], "kept"),
    ("HTML list running into a paragraph", '<ul class="x"><li>item</li></ul>\n<p>after</p>\n', ["HTML"], "after"),
    ("HTML table holding other HTML", "<table><tr><td><details>cell</details></td></tr></table>\n", ["HTML"], "cell"),
    ("HTML table with uneven rows", "<table><tr><td>a</td><td>b</td></tr><tr><td>c</td></tr></table>\n",
     ["HTML"], "&lt;td&gt;c"),
    ("inline HTML", "Press <kbd>Ctrl</kbd> now\n", ["HTML"], "&lt;kbd&gt;Ctrl"),
    ("unclosed formatting tag", "<u>open\n", ["HTML"], "&lt;u&gt;open"),
    ("quoted heading", "> # Heading\n> text\n", ["a quoted heading"], "Heading"),
    ("quoted code", "> ```\n> code\n> ```\n", ["a quoted code block"], "code"),
    ("quoted list", "> - one\n> - two\n", ["a quoted list"], "two"),
    ("quoted table", "> | a | b |\n> |---|---|\n> | 1 | 2 |\n", ["a quoted table"], "<table"),
    ("quoted rule", "> ---\n", ["a quoted rule"], "<hr"),
    ("nested quote", "> outer\n>\n> > inner\n", ["a nested quote"], "inner"),
    ("callout", "> [!NOTE]\n> Remember this\n", ["a callout"], "Remember this"),
    ("callout with a title", "> [!tip] Title\n>\n> Body\n", ["a callout"], "Body"),
    ("quoted list in an item", "- Title\n\n  > - a\n- end\n", ["a quoted list"], "Title"),
    ("item opening with a heading", "- # Head\n- next\n", ["a list item opening with a heading"], "Head"),
    ("item opening with a quote", "- > quoted\n- next\n", ["a list item opening with a quote"], "quoted"),
    ("item opening with a rule", "1. ---\n2. next\n", ["a list item opening with a rule"], "<hr"),
    ("item opening with a table", "- | x | y |\n  |---|---|\n  | 1 | 2 |\n",
     ["a list item opening with a table"], "<table"),
    ("several at once", "<!-- a -->\n\n> # H\n\n> outer\n>\n> > inner\n\n<!-- b -->\n",
     ["HTML", "a quoted heading", "a nested quote"], "inner"),
    # Qt's document keeps these for itself: its writer drops the run around
    # U+FFFC and splits the block at the other two (dialect).
    ("object placeholder", "first\n\na\ufffcb\n\nlast\n", [RESERVED], "a\ufffcb"),
    ("object placeholder in an item", "- t\ufffcwo\n", [RESERVED], "t\ufffcwo"),
    ("object placeholder in code", "`x\ufffc`\n", [RESERVED], "x\ufffc"),
    ("frame separators", "a\ufdd0b\ufdd1c\n", [RESERVED], "a\ufdd0b"),
    # Content outside a table's cells or a list's items has no place in
    # either: the block stays the HTML it is rather than lose it.
    ("table caption", "Report\n\n<table>\n<caption>Sales 2026</caption>\n<tr><td>5</td></tr>\n</table>\n",
     ["HTML"], "Sales 2026"),
    ("text loose in a list", "<ul>\nShopping for Friday:\n<li>milk</li>\n</ul>\n", ["HTML"], "Shopping for Friday"),
    ("text loose in a sublist", "<ul><li>a</li><ul>loose<li>b</li></ul></ul>\n", ["HTML"], "loose"),
]

# Two paths run here, because the app has two:
#   saved  — our HTML into the document, straight back out. Every save.
#   reread — the document handed its own HTML again, as a toolbar action does.
#            Qt's fragment markers are stripped first (see dialect); without
#            that the first block of the note silently loses its format.
QML_TEMPLATE = """
import QtQuick
import "__DIALECT_URL__" as Dialect
Window {
  visible: true
  TextEdit { id: e; textFormat: TextEdit.RichText; font.family: "sans-serif"; width: 600 }
  function strip(html) {
    return Dialect.documentHtml(html)
  }
  Timer { interval: 60; running: true; onTriggered: {
    var cases = %s, out = {}
    for (var key in cases) {
      e.text = cases[key]
      var saved = e.getFormattedText(0, e.length)
      e.text = strip(saved)
      var reread = e.getFormattedText(0, e.length)
      e.text = strip(reread)
      // How Qt itself counts blocks: a paragraph separator starts one, and so
      // does each table cell (docs/engine-notes.md).
      e.text = strip(saved)
      var plain = e.getText(0, e.length)
      var blocks = 1
      for (var i = 0; i < plain.length; i++) {
        if (plain.charCodeAt(i) === 0x2029 || plain.charCodeAt(i) === 0xFDD0) {
          blocks++
        }
      }
      out[key] = { saved: saved, reread: reread, blocks: blocks,
                   stable: strip(reread) === strip(e.getFormattedText(0, e.length)) }
    }
    console.error("<<<RESULT>>>" + JSON.stringify(out) + "<<<END>>>")
    Qt.exit(0)
  } }
}
"""


def through_qt(documents):
    """{name: html} -> {name: {html, fixpoint}} as Qt itself rewrites them."""
    script = (QML_TEMPLATE % json.dumps(documents)).replace(
        "__DIALECT_URL__", (Path(__file__).resolve().parents[3] / "ui/Dialect.js").as_uri())
    with tempfile.NamedTemporaryFile("w", suffix=".qml", delete=False) as handle:
        handle.write(script)
        path = handle.name
    try:
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_FORCE_STDERR_LOGGING="1")
        proc = subprocess.run(["qml6", path], capture_output=True, text=True, timeout=120, env=env)
    finally:
        os.unlink(path)
    if proc.returncode != 0:
        raise RuntimeError("qml6 failed (%s):\n%s" % (proc.returncode, proc.stderr[-2000:]))
    blob = proc.stderr.split("<<<RESULT>>>")
    if len(blob) < 2:
        raise RuntimeError("no result from qml6:\n" + proc.stderr[-2000:])
    return json.loads(blob[1].split("<<<END>>>")[0])


def check_display_cap(verbose):
    """The display cap is display only (dialect.MAX_IMAGE_DISPLAY): a large
    image with no stated width gets it on the way in and loses it on the way
    out, while a width the author stated survives — even through a rename of
    the same number onto a small image. Needs a real file, so it lives here
    rather than in CASES (only the PNG header matters to width_of)."""
    failures = 0
    with tempfile.TemporaryDirectory() as directory:
        big = os.path.join(directory, "big.png")
        with open(big, "wb") as handle:
            handle.write(b"\x89PNG\r\n\x1a\n" + b"\0" * 8 + struct.pack(">II", 800, 600))
        cases = [
            # (name, markdown, html must contain, must read back as)
            ("cap applied", "![shot](file://%s)\n" % big,
             ' width="%d"' % dialect.MAX_IMAGE_DISPLAY, "![shot](file://%s)\n" % big),
            ("author width kept", "![shot](file://%s){width=300}\n" % big,
             ' width="300"', "![shot](file://%s){width=300}\n" % big),
            ("cap through a base", "![shot](big.png)\n",
             ' width="%d"' % dialect.MAX_IMAGE_DISPLAY, "![shot](big.png)\n"),
        ]
        for name, markdown, contains, back in cases:
            html = to_html(markdown, base=directory)
            if contains not in html:
                failures += 1
                report(name, "cap html", contains, html, verbose)
            elif to_markdown(html, base=directory) != back:
                failures += 1
                report(name, "cap markdown", back, to_markdown(html, base=directory), verbose)
    print("display cap (large image, no stated width)")
    print("  %d/3 cases" % (3 - failures))
    return failures


def check_code_chip(verbose):
    """The chip behind inline code (--code-chip) is display only: the writer
    states it beside the mono family, and `reader` answers the backticks
    before it ever looks at a background — so the colour never reaches the
    note, and is never mistaken for a highlight. Transparent (the default)
    writes no background at all."""
    failures = 0
    markdown = "`x` in ==lit== prose\n"
    chipped = to_html(markdown, code_chip="#2a2c3c")
    if "font-family:'%s'; background-color:#2a2c3c;" % dialect.MONO_FAMILY not in chipped:
        failures += 1
        report("chip stated", "chip html", "mono span with #2a2c3c", chipped, verbose)
    if to_markdown(chipped).strip() != markdown.strip():
        failures += 1
        report("chip never read back", "chip markdown", markdown, to_markdown(chipped), verbose)
    if "background-color" in to_html("`x` alone\n"):
        failures += 1
        report("no chip by default", "chip html", "no background", to_html("`x` alone\n"), verbose)
    print("code chip (inline code with --code-chip)")
    print("  %d/3 cases" % (3 - failures))
    return failures


def check_typed_filler(verbose):
    """Typing into a blank line lands in front of its U+00A0 filler (the
    editor keeps the caret there — NoteEditor.normalizeNow), so the filler
    trails the typed text and must come off on the way out — while a blank
    line alone, and a leading indent run, stay exactly what they are.
    Hand-made HTML, because to_html never writes a filler beside text."""
    failures = 0
    cases = [
        ("typed before the filler", "<p>x\u00a0</p>", "x\n"),
        ("a blank line stays blank", "<p>\u00a0</p><p>after</p>", "\u00a0\n\nafter\n"),
        ("an indent is not a filler", '<p style="margin-left:36px">x</p>', "\u00a0" * 4 + "x\n"),
        ("empty quote without a filler", '<p style="margin-left:40px;margin-right:40px"></p>', "> \u00a0\n"),
        ("typed before a quote filler", '<p style="margin-left:40px;margin-right:40px">x\u00a0</p>', "> x\n"),
    ]
    for name, html, back in cases:
        actual = to_markdown(html)
        if actual != back:
            failures += 1
            report(name, "typed filler", back, actual, verbose)
    print("typed-beside-filler (a blank line's U+00A0 with text typed into it)")
    print("  %d/%d cases" % (len(cases) - failures, len(cases)))
    return failures


def check_as_text(verbose):
    """`as_text` reads one code block as paragraphs — the code block tool
    toggling off. Each line keeps its block, so the caret map is unchanged
    in shape; the text comes out escaped the way any paragraph's is, an
    empty line as the dialect's blank; and a code block elsewhere in the
    note stays a fence."""
    failures = 0
    cases = [
        ("lines become paragraphs", "```\na = 1\n\nb = 2\n```\n", 1,
         {"markdown": "a = 1\n\n\u00a0\n\nb = 2\n", "blocks": [0, -1, 1, -1, 2], "count": 3}),
        ("the text is escaped", "```\n# not a heading\n*x* and `y`\n```\n", 0,
         {"markdown": "\\# not a heading\n\n\\*x\\* and \\`y\\`\n",
          "blocks": [0, -1, 1], "count": 2}),
        ("only the block's own fence opens", "```\nfirst\n```\n\npara\n\n```\nsecond\n```\n", 2,
         {"markdown": "```\nfirst\n```\n\npara\n\nsecond\n",
          "blocks": [-1, 0, -1, -1, 1, -1, 2], "count": 3}),
        ("an empty block becomes a blank", "```\n\n```\n", 0,
         {"markdown": "\u00a0\n", "blocks": [0], "count": 1}),
        ("code stays in its list item", "- Run\n\n  ```\n  a = 1\n\n  b = 2\n  ```\n- Done\n", 2,
         {"markdown": "- Run\n\n  a = 1\n\n  \u00a0\n\n  b = 2\n- Done\n",
          "blocks": [0, -1, 1, -1, 2, -1, 3, 4], "count": 5}),
        ("a block outside any code is a plain read", "para\n\n```\ncode\n```\n", 0,
         convert(to_html("para\n\n```\ncode\n```\n"))),
    ]
    for name, markdown, block, expected in cases:
        actual = convert(to_html(markdown), as_text=block)
        # The read serves the caret map; `note` is checked once, below, and
        # the line kinds by the regression suite.
        actual = {key: value for key, value in actual.items() if key not in ("note", "kinds")}
        expected = {key: value for key, value in expected.items() if key not in ("note", "kinds")}
        if actual != expected:
            failures += 1
            report(name, "as text", expected, actual, verbose)
    blank = convert(to_html("```\n\n```\n"), as_text=0)
    if blank["note"] != "":
        failures += 1
        report("a lone blank is not a note", "as text", "", blank["note"], verbose)
    print("as text (one code block read as paragraphs)")
    print("  %d/%d cases" % (len(cases) - failures, len(cases)))
    return failures


def check_command_line(verbose):
    """The frame Markdown.qml reads: one JSON object per run, both directions.

    Markdown.qml parses stdout and treats anything that does not parse as a
    failed conversion, so the contract worth pinning is the shape of what
    __main__.py writes — an empty note is `{"html": "", "reason": ""}`, never
    nothing — and
    that a bad invocation writes nothing parseable at all.
    """
    main_py = os.path.join(os.path.dirname(os.path.abspath(__file__)), "__main__.py")

    def run(args, payload):
        proc = subprocess.run([sys.executable, main_py] + args, input=payload,
                              capture_output=True, timeout=60)
        return proc.returncode, proc.stdout.decode("utf-8", "replace")

    failures = 0
    cases = [
        ("to-html frames the note", ["to-html"], b"# x\n", {"html": to_html("# x\n"), "reason": ""}),
        ("to-html frames an empty note", ["to-html"], b"", {"html": "", "reason": ""}),
        ("to-html says why a note opens read-only", ["to-html"], "a\ufffcb\n\n<div>x</div>\n".encode("utf-8"),
         {"html": to_html("a\ufffcb\n\n<div>x</div>\n"),
          "reason": "This note holds %s and HTML, which Note Note cannot write back, so it opened read-only"
                    % RESERVED}),
        ("to-markdown answers with its map", ["to-markdown"], to_html("- a\n").encode("utf-8"),
         convert(to_html("- a\n"))),
        ("to-markdown reads a block as text", ["to-markdown", "--as-text", "0"],
         to_html("```\nx\n```\n").encode("utf-8"), convert(to_html("```\nx\n```\n"), as_text=0)),
    ]
    for name, args, payload, expected in cases:
        code, out = run(args, payload)
        try:
            actual = json.loads(out)
        except ValueError:
            actual = None
        if code != 0 or actual != expected:
            failures += 1
            report(name, "command line", expected, actual, verbose)
    bad = [("a bad invocation writes nothing", ["to-html", "--no-such-option"]),
           ("a bad block index writes nothing", ["to-markdown", "--as-text", "x"])]
    for name, args in bad:
        code, out = run(args, b"x")
        if code == 0 or out.strip():
            failures += 1
            report(name, "command line", "non-zero exit, empty stdout", (code, out), verbose)
    print("command line (the JSON frame Markdown.qml reads)")
    print("  %d/%d cases" % (len(cases) + len(bad) - failures, len(cases) + len(bad)))
    return failures


def check_pasted_prose_indentation(verbose):
    """Literal clipboard indentation must keep prose and its inline formatting."""
    documents = {
        "tab before inline code": '<p style="white-space:pre-wrap;">\tfind: <code>iam.disableServiceAccountKeyCreation</code></p>',
        "spaces before inline code": '<p style="white-space:pre-wrap;">    find: <code>iam.disableServiceAccountKeyCreation</code></p>',
    }
    expected = "\u00a0" * 4 + "find: `iam.disableServiceAccountKeyCreation`\n"
    rendered = through_qt(documents)
    failures = 0
    for name, result in rendered.items():
        for stage in ("saved", "reread"):
            actual = to_markdown(result[stage])
            if actual != expected:
                failures += 1
                report(name, stage, expected, actual, verbose)
    print("pasted prose indentation (through Qt)")
    print("  %d/%d cases" % (len(documents) * 2 - failures, len(documents) * 2))
    return failures


# Documents as Qt holds them once the editor has been at them — text typed
# into an item, a pasted page's <pre>, two Shift+Enters, an indent over two
# lines — and the note each must save as. Each saves the same again after a
# reopen: the note is rendered, run through Qt and read once more.
#   (name, HTML handed to Qt, the note it saves as)
QT_DOCUMENTS = [
    ("item text like a heading", "<ul><li># of guests: 5</li></ul>", "- \\# of guests: 5\n"),
    ("item text like a bullet", "<ul><li>- cons</li><li>+ pros</li></ul>", "- \\- cons\n- \\+ pros\n"),
    ("item text like a number", "<ul><li>1. first</li></ul>", "- 1\\. first\n"),
    ("item text like a checkbox", "<ul><li>[ ] not a task</li></ul>", "- \\[ ] not a task\n"),
    ("a lone plus", "<p>+</p>", "\\+\n"),
    ("heading ending in a hash",
     '<h2><span style="font-size:x-large; font-weight:700;">Notes on C #</span></h2>', "## Notes on C \\#\n"),
    ("empty first sub-bullet", "<ul><li>Shopping<ul><li>\u00a0</li></ul></li></ul>", "- Shopping\n\n  - \n"),
    ("sublist counting from two", '<ul><li>a<ol start="2"><li>b</li></ol></li></ul>', "- a\n\n  2. b\n"),
    ("decimal and tag", "<p>3.5 hours</p><p>#tag one</p>", "3.5 hours\n\n#tag one\n"),
    ("two breaks in a paragraph", "<p>line one<br /><br />line three</p>", "line one  \n\\\nline three\n"),
    ("two breaks in an item", "<ul><li>a<br /><br />b</li></ul>", "- a  \n  \\\n  b\n"),
    ("a break ending a paragraph", "<p>a<br /></p><p>b</p>", "a\n\nb\n"),
    ("indent over two lines", '<p style="margin-left:36px">a<br />b</p>',
     "\u00a0\u00a0\u00a0\u00a0a  \n\u00a0\u00a0\u00a0\u00a0b\n"),
    ("pasted code block", "<p>before</p><pre>def f():\n    return 1\n\nprint(f())</pre><p>after</p>",
     "before\n\n```\ndef f():\n    return 1\n\nprint(f())\n```\n\nafter\n"),
    ("pasted code in a cell", "<p>x</p><table><tr><td><pre>a\n  b</pre></td><td>y</td></tr></table>",
     "x\n\n<table><tr><td><pre><code>a&#10;  b</code></pre></td><td><p>y</p></td></tr></table>\n"),
    ("pasted element ids", '<h2 id="intro">Intro</h2><p id="p1">para <span id="s1">span</span></p>',
     "## Intro\n\npara span\n"),
    ("a break inside a heading",
     '<h2><span style="font-size:x-large; font-weight:700;">Title line<br />second line</span></h2>',
     "## Title line second line\n"),
    ("an exclamation mark before a link", '<p>see!<a href="https://example.org" style="-qt-foreground:none;">x</a>'
     ' and !<a href="https://example.org/2" style="-qt-foreground:none;">y</a></p>',
     "see\\![x](https://example.org) and \\![y](https://example.org/2)\n"),
    ("an exclamation mark in text", "<p>Hey![note] wow!</p>", "Hey![note] wow!\n"),
]


def check_qt_documents(verbose):
    """Each QT_DOCUMENTS document, as Qt exports it, saves as its note: the
    blocks counted as Qt counts them, and the same note again after a
    reopen."""
    first = through_qt({name: html for name, html, _ in QT_DOCUMENTS})
    failures, notes = 0, {}
    for name, _, expected in QT_DOCUMENTS:
        try:
            result = convert(first[name]["saved"])
        except ValueError as error:
            result = {"note": "ValueError: %s" % error, "count": None}
        notes[name] = result["note"]
        if result["note"] != expected:
            failures += 1
            report(name, "qt document", expected, result["note"], verbose)
        elif result["count"] != first[name]["blocks"]:
            failures += 1
            report(name, "qt document blocks", first[name]["blocks"], result["count"], verbose)
    again = through_qt({name: to_html(note) for name, note in notes.items() if not note.startswith("ValueError")})
    for name, result in again.items():
        if to_markdown(result["saved"]) != notes[name]:
            failures += 1
            report(name, "qt document reopened", notes[name], to_markdown(result["saved"]), verbose)
    total = len(QT_DOCUMENTS) * 2
    print("documents as Qt holds them (through Qt, then reopened)")
    print("  %d/%d cases" % (total - failures, total))
    return failures


def check_unkept(verbose):
    """Every note in UNKEPT names what it holds and shows all of it; no note
    in CASES — each one the editor writes back as it is — names anything."""
    failures = 0
    for name, markdown, named, shown in UNKEPT:
        if unkept(markdown) != named:
            failures += 1
            report(name, "unkept", named, unkept(markdown), verbose)
        elif shown not in to_html(markdown):
            failures += 1
            report(name, "still shown", shown, to_html(markdown), verbose)
    for name, markdown in CASES.items():
        if unkept(markdown):
            failures += 1
            report(name, "kept", [], unkept(markdown), verbose)
    total = len(UNKEPT) + len(CASES)
    print("unkept (what the editor cannot write back, and only that)")
    print("  %d/%d cases" % (total - failures, total))
    return failures


# A selection styled the way Qt holds it: one flat span per run of styles.
STYLE_CSS = {
    "bold": "font-weight:700;",
    "italic": "font-style:italic;",
    "underline": "text-decoration: underline;",
    "strike": "text-decoration: line-through;",
    "highlight": "background-color:%s;" % dialect.DEFAULT_HIGHLIGHT,
}
TOKEN_STYLE = {"strong": "bold", "emphasis": "italic", "underline": "underline",
               "strikethrough": "strike", "mark": "highlight"}


def styled_paragraph(text, spans):
    """`text` with each (start, end, style) applied, as Qt's flat spans."""
    styles = [frozenset(s for start, end, s in spans if start <= i < end) for i in range(len(text))]
    out = []
    for style, group in itertools.groupby(zip(text, styles), key=lambda pair: pair[1]):
        chunk = _html.escape("".join(c for c, _ in group), quote=False)
        decorations = " ".join(d for s, d in (("underline", "underline"), ("strike", "line-through")) if s in style)
        css = "".join(STYLE_CSS[s] for s in sorted(style) if s not in ("underline", "strike"))
        css += "text-decoration: %s;" % decorations if decorations else ""
        out.append('<span style="%s">%s</span>' % (css, chunk) if css else chunk)
    return "<p>%s</p>" % "".join(out), [(c, s) for c, s in zip(text, styles) if not c.isspace()]


def styled_characters(tokens, styles=frozenset()):
    """(character, styles) for each visible character the tokens draw."""
    out = []
    for token in tokens:
        if token["type"] == "text":
            out.extend((c, styles) for c in token["raw"] if not c.isspace())
        elif token["type"] in TOKEN_STYLE:
            out.extend(styled_characters(token.get("children") or [], styles | {TOKEN_STYLE[token["type"]]}))
        else:
            out.extend(styled_characters(token.get("children") or [], styles))
    return out


def check_inline_boundaries(verbose):
    """A style on any selection reads back as that style on exactly that
    text. Markers used to be written whatever stood beside them, so an
    underline inside a word, or bold between a letter and punctuation,
    stayed literal and the save was refused, and an underline over `a_b`
    came back italic. Each text below goes through the reader with every
    selection in every style, and the shorter ones with two overlapping
    styles, and the Markdown is parsed again."""
    singles = [(style,) for style in STYLE_CSS]
    pairs = [("bold", "italic"), ("underline", "bold"), ("highlight", "strike"), ("underline", "italic")]
    sweeps = [(text, singles) for text in ("abc", "undo", "a_b c", "example.com", "x*y_z", "a=b~c", "\\_[x]")]
    sweeps += [(text, pairs) for text in ("a_b", "x*y", "a.b", "a\\b")]
    failures = total = 0
    for text, style_sets in sweeps:
        selections = [(i, j) for i in range(len(text)) for j in range(i + 1, len(text) + 1)]
        for styles in style_sets:
            for picks in itertools.product(selections, repeat=len(styles)):
                spans = [(i, j, s) for (i, j), s in zip(picks, styles)]
                document, expected = styled_paragraph(text, spans)
                total += 1
                try:
                    markdown = to_markdown(document)
                except ValueError as error:
                    failures += 1
                    report("%r %r" % (text, spans), "inline save", expected, str(error), verbose)
                    continue
                if styled_characters(parse(markdown)) != expected:
                    failures += 1
                    report("%r %r" % (text, spans), "inline reread", expected, markdown, verbose)
    print("inline boundaries (every selection, styled, saved and parsed again)")
    print("  %d/%d cases" % (total - failures, total))
    return failures


def report(name, stage, expected, actual, verbose):
    print("  FAIL  %-18s (%s)" % (name, stage))
    if verbose:
        print("        expected: %r" % expected)
        print("        actual:   %r" % actual)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    failures = 0
    print("pure round-trip (markdown -> html -> markdown)")
    documents = {}
    for name, markdown in CASES.items():
        html = to_html(markdown)
        documents[name] = html
        back = to_markdown(html)
        if back.strip() != markdown.strip():
            failures += 1
            report(name, "pure", markdown, back, args.verbose)
    print("  %d/%d cases" % (len(CASES) - failures, len(CASES)))

    failures += check_display_cap(args.verbose)
    failures += check_code_chip(args.verbose)
    failures += check_typed_filler(args.verbose)
    failures += check_as_text(args.verbose)
    failures += check_command_line(args.verbose)
    failures += check_pasted_prose_indentation(args.verbose)
    failures += check_qt_documents(args.verbose)
    failures += check_unkept(args.verbose)
    failures += check_inline_boundaries(args.verbose)

    # The chip rides through Qt too: the span must keep both halves — the
    # family that means code and the colour that shows it — and still read
    # back as bare backticks.
    documents["inline code chip"] = to_html("`x` in prose\n", code_chip="#2a2c3c")

    print("through Qt (markdown -> html -> document -> html -> markdown)")
    try:
        rendered = through_qt(documents)
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print("  FAILED: %s" % error)
        return 1

    qt_failures = 0
    for name, markdown in CASES.items():
        result = rendered.get(name)
        if not result:
            qt_failures += 1
            report(name, "qt", markdown, None, args.verbose)
            continue
        if not result["stable"]:
            qt_failures += 1
            report(name, "document fixpoint", "stable html", "unstable", args.verbose)
        for stage in ("saved", "reread"):
            back = to_markdown(result[stage])
            if back.strip() != markdown.strip():
                qt_failures += 1
                report(name, stage, markdown, back, args.verbose)

        # The caret map is only useful if it counts blocks the way Qt does.
        counted = convert(result["saved"])["count"]
        if counted != result["blocks"]:
            qt_failures += 1
            report(name, "block map", "%d blocks" % result["blocks"], "%d mapped" % counted, args.verbose)

    chip = rendered.get("inline code chip")
    if not chip or "background-color:#2a2c3c" not in chip["saved"]:
        qt_failures += 1
        report("inline code chip", "chip through qt", "chip kept on the span",
               chip and chip["saved"], args.verbose)
    elif any(to_markdown(chip[stage]).strip() != "`x` in prose" for stage in ("saved", "reread")):
        qt_failures += 1
        report("inline code chip", "chip through qt", "`x` in prose",
               to_markdown(chip["saved"]), args.verbose)
    print("  %d/%d cases" % (len(CASES) + 1 - qt_failures, len(CASES) + 1))

    total = failures + qt_failures
    print("\n%s" % ("all green" if not total else "%d failure(s)" % total))
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
