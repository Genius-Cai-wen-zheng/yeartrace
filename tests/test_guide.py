"""The offline guide must be reproducible from data alone. Never run its inputs."""

import base64
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "packaging" / "guide"
SHA = "0123456789abcdef" * 2 + "deadbeef"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class OfflineGuide(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.dist = self.tmp / "合成发布 & x64"
        self.dist.mkdir()
        self.exe = self.dist / "YearTrace-Setup-x64.exe"
        self.prompt = self.dist / "YearTrace-Agent.txt"
        self.sums = self.dist / "SHA256SUMS.txt"
        self.out = self.tmp / "首次使用.html"
        self.exe.write_bytes(b"Not executable: synthetic guide fixture only.\x00")
        shutil.copyfile(ROOT / "prompts" / self.prompt.name, self.prompt)
        self.write_manifest()

    def write_manifest(self):
        lines = [f"{digest(path)}  {path.name}" for path in (self.exe, self.prompt)]
        self.sums.write_bytes(("\r\n".join(lines) + "\r\n").encode("ascii"))

    def run_builder(self, commit=SHA, target=None, script=None, ok=True):
        args = [
            sys.executable,
            "-I",
            "-B",
            "-X",
            "utf8",
            str(script or GUIDE / "build.py"),
            str(self.dist),
            str(target or self.out),
        ]
        if commit is not None:
            args.extend(["--commit", commit])
        proc = subprocess.run(args, cwd=self.tmp, check=False, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode == 0, ok, proc.stderr.decode("utf-8", "replace"))
        return proc

    def test_reproducible_utf8_and_offline_assets(self):
        self.run_builder()
        raw = self.out.read_bytes()
        self.run_builder(commit=SHA.upper())
        self.assertEqual(raw, self.out.read_bytes())
        self.assertTrue(raw.startswith(b"<!doctype html>\n"))
        self.assertNotIn(b"\r", raw)
        page = raw.decode("utf-8")
        self.assertIn("源码版本 " + SHA[:12], page)
        self.assertNotIn("{{", page)
        self.assertIn("connect-src 'none'", page)
        self.assertNotRegex(page, r"https?://|\bfetch\(")
        self.assertEqual(page.count(digest(self.exe)), 2)
        self.assertIn(f"bytes={self.exe.stat().st_size},", page)
        sections = json.loads(re.search(r", sections=(\[.+\]);", page).group(1))
        self.assertEqual([s[0] for s in sections], list("123456789"))
        source = self.prompt.read_text("utf-8-sig")
        for number, title, text in sections:
            self.assertIn(number + "　" + title + "\n\n" + text, source)
        images = re.findall(r'data:image/png;base64,([^"]+)', page)
        self.assertEqual(len(images), 6)
        for i, scene in enumerate(("review", "channels", "projects")):
            for j, width in enumerate((390, 1366)):
                blob = base64.b64decode(images[2 * i + j], validate=True)
                self.assertEqual(blob, (GUIDE / "screens" / f"{scene}-{width}.png").read_bytes())
                self.assertTrue(blob.startswith(b"\x89PNG\r\n\x1a\n"))
                self.assertEqual(int.from_bytes(blob[16:20], "big"), width)

    def test_altered_artifacts_and_rehashed_prompt_are_rejected(self):
        self.out.write_bytes(b"earlier guide")
        for path in (self.exe, self.prompt):
            original = path.read_bytes()
            path.write_bytes(original + b"!")
            self.run_builder(ok=False)
            path.write_bytes(original)
        # Replacing both the release prompt and its checksum must not determine
        # what instructions a recipient copies from the generated guide.
        self.prompt.write_bytes(self.prompt.read_bytes().replace(b"Codex", b"Other", 1))
        self.write_manifest()
        self.run_builder(ok=False)
        self.assertEqual(self.out.read_bytes(), b"earlier guide")

    def test_missing_ambiguous_and_invalid_manifest_entries(self):
        exe, prompt = self.sums.read_text("ascii").splitlines()
        for listing in (
            [exe],
            [prompt],
            [exe, prompt, prompt],
            [exe, prompt, exe.lower()],
            [exe, prompt, "bad record"],
            [exe, prompt.replace("YearTrace", "../YearTrace")],
        ):
            with self.subTest(listing=listing):
                self.sums.write_bytes(("\n".join(listing) + "\n").encode("ascii"))
                self.run_builder(ok=False)
                self.assertFalse(self.out.exists())

    def test_archive_requires_explicit_sha_and_protects_inputs(self):
        archive = self.tmp / "archive"
        script = archive / "packaging" / "guide" / "build.py"
        shutil.copytree(GUIDE, script.parent)
        (archive / "prompts").mkdir()
        shutil.copyfile(self.prompt, archive / "prompts" / self.prompt.name)
        for bad_sha in (None, SHA[:12], "f" * 41, "x" * 40):
            with self.subTest(sha=bad_sha):
                self.run_builder(script=script, commit=bad_sha, ok=False)
                self.assertFalse(self.out.exists())
        for path in (self.exe, self.prompt, self.sums, script.parent / "start-page.html"):
            before = path.read_bytes()
            self.run_builder(script=script, target=path, ok=False)
            self.assertEqual(path.read_bytes(), before)
        self.run_builder(script=script)
        self.assertIn(SHA[:12].encode("ascii"), self.out.read_bytes())
