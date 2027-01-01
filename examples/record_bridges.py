"""Record a local human review of work performed via MCP and A2A."""

import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.async_api import async_playwright

from examples.bridges import FINAL, TASK, run


async def record(tmp):
    url = "http://127.0.0.1:8787"
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        context = await browser.new_context(
            viewport={"width": 1440, "height": 960},
            record_video_dir=tmp,
            record_video_size={"width": 1440, "height": 960},
        )
        page = await context.new_page()
        page.set_default_timeout(10000)
        await page.goto(url)
        await page.fill("#who", "Alex")
        await page.eval_on_selector("#moreOptions", "box => box.open = true")
        await page.select_option("#security", "open")
        await page.wait_for_timeout(800)
        async with page.expect_response(url + "/sandboxes") as created:
            await page.click("#create")
        room = await (await created.value).json()
        try:
            await page.wait_for_selector("#send:enabled")
            await page.click("#tabwork")
            await page.locator("#title").press_sequentially(TASK, delay=45)
            await page.click("#newTask button")
            await page.locator("#board").get_by_text(TASK).wait_for()
            await run(room["sandbox_id"], walkthrough=True)
            await page.get_by_text("notice.txt · v1").click()
            await page.wait_for_timeout(1000)
            async with page.expect_download() as downloaded:
                await page.get_by_text("Download v1").click()
            path = await (await downloaded.value).path()
            assert path and path.read_text() == FINAL
            await page.wait_for_timeout(1500)
            await page.get_by_role("button", name="Approve", exact=True).click()
            await page.get_by_text("Done · 1").wait_for()
            await page.wait_for_timeout(2200)
            video = page.video
            assert video
            await page.close()
            await video.save_as(Path("docs/m2-demo.webm"))
        finally:
            response = await context.request.post(
                url + "/admin", data={**room, "action": "close"}
            )
            await context.close()
            await browser.close()
            assert response.ok


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        asyncio.run(record(tmp))
