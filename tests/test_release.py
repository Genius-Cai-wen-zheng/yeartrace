"""Validate our own complete trial distribution without executing its Windows payload."""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
EXE, ZIP = "YearTrace-Setup-x64.exe", "YearTrace-Windows-x64.zip"
PROMPT, SKILL = "YearTrace-Agent.txt", "YearTrace-Skill.zip"
LIST = "SHA256SUMS.txt"
FILES = {EXE, ZIP, SKILL, PROMPT, "Install-YearTrace.ps1"}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@unittest.skipUnless(os.environ.get("YEARTRACE_AUDIT_DIST"), "needs full trial build and pinned cache")
class Release(unittest.TestCase):
    def setUp(self):
        self.folder = Path(os.environ["YEARTRACE_AUDIT_DIST"]).resolve(strict=True)

    def test_offline_rebuild_matches_every_artifact(self):
        self.assertEqual({item.name for item in self.folder.iterdir()}, FILES | {LIST})
        lines = (self.folder / LIST).read_text("ascii").splitlines()
        self.assertCountEqual(lines, [f"{digest(self.folder / name)}  {name}" for name in FILES])
        with tempfile.TemporaryDirectory(prefix="yeartrace-verify-") as out:
            # Same checkout, compiler, zlib and validated cache. This is not a
            # claim about identical compression across platforms or toolchains.
            subprocess.run(
                [sys.executable, str(ROOT / "packaging/build_windows.py"), "--offline", "--out", out],
                cwd=ROOT,
                check=True,
                timeout=240,
                stdout=subprocess.DEVNULL,
            )
            for name in sorted(FILES | {LIST}):
                with self.subTest(file=name):
                    self.assertEqual(digest(self.folder / name), digest(Path(out) / name))

    def test_embedded_payload_and_sources(self):
        exe = (self.folder / EXE).read_bytes()
        self.assertTrue(exe.startswith(b"MZ"))
        self.assertEqual(exe.count((self.folder / ZIP).read_bytes()), 1)
        with zipfile.ZipFile(self.folder / ZIP) as app:
            names = app.namelist()
            self.assertEqual(len({n.casefold() for n in names}), len(names))
            self.assertNotIn("app/docs/reference.md", names)
            self.assertNotIn("app/yeartrace/yeartrace-verify.exe", names)
            self.assertFalse(
                any(
                    n.casefold().endswith(
                        (
                            ".pem",
                            ".key",
                            ".env",
                            ".dpapi",
                            ".db",
                            ".sqlite",
                            ".sqlite3",
                            ".ytpass",
                            ".pfx",
                        )
                    )
                    for n in names
                )
            )
            manifest = json.loads(app.read("app/manifest.json"))
            self.assertEqual(manifest["edition"], "trial")
            self.assertEqual(
                manifest["files"],
                {
                    n[4:]: hashlib.sha256(app.read(n)).hexdigest()
                    for n in names
                    if n.startswith("app/") and n != "app/manifest.json"
                },
            )
            self.assertEqual(app.read("app/prompts/" + PROMPT), (self.folder / PROMPT).read_bytes())
            self.assertEqual(app.read("app/" + SKILL), (self.folder / SKILL).read_bytes())
            with zipfile.ZipFile(self.folder / SKILL) as skill:
                self.assertCountEqual(
                    skill.namelist(), ["yeartrace/SKILL.md", "yeartrace/manifest.yaml"]
                )
                for name in skill.namelist():
                    self.assertEqual(skill.read(name), app.read("app/skills/" + name))
            sources = json.loads(app.read("app/notices/sources.json"))
            for path, pin in sources["synthetic_sample_sha256"].items():
                self.assertEqual(hashlib.sha256(app.read("app/" + path)).hexdigest(), pin)

    def test_bundled_markdown_links(self):
        with zipfile.ZipFile(self.folder / ZIP) as app:
            names = set(app.namelist())
            for source in sorted(n for n in names if n.endswith(".md")):
                text = app.read(source).decode("utf8")
                for href in re.findall(r"\]\(([^)]+)\)", text):
                    link = urlsplit(href)
                    if link.scheme or not link.path:
                        continue
                    target = posixpath.normpath(
                        posixpath.join(posixpath.dirname(source), unquote(link.path))
                    )
                    with self.subTest(source=source, href=href):
                        self.assertTrue(
                            target in names or any(n.startswith(target + "/") for n in names)
                        )
                        if target.endswith(".md") and link.fragment:
                            content = app.read(target).decode("utf8")
                            headings = re.findall(r"^#{1,6} (.+)$", content, re.MULTILINE)
                            anchors = [
                                re.sub(r"[^\w -]", "", h.lower()).strip().replace(" ", "-")
                                for h in headings
                            ]
                            self.assertIn(unquote(link.fragment), anchors)


if __name__ == "__main__":
    unittest.main()
