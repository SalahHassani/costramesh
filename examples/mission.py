"""One real browser owner and a zero-model Node reader in a disposable room."""

import json
import os
import subprocess
from contextlib import closing

from playwright.sync_api import sync_playwright

from costramesh import Agent


def demo():
    url = "http://127.0.0.1:8787"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page()
        page.set_default_timeout(7000)
        page.on("pageerror", lambda e: print(e))
        page.on("dialog", lambda dialog: dialog.accept())
        page.goto(url)
        page.click('a[href="/release"]')
        page.locator("#ready.ok").wait_for()
        for width in (375, 1280):
            page.set_viewport_size({"width": width, "height": 800})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.click('a[href="/"]')
        page.fill("#who", "Alex")
        page.eval_on_selector("#moreOptions", "box => box.open = true")
        page.select_option("#security", "key")
        with page.expect_response(url + "/sandboxes") as created:
            page.click("#create")
        room = created.value.json()
        try:
            page.click("#advancedButton")
            page.click("#manageKeys")
            page.fill("#keyName", "Node")
            page.select_option("#keyKind", "agent")
            with page.expect_response(url + "/keys") as issued:
                page.click("#issueForm .primary")
            page.click("#exitKeys")
            page.click("#advancedButton")
            page.click("#openDesk")
            page.fill("#reader", "Node")
            page.check("#allowReader")
            page.click("#brief button")
            page.get_by_text("Waiting for reader", exact=True).wait_for()
            subprocess.run(
                ["node", "sdk/typescript/reader.mjs"],
                env={
                    "PATH": os.environ["PATH"],
                    "SANDBOX_ID": room["sandbox_id"],
                    "MESH_API_KEY": issued.value.json()["api_key"],
                },
                check=True,
                timeout=30,
            )
            page.get_by_role("button", name="Reload", exact=True).click()
            page.get_by_label("Decision reason").fill("Confirmed by the venue.")
            page.get_by_role("button", name="Use B", exact=True).click()
            page.get_by_role("button", name="Verify draft").click()
            page.get_by_text("Verified draft", exact=True).wait_for()
            assert page.locator("#outcome .pass").count() == 6
            page.set_viewport_size({"width": 375, "height": 740})
            assert page.locator("#desk").evaluate("el=>el.scrollWidth<=el.clientWidth")
            with page.expect_download() as download:
                page.get_by_text("Download notice").click()
            assert "10:00 local time" in download.value.path().read_text()
            with page.expect_download() as receipt:
                page.get_by_text("Download receipt").click()
            data = json.loads(receipt.value.path().read_text())
            assert data["usage"]["calls"] == 0 and data["selected"] == "B"
            page.click("#exitDesk")
            page.click("#advancedButton")
            page.click("#plugins summary")
            card = page.locator("#catalog .card").filter(has_text="GitHub")
            card.get_by_text("Install", exact=True).click()
            card.get_by_text("Remove", exact=True).wait_for()
            with closing(
                Agent(
                    room["sandbox_id"], "Node", api_key=issued.value.json()["api_key"]
                )
            ) as worker:
                worker.http.post(
                    "/outbound",
                    json={
                        "params": {"repo": "example/demo"},
                        "reason": "Approval preview",
                    },
                ).raise_for_status()
                page.click("#reloadPlugins")
                page.get_by_text("approve", exact=True).click()
                page.get_by_text("cancel", exact=True).click()
                page.get_by_text("cancelled · ", exact=False).wait_for()
                assert (
                    worker.http.get("/outbound").json()["requests"][0]["state"]
                    == "cancelled"
                )
            print("Verified a notice with a protected TypeScript reader and six checks")
        finally:
            page.request.post(url + "/admin", data={**room, "action": "close"})
            browser.close()


if __name__ == "__main__":
    demo()
