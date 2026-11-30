import hashlib
from pathlib import Path

from build_manifest import manifest


def test_manifest_hashes_every_served_file_except_itself_and_the_worker(tmp_path: Path) -> None:
    for name, text in {"index.html": "a", "data/matches/1.json": "b", "sw.js": "c", "version.json": "d", ".DS_Store": "e"}.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)

    assert manifest(tmp_path) == {
        "data/matches/1.json": hashlib.sha256(b"b").hexdigest()[:8],
        "index.html": hashlib.sha256(b"a").hexdigest()[:8],
    }
