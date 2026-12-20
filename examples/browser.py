import os

from playwright.sync_api import sync_playwright

url = "http://127.0.0.1:8787"
with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
    a = browser.new_page()
    b = browser.new_page(viewport={"width": 375, "height": 700})
    a.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=url)
    for page, name in [(a, "Ada"), (b, "Bob")]:
        page.set_default_timeout(5000)
        page.goto(url)
        page.fill("#who", name)
    a.click("#create")
    a.wait_for_selector("#send:enabled")
    a.click("#copy")
    a.get_by_text("Copied").wait_for()
    b.fill("#invite", a.evaluate("navigator.clipboard.readText()"))
    b.click("#join")
    b.fill("#body", "Hello @Ada")
    b.click("#send")
    a.get_by_text("Hello @Ada").wait_for()
    a.on("dialog", lambda d: d.accept())
    a.click('[data-action="close"]')
    b.wait_for_selector("#home")
    browser.close()
    print("Browser exchange passed")
