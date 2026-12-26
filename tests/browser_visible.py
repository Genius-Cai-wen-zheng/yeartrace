"""Synthetic browser-only acceptance of opt-in window text capture.

No native window enumeration, OS automation, real chats, or external services.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import threading
from unittest.mock import patch

from browser_flow import ROOT, local_site, require


def run(chromium: str | None, width: int) -> None:
    from playwright.sync_api import expect

    sys.path.insert(0, str(ROOT))
    from yeartrace import bridge, db, visible, web

    dispatch = web.dispatch
    first_id, second_id = "A" * 32, "B" * 32
    choices = [
        {"id": first_id, "title": "家庭聊天（不要读）"},
        {"id": second_id, "title": "<b>试点群 & 业务组</b>"},
    ]
    message = "夏宁 2025-04-03 09:45\n<b>请确认试点名单</b>"
    raw = message + "\n无关侧栏信息，不应保存"
    pending, release = threading.Event(), threading.Event()

    def overview(server, route, params):
        result = dispatch(server, route, params)
        if route == "overview":
            return result | {"windows": True}
        return result

    def synthetic_read(token, authorized):
        require(token == second_id and authorized is True, "Unapproved window or missing authorization")
        if reader.call_count == 1:
            raise ValueError("所选微信窗口已变更、失效或已读取。")
        if reader.call_count == 2:
            pending.set()
            require(release.wait(10), "Draft safety check timed out")
        return {"text": raw, "count": 3, "truncated": True}

    with (
        patch.object(web, "dispatch", side_effect=overview),
        patch.object(
            visible, "_run", side_effect=AssertionError("Native window helper invoked")
        ) as native,
        patch.object(visible, "windows", return_value=choices) as enumerate_windows,
        patch.object(visible, "read", side_effect=synthetic_read) as reader,
        local_site(chromium, width) as (page, home, origin, nav, submit),
    ):

        def messages():
            with db.connect(home) as conn:
                return [dict(row) for row in conn.execute("SELECT * FROM evidence")]

        def fits():
            require(
                page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"),
                f"Visible-text form overflows at {width}px",
            )

        nav("import")
        page.locator('[data-a="type"][data-id="paste"]').click()
        page.locator("#capture summary").click()
        panel = page.locator("#capture")
        listing = panel.locator('[data-a="listWindows"]')
        consent = panel.locator("[name=listOk]")
        picker = panel.locator("#wechatWindow")
        allow_read = panel.locator("[name=readOk]")
        read = panel.locator('[data-a="readWindow"]')
        notice = panel.locator("#choices")
        paste = page.locator("#paste")
        field = paste.locator("[name=text]")
        expect(consent).not_to_be_checked()
        listing.click()
        expect(page.locator("#toast")).to_contain_text("请先确认")
        enumerate_windows.assert_not_called()
        reader.assert_not_called()
        fits()

        def select_target():
            consent.check()
            with page.expect_response(origin + "/api/visible_list") as response:
                listing.click()
            require(response.value.status == 200, "Window enumeration failed")
            enumerate_windows.assert_called_with(True)
            expect(consent).not_to_be_checked()
            expect(picker).to_have_value("")
            expect(picker.locator("option")).to_have_count(3)
            expect(picker.locator("option").last).to_have_text(choices[1]["title"])
            expect(allow_read).not_to_be_checked()
            picker.select_option(second_id)
            fits()

        select_target()
        read.click()
        expect(page.locator("#toast")).to_contain_text("单独授权")
        reader.assert_not_called()
        picker.select_option(first_id)
        allow_read.check()
        picker.select_option(second_id)
        changed_cleared_consent = not allow_read.is_checked()
        allow_read.check()
        field.fill("本人已有文字，禁止覆盖")
        read.click()
        expect(page.locator("#toast")).to_contain_text("已保留")
        expect(field).to_have_value("本人已有文字，禁止覆盖")
        reader.assert_not_called()
        field.fill("")
        allow_read.check()
        with page.expect_response(origin + "/api/visible_read") as response:
            read.click()
        require(response.value.status == 400, "Expired choice did not fail")
        expect(notice).to_contain_text("未能读取")
        expect(picker).to_have_count(0)
        expect(field).to_have_value("")
        require(not messages(), "Failed read created an index record")

        # A slow helper must not replace text entered after the request began.
        select_target()
        allow_read.check()
        with page.expect_response(origin + "/api/visible_read") as response:
            read.click()
            try:
                require(pending.wait(5), "No one-shot request to the selected window")
                field.fill("等待期间手工输入的草稿")
            finally:
                release.set()
        require(response.value.status == 200, "Mocked asynchronous read failed")
        expect(notice).to_contain_text("未写入")
        expect(field).to_have_value("等待期间手工输入的草稿")
        field.fill("")
        select_target()
        allow_read.check()
        with page.expect_response(origin + "/api/visible_read") as response:
            read.click()
        require(response.value.status == 200, "Mocked capture failed")
        expect(field).to_have_value(raw)
        expect(notice).to_contain_text("尚未保存")
        expect(notice).to_contain_text("有内容被省略")
        expect(read).to_have_count(0)
        expect(paste.locator("[name=chat]")).to_have_value("")
        expect(paste.locator("[name=authorized]")).not_to_be_checked()
        require(not messages(), "Preview text persisted before approval")
        require(not bridge.status(home)["authorized"], "Capture granted model access")
        fits()

        # Edit sidebar content out and explicitly review the parsed message.
        field.fill(message)
        paste.locator("[name=chat]").fill("用户核实的项目群")
        paste.locator("[name=authorized]").check()
        submit("#paste", "paste")
        review = page.locator("#commitPaste")
        expect(review.locator(".listItem")).to_have_count(1)
        expect(review).to_contain_text("<b>请确认试点名单</b>")
        expect(review.locator(".listItem b")).to_have_count(0)
        expect(review.locator("[name=verified]")).not_to_be_checked()
        page.locator('#modal [data-a="close"]').click()
        require(not messages(), "Dismissing review persisted a record")
        submit("#paste", "paste")
        review.locator("[name=verified]").check()
        result = submit("#commitPaste", "paste")
        require(result["done"] == 1, "Reviewed text not saved")
        rows = messages()
        require(len(rows) == 1 and rows[0]["body"] == "<b>请确认试点名单</b>", "Wrong saved message")
        require(rows[0]["chat"] == "用户核实的项目群", "Window title became the conversation")
        for private in ("侧栏信息", first_id, second_id, choices[0]["title"], choices[1]["title"]):
            require(private not in str(rows), "Unreviewed window data was persisted")
        require(not bridge.status(home)["authorized"], "Saving a record activated MCP")
        native.assert_not_called()
        require(
            enumerate_windows.call_count == 3 and reader.call_count == 3, "Unexpected background reads"
        )
        require(
            changed_cleared_consent,
            "Changing the selected window reused consent for the earlier window",
        )
    print(f"Mock Windows visible-text consent and manual confirmation passed at {width}px.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chromium", default=shutil.which("chromium") or shutil.which("google-chrome"))
    parser.add_argument("--width", type=int, default=1366)
    args = parser.parse_args()
    run(args.chromium, args.width)
