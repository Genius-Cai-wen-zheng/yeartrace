"""Manual, private, same-SHA GitHub draft staging. Never publish or replace an asset."""

from __future__ import annotations

import hashlib
import http.client
import io
import json
import os
import re
import stat
import subprocess
import sys
import time
import tomllib
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
EXE = "YearTrace-Setup-x64.exe"
GUIDE = "YearTrace-Start.html"
PINS = "SHA256SUMS.txt"
FILES = {
    EXE,
    "YearTrace-Windows-x64.zip",
    "YearTrace-Agent.txt",
    "YearTrace-Skill.zip",
    "Install-YearTrace.ps1",
}
COMPLETE = FILES | {PINS, GUIDE}
MAX_BYTES = 40 * 1024 * 1024
BUILD_JOBS = {
    "Offline tests (windows-2022, CPython 3.12)",
    "Offline tests (windows-2025, CPython 3.14)",
    "Offline tests (ubuntu-latest, CPython 3.12)",
    "Build and install EXE and ZIP",
    "Local CPU recognition (opt-in)",
    "MCP SDK 1.30.0 (opt-in)",
    "MCP SDK 2.4.1 (opt-in)",
}
BROWSER_JOBS = {"Synthetic UI tests (ubuntu-24.04)", "Synthetic UI tests (windows-2025)"}


def require(ok, text):
    if not ok:
        raise ValueError(text)


def number(name):
    value = os.environ[name]
    require(re.fullmatch(r"[1-9][0-9]{0,18}", value), "Invalid numeric run or draft ID")
    return int(value)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def unpack(raw, expected, files):
    """Check the compressed artifact and an exact, bounded set of regular members."""
    require(
        0 < len(raw) <= MAX_BYTES and digest(raw) == expected.removeprefix("sha256:"),
        "Artifact digest or length mismatch",
    )
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        names = archive.namelist()
        require(len(names) == len(files) and set(names) == files, "Unexpected artifact members")
        require(sum(x.file_size for x in archive.infolist()) <= MAX_BYTES, "Payload too large")
        for entry in archive.infolist():
            kind = stat.S_IFMT(entry.external_attr >> 16)
            require(kind in (0, stat.S_IFREG) and entry.file_size > 0, "Non-regular or empty file")
        result = {k: archive.read(k) for k in files}
    require(len(result[PINS]) <= 4096, "Unexpected checksum file")
    listing = result[PINS].decode("ascii").splitlines()
    require(sorted(listing) == sorted(f"{digest(result[k])}  {k}" for k in FILES), "Payload mismatch")
    return result


def confirmed_assets(release, files):
    seen = set()
    for asset in release["assets"]:
        name = asset["name"]
        require(name in files and name not in seen, "Unexpected or duplicate asset")
        require(
            asset["state"] == "uploaded"
            and asset["size"] == len(files[name])
            and asset["digest"] == "sha256:" + digest(files[name]),
            "Existing asset has different bytes. No overwrite allowed.",
        )
        seen.add(name)
    return seen


class Draft:
    def __init__(self):
        require(
            os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
            and os.environ.get("GITHUB_SERVER_URL") == "https://github.com",
            "Manual GitHub.com run required",
        )
        self.repo = os.environ["GITHUB_REPOSITORY"]
        self.sha = os.environ["GITHUB_SHA"]
        require(re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", self.repo), "Unexpected repository")
        require(re.fullmatch("[a-f0-9]{40}", self.sha), "Unexpected commit")
        self.id = number("YT_DRAFT")
        self.run = number("YT_NATIVE")
        self.browser = number("YT_BROWSER")
        self.job = number("GITHUB_RUN_ID")
        self.attempt = number("GITHUB_RUN_ATTEMPT")
        self.repo_id = number("GITHUB_REPOSITORY_ID")
        self.tag = (
            "v" + tomllib.loads((ROOT / "pyproject.toml").read_text("utf8"))["project"]["version"]
        )
        require(re.fullmatch(r"v\d+\.\d+\.\d+", self.tag), "Invalid version")

    def get(self, path, *, binary=False):
        command = ["gh", "api", "--hostname", "github.com", f"repos/{self.repo}/{path}".rstrip("/")]
        # Do not echo gh stderr. A failed artifact redirect can include a
        # temporary signed URL. Retry safe reads, never an uncertain upload.
        for attempt in range(3):
            try:
                result = subprocess.run(command, capture_output=True, timeout=90, check=False)
                if result.returncode == 0:
                    return result.stdout if binary else json.loads(result.stdout)
            except subprocess.TimeoutExpired:
                pass
            if attempt < 2:
                time.sleep(1 + attempt)
        raise ValueError("GitHub read failed for " + path.split("?")[0])

    def check_run(self, run_id, browser=False):
        run = self.get(f"actions/runs/{run_id}")
        workflow = "browser.yml" if browser else "windows.yml"
        require(
            run["id"] == run_id
            and run["head_sha"] == self.sha
            and run["head_branch"] == os.environ["GITHUB_REF_NAME"]
            and run["repository"]["id"] == run["head_repository"]["id"] == self.repo_id
            and run["event"] in (("push", "workflow_dispatch") if browser else ("workflow_dispatch",))
            and run["path"] == ".github/workflows/" + workflow
            and run["workflow_id"] == self.get("actions/workflows/" + workflow)["id"]
            and run["status"] == "completed"
            and run["conclusion"] == "success",
            "CI origin, commit or outcome mismatch",
        )
        attempt = run["run_attempt"]
        jobs = self.get(f"actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100")
        required = BROWSER_JOBS if browser else BUILD_JOBS
        require(
            jobs["total_count"] == len(jobs["jobs"]) == len(required)
            and {x["name"] for x in jobs["jobs"]} == required
            and all(x["conclusion"] == "success" and x["head_sha"] == self.sha for x in jobs["jobs"]),
            "Expected the full successful test matrix in the latest attempt",
        )
        if not browser:
            return next(x for x in jobs["jobs"] if x["name"] == "Build and install EXE and ZIP")

    def check_head(self):
        metadata = self.get("")
        branch = metadata["default_branch"]
        require(
            metadata["private"] is True
            and metadata["id"] == self.repo_id
            and os.environ["GITHUB_REF"] == "refs/heads/" + branch
            and self.get("branches/" + quote(branch, safe=""))["commit"]["sha"] == self.sha,
            "Only the current head of a private repository's default branch is eligible",
        )

    def draft(self):
        self.check_head()
        for ref in self.get(f"git/matching-refs/tags/{self.tag}"):
            if ref["ref"] == "refs/tags/" + self.tag:
                require(
                    ref["object"]["type"] == "commit" and ref["object"]["sha"] == self.sha,
                    "Tag mismatch",
                )
        release = self.get(f"releases/{self.id}")
        require(
            release["id"] == self.id
            and release["draft"] is True
            and release["prerelease"] is True
            and release["tag_name"] == self.tag
            and release["target_commitish"] == self.sha,
            "Need an existing private prerelease draft pinned to the reviewed commit",
        )
        return release

    def artifact(self, item, run, name, *, guide=False):
        source = item["workflow_run"]
        require(
            source["id"] == run
            and source["head_sha"] == self.sha
            and source["repository_id"] == source["head_repository_id"] == self.repo_id
            and item["name"] == name
            and item["expired"] is False
            and 0 < item["size_in_bytes"] <= MAX_BYTES,
            "Unexpected artifact provenance",
        )
        raw = self.get(f"actions/artifacts/{item['id']}/zip", binary=True)
        require(len(raw) == item["size_in_bytes"], "Truncated artifact")
        return unpack(raw, item["digest"], COMPLETE if guide else FILES | {PINS})

    def verify(self):
        # Private drafts are visible only with push access. This job has
        # read access alone and verifies the source and the test matrices.
        self.check_head()
        build = self.check_run(self.run)
        self.check_run(self.browser, browser=True)
        artifacts = self.get(f"actions/runs/{self.run}/artifacts")
        require(
            artifacts["total_count"] == len(artifacts["artifacts"]) == 1, "Ambiguous native artifact"
        )
        item = artifacts["artifacts"][0]
        require(
            datetime.fromisoformat(build["started_at"])
            <= datetime.fromisoformat(item["created_at"])
            <= datetime.fromisoformat(build["completed_at"]),
            "The artifact does not belong to the latest build attempt",
        )
        package = self.artifact(item, self.run, "YearTrace-Windows-x64")
        target = Path(os.environ["RUNNER_TEMP"]) / "yeartrace-release"
        target.mkdir(mode=0o700)
        for name, content in package.items():
            (target / name).write_bytes(content)
        # Only execute the reviewed generator from the default branch, with no
        # GitHub credentials. Never invoke a script or installer in the ZIP.
        subprocess.run(
            [
                sys.executable,
                "-I",
                str(ROOT / "packaging/guide/build.py"),
                str(target),
                str(target / GUIDE),
                "--commit",
                self.sha,
            ],
            env={"PATH": os.environ["PATH"]},
            timeout=30,
            check=True,
        )
        require({p.name for p in target.iterdir()} == COMPLETE, "Unexpected output")
        for name in (EXE, GUIDE):
            print("Verified", name, digest((target / name).read_bytes()))
        print("Native artifact, browser matrix and companion verified.")

    def upload(self, name, content):
        require(name in COMPLETE, "Invalid upload filename")
        # Pin scheme, host, repo and numeric release ID. Never follow a redirect.
        conn = http.client.HTTPSConnection("uploads.github.com", timeout=120)
        try:
            conn.request(
                "POST",
                f"/repos/{self.repo}/releases/{self.id}/assets?name={quote(name)}",
                body=content,
                headers={
                    "User-Agent": "yeartrace-private-draft",
                    "Content-Type": "application/octet-stream",
                    "Accept": "application/vnd.github+json",
                    "Authorization": "Bearer " + os.environ["GH_TOKEN"],
                },
            )
            response = conn.getresponse()
            require(response.status == 201, f"Upload rejected with HTTP {response.status}")
            received = json.loads(response.read(128 * 1024))
            require(
                confirmed_assets({"assets": [received]}, {name: content}) == {name},
                "Upload not confirmed",
            )
        finally:
            conn.close()

    def attach(self):
        bundle = number("YT_BUNDLE")
        meta = self.get(f"actions/artifacts/{bundle}")
        require(
            meta["id"] == bundle
            and meta["digest"].removeprefix("sha256:")
            == os.environ["YT_DIGEST"].removeprefix("sha256:"),
            "Unexpected job output",
        )
        verified_attempt = number("YT_VERIFIED_ATTEMPT")
        require(verified_attempt <= self.attempt, "Future verification attempt")
        package = self.artifact(
            meta, self.job, f"YearTrace-Verified-{self.job}-{verified_attempt}", guide=True
        )
        for name in sorted(COMPLETE):
            release = self.draft()
            require(
                all(digest(package[n]) in (release["body"] or "") for n in (EXE, GUIDE)),
                "Draft hashes changed",
            )
            if name not in confirmed_assets(release, package):
                self.upload(name, package[name])
            print("Verified", name, digest(package[name]))
        require(confirmed_assets(self.draft(), package) == COMPLETE, "Incomplete draft")
        print("All seven assets match. The release remains a draft.")


if __name__ == "__main__":
    require(len(sys.argv) == 2 and sys.argv[1] in ("verify", "attach"), "Specify verify or attach")
    getattr(Draft(), sys.argv[1])()
