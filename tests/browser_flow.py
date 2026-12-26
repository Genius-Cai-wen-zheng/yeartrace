"""Headless browser acceptance check with a fresh local library and synthetic data.

Install Playwright in a test environment, then run python tests/browser_flow.py.
Use --chromium PATH to select a system Chromium or install Playwright's Chromium.
No real applications, personal library or model services are contacted.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import threading
from contextlib import ExitStack, contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
YEAR = 2025


def require(condition: object, message: str) -> None:
    if not condition:
        raise AssertionError(message)


@contextmanager
def local_site(chromium: str | None, width: int):
    """Independent loopback service and ephemeral Chromium profile for each test."""
    from playwright.sync_api import expect, sync_playwright

    sys.path.insert(0, str(ROOT))
    from yeartrace import jobs, web

    with ExitStack() as resources:
        temporary = Path(resources.enter_context(tempfile.TemporaryDirectory(prefix="yeartrace-")))
        home = temporary / "独立资料库"
        resources.enter_context(jobs.worker_lock(home))
        server = web.create_server(home, 0)
        resources.callback(server.server_close)
        server.worker.start()
        resources.callback(server.worker.close)
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        resources.callback(thread.join, 5)
        resources.callback(server.shutdown)
        origin = "http://" + server.host
        requests = []
        errors = []

        def local_only(route):
            if route.request.url.startswith((origin + "/", "blob:" + origin + "/")):
                route.continue_()
            else:
                requests.append(route.request.resource_type)
                route.abort()

        pw = resources.enter_context(sync_playwright())
        browser = pw.chromium.launch(
            executable_path=None if chromium == "bundled" else chromium,
            headless=True,
            args=[
                "--disable-background-networking",
                "--disable-component-update",
                "--disable-sync",
                "--no-proxy-server",
                "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
            ],
        )
        resources.callback(browser.close)
        context = browser.new_context(
            accept_downloads=True,
            service_workers="block",
            viewport={"width": width, "height": 860},
            locale="zh-CN",
        )
        resources.callback(context.close)
        context.route("**/*", local_only)
        page = context.new_page()
        page.set_default_timeout(12_000)
        page.on("pageerror", lambda error: errors.append(error.name))
        page.goto(origin + "/#" + server.token)
        expect(page.locator("#year")).to_be_visible()
        require("#" not in page.url, "Private browser fragment still visible")

        def nav(name):
            page.locator(f'#nav button[data-id="{name}"]').click()

        def submit(selector, endpoint, status=200):
            with page.expect_response(origin + "/api/" + endpoint) as response:
                page.locator(f"{selector} button[type=submit]").click()
            require(response.value.status == status, f"{endpoint} failed, HTTP {response.value.status}")
            return response.value.json()

        yield page, home, origin, nav, submit
        require(not requests, f"Unexpected external browser requests: {requests}")
        require(not errors, f"Page errors: {errors}")


def run(chromium: str | None, width: int, capture: Path | None) -> None:
    from playwright.sync_api import expect

    with local_site(chromium, width) as (page, home, origin, nav, submit):
        from yeartrace import bridge, mcp

        session = mcp.Session(home)

        def call(tool, **arguments):
            response = session.handle(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "yeartrace_" + tool,
                        "arguments": arguments,
                        "_meta": {
                            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                            "io.modelcontextprotocol/clientCapabilities": {},
                        },
                    },
                }
            )
            return response["result"]

        require(not call("status")["structuredContent"]["demo"], "Expected a new, non-demo library")
        require(call("search", year=YEAR)["isError"], "Unexpected disclosure before authorization")

        def capture_page(name):
            if capture:
                capture.mkdir(parents=True, exist_ok=True)
                expect(page.locator("#toast")).to_be_empty(timeout=6_000)
                page.screenshot(path=capture / f"{name}-{width}.png", full_page=True)

        # Import through the real form and worker. Nothing is inserted into SQLite by the test.
        nav("import")
        form = page.locator("#import")
        form.locator('[name="path"]').fill(str(ROOT / "examples" / "messages.jsonl"))
        form.locator('[name="start"]').fill("2025-01-01")
        form.locator('[name="end"]').fill("2025-12-31")
        expect(form.locator('[name="authorized"]')).not_to_be_checked()
        form.locator('[name="authorized"]').check()
        submit("#import", "enqueue")
        expect(page.locator(".job").first).to_contain_text("已结束", timeout=25_000)
        nav("evidence")
        expect(page.locator("#view .listItem")).to_have_count(4)
        require(call("search", year=YEAR)["isError"], "Local indexing must not imply model consent")

        # Narrow the user grant to two group messages. The private chat stays local.
        nav("privacy")
        grant = page.locator("#grant")
        expect(grant.locator('[name="ack"]')).not_to_be_checked()
        grant.locator('[name="scope"]').select_option("evidence")
        grant.locator('[name="month"]').select_option("3")
        grant.locator('[name="chat"]').select_option("春季发布组")
        grant.locator('[name="mask"]').fill("春季交付清单")
        grant.locator('[name="budget"]').fill("2")
        grant.locator('[name="ack"]').check()
        submit("#grant", "grant")
        expect(page.locator('[data-a="revoke"]')).to_be_visible()
        evidence = call("search", year=YEAR, month=3, kind="chat", limit=2)["structuredContent"]
        require(evidence["total"] == 2 and evidence["remaining"] == 0, "Scope or budget mismatch")
        for hidden in ("春季交付清单", "林舟", "春季发布组", "转发评审结果", "messages.jsonl"):
            require(hidden not in str(evidence), "A masked field escaped the authorized view")
        proof_ids = [item["id"] for item in evidence["results"]]
        links = evidence["results"][0]["links"]
        require(
            any(item["id"] == proof_ids[1] and "引用目标" in item["reasons"] for item in links),
            "In-scope reply link did not reference the original message",
        )
        require(call("confirmed", year=YEAR)["isError"], "Evidence grant allowed confirmed facts")

        # A model can only propose. Local forms and user actions perform the edit and confirmation.
        proposal = bridge.propose(
            home,
            date="2025-03-18",
            title="核对发布范围",
            evidence=proof_ids,
            project="春季发布",
            detail="有两个项目待确认",
            category="进展",
        )
        require(proposal["uncertainty"] == "待确认", "The proposal was not created as a draft")
        nav("review")
        card = page.locator("article.event").first
        expect(card).to_contain_text("核对发布范围")
        card.locator('[data-a="proofs"]').click()
        expect(page.locator('#modal [data-a="detail"]')).to_have_count(2)
        page.locator('#modal [data-a="detail"]').first.click()
        expect(page.locator("#modal")).to_contain_text("春季发布组")
        page.locator('#modal [data-a="close"]').click()
        card.locator('[data-a="edit"]').click()
        fact = page.locator("#fact")
        title = "完成首轮范围核对 <春季发布>"
        fact.locator('[name="title"]').fill(title)
        fact.locator('[name="outcome"]').fill("整理出两个待确认项目")
        fact.locator('[name="people"]').fill("林舟")
        # Verify ordinary dialog submission before the separate confirmation action.
        submit("#fact", "save")
        expect(page.locator("#modal")).not_to_be_visible()
        expect(card.locator("h3")).to_have_text(title)
        expect(card).to_contain_text("待确认")
        page.once("dialog", lambda dialog: dialog.accept())
        with page.expect_response(origin + "/api/save") as confirmed:
            card.locator('[data-a="confirm"]').click()
        require(confirmed.value.status == 200, "User confirmation failed")
        expect(card).to_contain_text("已确认")
        capture_page("confirmed")
        page.locator('.projectRow[data-id="春季发布"]').click()
        expect(page.locator("#header h1")).to_have_text("项目进展")
        expect(page.locator("#selectedProject")).to_have_value("春季发布")
        progress = page.locator("#view section.card").filter(has_text="最近确认的进展")
        expect(progress).to_contain_text(title)
        expect(progress).to_contain_text("林舟")
        expect(page.locator("#view")).to_contain_text("关键里程碑与交付")
        expect(page.locator("#view")).to_contain_text("待核问题")
        capture_page("project")
        nav("review")
        expect(card.locator("h3")).to_have_text(title)

        # Verify the actual browser download and local proof references.
        with page.expect_download() as result:
            page.locator('#header [data-a="export"]').click()
        exported = json.loads(result.value.path().read_text("utf-8"))
        require(exported["year"] == YEAR and len(exported["facts"]) == 1, "Unexpected export scope")
        row = exported["facts"][0]
        require(row["title"] == title and row["uncertainty"] == "已确认", "The edit was not exported")
        require({r["id"] for r in row["proofs"]} == set(proof_ids), "Export lost proof IDs")
        require(call("confirmed", year=YEAR)["isError"], "Local confirmation broadened model access")

        nav("privacy")
        expect(grant.locator('[name="scope"]')).to_have_value("confirmed")
        grant.locator('[name="ack"]').check()
        submit("#grant", "grant")
        approved = call("confirmed", year=YEAR)["structuredContent"]
        require(approved["total"] == 1, "Wrong number of confirmed facts")
        require(approved["results"][0]["title"] == title, "Confirmed result differs from user edit")
        require("林舟" not in str(approved), "Names were not authorized")
        require(call("search", year=YEAR)["isError"], "Replacing a grant retained old evidence scope")
        with page.expect_response(origin + "/api/revoke") as revoked:
            page.locator('[data-a="revoke"]').click()
        require(revoked.value.status == 200, "Revocation failed")
        expect(page.locator('[data-a="revoke"]')).not_to_be_visible()
        require(call("confirmed", year=YEAR)["isError"], "Open session ignored user revocation")
        require(not call("status")["structuredContent"]["authorized"], "Grant still active")
    print(f"YearTrace browser flow passed at {width}px with {len(proof_ids)} synthetic proofs.")


def main():
    parser = argparse.ArgumentParser(
        description="Run an isolated YearTrace Playwright acceptance test."
    )
    parser.add_argument("--chromium", default=shutil.which("chromium") or shutil.which("google-chrome"))
    parser.add_argument("--width", type=int, default=1366)
    parser.add_argument(
        "--capture", type=Path, help="Optional screenshot directory, synthetic data only"
    )
    args = parser.parse_args()
    run(args.chromium, args.width, args.capture)


if __name__ == "__main__":
    main()
