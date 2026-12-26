"""Exercise subscription display and explicit GPU consent without buying or downloading."""

from __future__ import annotations

import argparse
import shutil
import sys
from contextlib import ExitStack
from unittest.mock import patch

from browser_flow import ROOT, local_site, require


def run(chromium, width):
    sys.path.insert(0, str(ROOT))
    from playwright.sync_api import expect

    from yeartrace import bridge, edition, jobs, licensing, media, web

    media_status = media.status

    def gpu_assets(path):
        result = media_status(path)
        result["cuda"] = {
            "download_bytes": 750661333,
            "engine": "cuda-test",
            "ready": False,
            "license_url": "https://docs.nvidia.com/cuda/archive/11.8.0/eula/index.html",
        }
        result["hardware"]["nvidia_detected"] = False
        return result

    def verified(_, token):
        if token not in ("renew", "cancel", "refund"):
            raise ValueError("无效测试凭证")
        return {
            "plan": "fixture_test",
            "access": "term",
            "issued": "2026-01-02T00:00:00Z",
            "valid_until": "2099-01-01T00:00:00Z",
            "state": "revoked" if token == "refund" else "active",
            "revision": {"renew": 2, "cancel": 3, "refund": 4}[token],
            "renewal": "automatic" if token == "renew" else "cancelled",
        }

    with ExitStack() as resources:
        resources.enter_context(patch.object(media, "status", side_effect=gpu_assets))
        resources.enter_context(patch.object(edition, "PAID", True))
        resources.enter_context(
            patch.object(licensing.protection, "seal_local", side_effect=lambda x: b"fixture" + x)
        )
        resources.enter_context(
            patch.object(licensing.protection, "unseal_local", side_effect=lambda x: x[7:])
        )
        resources.enter_context(patch.object(licensing, "_verify", side_effect=verified))
        page, home, origin, nav, submit = resources.enter_context(local_site(chromium, width))
        nav("privacy")
        page.locator('[data-a="licenseStatus"]').click()
        modal = page.locator("#modal")
        expect(modal).to_contain_text("需要有效的本机授权凭证")
        require(not (home / "licensing").exists(), "Opening the dialog created a request")
        with page.expect_response(origin + "/api/license") as response:
            page.locator('[data-a="licenseRequest"]').click()
        if response.value.status != 200:
            error = response.value.json().get("error", "no details")
            raise AssertionError(f"Local request rejected (HTTP {response.value.status}): {error}")
        expect(page.locator("#licenseCode")).to_contain_text("YT1-")
        for action, expected, status in (
            ("renew", "渠道记录为自动续费", 200),
            ("cancel", "已取消下期续费", 200),
            ("renew", "已保留本机较新的记录", 400),
            ("refund", "当前凭证已撤销", 200),
        ):
            form = page.locator("#licenseForm")
            form.locator('[name="token"]').fill(action)
            form.locator('[name="ack"]').check()
            submit("#licenseForm", "license", status=status)
            expect(modal).to_contain_text(expected)
            if status == 200:
                expect(form.locator('[name="token"]')).to_have_value("")
            require(not bridge.status(home)["authorized"], "Receipt granted model access")
        modal.locator('[data-a="close"]').click()

        # UI choices, including the optional GPU notice, remain available even
        # when this synthetic license is no longer active. Queue is stubbed.
        calls = []

        def enqueue(root, p):
            calls.append(p)
            return 1

        resources.enter_context(patch.object(jobs, "enqueue", side_effect=enqueue))
        try:
            web.dispatch(
                type("Scope", (), {"home": home})(),
                "enqueue",
                {"module": "models", "component": "cuda", "gpu_ack": 1},
            )
        except ValueError:
            pass
        else:
            raise AssertionError("CUDA request accepted a non-boolean acknowledgment")
        nav("media")
        button = page.locator('[data-a="install"][data-id="cuda"]')
        button.click()
        expect(modal).to_contain_text("未检测到 NVIDIA 驱动")
        expect(modal).to_contain_text("3 GB")
        expect(modal.locator("a")).to_have_attribute(
            "href", "https://docs.nvidia.com/cuda/archive/11.8.0/eula/index.html"
        )
        modal.locator('#cudaConfirm [type="submit"]').click()
        require(not calls, "A download started without consent")
        modal.locator('#cudaConfirm [data-a="close"]').click()
        require(not calls, "A download started on cancellation")
        button.click()
        modal.locator('[name="gpu"]').check()
        submit("#cudaConfirm", "enqueue")
        require(
            calls == [{"module": "models", "component": "cuda", "download": True, "gpu_ack": True}],
            "Unexpected queue parameters",
        )
        require(not bridge.status(home)["authorized"], "GPU choice granted model access")
        require(page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "Overflow")
    print(f"Synthetic subscription changes and GPU consent passed at {width}px.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chromium", default=shutil.which("chromium") or shutil.which("google-chrome"))
    parser.add_argument("--width", type=int, default=1366)
    args = parser.parse_args()
    run(args.chromium, args.width)
