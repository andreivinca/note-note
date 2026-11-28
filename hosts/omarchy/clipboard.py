"""The Omarchy host's clipboard, read through `wl-paste` — the transport
behind Backend.readClipboard, answering the same shapes the native host's
QClipboard reader does (hosts/standalone/runtime.cpp):

    python3 clipboard.py types   -> {"types": ["image/png", …], "image": "image/png" | "",
                                     "text": true | false}
    python3 clipboard.py text    -> {"text": "…"}      ("" when no text is on offer)
    python3 clipboard.py html    -> {"html": "…"}      ("" when no HTML is on offer)
    python3 clipboard.py image   -> {"mime": …, "data": <base64>}   ({} when none is on offer)

Staging a picture where the editor can show it is the clipboard service's
policy, shared by both hosts (services/clipboard/clipboard.py); this only
carries the bytes, bounded.
"""
import base64
import json
import os
import select
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "services", "clipboard"))
from clipboard import MIME_SUFFIX, MAX_CLIPBOARD, MAX_TEXT  # noqa: E402


def out(obj):
    sys.stdout.write(json.dumps(obj))


def types():
    try:
        listed = subprocess.run(["wl-paste", "--list-types"], capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return []
    return [t.strip() for t in listed.stdout.decode("utf-8", "replace").split("\n") if t.strip()]


# The plain-text flavours a clipboard offers; HTML is not among them.
PLAIN_TEXT = ("text/plain", "text/plain;charset=utf-8", "UTF8_STRING", "STRING", "TEXT")


def image_type(available):
    for mime in MIME_SUFFIX:
        if mime in available:
            return mime
    return ""


def clipboard_image():
    mime = image_type(types())
    if not mime:
        return {}    # no image on offer: the ordinary answer, not a failure
    try:
        data = bounded(["wl-paste", "--type", mime], MAX_CLIPBOARD, 20)
    except (OSError, subprocess.SubprocessError) as error:
        return {"error": "could not read the clipboard: %s" % error}
    if data is None:
        return {"error": "the clipboard image is too large"}
    return {"mime": mime, "data": base64.b64encode(data).decode("ascii")}


def clipboard_text():
    """The clipboard's text flavour, for the plain paste (Ctrl+Shift+V).
    "text" is wl-paste's own shorthand for any text type on offer; a
    clipboard holding none (an image, nothing) answers with empty text —
    the ordinary case, not a failure."""
    available = types()
    if not any(t.startswith("text/") or t in ("TEXT", "STRING", "UTF8_STRING") for t in available):
        return {"text": ""}
    return flavour("text", "text")


def clipboard_html():
    """The clipboard's rich flavour, for the editor's own paste
    (NoteEditor.pasteRich). No HTML on offer answers empty — the ordinary
    case, not a failure — and the paste falls back to Qt's own."""
    if "text/html" not in types():
        return {"html": ""}
    return flavour("html", "text/html")


def flavour(key, mime):
    try:
        data = bounded(["wl-paste", "--no-newline", "--type", mime], MAX_TEXT, 10)
    except (OSError, subprocess.SubprocessError) as error:
        return {"error": "could not read the clipboard: %s" % error}
    if data is None:
        return {"error": "the clipboard text is too large"}
    return {key: data.decode("utf-8", "replace")}


def bounded(command, limit, timeout):
    """The command's output, read no further than `limit` bytes: None when
    it has more, and the command is stopped rather than read to its end."""
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        try:
            data = read_until(proc.stdout, limit + 1, time.monotonic() + timeout)
        finally:
            proc.kill()
    return None if len(data) > limit else data


def read_until(stream, limit, deadline):
    """Up to `limit` bytes from the pipe, before `deadline`."""
    chunks, size = [], 0
    while size < limit:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([stream], [], [], remaining)[0]:
            raise subprocess.TimeoutExpired("wl-paste", 0)
        chunk = os.read(stream.fileno(), min(65536, limit - size))
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    return b"".join(chunks)


def main(argv):
    command = argv[1] if len(argv) > 1 else ""
    if command == "types":
        available = types()
        out({"types": available, "image": image_type(available),
             "text": any(t in PLAIN_TEXT for t in available)})
    elif command == "text":
        out(clipboard_text())
    elif command == "html":
        out(clipboard_html())
    elif command == "image":
        out(clipboard_image())
    else:
        out({"error": "usage: clipboard.py types | text | html | image"})
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
