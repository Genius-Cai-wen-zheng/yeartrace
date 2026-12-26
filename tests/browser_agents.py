"""Check the client wizard using only temporary synthetic profiles and local MCP."""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from browser_flow import ROOT, local_site, require


def run(chromium: str | None, width: int) -> None:
    from playwright.sync_api import expect

    sys.path.insert(0, str(ROOT))
    from yeartrace import agents, bridge, mcp, onboarding, web

    dispatch = web.dispatch

    def desktop_view(server, route, params):
        value = dispatch(server, route, params)
        return value | {"windows": True} if route == "overview" else value

    with tempfile.TemporaryDirectory(prefix="yeartrace-agent-") as tmp:
        profile = Path(tmp).resolve() / "合成账户 & 本机演练"
        local = profile / "AppData/Local"
        local.mkdir(parents=True)
        with (
            patch.object(onboarding, "_local_root", return_value=local),
            patch.object(web, "dispatch", side_effect=desktop_view),
            local_site(chromium, width) as (page, home, origin, nav, _submit),
        ):
            nav("privacy")
            expect(page.locator("#grant")).to_be_visible()
            modal = page.locator("#modal")
            panel = modal.locator("#agentState")
            picker = modal.locator("#agentClient")
            ack = modal.locator("[name=workspaceAck]")
            install = modal.locator('[data-a="workspaceInstall"]')
            check = modal.locator('[data-a="workspaceCheck"]')
            remove = modal.locator('[data-a="workspaceRemove"]')

            # The ordinary trial status endpoint must neither request an
            # activation ID nor create a credential or order.
            license_button = page.locator('[data-a="licenseStatus"]')
            expect(license_button).to_have_text("版本与订阅")
            with page.expect_response(origin + "/api/license") as receipt:
                license_button.click()
            require(
                receipt.value.request.post_data_json == {"action": "status"},
                "Unexpected license action",
            )
            require(receipt.value.json()["paid"] is False, "Source build is expected to be a trial")
            expect(modal).to_contain_text("版本与订阅")
            expect(modal).to_contain_text("无需激活")
            expect(modal.locator('#licenseForm,[data-a="licenseRequest"]')).to_have_count(0)
            modal.locator('[data-a="close"]').click()
            require(not (home / "licensing").exists(), "Status created a local receipt")

            def action(name, client, perform):
                with page.expect_response(origin + "/api/agent", timeout=55000) as response:
                    perform()
                request = response.value.request.post_data_json
                require(
                    request == {"action": name, "client": client, "ack": name in ("install", "remove")},
                    "Unexpected permission, path or client request",
                )
                require(response.value.status == 200, f"{name} failed for {client}")
                payload = response.value.json()
                expect(picker).to_have_value(client)
                expect(panel).to_contain_text("本人资料库")
                work = local / f"YearTrace-{client}-Local"
                expect(panel.locator("#workspacePath")).to_have_text(str(work))
                require(payload["workspace"] == str(work), "Workspace escaped the test profile")
                require(modal.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), "Dialog overflow")
                require(not bridge.status(home)["authorized"], "Client setup granted evidence access")
                return payload

            def choose(client):
                return action("select", client, lambda: picker.select_option(client))

            initial = action("select", "workbuddy", page.locator('[data-a="agentWizard"]').click)
            require(initial["status"] == "available", "Unexpected preexisting WorkBuddy project")
            expect(picker.locator("option")).to_have_count(4)
            expect(ack).not_to_be_checked()
            install.click()
            expect(modal.locator("#dialogerror")).to_contain_text("请先核对")
            require(not list(local.iterdir()), "Unacknowledged install made changes")
            ack.check()
            choose("codex")
            expect(ack).not_to_be_checked()
            require(not list(local.iterdir()), "Client selection wrote files")
            for client in ("codex", "claude", "kimi", "workbuddy"):
                if client != "codex":
                    require(choose(client)["status"] == "available", "Wrong workspace selection")
                expect(ack).not_to_be_checked()
                ack.check()
                installed = action("install", client, install.click)
                work = Path(installed["workspace"])
                require(installed["status"] == "installed", "Install did not complete")
                files = [work / name for name in agents.TARGETS[client]]
                require(all(p.is_file() for p in files), "Missing MCP configuration or Skill")
                expect(ack).not_to_be_checked()
                state = action("check", client, check.click)
                require(
                    state["status"] == "verified" and set(state["tools"]) == set(mcp._SCHEMAS),
                    "Missing required MCP tools",
                )
                expect(modal).to_contain_text("yeartrace_conversations")
                expect(modal).to_contain_text("本机自检通过")
                expect(ack).not_to_be_checked()
                remove.click()
                expect(modal.locator("#dialogerror")).to_contain_text("请先核对")
                require(all(p.is_file() for p in files), "Unconfirmed removal")
                draft = work / "本人的草稿.md"
                draft.write_text("保留内容", "utf-8")
                ack.check()
                removed = action("remove", client, remove.click)
                require(removed["status"] == "removed", "Workspace removal failed")
                require(not any(p.exists() for p in files), "Workspace artifacts remained")
                require(draft.read_text("utf-8") == "保留内容", "Personal draft lost")
                expect(ack).not_to_be_checked()
            conflict = choose("codex")
            require(
                not conflict["ok"] and conflict["status"] == "conflict", "Occupied folder not detected"
            )
            expect(install).to_have_count(0)
            expect(remove).to_have_count(0)
            expect(ack).to_have_count(0)
            expect(modal).not_to_contain_text("保留内容")
            modal.locator('[data-a="close"]').click()
            for dotdir in (".workbuddy", ".kimi-code", ".codex", ".claude", ".agents"):
                require(not (profile / dotdir).exists(), "Global client data was created")
            expect(page.locator('#grant [name="ack"]')).not_to_be_checked()
    print(f"Agent wizard, isolated MCP, safe removal and trial status passed at {width}px.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chromium", default=shutil.which("chromium") or shutil.which("google-chrome"))
    parser.add_argument("--width", type=int, default=1366)
    args = parser.parse_args()
    run(args.chromium, args.width)
