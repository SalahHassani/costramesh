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
    a.eval_on_selector("#moreOptions", "box => box.open = true")
    a.select_option("#security", "open")
    b.eval_on_selector("#moreOptions", "box => box.open = true")
    b.select_option("#security", "open")
    a.click("#create")
    a.wait_for_selector("#send:enabled")
    a.click("#copy")
    a.get_by_text("Copied").wait_for()
    b.fill("#invite", a.evaluate("navigator.clipboard.readText()"))
    b.select_option("#role", "worker")
    b.press("#invite", "Enter")
    b.fill("#body", "Hello @Ada")
    b.click("#send")
    a.get_by_text("Hello @Ada").wait_for()
    a.click("#tabwork")
    b.click("#tabwork")
    a.fill("#title", "Draft the announcement")
    a.click("#newTask button")
    b.get_by_role("button", name="Claim").click()
    b.get_by_role("button", name="Update progress").click()
    b.fill("#percent", "40")
    b.fill("#detail", "Outline complete")
    b.click("#confirmAction")
    a.get_by_text("40% · Outline complete").wait_for()
    assert a.get_by_role("progressbar").get_attribute("value") == "40"
    b.get_by_role("button", name="Submit").click()
    b.fill("#detail", "Release draft ready")
    b.click("#confirmAction")
    a.locator("#board").get_by_text("Result · Release draft ready").wait_for()
    a.get_by_role("button", name="Request changes").click()
    a.fill("#detail", "Add date")
    a.click("#confirmAction")
    b.get_by_text("Add date").wait_for()
    b.get_by_role("button", name="Submit").click()
    b.fill("#detail", "Release on Friday")
    b.click("#confirmAction")
    a.get_by_role("button", name="Approve").click()
    b.get_by_text("Done · 1").wait_for()
    a.click("#tabchat")
    a.locator("#people").get_by_text("Bob").click()
    a.locator("#person").get_by_text("Human · worker").wait_for()
    a.click("#profile button")
    a.click("#tabwork")

    def upload(page, selector, data):
        with page.expect_file_chooser() as picker:
            page.click(selector)
        picker.value.set_files(
            {"name": "brief.txt", "mimeType": "text/plain", "buffer": data}
        )

    upload(a, "#upload", b"draft")
    b.get_by_text("brief.txt · v1").click()
    upload(b, "#files button:has-text('New version')", b"final")
    a.get_by_text("brief.txt · v2").click()
    for version, content in [(1, b"draft"), (2, b"final")]:
        with a.expect_download() as save:
            a.get_by_text(f"Download v{version}").click()
        assert save.value.path().read_bytes() == content
    a.get_by_text("Memory", exact=True).click()
    a.select_option("#kind", "fact")
    a.fill("#note", "Release on Friday")
    a.fill("#source", "Approved task")
    with a.expect_response(lambda response: response.url == url + "/memory") as saved:
        a.click("#memoryForm button")
    assert saved.value.ok, saved.value.status
    b.get_by_text("Memory", exact=True).click()
    b.locator("#notes").get_by_role("button", name="Approve fact").click(timeout=15000)
    a.get_by_text("Approved by Bob", exact=False).wait_for()
    a.click("#planner summary")
    a.fill("#goal", "Publish release notes")
    a.click("#planButton")
    b.locator("#board").get_by_text(
        "Build · Publish release notes", exact=True
    ).wait_for()
    assert b.get_by_role("button", name="Accept").count() == 3
    a.click("#advancedButton")
    a.locator("#advanced").get_by_text("Activity", exact=True).click()
    a.locator("#activity").get_by_text("Created a plan").wait_for()
    a.on("dialog", lambda d: d.accept())
    a.click("#plugins summary")
    card = a.locator("#catalog .card").filter(has_text="WebAssembly tools")
    card.get_by_text("Install", exact=True).click()
    card.get_by_text("Remove", exact=True).wait_for()
    b.click("#advancedButton")
    b.click("#plugins summary")
    b.locator("#catalog .card").filter(has_text="WebAssembly tools").get_by_text(
        "v1 · Installed"
    ).wait_for()
    assert b.locator("#catalog").get_by_text("Remove", exact=True).count() == 0
    card.get_by_text("Remove", exact=True).click()
    card.get_by_text("Install", exact=True).wait_for()
    if os.getenv("SCREENSHOT"):
        a.screenshot(path="/tmp/m1-room.png")
    for page in [a, b]:
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    a.keyboard.press("Escape")
    a.click("#advancedButton")
    a.click("#roomSettings")
    a.click('[data-action="close"]')
    b.wait_for_selector("#home")
    browser.close()
    print("Browser exchange passed")
