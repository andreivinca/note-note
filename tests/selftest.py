"""Run every required suite; runtime failures and missing dependencies fail.

Use --host on a Wayland desktop to include host compilation and startup.
All fixtures use temporary files or scripted network responses.
"""
import os
from pathlib import Path
import subprocess
import sys

from transition_selftest import SUITES as TRANSITION_SUITES

ROOT = Path(__file__).resolve().parents[1]
TRANSITIONS = "tests/transition_selftest.py"
SCRIPTS = [
    "plugins/org.note-note.onenote/audio_selftest.py",
    "lib/notemerge/selftest.py",
    "plugins/org.note-note.local/selftest.py",
    "plugins/org.note-note.notion/selftest.py",
    "plugins/org.note-note.sticky/selftest.py",
    "plugins/org.note-note.onenote/selftest.py",
    "plugins/org.note-note.onenote/merge_selftest.py",
    "plugins/org.note-note.onenote/search_selftest.py",
    "plugins/org.note-note.onenote/page_inventory_selftest.py",
    "plugins/org.note-note.onenote/page_order_selftest.py",
    "plugins/org.note-note.onenote/blank_lines_selftest.py",
    "plugins/org.note-note.onenote/list_edits_selftest.py",
    "plugins/org.note-note.onenote/order_selftest.py",
    "plugins/org.note-note.onenote/changes_selftest.py",
    "plugins/org.note-note.onenote/kept_pages_selftest.py",
    "services/microsoft/selftest.py",
    "lib/ratelimit_selftest.py",
    "services/requests/selftest.py",
    "services/settings/selftest.py",
    "services/extensions/selftest.py",
    "services/markdown/qthtml/selftest.py",
    "cpp/selftest.py",
    "tests/test_regressions.py",
    "tests/statusbar_selftest.py",
    "tests/tabstrip_selftest.py",
    "tests/ordering_selftest.py",
    "tests/signout_selftest.py",
]
# Each run's arguments: every script, then each transition suite — which has
# a harness and a deadline of its own — then the extension check.
SUITES = ([(script,) for script in SCRIPTS]
          + [(TRANSITIONS, "--suite", name) for name in TRANSITION_SUITES]
          + [("tests/extensions_selftest.py",)])


def main():
    failures = []
    env = dict(os.environ, QT_QPA_PLATFORMTHEME="generic")
    for suite in SUITES:
        command = [sys.executable, *suite]
        if suite[0] in ("tests/extensions_selftest.py", "tests/tabstrip_selftest.py"):
            command.append("--shell")
        # The host check belongs to the core suite; the editor suites stay
        # offscreen, as they are without it.
        if suite == (TRANSITIONS, "--suite", "core") and "--host" in sys.argv:
            command.append("--host")
        try:
            result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, timeout=240)
            passed = result.returncode == 0
            output = result.stdout + result.stderr
        except (OSError, subprocess.SubprocessError) as error:
            passed, output = False, str(error)
        print(("PASS " if passed else "FAIL ") + " ".join(suite), flush=True)
        if not passed:
            failures.append(suite)
            print(output, flush=True)
    print("%d/%d suites passed" % (len(SUITES) - len(failures), len(SUITES)))
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
