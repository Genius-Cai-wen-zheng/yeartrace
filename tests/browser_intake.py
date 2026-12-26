"""Local-only Playwright checks of explicit export selection and chat excerpt preview."""

from __future__ import annotations

import argparse
import json
import shutil

from browser_flow import YEAR, local_site, require


def run(chromium: str | None, width: int) -> None:
    from playwright.sync_api import expect

    with local_site(chromium, width) as (page, home, origin, nav, submit):
        from yeartrace import bridge, db

        def count(table):
            with db.connect(home) as conn:
                return conn.execute("SELECT count(*) FROM " + table).fetchone()[0]

        folder = home.parent / "导出样本"
        folder.mkdir()
        nested = folder / "子目录"
        nested.mkdir()
        one, two, unselected = "清单一.jsonl", "项目 & 业务二.csv", "私人未选中.json"
        group = "测试，运营,甲组"
        seed = {"chat": group, "sender": "我", "time": "2025-03-01 09:15:00", "text": "核对项目范围"}
        (folder / one).write_text(
            "\n".join(
                json.dumps(row, ensure_ascii=False)
                for row in (
                    seed,
                    seed | {"chat": "测试", "text": "名称前半段不应命中"},
                    seed | {"chat": "不导入，乙组", "text": "排除内容"},
                    seed | {"time": "2024-03-01 09:15:00", "text": "范围外"},
                )
            ),
            encoding="utf-8",
        )
        (folder / two).write_text(
            "time,chat,sender,text\n2025-03-02 12:00:00,项目二,我,提出修改建议\n",
            encoding="utf-8",
        )
        for name in (folder / unselected, nested / "子目录.json", folder / ".隐藏.json"):
            name.write_text(json.dumps([seed | {"text": "未选中"}]), encoding="utf-8")
        (folder / "无关.txt").write_text("无关内容", encoding="utf-8")
        nav("import")
        page.locator('[data-a="type"][data-id="bulk"]').click()
        bulk = page.locator("#import")
        bulk.locator('[name="path"]').fill(str(folder))
        bulk.locator('[name="start"]').fill("2025-03-01")
        bulk.locator('[name="end"]').fill("2025-03-31")
        bulk.locator('[name="chats"]').fill(f"{group}\n项目二\n不导入，乙组")
        bulk.locator('[name="exclude"]').fill("不导入，乙组")
        authorized = bulk.locator('[name="authorized"]')
        expect(authorized).not_to_be_checked()
        authorized.check()
        result = submit("#import", "list_exports")
        require(
            {r["name"] for r in result["files"]} == {one, two, unselected}, "Directory scope mismatch"
        )
        selections = page.locator("#batch [name=names]")
        expect(selections).to_have_count(3)
        expect(page.locator("#batch [name=names]:checked")).to_have_count(0)
        require(count("jobs") == 0 and count("evidence") == 0, "Listing files imported data")
        submit("#batch", "batch", status=400)
        expect(page.locator("#dialogerror")).not_to_be_empty()
        require(count("jobs") == 0, "Unselected files became background tasks")
        for name in (one, two):
            page.locator(f'#batch [name=names][value="{name}"]').check()
        jobs = submit("#batch", "batch")["ids"]
        require(len(jobs) == 2, "Unexpected batch size")
        expect(page.locator(".job").filter(has_text="已结束")).to_have_count(2, timeout=25_000)
        nav("evidence")
        expect(page.locator("#view .listItem")).to_have_count(2)
        expect(page.locator("#view")).to_contain_text("核对项目范围")
        expect(page.locator("#view")).to_contain_text("提出修改建议")
        with db.connect(home) as conn:
            rows = conn.execute("SELECT chat FROM evidence").fetchall()
            require(
                {row[0] for row in rows} == {group, "项目二"}, "Chat/exclusion filter lost punctuation"
            )

        nav("import")
        page.locator('[data-a="type"][data-id="paste"]').click()
        pasted = page.locator("#paste")
        raw = "林舟 2025-03-06 15:00\n第一次评审\n<b>待修改</b>\n我 2025年3月6日 15:05:18\n[图片]"

        def prepare(text):
            pasted.locator('[name="chat"]').fill("合成会话")
            pasted.locator('[name="mode"]').select_option("private")
            pasted.locator('[name="project"]').fill("合成项目")
            pasted.locator('[name="text"]').fill(text)
            pasted.locator('[name="authorized"]').check()

        prepare("林舟 昨天 15:00\n不猜测日期")
        submit("#paste", "paste", status=400)
        expect(page.locator("#toast")).to_contain_text("第 1 行")
        require(count("evidence") == 2, "Invalid timestamp led to persisted text")
        prepare(raw)
        preview = submit("#paste", "paste")
        require(len(preview["preview"]) == 2, "Multiline segmentation failed")
        modal = page.locator("#commitPaste")
        expect(modal.locator(".listItem")).to_have_count(2)
        expect(modal.locator(".listItem").first).to_contain_text("<b>待修改</b>")
        expect(modal.locator(".listItem b")).to_have_count(0)
        expect(modal.locator(".listItem").last).to_contain_text("2025-03-06 15:05:18")
        expect(modal.locator('[name="verified"]')).not_to_be_checked()
        page.locator('#modal [data-a="close"]').click()
        require(count("evidence") == 2, "Cancelling an excerpt preview persisted data")
        for attempt in range(2):
            if attempt:
                nav("import")
                page.locator('[data-a="type"][data-id="paste"]').click()
                prepare(raw)
            submit("#paste", "paste")
            modal.locator('[name="verified"]').check()
            saved = submit("#commitPaste", "paste")
            require(
                saved["done"] == 2 - 2 * attempt and saved["skipped"] == 2 * attempt,
                "Unexpected excerpt deduplication",
            )
            expect(page.locator("#view .listItem")).to_have_count(4)
        page.locator("#view .listItem").filter(has_text="[图片]").locator('[data-a="detail"]').click()
        expect(page.locator("#modal")).to_contain_text("手动粘贴")
        expect(page.locator("#modal")).to_contain_text("缺少附件")
        expect(page.locator('#modal [data-a="reveal"]')).to_have_count(0)
        page.locator('#modal [data-a="close"]').click()
        require(not bridge.status(home)["authorized"], "Manual paste activated model access")
        nav("privacy")
        grant = page.locator("#grant")
        grant.locator('[name="scope"]').select_option("evidence")
        grant.locator('[name="chat"]').select_option("合成会话")
        grant.locator('[name="ack"]').check()
        submit("#grant", "grant")
        expect(page.locator('[data-a="revoke"]')).to_be_visible()
        records = bridge.search(home, year=YEAR)
        require(records["total"] == 2 and "林舟" not in str(records), "Unexpected manual chat exposure")
        page.once("dialog", lambda dialog: dialog.accept())
        with page.expect_response(origin + "/api/quit") as stopped:
            page.locator('#foot [data-a="exit"]').click()
        require(stopped.value.status == 200, "The explicit exit failed")
        expect(page.locator("body")).to_contain_text("已退出年迹")
        require(not bridge.status(home)["authorized"], "Exiting left MCP authorized")
    print(f"YearTrace selected import, preview, deduplication and exit passed at {width}px.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run isolated YearTrace intake UI checks.")
    parser.add_argument("--chromium", default=shutil.which("chromium") or shutil.which("google-chrome"))
    parser.add_argument("--width", type=int, default=1366)
    args = parser.parse_args()
    run(args.chromium, args.width)
