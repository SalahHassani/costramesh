"""From the front page to an accepted result: a goal, a name and no model (M121)."""

import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

URL = os.getenv("MESH_URL", "http://127.0.0.1:8787")
SHOTS = os.getenv("MESH_SHOTS")


def run(browser, width):
    page = browser.new_page(viewport={"width": width, "height": 844})
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(URL)
    clicks = 0

    def click(target):
        nonlocal clicks
        clicks += 1
        target.click()

    def shot(name):
        if SHOTS:
            page.screenshot(path=Path(SHOTS) / f"{name}-{width}.png")

    def fits():
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    expect(page.locator("#security")).to_be_hidden()
    page.fill("#mission", "Fix the order total of our shop")
    page.fill("#who", "Ada")
    page.set_input_files(
        "#goalFiles",
        files=[{"name": "notes.md", "mimeType": "text/markdown", "buffer": b"# 10 %"}],
    )
    shot("start")
    fits()
    click(page.locator("#create"))
    title = "Fix the order total of our shop"
    expect(page.locator("#sandboxTitle")).to_have_text(title)
    expect(page).to_have_title(title + " · CostraMesh")
    expect(page.locator("#startAgent")).to_be_visible()
    expect(page.locator("#files")).to_contain_text("notes.md")
    shot("start-chat")
    fits()
    # A chat assistant gets an address and a key, and that key opens /mcp.
    page.click("#startAssistant")
    page.click("#connectGo")
    expect(page.locator("#connectByAddress")).to_be_visible()
    key = page.locator("#mcpKey").inner_text()
    reply = page.request.post(
        page.locator("#mcpAddress").inner_text(),
        data={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        headers={
            "Authorization": "Bearer " + key,
            "Accept": "application/json, text/event-stream",
        },
    )
    assert reply.status == 200, reply.text()
    shot("assistant")
    fits()
    page.click("#exitConnect")
    click(page.locator("#startExample"))
    content = page.locator("#officeContent")
    for step in (
        "Start the example",
        "Accept: Fix the order total",
        "Accept: Check the fix independently",
        "Accept the mission",
    ):
        click(content.get_by_role("button", name=step, exact=True))
    expect(content.get_by_text("Done. You accepted")).to_be_visible()
    assert clicks <= 6, clicks
    # The name stays, and the device lists the sandbox under it.
    page.reload()
    expect(page.locator("#sandboxTitle")).to_have_text(title)
    page.click("#leave")
    expect(page.locator("#recentSandbox")).to_contain_text(title)
    assert not errors, errors
    page.close()


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        run(browser, 1280)
        run(browser, 390)
        browser.close()
    print("start: ok")


if __name__ == "__main__":
    main()
