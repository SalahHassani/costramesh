"""Chat, Work and Review in a real browser, with a keyboard and at the width of a phone."""

import os

from playwright.sync_api import expect, sync_playwright

URL = os.getenv("MESH_URL", "http://127.0.0.1:8787")

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH") or None)
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(URL)
    page.fill("#who", "Ada")
    page.click("#create")
    expect(page.locator("#tabchat")).to_have_attribute("aria-selected", "true")
    expect(page.locator("#body")).to_be_visible()
    expect(page.locator("#title")).to_be_hidden()
    expect(page.locator("#openOffice")).to_be_hidden()

    page.locator("#tabchat").focus()
    page.keyboard.press("ArrowRight")
    expect(page.locator("#tabwork")).to_be_focused()
    expect(page.locator("#title")).to_be_visible()
    expect(page.locator("#body")).to_be_hidden()

    page.fill("#title", "Write the notice")
    page.click("#newTask button")
    board = page.locator("#board")
    board.get_by_role("button", name="Claim").click()
    board.get_by_role("button", name="Submit").click()
    page.fill("#detail", "Saturday at nine.")
    page.click("#confirmAction")
    expect(page.locator("#reviewCount")).to_have_text("1")

    page.click("#tabreview")
    waiting = page.locator("#waiting")
    expect(waiting).to_contain_text("Write the notice")
    waiting.get_by_role("button", name="Approve").click()
    expect(page.locator("#reviewCount")).to_be_hidden()
    expect(waiting).to_contain_text("Nothing is waiting")

    page.click("#advancedButton")
    expect(page.locator("#openOffice")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#openOffice")).to_be_hidden()

    page.set_viewport_size({"width": 375, "height": 720})
    for tab, seen in (
        ("#tabchat", "#body"),
        ("#tabwork", "#title"),
        ("#tabreview", "#waiting"),
    ):
        page.click(tab)
        expect(page.locator(seen)).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), tab
    assert not errors, errors
    browser.close()
    print("places: ok")
