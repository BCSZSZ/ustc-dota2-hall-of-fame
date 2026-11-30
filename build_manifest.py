"""Write site/version.json for site/sw.js: a short content hash of every file the site serves.

Run at deploy, after the data refresh: `python build_manifest.py site`.
"""

import hashlib
import json
import sys
from pathlib import Path

SKIP = {"version.json", "sw.js"}  # the manifest itself, and the worker, which the browser updates on its own


def manifest(site: Path) -> dict[str, str]:
    files = (path for path in sorted(site.rglob("*")) if path.is_file())
    return {
        name: hashlib.sha256(path.read_bytes()).hexdigest()[:8]
        for path in files
        if (name := path.relative_to(site).as_posix()) not in SKIP and not path.name.startswith(".")
    }


if __name__ == "__main__":
    site = Path(sys.argv[1] if len(sys.argv) > 1 else "site")
    (site / "version.json").write_text(json.dumps(manifest(site), separators=(",", ":")) + "\n", encoding="utf-8")
