import json
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import TestCase

import xxhash

from dintact import check
from index import Index


def _xxh(data: bytes) -> str:
    return xxhash.xxh3_128(data).hexdigest()


def _write_index(cold_dir: Path, entries: dict) -> None:
    meta = {"version": 1, "algorithm": "XXH128", "coding": "utf8"}
    with (cold_dir / Index.FILENAME).open('w', encoding='utf8') as f:
        f.write(f"# dintact index {json.dumps(meta)}\n")
        for name, h in entries.items():
            f.write(f"{h}  {name}\n")


def _write_files(cold_dir: Path, files: dict) -> None:
    for name, content in files.items():
        p = cold_dir / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)


def _run_check(cold_dir: Path):
    out, err = StringIO(), StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        check(Namespace(cold_dir=str(cold_dir)))
    return out.getvalue(), err.getvalue()


class TestCheck(TestCase):
    def test_check_reports_ok_when_everything_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            cold = Path(tmp)
            _write_files(cold, {'a.txt': b'hello'})
            _write_index(cold, {'a.txt': _xxh(b'hello')})
            out, err = _run_check(cold)
            self.assertIn("OK: Data is intact!", out)
            self.assertNotIn("FAIL", out)
            self.assertNotIn("Verification failed", err)
            self.assertNotIn("missing", err)

    def test_check_reports_hash_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            cold = Path(tmp)
            _write_files(cold, {'a.txt': b'real content'})
            _write_index(cold, {'a.txt': _xxh(b'different content')})
            out, err = _run_check(cold)
            self.assertIn("Verification failed: 'a.txt'", err)
            self.assertIn("FAIL", out)

    def test_check_reports_file_missing_from_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            cold = Path(tmp)
            _write_files(cold, {'a.txt': b'a', 'b.txt': b'b'})
            _write_index(cold, {'a.txt': _xxh(b'a')})
            out, err = _run_check(cold)
            self.assertIn("File missing from index: 'b.txt'", err)
            self.assertIn("FAIL", out)

    def test_check_reports_file_missing_from_disk(self):
        # Pre-C4 assertion: "Unable to open" lands on stderr via slurp().
        # C4 flips this to an explicit "File missing from disk: '...'" line.
        with tempfile.TemporaryDirectory() as tmp:
            cold = Path(tmp)
            _write_index(cold, {'gone.txt': _xxh(b'x')})
            out, err = _run_check(cold)
            self.assertIn("Unable to open", err)
            self.assertIn("gone.txt", err)
            self.assertIn("FAIL", out)


if __name__ == "__main__":
    unittest.main()
