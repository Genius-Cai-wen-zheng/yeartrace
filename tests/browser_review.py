"""Exercise review filters and project reconciliation using the isolated demo year."""

from __future__ import annotations

import argparse
import json
import shutil

from browser_flow import YEAR, local_site, require


def run(chromium: str | None, width: int) -> None:
    from playwright.sync_api import expect

    with local_site(chromium, width) as (page, home, origin, _nav, submit):
        from yeartrace import bridge, demo

        demo.create(home)
        page.reload()
        expect(page.locator("#header .demo")).to_have_text("合成演示")
        expect(page.locator("#year")).to_have_value(str(YEAR))
        project = "服务台改版"
        events = page.locator("#view article.event")
        form = page.locator("#fact")
        selected = page.locator("#selectedProject")
        recent = page.locator("#view section.card").filter(has_text="最近确认的进展")
        milestones = page.locator("#view div.card").filter(has_text="关键里程碑与交付")
        questions = page.locator("#view div.card").filter(has_text="待核问题")

        def event(title):
            return events.filter(has=page.get_by_role("heading", name=title, exact=True))

        def counts(total, confirmed, pending):
            expect(page.locator("#header h1")).to_have_text("年度回顾")
            for index, number in enumerate((total, confirmed, pending)):
                expect(page.locator(".metric strong").nth(index)).to_have_text(str(number))

        def choose(name, value):
            page.locator(f'#filters [name="{name}"]').select_option(value)

        def reset():
            page.locator('#filters [data-a="clear"]').click()
            expect(page.locator('#filters [name="month"]')).to_have_value("")
            expect(page.locator('#filters [name="project"]')).to_have_value("")
            expect(events).to_have_count(15)

        def drill():
            page.locator(f'.projectRow[data-id="{project}"]').click()
            expect(page.locator("#header h1")).to_have_text("项目进展")
            expect(selected).to_have_value(project)

        def close():
            page.locator('#modal [data-a="close"]').click()
            expect(page.locator("#modal")).not_to_be_visible()

        def proofs(title, expected=2):
            event(title).locator('[data-a="proofs"]').click()
            buttons = page.locator('#modal [data-a="detail"]')
            expect(buttons).to_have_count(expected)
            ids = [int(b.get_attribute("data-id")) for b in buttons.all()]
            close()
            return ids

        panel = page.locator("#proofPanel")
        options = panel.locator('#proofResults [data-a="pickProof"]')

        def open_picker(dialog):
            toggle = dialog.locator('[data-a="picker"]')
            expect(toggle).to_have_attribute("aria-expanded", "false")
            expect(panel).to_be_hidden()
            toggle.click()
            expect(toggle).to_have_attribute("aria-expanded", "true")
            expect(panel).to_be_visible()
            expect(panel.locator("#proofInfo")).to_contain_text("找到")
            require(
                panel.evaluate("el => el.scrollWidth <= el.clientWidth + 1"),
                "Selection panel overflowed its dialog",
            )

        def find_in_picker(query, *, enter=False):
            box = panel.locator("#proofQuery")
            box.fill(query)
            with page.expect_response(origin + "/api/search") as response:
                if enter:
                    box.press("Enter")
                else:
                    panel.locator("#proofSearch").click()
            require(response.value.status == 200, "Local picker search failed")
            expect(panel).to_be_visible()

        def check_ids(expected):
            value = form.locator('[name="evidence"]').input_value()
            current = [int(token.strip()) for token in value.split(",") if token.strip()]
            require(sorted(current) == sorted(expected), "Picker lost, duplicated or added proof IDs")

        def action(button):
            page.once("dialog", lambda dialog: dialog.accept())
            with page.expect_response(origin + "/api/save") as response:
                button.click()
            require(response.value.status == 200, "User review action failed")
            expect(page.locator("#modal")).not_to_be_visible()

        # The annual dashboard remains annual as the user narrows and pages the list.
        counts(16, 12, 4)
        expect(page.locator(".chart button")).to_have_count(12)
        expect(events).to_have_count(15)
        page.get_by_role("button", name="下一页", exact=True).click()
        expect(events).to_have_count(1)
        expect(events.first).to_contain_text("明确服务台改版目标")
        page.get_by_role("button", name="上一页", exact=True).click()
        expect(events).to_have_count(15)
        page.locator('.chart [data-id="12"]').click()
        expect(events).to_have_count(3)
        expect(page.locator('#filters [name="month"]')).to_have_value("12")
        choose("day", "15")
        expect(events).to_have_count(1)
        expect(events.first).to_contain_text("核对年度服务数据")
        choose("project", project)
        expect(events).to_have_count(0)
        expect(page.locator("#view")).to_contain_text("暂未找到工作事项")
        choose("month", "7")
        expect(page.locator('#filters [name="day"]')).to_have_value("")
        expect(events).to_have_count(1)
        expect(events.first).to_contain_text("启动工单分流试点")
        counts(16, 12, 4)
        reset()
        choose("project", project)
        expect(events).to_have_count(7)
        choose("state", "冲突")
        expect(events).to_have_count(1)
        expect(events.first).to_contain_text("复核试点上线日期")
        reset()

        # Project pages separate claims needing review from the latest confirmed result.
        drill()
        original = "交付服务台操作手册"
        expect(events).to_have_count(7)
        expect(recent).to_contain_text(original)
        expect(recent).to_contain_text("宋清")
        expect(recent).not_to_contain_text("周言")
        expect(milestones).to_contain_text("启动工单分流试点")
        expect(milestones).not_to_contain_text("组织跨组需求评审")
        expect(questions).to_contain_text("复核试点上线日期")
        expect(questions).to_contain_text("冲突")
        expect(questions).to_contain_text("召开服务台上线复盘会")
        expect(questions).not_to_contain_text(original)
        selected.select_option("运营分析")
        expect(recent).to_contain_text("完成三季度运营简报")
        expect(milestones).to_contain_text("核对季度运营数据")
        expect(questions).to_contain_text("核对年度服务数据")
        expect(events).to_have_count(4)
        selected.select_option(project)
        expect(recent).to_contain_text(original)
        source_ids = proofs(original)
        require(len(set(source_ids)) == 2, "Synthetic source must have chat and document proofs")

        # Create two scratch facts, each linked to one of the original proofs.
        main, duplicate = "补录操作手册交接", "操作手册交接的第二份记录"
        saved_ids = []
        for index, title in enumerate((main, duplicate)):
            if index == 0:
                page.get_by_role("button", name="补充事项", exact=True).click()
                expect(form.locator('[name="project"]')).to_have_value(project)
            else:
                page.locator('#header [data-a="edit"]').click()
                form.locator('[name="project"]').fill(project)
            form.locator('[name="title"]').fill(title)
            form.locator('[name="category"]').fill("交付")
            form.locator('[name="people"]').fill("合成核对员")
            form.locator('[name="date"]').fill("2025-12-28")
            form.locator('[name="evidence"]').fill(str(source_ids[index]))
            form.locator('[name="outcome"]').fill("核对合成材料")
            expect(form.locator('[name="uncertainty"]')).to_have_value("待确认")
            if not index:
                form.locator('[name="uncertainty"]').select_option("已确认")
            saved_ids.append(submit("#fact", "save")["id"])
            expect(event(title)).to_be_visible()
        counts(18, 13, 5)
        drill()
        expect(recent).to_contain_text(main)
        expect(recent).to_contain_text("合成核对员")
        expect(questions).to_contain_text(duplicate)
        expect(milestones).to_contain_text(main)
        event(main).locator('[data-a="edit"]').click()
        form.locator('[data-a="merge"]').click()
        other = page.locator('#merge [name="other"]')
        other.fill(str(saved_ids[0]))
        submit("#merge", "merge", status=400)
        expect(page.locator("#dialogerror")).to_contain_text("不同事项")
        # Find the duplicate in the modal. The active item must not be selectable.
        open_picker(page.locator("#merge"))
        expect(panel.locator("#proofYear")).to_have_count(0)
        find_in_picker("操作手册交接", enter=True)
        expect(panel.locator("#proofResults .listItem")).to_have_count(2)
        expect(panel.locator(".listItem").filter(has_text=main)).to_contain_text("当前事项")
        expect(options).to_have_count(1)
        expect(options).to_have_attribute("data-id", str(saved_ids[1]))
        options.click()
        expect(options).to_have_attribute("aria-pressed", "true")
        expect(other).to_have_value(str(saved_ids[1]))
        submit("#merge", "merge")
        counts(17, 12, 5)
        expect(event(duplicate)).to_have_count(0)
        expect(event(main)).to_contain_text("待确认")
        require(set(proofs(main)) == set(source_ids), "Merge lost references or double-counted proofs")
        event(main).locator('[data-a="edit"]').click()
        expect(page.locator("#modal")).to_contain_text("已并入的原记录")
        expect(page.locator("#modal")).to_contain_text(duplicate)
        close()
        drill()
        expect(recent).to_contain_text(original)
        expect(recent).not_to_contain_text("合成核对员")
        expect(questions).to_contain_text(main)

        # Exclude, restore without granting confirmation, then explicitly verify once.
        event(main).locator('[data-a="edit"]').click()
        action(form.locator('[data-a="exclude"]'))
        counts(16, 12, 4)
        expect(event(main)).to_have_count(0)
        choose("state", "已排除")
        expect(event(main)).to_contain_text("已排除")
        event(main).locator('[data-a="edit"]').click()
        form.locator('[name="uncertainty"]').select_option("待确认")
        submit("#fact", "save")
        counts(17, 12, 5)
        expect(event(main)).to_contain_text("待确认")
        action(event(main).locator('[data-a="confirm"]'))
        counts(17, 13, 4)
        expect(event(main)).to_contain_text("已确认")
        with page.expect_download() as result:
            page.locator('#header [data-a="export"]').click()
        exported = json.loads(result.value.path().read_text("utf-8"))
        facts = {item["id"]: item for item in exported["facts"]}
        require(
            len(facts) == 13 and saved_ids[1] not in facts, "Duplicate survived in confirmed export"
        )
        require(
            {p["id"] for p in facts[saved_ids[0]]["proofs"]} == set(source_ids),
            "Restoring a merged item lost the original references",
        )
        # Use free-text evidence selection on the edited item. Keep the merged
        # references, toggle one result off, and persist only the remainder.
        event(main).locator('[data-a="edit"]').click()
        check_ids(source_ids)
        open_picker(form)
        expect(panel.locator("#proofYear")).to_have_value(str(YEAR))
        find_in_picker("今天开始试点")
        expect(options).to_have_count(2)
        additional = [int(button.get_attribute("data-id")) for button in options.all()]
        require(len(set(source_ids + additional)) == 4, "Unexpected overlap in demo evidence")
        for n in range(2):
            options.nth(n).click()
            expect(options.nth(n)).to_have_attribute("aria-pressed", "true")
            check_ids(source_ids + additional[: n + 1])
        options.first.click()
        expect(options.first).to_have_attribute("aria-pressed", "false")
        expected_ids = source_ids + [additional[1]]
        check_ids(expected_ids)
        find_in_picker("完全不存在的合成记录", enter=True)
        expect(options).to_have_count(0)
        check_ids(expected_ids)
        find_in_picker("今天开始试点")
        expect(options).to_have_count(2)
        expect(options.last).to_have_attribute("aria-pressed", "true")
        form.locator('[data-a="picker"]').click()
        expect(panel).to_be_hidden()
        check_ids(expected_ids)
        expect(form.locator('[name="title"]')).to_have_value(main)
        expect(form.locator('[name="outcome"]')).to_have_value("核对合成材料")
        expect(form.locator('[name="uncertainty"]')).to_have_value("已确认")
        submit("#fact", "save")
        expect(page.locator("#modal")).not_to_be_visible()
        page.reload()
        counts(17, 13, 4)
        require(set(proofs(main, 3)) == set(expected_ids), "Reload did not preserve selected proofs")
        with page.expect_download() as result:
            page.locator('#header [data-a="export"]').click()
        edited = json.loads(result.value.path().read_text("utf-8"))
        row = next(item for item in edited["facts"] if item["id"] == saved_ids[0])
        require(
            sorted(p["id"] for p in row["proofs"]) == sorted(expected_ids),
            "Confirmed export did not retain the exact proof selection",
        )
        require(not bridge.status(home)["authorized"], "Local edits must not grant model access")
    print(
        f"YearTrace synthetic review, project views, selectors, merge and recovery passed at {width}px."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run an isolated YearTrace annual review UI check.")
    parser.add_argument("--chromium", default=shutil.which("chromium") or shutil.which("google-chrome"))
    parser.add_argument("--width", type=int, default=1366)
    args = parser.parse_args()
    run(args.chromium, args.width)
