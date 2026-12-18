"""Content preservation and confirmed IO regressions; temporary files only."""
import html
import base64
import contextlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / path) for path in (
    "lib", "services/markdown", "plugins/org.note-note.local", "plugins/org.note-note.notion")]
import fileio  # noqa: E402 — plugin modules are imported from the source tree
import readfile  # noqa: E402 — plugin modules are imported from the source tree
import operations  # noqa: E402 — plugin modules are imported from the source tree
import notefile  # noqa: E402 — plugin modules are imported from the source tree
import images  # noqa: E402 — plugin modules are imported from the source tree
import notion_md  # noqa: E402 — plugin modules are imported from the source tree
from mdtext import code_span, code_fence  # noqa: E402 — plugin modules are imported from the source tree
from parse import parse, walk_text  # noqa: E402 — plugin modules are imported from the source tree
from qthtml import convert, dialect, to_html, to_markdown  # noqa: E402 — plugin modules are imported from the source tree


class Files(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory(prefix="note-note-files-")
        self.root = Path(self.work.name)
        self.note = self.root / "note.md"
        self.note.write_text("original", encoding="utf-8")

    def tearDown(self):
        self.work.cleanup()

    def test_native_clipboard_staging_is_private_and_validated(self):
        data = b"synthetic clipboard image"
        staging = self.root / "cache with spaces/paste"
        command = [sys.executable, str(ROOT / "services/clipboard/clipboard.py"), "stage", str(staging)]
        result = subprocess.run(command, input=json.dumps({"mime": "image/png", "data": base64.b64encode(data).decode()}),
                                capture_output=True, text=True, timeout=5, check=True)
        payload = json.loads(result.stdout)
        pasted = Path(payload["path"])
        self.assertEqual(pasted.read_bytes(), data)
        self.assertEqual(pasted.parent, staging)
        self.assertEqual(pasted.stat().st_mode & 0o777, 0o600)
        self.assertEqual(staging.stat().st_mode & 0o777, 0o700)
        for invalid in ({"mime": "image/png", "data": "%%%"}, {"mime": "text/html", "data": "eA=="}, []):
            result = subprocess.run(command, input=json.dumps(invalid), capture_output=True, text=True, timeout=5, check=True)
            self.assertIn("error", json.loads(result.stdout))
        self.assertEqual(list(staging.iterdir()), [pasted])

    def test_a_scaled_clipboard_image_is_staged_as_the_png_it_became(self):
        sys.path.insert(0, str(ROOT / "services/clipboard"))
        import clipboard
        magick = self.root / "bin/magick"
        magick.parent.mkdir()
        # A stand-in for ImageMagick, writing a small PNG where it is told to.
        magick.write_text("#!%s\nimport sys\nopen(sys.argv[-1].removeprefix('png:'), 'wb')"
                          ".write(b'\\x89PNG\\r\\n\\x1a\\n' + b'scaled')\n" % sys.executable)
        magick.chmod(0o700)
        env = dict(os.environ, PATH=str(magick.parent) + os.pathsep + os.environ.get("PATH", ""))
        for mime, signature in (("image/bmp", b"BM"), ("image/tiff", b"II*\0"), ("image/jpeg", b"\xff\xd8\xff")):
            with self.subTest(mime=mime):
                staging = self.root / mime.replace("/", "-")
                data = signature + bytes(clipboard.MAX_STORED)
                command = [sys.executable, str(ROOT / "services/clipboard/clipboard.py"), "stage", str(staging)]
                result = subprocess.run(command, input=json.dumps({"mime": mime, "data": base64.b64encode(data).decode()}),
                                        capture_output=True, text=True, timeout=30, check=True, env=env)
                payload = json.loads(result.stdout)
                pasted = Path(payload["path"])
                self.assertEqual((pasted.suffix, payload["mime"]), (".png", "image/png"))
                self.assertTrue(pasted.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
                self.assertEqual(payload["bytes"], pasted.stat().st_size)
                self.assertEqual(pasted.stat().st_mode & 0o777, 0o600)
                self.assertEqual(list(staging.iterdir()), [pasted])

    def operation(self, action, **payload):
        return operations.execute(dict(root=str(self.root), file=str(self.note), action=action, **payload))

    def test_front_matter_the_app_does_not_own_survives_a_save(self):
        # A hand-written front matter (an outside editor's `tags:`) used to
        # open as body text and be written back under a second, empty one.
        self.note.write_text("---\ntitle: Shopping\ntags: a, b\n---\nmilk\n", encoding="utf-8")
        read = self.operation("read")
        self.assertEqual((read["title"], read["body"]), ("Shopping", "milk\n"))
        saved = self.operation("save", title="Groceries", body="milk\neggs\n",
                               base={"title": read["title"], "body": read["body"]})
        self.assertEqual(saved["preview"], "milk")
        self.assertEqual(self.note.read_text(encoding="utf-8"),
                         "---\ntitle: Groceries\ntags: a, b\n---\nmilk\neggs\n")

    def test_the_note_format_has_one_reading(self):
        for text, expected in (
                ("---\ntitle: X\ntags: a\n---\nbody\n", ("X", "body\n", ["tags: a"])),
                ("---\ntitle:\tTabbed  \n---\n# Head\n", ("Tabbed", "# Head\n", [])),
                ("no front matter\n", ("", "no front matter\n", [])),
                ("---\ntitle: never closed\nbody", ("", "---\ntitle: never closed\nbody", [])),
                ("---\n---\n", ("", "", []))):
            with self.subTest(text):
                title, body, extra = notefile.split(text)
                self.assertEqual((title, body, extra), expected)
                self.assertEqual(notefile.split(notefile.serialize(title, body, extra)), expected)
        self.assertEqual(notefile.serialize("two\nlines", "b"), "---\ntitle: two lines\n---\nb")
        self.assertEqual(notefile.preview("\n\n## *Hello* `world`\nnext"), "Hello world")
        self.assertEqual(len(notefile.preview("x" * 500)), notefile.PREVIEW_CHARS)

    def test_native_build_script_stops_at_the_first_failed_step(self):
        # `sh cpp/build.sh` ignores the shebang, so a `-e` there never
        # applied: a failed build still printed "built:" and exited 0.
        fake = self.root / "bin"
        fake.mkdir()
        (fake / "cmake").write_text("#!/bin/sh\necho 'configure failed' >&2\nexit 3\n")
        (fake / "cmake").chmod(0o755)
        result = subprocess.run(["sh", str(ROOT / "cpp/build.sh")], capture_output=True, text=True, timeout=30,
                                env=dict(os.environ, PATH=str(fake) + os.pathsep + os.environ.get("PATH", "")))
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("built:", result.stdout)
        self.assertIn("configure failed", result.stderr)

    def test_empty_missing_refused_and_oversize_are_distinct(self):
        self.note.write_bytes(b"")
        self.assertEqual(readfile.read_document(self.note, 8)["text"], "")
        self.assertEqual(readfile.read_document(self.root / "missing", 8)["kind"], "missing")
        link = self.root / "link"
        link.symlink_to(self.note)
        self.assertIn("error", readfile.read_document(link, 8))
        self.note.write_text("漢" * 4, encoding="utf-8")
        result = readfile.read_document(self.note, 8)
        self.assertEqual(result["kind"], "too-large")
        self.assertNotIn("text", result)
        self.assertEqual(readfile.read_document(self.note, 12)["bytes"], 12)

    def test_invalid_utf8_is_not_an_editable_replacement(self):
        self.note.write_bytes(b"before\xffafter")
        self.assertEqual(readfile.read_document(self.note, 100)["kind"], "invalid-encoding")

    def test_every_private_file_goes_through_the_one_writer(self):
        # provider_io, ratelimit and the local notes share fileio.write_atomic:
        # 0600 in a 0700 directory whatever the file had before, fsync before
        # the rename, and never through a symlink.
        import provider_io
        import ratelimit
        base = Path(self.work.name)
        target = base / "private" / "tokens.json"
        with patch.object(fileio.os, "fsync", wraps=os.fsync) as fsync:
            provider_io.save_private(str(target), {"k": 1})
            with patch.dict(os.environ, {"NOTE_NOTE_RATE_DIR": str(base / "rate")}):
                ratelimit._save("key", ratelimit._State(stamps=[], cooldownUntil=0.0, holders=[], usage={}))
        self.assertEqual(fsync.call_count, 2)
        self.assertEqual(json.loads(target.read_text()), {"k": 1})
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(target.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual((base / "rate" / "key.json").stat().st_mode & 0o777, 0o600)
        target.chmod(0o644)
        provider_io.save_private(str(target), {"k": 2})
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        link = base / "link.json"
        link.symlink_to(target)
        with self.assertRaises(OSError):
            provider_io.save_private(str(link), {"k": 3})
        self.assertEqual(json.loads(target.read_text()), {"k": 2})
        self.assertEqual([path.name for path in base.rglob("*") if path.suffix == ".tmp"], [])
        fileio.write_atomic(base / "picture.bin", b"\x00\xff", mode=0o600)
        self.assertEqual((base / "picture.bin").read_bytes(), b"\x00\xff")

    def test_failed_commit_preserves_original_and_cleans_temporary(self):
        with patch.object(fileio.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                fileio.write_atomic(self.note, "replacement")
        self.assertEqual(self.note.read_text(), "original")
        self.assertEqual(list(self.root.iterdir()), [self.note])

    def test_failed_create_delete_and_section_are_errors(self):
        with self.assertRaises(FileNotFoundError):
            fileio.write_atomic(self.root / "missing" / "note.md", "new")
        self.note.unlink()
        self.note.mkdir()
        with self.assertRaises(ValueError):
            self.operation("remove")
        (self.root / "occupied").write_text("existing file")
        with self.assertRaises(FileExistsError):
            self.operation("section", key="occupied")

    def test_save_and_delete_cannot_recreate_a_removed_note(self):
        self.operation("save", title="New", body="newest", base={"title": "", "body": "original"})
        self.assertIn("newest", self.note.read_text())
        self.operation("remove")
        with self.assertRaises(FileNotFoundError):
            self.operation("save", title="Old", body="stale")
        self.assertFalse(self.note.exists())

    def test_failed_image_copy_keeps_note_unchanged(self):
        with patch.object(images, "STAGING", str(self.root)):
            with self.assertRaises(OSError):
                self.operation("save", title="", body="![](file://" + str(self.root / "absent.png") + ")",
                               base={"title": "", "body": "original"})
        self.assertEqual(self.note.read_text(), "original")

    def test_versions_distinguish_writes_within_one_second(self):
        os.utime(self.note, ns=(1_000_000_001, 1_000_000_001))
        first = readfile.read_document(self.note, 100)["version"]
        os.utime(self.note, ns=(1_000_000_002, 1_000_000_002))
        self.assertNotEqual(first, readfile.read_document(self.note, 100)["version"])
        result = subprocess.run([sys.executable, str(ROOT / "plugins/org.note-note.local/list.py"), str(self.root), "10000"],
                                capture_output=True, text=True, check=True)
        self.assertIn("1000000002", result.stdout)

    def test_image_fifo_and_symlink_return_without_waiting(self):
        fifo = self.root / "image.png"
        os.mkfifo(fifo)
        script = "from qthtml.imagesize import width_of; import sys; print(width_of(sys.argv[1]))"
        env = dict(os.environ, PYTHONPATH=str(ROOT / "services/markdown"))
        result = subprocess.run([sys.executable, "-c", script, str(fifo)], env=env,
                                capture_output=True, text=True, timeout=2, check=True)
        self.assertEqual(result.stdout.strip(), "0")


class ProviderFiles(unittest.TestCase):
    """What a provider script reads back — tokens, config, caches, payloads
    (lib/provider_io.py) — is bounded in bytes, never read through a symlink
    or from a FIFO, and is a JSON object or nothing."""

    def setUp(self):
        self.work = tempfile.TemporaryDirectory(prefix="note-note-provider-files-")
        self.root = Path(self.work.name)

    def tearDown(self):
        self.work.cleanup()

    def stored(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return str(path)

    def from_stdin(self, data):
        """`read_payload("-")` with `data` on stdin: (payload, failure)."""
        import provider_io
        printed = io.StringIO()
        with patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(data), encoding="utf-8")), \
                contextlib.redirect_stdout(printed):
            try:
                return provider_io.read_payload("-"), None
            except SystemExit:
                return None, json.loads(printed.getvalue())

    def test_json_files_are_bounded_objects(self):
        import provider_io
        cap = 1024
        whole = self.stored("whole.json", b'{"pad": "' + b"x" * (cap - 11) + b'"}')
        self.assertEqual(os.path.getsize(whole), cap)
        self.assertEqual(provider_io.load_json(whole, None, cap), {"pad": "x" * (cap - 11)})
        over = self.stored("over.json", b'{"pad": "' + b"x" * (cap - 10) + b'"}')
        self.assertEqual(provider_io.load_json(over, "fallback", cap), "fallback")
        nine_mib = self.stored("nine.json", b'{"pad": "' + b"x" * (9 * 1024 * 1024) + b'"}')
        self.assertEqual(provider_io.load_json(nine_mib, "fallback"), "fallback")
        link = self.root / "link.json"
        link.symlink_to(whole)
        self.assertEqual(provider_io.load_json(str(link), "fallback"), "fallback")
        for name, data in (("latin1.json", b'{"name": "\xe9"}'), ("list.json", b'[{"token": "t"}]'),
                           ("string.json", b'"token"'), ("broken.json", b'{"token": ')):
            self.assertEqual(provider_io.load_json(self.stored(name, data), "fallback"), "fallback", name)
        self.assertEqual(provider_io.load_json(str(self.root / "missing.json"), "fallback"), "fallback")

    def test_a_fifo_is_refused_without_waiting(self):
        fifo = self.root / "token.json"
        os.mkfifo(fifo)
        script = "import provider_io, sys; print(provider_io.load_json(sys.argv[1], 'fallback'))"
        env = dict(os.environ, PYTHONPATH=str(ROOT / "lib"))
        result = subprocess.run([sys.executable, "-c", script, str(fifo)], env=env,
                                capture_output=True, text=True, timeout=2, check=True)
        self.assertEqual(result.stdout.strip(), "fallback")

    def test_the_payload_limit_counts_bytes(self):
        head, tail, wide = b'{"body": "', b'"}', "漢".encode("utf-8")
        room = fileio.MAX_PAYLOAD - len(head) - len(tail)
        count, filler = room // len(wide), room % len(wide)
        at_limit = head + wide * count + b"a" * filler + tail
        self.assertEqual(len(at_limit), fileio.MAX_PAYLOAD)
        payload, failure = self.from_stdin(at_limit)
        self.assertIsNone(failure)
        self.assertEqual(len(payload["body"]), count + filler)
        payload, failure = self.from_stdin(head + wide * count + b"a" * (filler + 1) + tail)
        self.assertEqual((payload, failure), (None, {"error": "payload too large"}))
        self.assertEqual(self.from_stdin(b'{"body": "\xff"}'), (None, None))
        self.assertEqual(self.from_stdin(b'["body"]'), (None, None))

    def test_a_payload_file_is_bounded_too(self):
        import provider_io
        oversized = self.stored("payload.json", b'{"body": "' + b"x" * fileio.MAX_PAYLOAD + b'"}')
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed), self.assertRaises(SystemExit):
            provider_io.read_payload(oversized)
        self.assertEqual(json.loads(printed.getvalue()), {"error": "payload too large"})


class Content(unittest.TestCase):
    def test_image_descriptions_remain_labels_through_editor_conversion(self):
        descriptions = (
            "Text alternativ generat automat:\n\n",
            "First line\r\n\t\r\nsecond line",
            "Scan [page] and ] unmatched [",
            r"**bold** _underlined_ `code` ==mark== <tag> | C:\scan",
            "Literal &copy; and &#10; & text",
        )
        for description in descriptions:
            with self.subTest(description=description):
                source = ('<p>Before</p><p><img src="file:///tmp/scan.png" alt="'
                          + html.escape(description, quote=True) + '" width="624"/></p><p>After</p>')
                converted = convert(source)
                self.assertEqual(converted["count"], 3)
                markdown = converted["markdown"]
                for _ in range(3):
                    rendered = to_html(markdown)
                    tree = ET.fromstring("<body>" + rendered + "</body>")
                    pictures = list(tree.iter("img"))
                    self.assertEqual(len(pictures), 1)
                    self.assertEqual(pictures[0].attrib, {
                        "src": "file:///tmp/scan.png", "alt": " ".join(description.split()), "width": "624",
                    })
                    self.assertEqual(walk_text(parse(markdown)), "BeforeAfter")
                    self.assertEqual(to_markdown(rendered), markdown)
                    markdown = to_markdown(rendered)

    def test_notion_preserves_long_plain_styled_and_code_text(self):
        text = "漢" * 2101
        cases = [text, "**" + text + "**", code_span(text), "```\n" + text + "\n```"]
        for markdown in cases:
            with self.subTest(markdown=markdown[:12]):
                blocks = notion_md.markdown_to_blocks(markdown)
                notion_md.append_batches(blocks)
                rich = blocks[0][blocks[0]["type"]]["rich_text"]
                self.assertEqual("".join(item["text"]["content"] for item in rich), text)
                self.assertTrue(all(len(item["text"]["content"]) <= 2000 for item in rich))
                if rich[0].get("annotations"):
                    self.assertEqual(rich[0]["annotations"], rich[1]["annotations"])

    def test_notion_chunked_annotations_serialize_as_one_run(self):
        for annotation in ("code", "bold", "italic"):
            rich = [{"plain_text": "a" * 2000, "annotations": {annotation: True}},
                    {"plain_text": "b", "annotations": {annotation: True}}]
            markdown = notion_md.rich_to_md(rich)
            self.assertEqual(walk_text(parse(markdown)), "a" * 2000 + "b")

    def test_notion_preserves_links_across_chunks(self):
        rich = notion_md.text_items("a" * 2001, {"bold": True}, "https://example.com")
        self.assertEqual(rich[0]["text"]["link"], rich[1]["text"]["link"])
        with self.assertRaises(ValueError):
            notion_md.text_items("a", link="x" * 2001)

    def test_notion_rejects_unrepresentable_payload_before_mutation(self):
        import notion
        calls = []
        payload = {"title": "changed", "body": "a" * 200001}
        with patch.object(notion, "read_payload", return_value=payload), \
             patch.object(notion, "api", side_effect=lambda *a, **kw: calls.append(a)), \
             patch.object(notion, "fail", side_effect=ValueError):
            with self.assertRaises(ValueError):
                notion.cmd_update("page", "-")
        self.assertEqual(calls, [])
        with self.assertRaises(ValueError):
            notion_md.validate_payload({"children": [{"type": "divider", "divider": {}}] * 101})

    def test_markdown_code_delimiters_preserve_literal_backticks(self):
        for value in ("a`b", "`edge`", "a``b", " a "):
            markdown = code_span(value)
            saved = to_markdown(to_html(markdown))
            self.assertEqual(walk_text(parse(saved)), value)
        value = "first\n```\nlast"
        fence = code_fence(value)
        saved = to_markdown(to_html(fence + "\n" + value + "\n" + fence))
        self.assertEqual(parse(saved)[0]["raw"], value + "\n")

    def test_prose_indentation_does_not_turn_inline_formatting_into_code(self):
        # A leading tab made the whole line an indented Markdown code block,
        # so its generated inline-code backticks became literal characters.
        for indent in ("\t", "    ", "  \t", "\t\t", "     "):
            for body, inline in (
                    ('<span style="font-family:monospace;">iam.disableServiceAccountKeyCreation</span>',
                     '`iam.disableServiceAccountKeyCreation`'),
                    ('<span style="font-weight:700;">value</span>', '**value**'),
                    ('<a href="https://example.com">value</a>', '[value](https://example.com)'),
                    ('literal *stars*', r'literal \*stars\*')):
                with self.subTest(indent=indent, body=body):
                    source = '<p>' + indent + 'find: ' + body + '</p>'
                    saved = to_markdown(source)
                    expected_indent = "\u00a0" * len(indent.expandtabs(4))
                    self.assertEqual(saved, expected_indent + "find: " + inline + "\n")
                    self.assertEqual(parse(saved)[0]["type"], "paragraph")
                    self.assertEqual(to_markdown(to_html(saved)), saved)

    def test_deep_headings_keep_their_level(self):
        # Levels four to six were clamped to three on both sides, so a note's
        # `####` became `###` at its first save.
        for level in range(1, 7):
            markdown = "#" * level + " Title\n\nbody\n"
            with self.subTest(level=level):
                self.assertEqual(to_markdown(to_html(markdown)), markdown)

    def test_unbolded_heading_format_does_not_restore_bold(self):
        for level in range(1, 7):
            size = dialect.HEADING_FONT_SIZE[level]
            variant = ' font-variant:small-caps;' if level == 6 else ''
            content = '<span style="font-size:%s;%s">notes</span>' % (size, variant)
            for tag in ('p', 'h%d' % level):
                with self.subTest(level=level, tag=tag):
                    saved = to_markdown('<%s>%s</%s>' % (tag, content, tag))
                    self.assertEqual(saved, 'notes\n')
                    self.assertEqual(to_markdown(to_html(saved)), saved)

    def test_partially_unbolded_heading_keeps_remaining_inline_formatting(self):
        source = ('<h3><span style="font-size:large;">notes</span>'
                  '<span style="font-size:large; font-weight:700;"> and </span>'
                  '<span style="font-size:large; font-weight:700; font-style:italic;">details</span></h3>')
        saved = to_markdown(source)
        self.assertEqual(saved, 'notes **and *details***\n')
        self.assertEqual(to_markdown(to_html(saved)), saved)

    def test_text_shapes_the_parser_would_consume_stay_text(self):
        # Each of these used to vanish on re-parse: a two-dash signature line
        # (a setext underline), a table delimiter row, a link reference
        # definition and an HTML comment. The signature line could not be
        # saved at all; the others flipped the whole note to strict escaping.
        for html_in, words in (
                ("<p>Regards,<br />--<br />Andrei</p>", "Regards,--Andrei"),
                ("<p>a | b<br />---|---<br />c | d</p>", "a|b---|---c|d"),
                ("<p>a | b<br />:---|---:<br />c | d</p>", "a|b:---|---:c|d"),
                ("<p>[foo]: /url</p><p>see [foo]</p>", "[foo]:/urlsee[foo]"),
                ("<p>&lt;!-- hidden --&gt; shown</p>", "<!--hidden-->shown"),
                ("<p>Foo<br />==<br />Bar</p>", "Foo==Bar")):
            with self.subTest(html_in):
                saved = to_markdown(html_in)
                self.assertEqual("".join(walk_text(parse(saved)).split()), words)
                self.assertEqual(to_markdown(to_html(saved)), saved)

    def test_a_literal_highlight_does_not_escape_the_rest_of_the_note(self):
        saved = to_markdown("<p>a ==mark== b</p><p>2 * 3 = 6 and user_name [ok] a|b</p>")
        self.assertEqual(saved, "a \\=\\=mark\\=\\= b\n\n2 * 3 = 6 and user_name [ok] a|b\n")

    def test_literal_highlight_markers_are_escaped_on_fallback(self):
        self.assertEqual(walk_text(parse(to_markdown("<p>==literal==</p>"))), "==literal==")

    def test_strict_escaping_preserves_table_pipes_and_structure(self):
        source = ("<p>==literal==</p><table><tr><td><p>|</p></td><td><p>|</p></td></tr>"
                  "<tr><td><p>left|right</p></td><td><p>|</p></td></tr></table>")
        saved = to_markdown(source)
        tokens = [token for token in parse(saved) if token["type"] != "blank_line"]
        self.assertEqual([token["type"] for token in tokens], ["paragraph", "table"])
        self.assertEqual(walk_text(tokens), "==literal==||left|right|")
        self.assertEqual(to_markdown(to_html(saved)), saved)

    def test_empty_table_cells_carry_the_line_height(self):
        # A bare cell would get it from normalizeLineHeights on the first
        # edit, and a row of empty cells would grow under the caret.
        empty = '<p style="line-height:%d%%;"></p>' % dialect.LINE_HEIGHT_PCT
        self.assertEqual(to_html("| a |  |\n|---|---|\n|  | b |\n").count(empty), 2)
        self.assertEqual(to_html("<table><tr><td><p></p></td><td><p>b</p></td></tr></table>\n").count(empty), 1)

    def test_classic_markdown_keeps_shell_code_in_ordered_items(self):
        markdown = ("1. **Install:**\n\n   ```bash\n   install-driver --needed\n   enable-service\n   ```\n\n"
                    "2. **Configure:**\n\n   ```bash\n   name=Token\n   slotListIndex=0\n   ```\n")
        items = parse(to_markdown(to_html(markdown)))[0]["children"]
        self.assertEqual(len(items), 2)
        for item, expected in zip(items, ["install-driver --needed\nenable-service\n",
                                          "name=Token\nslotListIndex=0\n"]):
            self.assertEqual([child["type"] for child in item["children"]], ["paragraph", "blank_line", "block_code"])
            self.assertEqual(item["children"][-1]["raw"], expected)

    def test_table_map_counts_all_exported_cell_paragraphs(self):
        html = ("<p>Before</p><table><tr><td><p>a</p><p>more</p></td><td><p>b</p></td></tr>"
                "<tr><td><p>1</p><p></p><p>extra</p></td><td><p>2</p></td></tr></table><p>After</p>")
        expected = ("Before\n\n<table><tr><td><p>a</p><p>more</p></td><td><p>b</p></td></tr>"
                    "<tr><td><p>1</p><p>\u00a0</p><p>extra</p></td><td><p>2</p></td></tr></table>\n\nAfter\n")
        self.assertEqual(convert(html), {
            "markdown": expected, "note": expected,
            "blocks": [0, -1, 1, -1, 8], "count": 9,
            "kinds": ["text", "separator", "html", "separator", "text"]})
        self.assertEqual(to_markdown(to_html(expected)), expected)

    def test_the_shipped_answer_carries_the_note_as_saved(self):
        # The editor saves the converter's `note`, so the trailing blank lines
        # it parks the caret on stay out of the file — through the command
        # line the app runs, not only through to_markdown().
        html = to_html("Text\n") + '<p style="margin-top:0;margin-bottom:0">\u00a0</p>' * 2
        answer = json.loads(subprocess.run(
            [sys.executable, str(ROOT / "services/markdown/qthtml/__main__.py"), "to-markdown"],
            input=html, capture_output=True, text=True, check=True).stdout)
        self.assertEqual(answer["note"], "Text\n")
        self.assertEqual(answer["note"], to_markdown(html))
        self.assertEqual(answer["markdown"].count("\n"), 5)

    def test_inline_code_is_the_exact_family(self):
        # A monospace note face is prose; the generic family, alone or among
        # fallbacks, is code — the same in the reader and in the editor's JS.
        cases = [("'monospace'", True), ("'DejaVu Sans Mono','monospace'", True),
                 ("'iA Writer Mono S'", False), ("'Monospace'", False), ("", False)]
        for value, expected in cases:
            self.assertEqual(dialect.is_mono({"font-family": value}), expected, value)
        js = (ROOT / "ui/Dialect.js").read_text()
        self.assertEqual(re.search(r'var MONO_FAMILY = "([^"]*)"', js)[1], dialect.MONO_FAMILY)

    def test_the_converter_says_what_every_line_is(self):
        # The editor asks the converter which lines are a fenced block, a table
        # row or a nested table, instead of parsing the Markdown again itself.
        html = to_html("para\n\n```\ncode\n```\n\n| a |\n|---|\n| 1 |\n\n- item\n\n  ```\n  c\n  ```\n- next\n\n---\n")
        self.assertEqual(convert(html)["kinds"],
                         ["text", "separator", "code", "code", "code", "separator",
                          "table", "table", "table", "separator",
                          "item", "separator", "code", "code", "code", "item", "separator", "rule"])
        nested = ('<table><tr><td><p>x</p><table><tr><td><p>y</p></td></tr></table></td></tr></table>')
        self.assertEqual(convert(nested)["kinds"], ["html"])

    def test_a_bare_meta_tag_hides_nothing(self):
        # A browser's clipboard writes <meta charset="utf-8"> unclosed; a
        # skipped tag that is also void must not swallow the document.
        self.assertEqual(convert('<meta charset="utf-8"><p>Text</p>')["markdown"], "Text\n")
        self.assertEqual(convert('<head><meta charset="utf-8"><title>x</title></head><body><p>Text</p></body>')["markdown"], "Text\n")

    def test_clipboard_readers_share_one_policy(self):
        # The two hosts read the system clipboard on their own (QClipboard in
        # runtime.cpp, wl-paste in hosts/omarchy/clipboard.py); the ceilings and
        # the image types they accept are the staging policy's, once.
        sys.path.insert(0, str(ROOT / "services/clipboard"))
        import clipboard
        native = (ROOT / "hosts/standalone/runtime.cpp").read_text()
        self.assertEqual(eval(re.search(r"constexpr qsizetype maxText = ([^;]+);", native)[1]), clipboard.MAX_TEXT)
        self.assertEqual(eval(re.search(r"constexpr qsizetype maxImage = ([^;]+);", native)[1]), clipboard.MAX_CLIPBOARD)
        types = re.findall(r'QStringLiteral\("(image/[a-z]+)"\)', re.search(r"const QStringList types = \{([^}]*)\}", native, re.S)[1])
        self.assertEqual(types, list(clipboard.MIME_SUFFIX))
        shell = (ROOT / "hosts/omarchy/clipboard.py").read_text()
        self.assertIn("from clipboard import MIME_SUFFIX, MAX_CLIPBOARD, MAX_TEXT", shell)
        # The Omarchy reader answers through a process, whose output is capped:
        # the cap must hold the largest image the policy accepts, as base64.
        self.assertGreaterEqual(clipboard.MAX_IMAGE_ANSWER, -(-clipboard.MAX_CLIPBOARD // 3) * 4 + 4096)
        backend = (ROOT / "hosts/omarchy/Backend.qml").read_text()
        self.assertEqual(eval(re.search(r"clipboardAnswerBytes: ([^\n]+)", backend)[1]), clipboard.MAX_IMAGE_ANSWER)
        self.assertIn("maxOutputBytes: backend.clipboardAnswerBytes", backend)

    def test_the_omarchy_clipboard_reads_no_further_than_its_ceiling(self):
        # A stand-in for wl-paste that offers more text than the policy takes,
        # and never stops writing: the reader must refuse at the ceiling and
        # return, rather than collect everything first.
        work = tempfile.TemporaryDirectory(prefix="note-note-wl-paste-")
        self.addCleanup(work.cleanup)
        bin_dir = Path(work.name)
        fake = bin_dir / "wl-paste"
        fake.write_text("#!%s\nimport sys\n"
                        "if '--list-types' in sys.argv:\n"
                        "    print('text/plain')\n    print('image/png')\n    sys.exit()\n"
                        "while True:\n    sys.stdout.buffer.write(b'x' * 65536)\n" % sys.executable)
        fake.chmod(0o700)
        env = dict(os.environ, PATH=str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
        reader = str(ROOT / "hosts/omarchy/clipboard.py")
        started = time.monotonic()
        text = subprocess.run([sys.executable, reader, "text"], capture_output=True, text=True,
                              timeout=60, check=True, env=env)
        self.assertEqual(json.loads(text.stdout), {"error": "the clipboard text is too large"})
        self.assertLess(time.monotonic() - started, 30)
        types = subprocess.run([sys.executable, reader, "types"], capture_output=True, text=True,
                               timeout=10, check=True, env=env)
        self.assertEqual(json.loads(types.stdout), {"types": ["text/plain", "image/png"], "image": "image/png",
                                                    "text": True})

    def test_only_the_playback_component_imports_qt_multimedia(self):
        # Qt Multimedia is optional: the Omarchy shell does not install it.
        # A QML file importing a missing module fails to load, and so does
        # every file that uses it — the whole note editor. Only the player's
        # Loader target may import it (tests/audio_selftest.py runs without).
        folders = ("design", "examples", "extensions", "hosts", "plugins", "services", "ui")
        sources = [ROOT / "Workspace.qml"] + [path for folder in folders for path in (ROOT / folder).rglob("*.qml")]
        importers = [path.relative_to(ROOT).as_posix() for path in sources
                     if re.search(r"^\s*import\s+QtMultimedia\b", path.read_text(), re.M)]
        self.assertEqual(importers, ["ui/AudioPlayback.qml"])

    def test_document_dialect_agrees_across_adapters(self):
        js = (ROOT / "ui/Dialect.js").read_text()
        for name in ("QUOTE_PX", "CODE_PAD_PX", "MAX_IMAGE_DISPLAY", "LINE_HEIGHT_PCT",
                     "IMAGE_LINE_GAP_PX"):
            match = re.search(r"var " + name + r" = (\d+)", js)
            self.assertIsNotNone(match, name)
            self.assertEqual(int(match[1]), getattr(dialect, name), name)
        for name in ("BLANK_PARAGRAPH", "IMAGE_LEAD", "EMPTY_ITEM", "INDENT_TEXT"):
            match = re.search(r'var ' + name + r' = ("[^"]*")', js)
            self.assertIsNotNone(match, name)
            self.assertEqual(json.loads(match[1]), getattr(dialect, name), name)
        # The indent tools take one level as the dialect's.
        self.assertIn("nbsp4: Dialect.INDENT_TEXT", (ROOT / "ui/editing/EditorApi.qml").read_text())
        native = (ROOT / "cpp/dialect.h").read_text()
        for name in ("QUOTE_PX", "LINE_HEIGHT_PCT", "IMAGE_LINE_GAP_PX", "CODE_MARGIN_PX", "CODE_PAD_PX"):
            self.assertEqual(int(re.search(r"constexpr qreal " + name + r" = (\d+);", native)[1]), getattr(dialect, name), name)
        self.assertEqual(chr(int(re.search(r"BLANK_PARAGRAPH = QChar\(0x([0-9a-f]+)\)", native)[1], 16)), dialect.BLANK_PARAGRAPH)
        self.assertEqual(int(re.search(r"INDENT_TEXT = QString\((\d+), BLANK_PARAGRAPH\)", native)[1]) * dialect.BLANK_PARAGRAPH,
                         dialect.INDENT_TEXT)
        self.assertEqual(re.search(r'MONO_FAMILY = QStringLiteral\("([^"]*)"\)', native)[1], dialect.MONO_FAMILY)
        for name in ("BOLD_WEIGHT", "HEAVY_WEIGHT"):
            self.assertEqual(int(re.search(r"constexpr int " + name + r" = (\d+);", native)[1]), getattr(dialect, name), name)
        sizes = re.search(r"HEADING_FONT_SIZE = \{(.*?)\};", native, re.S)[1]
        self.assertEqual(re.findall(r'QStringLiteral\("([^"]*)"\)', sizes),
                         [dialect.HEADING_FONT_SIZE[level] for level in range(1, 7)])
        self.assertEqual(re.search(r'LAST_HEADING_VARIANT = QStringLiteral\("([^"]*)"\)', native)[1],
                         dialect.HEADING_VARIANT[6])
        # The toolbar's rule and empty table, inserted natively, are the
        # writer's own: the snippets the tools give the Markdown route.
        def snippet(tool):
            return json.loads(re.search(r'property string markdown: ("(?:[^"\\]|\\.)*")',
                                        (ROOT / "ui/tools" / tool).read_text())[1])
        def literal(name):
            body = re.search(name + r" = QStringLiteral\((.*?)\);", native, re.S)[1]
            return "".join(json.loads(part) for part in re.findall(r'"(?:[^"\\]|\\.)*"', body))
        self.assertTrue(to_html(snippet("HorizontalRule.qml")).endswith(literal("RULE_HTML")))
        self.assertTrue(to_html(snippet("InsertTable.qml")).endswith(literal("EMPTY_TABLE_HTML")))
        native = (ROOT / "cpp/textblocks.h").read_text()
        # The editor and the native module agree on the interface version.
        self.assertEqual(int(re.search(r"var NATIVE_VERSION = (\d+)", js)[1]),
                         int(re.search(r"static constexpr int Version = (\d+);", native)[1]))


if __name__ == "__main__":
    unittest.main()
