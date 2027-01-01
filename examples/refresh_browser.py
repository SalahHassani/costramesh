"""Return to the same sandbox after a refresh, and find it again in a new tab."""

import os

from playwright.sync_api import expect, sync_playwright

URL = "http://127.0.0.1:8787/"


def create(page, name, security="key", persistent=True, remember=True):
    page.goto(URL)
    page.locator("#who").fill(name)
    page.eval_on_selector("#moreOptions", "box => box.open = true")
    page.locator("#security").select_option(security)
    if security == "key":
        page.locator("#persistent").set_checked(persistent)
        page.locator("#rememberAccess").set_checked(remember)
    page.locator("#create").click()
    expect(page.locator("#status")).to_contain_text(name)
    page.locator("#body").fill("Kept by " + name)
    page.locator("#send").click()
    expect(page.locator("#feed")).to_contain_text("Kept by " + name)


def same_room(page, name):
    expect(page.locator("#room")).to_be_visible()
    expect(page.locator("#status")).to_contain_text(name)
    expect(page.locator("#feed")).to_contain_text("Kept by " + name)


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        context = browser.new_context()
        page = context.new_page()
        create(page, "Keeper")
        page.reload()
        same_room(page, "Keeper")
        page.goto(URL)  # The same as pressing Enter in the address bar.
        same_room(page, "Keeper")
        page.click("#advancedButton")
        expect(page.locator("#manageKeys")).to_be_visible()
        page.keyboard.press("Escape")

        # A new tab starts at the landing page and lists the sandbox.
        tab = context.new_page()
        tab.goto(URL)
        expect(tab.locator("#home")).to_be_visible()
        expect(tab.locator("#recentSandbox option")).to_have_count(1)
        page.locator("#leave").click()
        expect(page.locator("#home")).to_be_visible()
        tab.locator("#resumeSandbox").click()
        same_room(tab, "Keeper")

        # Refused access keeps the saved entry, because it may hold the only owner token.
        tab.locator("#leave").click()
        tab.evaluate(
            """() => {
                const rooms = JSON.parse(localStorage.getItem('mesh-recent-rooms'))
                rooms[0].id = 'sbx_missing'
                localStorage.setItem('mesh-recent-rooms', JSON.stringify(rooms))
            }"""
        )
        tab.reload()
        tab.locator("#resumeSandbox").click()
        expect(tab.locator("#notice")).to_contain_text("Access unavailable")
        expect(tab.locator("#recentSandbox option")).to_have_count(1)

        for name, options in (
            ("Private", {"remember": False}),
            ("Preview", {"persistent": False}),
            ("Visitor", {"security": "open"}),
        ):
            other = browser.new_context()
            page = other.new_page()
            create(page, name, **options)
            page.reload()
            same_room(page, name)
            assert page.evaluate("localStorage.getItem('mesh-recent-rooms')") is None
            page.locator("#leave").click()
            expect(page.locator("#home")).to_be_visible()
            page.reload()
            expect(page.locator("#home")).to_be_visible()
        browser.close()
    print("Refresh, address bar, new tab, private and preview access passed")


if __name__ == "__main__":
    main()
