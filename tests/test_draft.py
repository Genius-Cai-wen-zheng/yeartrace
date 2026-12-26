"""Simulated GitHub records only. Unit tests never connect, upload or publish."""

from __future__ import annotations

import importlib.util
import io
import os
import stat
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "draft", Path(__file__).resolve().parents[1] / "packaging/draft.py"
)
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)


def fixture():
    files = {key: key.encode() for key in d.FILES}
    files[d.PINS] = "".join(f"{d.digest(files[k])}  {k}\n" for k in sorted(d.FILES)).encode()
    files[d.GUIDE] = b"offline"
    return files


def bundle(files, symlink=None):
    blob = io.BytesIO()
    with zipfile.ZipFile(blob, "w") as z:
        for k, v in files.items():
            key = zipfile.ZipInfo(k)
            if k == symlink:
                key.external_attr = (stat.S_IFLNK | 0o777) << 16
            z.writestr(key, v)
    return blob.getvalue()


def asset(n, b):
    return {"name": n, "size": len(b), "state": "uploaded", "digest": "sha256:" + d.digest(b)}


class TestStaging(unittest.TestCase):
    def setUp(self):
        flags = {
            "GITHUB_REPOSITORY_ID": "27",
            "GITHUB_SHA": "b" * 40,
            "GITHUB_REPOSITORY": "team/project",
            "GITHUB_EVENT_NAME": "workflow_dispatch",
            "GITHUB_SERVER_URL": "https://github.com",
            "YT_DRAFT": "19",
            "YT_NATIVE": "20",
            "YT_BROWSER": "21",
            "GITHUB_RUN_ID": "22",
            "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_REF": "refs/heads/trunk",
            "GITHUB_REF_NAME": "trunk",
            "YT_VERIFIED_ATTEMPT": "1",
            "YT_BUNDLE": "8",
            "YT_DIGEST": "a" * 64,
        }
        self.enterContext(patch.dict(os.environ, flags))
        self.api = d.Draft()
        self.assert_no_network = self.enterContext(
            patch("socket.create_connection", side_effect=AssertionError)
        )
        self.addCleanup(self.assert_no_network.assert_not_called)
        self.files = fixture()
        self.release = {
            "id": 19,
            "draft": True,
            "prerelease": True,
            "tag_name": self.api.tag,
            "target_commitish": self.api.sha,
            "assets": [],
            "body": " ".join(d.digest(x) for x in self.files.values()),
        }
        self.responses = {
            "": {"private": True, "id": 27, "default_branch": "trunk"},
            "branches/trunk": {"commit": {"sha": self.api.sha}},
            "git/matching-refs/tags/" + self.api.tag: [],
            "releases/19": self.release,
            "actions/artifacts/8": {"id": 8, "digest": "sha256:" + "a" * 64},
        }
        self.api.get = self.responses.__getitem__

    def test_only_private_draft_at_current_head(self):
        self.assertEqual(self.api.draft(), self.release)
        for key, changes in (
            ("", {"private": False}),
            ("branches/trunk", {"commit": {"sha": "other"}}),
            ("releases/19", {"draft": False}),
            ("releases/19", {"prerelease": False}),
            ("releases/19", {"target_commitish": "trunk"}),
            ("releases/19", {"tag_name": "v9"}),
        ):
            with (
                self.subTest(key=key, changes=changes),
                patch.dict(self.responses[key], changes),
                self.assertRaises(ValueError),
            ):
                self.api.draft()
        self.responses["git/matching-refs/tags/" + self.api.tag].append(
            {"ref": "refs/tags/" + self.api.tag, "object": {"type": "commit", "sha": "other"}}
        )
        with self.assertRaises(ValueError):
            self.api.draft()

    def test_reject_missing_optional_checks_different_sha_and_pr(self):
        repo = {"id": 27}
        run = {
            "id": 20,
            "head_sha": self.api.sha,
            "head_branch": "trunk",
            "repository": repo,
            "head_repository": repo,
            "event": "workflow_dispatch",
            "path": ".github/workflows/windows.yml",
            "workflow_id": 23,
            "status": "completed",
            "conclusion": "success",
            "run_attempt": 1,
        }
        jobs = [
            {"name": name, "conclusion": "success", "head_sha": self.api.sha} for name in d.BUILD_JOBS
        ]
        self.responses.update(
            {
                "actions/runs/20": run,
                "actions/workflows/windows.yml": {"id": 23},
                "actions/runs/20/attempts/1/jobs?per_page=100": {
                    "total_count": len(jobs),
                    "jobs": jobs,
                },
            }
        )
        self.api.check_run(20)
        for record, changes in (
            (run, {"event": "pull_request"}),
            (run, {"head_repository": {"id": 26}}),
            (run, {"head_sha": "wrong"}),
            (jobs[0], {"conclusion": "skipped"}),
        ):
            with patch.dict(record, changes), self.assertRaises(ValueError):
                self.api.check_run(20)

    def test_validate_before_writing_any_payload(self):
        files = self.files
        raw = bundle(files)
        self.assertEqual(d.unpack(raw, d.digest(raw), d.COMPLETE), files)
        with self.assertRaises(ValueError):
            d.unpack(raw, "0" * 64, d.COMPLETE)
        for source in (
            bundle(files | {"../x": b"x"}),
            bundle(files, d.GUIDE),
            bundle(files | {d.EXE: b"different"}),
        ):
            with self.assertRaises(ValueError):
                d.unpack(source, d.digest(source), d.COMPLETE)

    def test_only_missing_items_when_resuming_and_no_replacement(self):
        self.release["assets"] = [asset(d.EXE, self.files[d.EXE])]

        def receive(name, value):
            self.release["assets"].append(asset(name, value))

        with (
            patch.object(self.api, "artifact", return_value=self.files),
            patch.object(self.api, "upload", side_effect=receive) as upload,
            redirect_stdout(io.StringIO()),
        ):
            self.api.attach()
            self.api.attach()
            self.assertEqual(upload.call_count, len(self.files) - 1)
            self.assertTrue(self.release["draft"])
            self.release["assets"][0]["digest"] = "sha256:" + "c" * 64
            with self.assertRaises(ValueError):
                self.api.attach()
            self.assertEqual(upload.call_count, len(self.files) - 1)

    def test_stop_if_draft_changes_during_staging(self):
        def published(*args):
            self.release["draft"] = False

        with (
            patch.object(self.api, "artifact", return_value=self.files),
            patch.object(self.api, "upload", side_effect=published) as uploaded,
            redirect_stdout(io.StringIO()),
            self.assertRaises(ValueError),
        ):
            self.api.attach()
        self.assertEqual(uploaded.call_count, 1)

    def test_official_upload_host_numeric_id_no_redirects(self):
        with (
            patch.dict(os.environ, GH_TOKEN="unit-test-placeholder"),
            patch.object(d.http.client, "HTTPSConnection") as https,
        ):
            conn = https.return_value
            conn.getresponse.return_value.status = 307
            with self.assertRaises(ValueError):
                self.api.upload(d.EXE, b"unused")
            https.assert_called_once_with("uploads.github.com", timeout=120)
            self.assertEqual(conn.request.call_count, 1)
            self.assertEqual(
                conn.request.call_args.args,
                ("POST", f"/repos/team/project/releases/19/assets?name={d.EXE}"),
            )
            conn.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
