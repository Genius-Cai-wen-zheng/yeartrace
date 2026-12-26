"""Browser + MCP regression for local chat triage. Only synthetic, ephemeral data."""

from __future__ import annotations

import argparse
import json
import shutil

from browser_flow import ROOT, YEAR, local_site, require


def run(chromium: str | None, width: int) -> None:
    from playwright.sync_api import expect

    with local_site(chromium, width) as (page, home, origin, nav, submit):
        from yeartrace import mcp

        client = mcp.Session(home)

        def call(name, **args):
            reply = client.handle(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "yeartrace_" + name,
                        "arguments": {"year": YEAR, **args},
                        "_meta": {
                            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                            "io.modelcontextprotocol/clientCapabilities": {},
                        },
                    },
                }
            )
            return reply["result"]

        def no_overflow():
            require(
                page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"),
                f"Horizontal overflow in chat triage at {width}px",
            )

        def absent(content, *terms):
            require(
                all(value not in str(content) for value in terms), "Excluded material escaped the grant"
            )

        # Extend the shipped fixture with a supervisor and an unrelated social chat.
        # The file is imported through the normal local UI. Do not edit the fixture.
        group, lead, social = "春季发布组", "张主管", "家庭群"
        export = home.parent / "会话筛选.jsonl"
        base = (ROOT / "examples/messages.jsonl").read_text("utf-8").strip()
        extra = [
            {
                "time": "2025-03-23 11:00:00",
                "id": "105",
                "sender": lead,
                "chat": lead,
                "chat_type": "private",
                "text": "提交代号松柏的汇报，电话 13800001234。",
            },
            {
                "time": "2025-03-23 12:00:00",
                "id": "106",
                "sender": "家人",
                "chat": social,
                "chat_type": "group",
                "text": "仅限亲友的私人安排。",
            },
        ]
        export.write_text(
            base + "\n" + "\n".join(json.dumps(x, ensure_ascii=False) for x in extra), "utf-8"
        )
        nav("import")
        form = page.locator("#import")
        form.locator("[name=path]").fill(str(export))
        form.locator("[name=start]").fill("2025-01-01")
        form.locator("[name=end]").fill("2025-12-31")
        form.locator("[name=authorized]").check()
        submit("#import", "enqueue")
        expect(page.locator(".job").first).to_contain_text("已结束", timeout=25_000)
        nav("channels")
        filters = page.locator("#channelFilters")
        choices = page.locator(".channelItem")
        chosen = page.locator("#chosenChannels")
        grant = page.locator("#grant")

        def channel(name):
            return page.locator(f'.channelItem input[data-chat="{name}"]')

        def choose_mode(mode, codes):
            chosen.locator(f'[data-a="channelGrant"][data-id="{mode}"]').click()
            expect(grant.locator("#scope")).to_have_value(mode)
            expect(grant.locator("[name=channels]")).to_have_value(", ".join(codes))
            expect(grant.locator("[name=ack]")).not_to_be_checked()
            expect(grant.locator("[name=names]")).not_to_be_checked()
            no_overflow()

        def preview():
            with page.expect_response(origin + "/api/preview") as response:
                grant.locator('[data-a="preview"]').click()
            require(response.value.status == 200, "Directory preview rejected")
            dialog = page.locator("dialog[open]")
            expect(dialog).to_contain_text("不会激活授权")
            text = dialog.inner_text()
            dialog.locator('[data-a="close"]').last.click()
            expect(dialog).not_to_be_visible()
            return text

        def consent(scope, count):
            grant.locator("[name=ack]").check()
            result = submit("#grant", "grant")
            require(result["scope"] == scope and result["count"] == count, "Unexpected grant scope")
            expect(grant.locator("#scope")).to_have_value("confirmed")
            expect(page.locator('[data-a="revoke"]')).to_be_visible()
            expect(page.locator("#agentPrompt")).to_be_attached()
            prompt = page.locator("#agentPrompt").text_content()
            absent(prompt, group, lead, social, "林舟", "代号松柏", "13800001234")
            no_overflow()
            return prompt

        expect(choices).to_have_count(4)
        expect(page.locator(".stats")).to_contain_text("已索引 6 条")
        expect(choices.filter(has_text=lead)).to_contain_text("主管或汇报对象线索")
        expect(choices.filter(has_text=social)).to_contain_text("可能涉及私人内容")
        expect(choices.filter(has_text="林舟").locator(".present")).to_have_count(2)
        expect(chosen.locator('[data-id="evidence"]')).to_have_count(0)
        expect(filters.locator("[name=samples]")).not_to_be_checked()
        expect(page.locator("#view")).not_to_contain_text("代号松柏")
        no_overflow()
        group_id, lead_id, private_id, social_id = [
            channel(x).input_value() for x in (group, lead, "林舟", social)
        ]
        require(len({group_id, lead_id, private_id, social_id}) == 4, "Different chats shared one ID")
        filters.locator("[name=priority]").fill(group + "，" + lead)
        filters.locator("[name=samples]").check()
        submit("#channelFilters", "channels")
        expect(choices.first).to_contain_text(group)
        expect(choices.nth(1)).to_contain_text(lead)
        expect(choices.nth(1)).to_contain_text("代号松柏")
        expect(page.locator("#view")).not_to_contain_text("13800001234")
        channel(group).check()
        channel(social).check()
        chosen.locator(f'[data-a="removeChannel"][data-id="{social_id}"]').click()
        expect(channel(social)).not_to_be_checked()
        filters.locator("[name=query]").fill(lead_id)
        filters.locator("[name=kind]").select_option("private")
        submit("#channelFilters", "channels")
        expect(choices).to_have_count(1)
        expect(choices.first).to_contain_text(lead)
        channel(lead).check()
        expect(chosen).to_contain_text("已选 2 个会话")
        require(call("conversations")["isError"], "On-device selection granted access")
        choose_mode("catalog", [group_id, lead_id])
        expect(grant.locator("[name=catalog_kind]")).to_have_value("")
        expect(grant.locator("[name=samples]")).not_to_be_checked()
        blind = preview()
        absent(blind, group, lead, "代号松柏", "已经核对清单", "林舟", social)
        require(
            "未提供名称" in blind and group_id in blind and lead_id in blind,
            "Expected anonymous preview",
        )
        require(call("conversations")["isError"], "Preview activated model access")
        prompt = consent("catalog", 2)
        require("yeartrace_conversations" in prompt, "Wrong catalog guidance")
        directory = call("conversations", limit=1)["structuredContent"]
        require(directory["total"] == 2 and directory["remaining"] == 1, "Directory budget")
        second = call("conversations", limit=1, offset=1)["structuredContent"]
        rows = directory["results"] + second["results"]
        require([row["code"] for row in rows] == [group_id, lead_id], "Unexpected directory order")
        require(
            all("name" not in item and "sample" not in item for item in rows), "Optional field leaked"
        )
        absent(rows, group, lead, social, "林舟", "转发评审结果", "代号松柏", "已经核对清单")
        require(call("search")["isError"], "Directory access allowed searching evidence")
        require(call("confirmed")["isError"], "Directory access allowed reading confirmed facts")

        # The local checkbox above does not constitute consent to sharing samples.
        nav("channels")
        expect(chosen).to_contain_text("已选 2 个会话")
        choose_mode("catalog", [group_id, lead_id])
        grant.locator("[name=names]").check()
        grant.locator("[name=samples]").check()
        grant.locator("[name=mask]").fill(lead + "\n代号松柏")
        masked = preview()
        require(
            group in masked and "[已隐藏]" in masked and "的汇报" in masked, "Missing masked sample"
        )
        absent(masked, lead, "代号松柏", "13800001234", "转发评审结果", "仅限亲友")
        prior = call("conversations")["structuredContent"]["results"]
        require(prior == rows, "Preview replaced previous consent")
        consent("catalog", 2)
        sampled = call("conversations", kind="private")["structuredContent"]["results"]
        require(len(sampled) == 1 and sampled[0]["code"] == lead_id, "Wrong private chat")
        require(
            sampled[0]["name"] == "[已隐藏]" and "的汇报" in sampled[0]["sample"], "Wrong redaction"
        )
        absent(sampled, lead, "代号松柏", "13800001234", "转发评审结果", "仅限亲友")

        # Narrow from two directory rows to exactly one group. Even the supervisor
        # explicitly listed above is excluded from the new evidence grant.
        nav("channels")
        chosen.locator(f'[data-a="removeChannel"][data-id="{lead_id}"]').click()
        expect(chosen).to_contain_text("已选 1 个会话")
        choose_mode("evidence", [group_id])
        grant.locator("[name=month]").select_option("3")
        prompt = consent("evidence", 2)
        require(group_id in prompt and "yeartrace_search" in prompt, "Missing scoped instructions")
        require(call("conversations")["isError"], "Old catalog survived grant replacement")
        selected = call("search", conversation=group_id)["structuredContent"]
        require(selected["total"] == 2 and "已经核对清单" in str(selected), "Wrong selected evidence")
        require(
            call("search")["structuredContent"]["results"] == selected["results"],
            "Default query expanded scope",
        )
        absent(selected, lead, "林舟", social, "代号松柏", "转发评审结果", "仅限亲友")
        for hidden in (lead_id, private_id, social_id):
            require(
                call("search", conversation=hidden)["isError"], "Explicit out-of-scope query accepted"
            )

        # No confirmed facts exist. The browser blocks an unchecked submit,
        # and a preview is read-only even if the checkbox has been selected.
        expect(grant.locator("#scope")).to_have_value("confirmed")
        ack = grant.locator("[name=ack]")
        expect(ack).not_to_be_checked()
        grant.locator("button[type=submit]").click()
        require(ack.evaluate("el => el.validity.valueMissing"), "Missing consent was accepted")
        require(not call("search")["isError"], "Incomplete form revoked access")
        ack.check()
        require("当前范围共 0 条" in preview(), "Expected an empty confirmation preview")
        require(not call("search")["isError"], "Preview changed access")
        failed = submit("#grant", "grant", status=400)
        require("已撤销原授权" in failed["error"], "Missing replacement warning")
        expect(page.locator("#toast")).to_contain_text("已撤销原授权")
        expect(page.locator("#agentPrompt")).not_to_be_attached()
        expect(page.locator('[data-a="revoke"]')).not_to_be_attached()
        expect(ack).not_to_be_checked()
        require(call("search")["isError"], "Failed replacement left prior evidence visible")
        require(call("confirmed")["isError"], "Failed replacement granted new access")

        # Restore a valid grant before exercising the explicit revoke action.
        nav("channels")
        expect(chosen).to_contain_text("已选 1 个会话")
        choose_mode("evidence", [group_id])
        consent("evidence", 2)
        require(not call("search")["isError"], "Valid replacement cannot be restored")
        with page.expect_response(origin + "/api/revoke") as revoked:
            page.locator('[data-a="revoke"]').click()
        require(revoked.value.status == 200, "Revoke failed")
        expect(page.locator("#agentPrompt")).not_to_be_attached()
        require(call("search")["isError"] and call("conversations")["isError"], "Revoke not enforced")
    print(f"Chat triage, directory consent and scoped evidence passed at {width}px.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chromium", default=shutil.which("chromium") or shutil.which("google-chrome"))
    parser.add_argument("--width", type=int, default=1366)
    args = parser.parse_args()
    run(args.chromium, args.width)
