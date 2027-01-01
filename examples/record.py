"""Record the scripted collaboration walkthrough using the local UI."""

import os
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

from examples.team import GOAL, deliver, workers


def record():
    url = "http://127.0.0.1:8787"
    with TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        ctx = browser.new_context(
            viewport={"width": 1440, "height": 900},
            record_video_dir=tmp,
            record_video_size={"width": 1440, "height": 900},
        )
        page = ctx.new_page()
        page.set_default_timeout(10000)
        page.goto(url)
        page.fill("#who", "Alex")
        page.wait_for_timeout(900)
        page.eval_on_selector("#moreOptions", "box => box.open = true")
        page.select_option("#security", "open")
        page.click("#create")
        page.wait_for_selector("#send:enabled")
        room = page.evaluate("id")
        owner = page.evaluate("owner")
        try:
            with ExitStack() as stack:
                team = workers(stack, room)
                page.locator("#people").get_by_text("Cedar").wait_for()
                page.click("#tabwork")
                page.click("#planner summary")
                page.locator("#goal").press_sequentially(GOAL, delay=50)
                page.wait_for_timeout(900)
                page.click("#planButton")
                page.wait_for_timeout(1600)
                for i, agent in enumerate(team):
                    deliver(agent, i)
                    approve = page.get_by_role("button", name="Approve", exact=True)
                    approve.scroll_into_view_if_needed()
                    page.wait_for_timeout(2200)
                    approve.click()
                    page.get_by_text(f"Done · {i + 1}").wait_for()
                    page.wait_for_timeout(900)
                page.get_by_text("Done · 3").scroll_into_view_if_needed()
                page.locator("#files").get_by_text("welcome.md · v1").click()
                page.wait_for_timeout(2000)
                page.click("#tabchat")
                page.locator("#people").get_by_text("Brook").click()
                page.wait_for_timeout(2300)
                page.click("#profile button")
                page.wait_for_timeout(1700)
                video = page.video
                ctx.close()
                assert video
                video.save_as(Path("docs/m1-demo.webm"))
        finally:
            cleanup = pw.request.new_context()
            cleanup.post(
                url + "/admin",
                data={"sandbox_id": room, "owner": owner, "action": "close"},
            )
            cleanup.dispose()
            browser.close()


if __name__ == "__main__":
    record()
