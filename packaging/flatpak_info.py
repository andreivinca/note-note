"""Write FLATPAK-BUILD-INFO.json beside a bundle: what it was built from."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "packaging/flatpak/io.github.andreivinca.note-note.json"


def output(command):
    return subprocess.run(command, check=True, cwd=ROOT, capture_output=True, text=True).stdout.strip()


def installed_commit(ref):
    return output(["flatpak", "info", "--show-commit", ref])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True, help="the OSTree repository the bundle was made from")
    parser.add_argument("--arch", required=True)
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()
    manifest = json.loads(MANIFEST.read_text())
    app_id = manifest["app-id"]
    platform = f"{args.arch}/{manifest['runtime-version']}"
    runtime = f"{manifest['runtime']}/{platform}"
    app_ref = args.repo / "refs/heads/app" / app_id / args.arch / manifest["branch"]
    bundle = args.bundle.read_bytes()
    info = {
        "version": json.loads((ROOT / "manifest.json").read_text())["version"],
        "architecture": args.arch,
        "application_id": app_id,
        "git_commit": output(["git", "rev-parse", "HEAD"]),
        "working_tree_modified": bool(output(["git", "status", "--porcelain"])),
        "flatpak_commit": app_ref.read_text().strip(),
        "runtime": runtime,
        "runtime_commit": installed_commit(runtime),
        "sdk_commit": installed_commit(f"{manifest['sdk']}/{platform}"),
        "bundle": args.bundle.name,
        "size_bytes": len(bundle),
        "sha256": hashlib.sha256(bundle).hexdigest(),
    }
    (args.bundle.parent / "FLATPAK-BUILD-INFO.json").write_text(json.dumps(info, indent=2) + "\n")


if __name__ == "__main__":
    main()
