"""Offline Playwright regression for paid-media review. Only synthetic data.

Run python tests/browser_cloud.py. The provider transport is replaced before a
worker is started. No real service, billable request or real credential is used.
Windows uses per-user DPAPI in a disposable folder. Other systems substitute a
memory-only test double at the native API boundary.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import socket
import struct
import sys
import zlib
from contextlib import ExitStack
from datetime import UTC, datetime
from unittest.mock import patch

from browser_flow import ROOT, YEAR, local_site, require

PROVIDER = "tencent"
KEYS = {"secret_id": "test-only-username", "secret_key": "synthetic-value-do-not-use"}
OCR = "仅供自动化测试的合成识别结果"
EXIF_MARKER = b"synthetic-metadata-to-discard"


def picture(pixel):
    """Produce a 64px square with an ancillary text chunk that must never be sent."""

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 64, 8, 0, 0, 0, 0))
        + chunk(b"tEXt", b"Comment\0" + EXIF_MARKER)
        + chunk(b"IDAT", zlib.compress((b"\0" + bytes([pixel]) * 64) * 64))
        + chunk(b"IEND", b"")
    )


def run(chromium, width):
    from playwright.sync_api import expect

    sys.path.insert(0, str(ROOT))
    from yeartrace import bridge, db, jobs, providers, vault
    from yeartrace.media.prepare import image_snapshot, pcm_to_wav

    calls = []
    denied = []
    in_memory = {}
    image = picture(64)

    def local_connect(action):
        # Windows may use loopback socket pairs for the Playwright event loop.
        def guarded(sock, address, *args, **kwargs):
            if isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1"):
                return action(sock, address, *args, **kwargs)
            denied.append(True)
            raise OSError("Outbound connections are prohibited in this test")

        return guarded

    def local_lookup(action):
        def guarded(host, *args, **kwargs):
            if host in ("localhost", "127.0.0.1", "::1", None):
                return action(host, *args, **kwargs)
            denied.append(True)
            raise OSError("External name resolution is prohibited in this test")

        return guarded

    def fake_protection(value, provider, *, decrypt):
        if decrypt:
            return bytearray(in_memory[(provider, bytes(value))])
        token = f"test-stub-opaque-reference-{len(in_memory)}".encode("ascii")
        in_memory[provider, token] = bytes(value)
        return token

    def post(host, path, headers, body):
        calls.append((host, path))
        require(host == "ocr.tencentcloudapi.com" and path == "/", "Unexpected upload destination")
        require(headers["X-TC-Action"] == "GeneralBasicOCR", "Wrong vendor operation")
        require(KEYS["secret_id"] in headers["Authorization"], "Stored credential was not used")
        require(set(json.loads(body)) == {"ImageBase64"}, "Extra material in upload")
        binary = base64.b64decode(json.loads(body)["ImageBase64"], validate=True)
        require(binary == image_snapshot(image), "The approved file was not uploaded")
        require(EXIF_MARKER not in binary, "Image metadata escaped into the upload")
        with db.connect(home) as conn:
            j = jobs._job(conn, job_id)
            require(j["reserved"] == j["cap"] == 15, "Charge was not reserved before sending")
        return {"Response": {"TextDetections": [{"DetectedText": OCR}]}}, None

    with ExitStack() as stack:
        stack.enter_context(patch.object(socket, "getaddrinfo", local_lookup(socket.getaddrinfo)))
        for name in ("connect", "connect_ex"):
            stack.enter_context(
                patch.object(socket.socket, name, local_connect(getattr(socket.socket, name)))
            )
        stack.enter_context(patch.object(providers, "_post", post))
        if os.name != "nt":
            stack.enter_context(patch.object(vault, "_crypt", fake_protection))
        unseal = stack.enter_context(patch.object(vault, "load", wraps=vault.load))
        page, home, origin, nav, submit = stack.enter_context(local_site(chromium, width))
        folder = home.parent / "合成图片"
        folder.mkdir()
        for filename, contents in (
            ("春季清单.png", image),
            ("春季清单副本.png", image),
            ("秋季凭单.png", picture(250)),
        ):
            path = folder / filename
            path.write_bytes(contents)
            stamp = datetime(YEAR, 3 if filename.startswith("春") else 10, 15, tzinfo=UTC).timestamp()
            os.utime(path, (stamp, stamp))

        def task(job_id):
            return page.locator(".job").filter(
                has=page.locator(f'[data-a="items"][data-id="{job_id}"]')
            )

        def authorize(budget):
            nav("privacy")
            form = page.locator("#grant")
            form.locator('[name="scope"]').select_option("evidence")
            form.locator('[name="kind"]').select_option("file")
            form.locator('[name="budget"]').fill(str(budget))
            form.locator('[name="ack"]').check()
            submit("#grant", "grant")
            expect(page.locator('[data-a="revoke"]')).to_be_visible()

        def ocr():
            nav("media")
            page.locator('[data-a="media"][data-id="ocr"]').click()
            page.locator("#service").select_option(PROVIDER)
            expect(page.locator("#recognize")).to_contain_text("只生成费用和上传清单")

        def quote(keyword, *, repeat=False):
            form = page.locator("#recognize")
            form.locator('[name="query"]').fill(keyword)
            form.locator('[name="repeat"]').set_checked(repeat)
            return submit("#recognize", "enqueue")["id"]

        def control(button):
            page.once("dialog", lambda dialog: dialog.accept())
            with page.expect_response(origin + "/api/control") as response:
                button.click()
            require(response.value.status == 200, "Task action failed")
            return response.value.json()["id"]

        # The user authorizes indexing, independently of paid processing and model disclosure.
        nav("import")
        form = page.locator("#import")
        form.locator('[data-a="type"][data-id="files"]').click()
        form.locator('[name="path"]').fill(str(folder))
        form.locator('[name="start"]').fill("2025-01-01")
        form.locator('[name="end"]').fill("2025-12-31")
        form.locator('[name="authorized"]').check()
        indexed = submit("#import", "enqueue")["id"]
        expect(task(indexed)).to_contain_text("已结束", timeout=25_000)
        expect(task(indexed)).to_contain_text("3 / 3")
        require(not bridge.status(home)["authorized"], "File indexing activated MCP")
        authorize(1)
        first = bridge.search(home, year=YEAR, kind="file", query="春季清单.png")
        require(first["total"] == 1 and first["remaining"] == 0, "Initial budget was not consumed")
        require(not first["results"][0]["transcript"], "Unexpected transcript before OCR")

        ocr()
        media_form = page.locator("#recognize")
        media_form.locator('[name="query"]').fill("春季")
        media_form.locator('[name="month"]').select_option("3")
        media_form.locator('[name="limit"]').fill("2")
        media_form.locator('[data-a="compare"]').click()
        expect(page.locator("#modal")).to_contain_text("去重后 1 件")
        expect(page.locator("#modal")).to_contain_text("参考 ¥0.15")
        expect(page.locator("#modal")).to_contain_text("参考 ¥0.0825")
        expect(page.locator("#modal")).to_contain_text("本机离线")
        expect(page.locator("#modal")).to_contain_text("百度智能云")
        page.locator('#modal [data-a="useService"][data-id="local"]').click()
        expect(media_form.locator("#service")).to_have_value("local")
        expect(media_form.locator('[name="query"]')).to_have_value("春季")
        media_form.locator("#service").select_option(PROVIDER)
        expect(media_form.locator('[name="month"]')).to_have_value("3")
        expect(media_form.locator('[name="limit"]')).to_have_value("2")
        require(not calls, "Comparing providers submitted a request")
        media_form.locator("#service").select_option("aliyun")
        fractional = task(quote("春季"))
        expect(fractional).to_contain_text("预计总费用 ¥0.0825", timeout=25_000)
        fractional.locator('[data-a="approve"]').click()
        expect(page.locator("#approve")).to_contain_text("本次待上传预计 ¥0.0825")
        expect(page.locator('#approve [name="cap"]')).to_have_value("0.09")
        page.locator('#modal [data-a="close"]').click()
        control(fractional.locator('[data-a="cancel"]'))
        require(not calls, "Fractional OCR quote submitted a request")
        ocr()
        job_id = quote("春季")
        job = task(job_id)
        expect(job).to_contain_text("待授权", timeout=25_000)
        expect(job).to_contain_text("预计总费用 ¥0.15")
        expect(job).to_contain_text("累计预留 ¥0.00")
        job.locator('[data-a="approve"]').click()
        form = page.locator("#approve")
        expect(form).to_contain_text("ocr.tencentcloudapi.com")
        expect(form).to_contain_text("1 件")
        expect(form).to_contain_text("请先前往")
        expect(form.locator('[name="consent"]')).to_have_count(0)
        form.locator('[data-a="quoted"]').click()
        expect(page.locator("#modal .listItem")).to_have_count(1)
        expect(page.locator("#modal")).to_contain_text("春季清单")
        expect(page.locator("#modal")).not_to_contain_text("秋季")
        page.locator('#modal [data-a="close"]').click()
        require(not calls, "Quoting or showing the manifest triggered an upload")
        unseal.assert_not_called()

        ocr()
        credentials = page.locator("#credentials")
        expect(credentials).to_contain_text("未保存")
        for field, value in KEYS.items():
            box = credentials.locator(f'[name="{field}"]')
            expect(box).to_have_attribute("type", "password")
            box.fill(value)
        require(submit("#credentials", "credentials") == {"ok": True}, "Credential echo")
        expect(credentials.locator('[data-a="forget"]')).to_be_visible()
        for field, value in KEYS.items():
            expect(credentials.locator(f'[name="{field}"]')).to_have_value("")
            require(value not in page.content(), "A secret was shown on screen")
            require(
                value not in page.evaluate("JSON.stringify([sessionStorage, localStorage])"),
                "Browser retained credentials",
            )
            for file in home.rglob("*"):
                if file.is_file() and file.suffix in (".sqlite3", ".sqlite3-wal", ".dpapi"):
                    require(value.encode() not in file.read_bytes(), "Secret stored in plaintext")
        require(vault.exists(home, PROVIDER), "No saved credential")

        nav("jobs")
        job.locator('[data-a="approve"]').click()
        consent = form.locator('[name="consent"]')
        expect(consent).not_to_be_checked()
        form.locator('button[type="submit"]').click()
        require(consent.evaluate("el => el.validity.valueMissing"), "Missing consent was accepted")
        consent.check()
        form.locator('[name="cap"]').fill("0.14")
        submit("#approve", "control", status=400)
        expect(page.locator("#dialogerror")).to_contain_text("费用上限")
        require(not calls, "Insufficient budget did not block upload")
        unseal.assert_not_called()
        form.locator('[name="cap"]').fill("0.15")
        # A second settings window changes the payer after the original review
        # was opened. Same provider, identical filenames, count and total.
        vault.save(home, PROVIDER, KEYS | {"secret_id": "different-synthetic-payer"})
        submit("#approve", "control", status=400)
        expect(page.locator("#dialogerror")).to_contain_text("重新打开费用清单")
        require(not calls, "A stale review authorized a different payer")
        unseal.assert_not_called()
        page.locator('#modal [data-a="close"]').click()
        vault.save(home, PROVIDER, KEYS)
        job.locator('[data-a="approve"]').click()
        expect(consent).not_to_be_checked()
        consent.check()
        submit("#approve", "control")
        expect(job).to_contain_text("已结束", timeout=25_000)
        expect(job).to_contain_text("累计预留 ¥0.15")
        require(len(calls) == 1, "Duplicate image was charged more than once")
        unseal.assert_called_once_with(home, PROVIDER, expected_revision=vault.revision(home, PROVIDER))
        hidden = bridge.search(home, year=YEAR, kind="file", query="春季")
        require(hidden["total"] == 0, "A previous MCP grant revealed new text")
        require(hidden["remaining"] == 0, "Recognizing an item gave back an already-spent MCP slot")

        # Remove the secret, then reuse the cache without credentials or another charge.
        ocr()
        page.once("dialog", lambda dialog: dialog.accept())
        credentials.locator('[data-a="forget"]').click()
        expect(credentials).to_contain_text("未保存")
        require(not vault.exists(home, PROVIDER), "Credential removal failed")
        in_memory.clear()
        cache = task(quote("春季", repeat=True))
        expect(cache).to_contain_text("已结束", timeout=25_000)
        expect(cache).to_contain_text("累计预留 ¥0.00")
        cache.locator('[data-a="items"]').click()
        expect(page.locator("#modal")).to_contain_text("使用已有识别缓存")
        page.locator('#modal [data-a="close"]').click()
        ocr()
        remaining = quote("秋季")
        expect(task(remaining)).to_contain_text("待授权", timeout=25_000)
        control(task(remaining).locator('[data-a="cancel"]'))
        expect(task(remaining)).to_contain_text("已取消")
        require(len(calls) == 1 and unseal.call_count == 1, "Cache reuse or cancellation sent data")

        authorize(3)
        rows = bridge.search(home, year=YEAR, kind="file")["results"]
        require(len(rows) == 3, "Unexpected file count")
        for row in rows:
            expected = OCR if row["title"].startswith("春") else ""
            require(row["transcript"] == expected, "Unexpected recognition association")
        page.locator('[data-a="revoke"]').click()
        expect(page.locator('[data-a="revoke"]')).not_to_be_visible()
        require(not bridge.status(home)["authorized"], "Revocation was not applied")

        # Eight seconds plus one 16 kHz sample crosses the per-second ceiling.
        # Check the full Decimal string in both the card and the review dialog.
        sound = folder / "时长样本.wav"
        sound.write_bytes(pcm_to_wav(bytes((8 * 16000 + 1) * 2), 16000))
        os.utime(sound, (stamp, stamp))
        nav("import")
        form = page.locator("#import")
        form.locator('[data-a="type"][data-id="files"]').click()
        form.locator('[name="path"]').fill(str(folder))
        form.locator('[name="authorized"]').check()
        indexed = submit("#import", "enqueue")["id"]
        expect(task(indexed)).to_contain_text("已结束", timeout=25_000)
        nav("media")
        page.locator('[data-a="media"][data-id="asr"]').click()
        page.locator("#service").select_option("volcengine")
        hourly = task(quote("时长样本"))
        expect(hourly).to_contain_text("预计总费用 ¥0.010000078125", timeout=25_000)
        hourly.locator('[data-a="approve"]').click()
        expect(page.locator("#approve")).to_contain_text("本次待上传预计 ¥0.010000078125")
        expect(page.locator('#approve [name="cap"]')).to_have_value("0.02")
        page.locator('#modal [data-a="close"]').click()
        control(hourly.locator('[data-a="cancel"]'))
        require(len(calls) == 1, "Hourly quote submitted a request")
        with db.connect(home) as conn:
            total = conn.execute("SELECT SUM(reserved) FROM jobs").fetchone()[0]
            require(total == 15, "Incorrect final simulated billing ledger")
    require(not denied, "An outbound connection was attempted")
    print(f"YearTrace offline cloud UI passed at {width}px with one simulated request, no network.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run an isolated YearTrace paid-media UI regression.")
    parser.add_argument("--chromium", default=shutil.which("chromium") or shutil.which("google-chrome"))
    parser.add_argument("--width", type=int, default=1366)
    args = parser.parse_args()
    run(args.chromium, args.width)
