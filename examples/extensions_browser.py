"""Install an extension, use its command with two assistants, upgrade and remove (M124)."""

import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from examples.team_browser import URL, assistant

SHOTS = os.getenv("MESH_SHOTS")
FILE = Path(__file__).parent / "extensions" / "build-and-check.json"


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("dialog", lambda dialog: dialog.accept())
        page.goto(URL)
        page.fill("#who", "Sam")
        page.click("#create")
        claude, cursor = assistant(page, "claude"), assistant(page, "cursor")
        page.click("#advancedButton")
        page.click("#extensions summary")
        page.set_input_files("#extensionFile", str(FILE))
        page.click("#previewExtension")
        shown = page.locator("#extensionShown")
        expect(shown).to_contain_text("Command /build")
        if SHOTS:
            page.screenshot(path=Path(SHOTS) / "extension.png")
        page.get_by_role("button", name="Install exactly this").click()
        installed = page.locator("#installedExtensions")
        expect(installed).to_contain_text("Build and check · version 1.0")
        page.keyboard.press("Escape")
        # The command fills the box and sends nothing; the person sends it.
        page.fill("#body", "/build a notice")
        page.press("#body", "Enter")
        expect(page.locator("#body")).to_have_value(
            "Please build this, and have someone else check it: a notice"
        )
        expect(page.locator("#feed article")).to_have_count(0)
        page.press("#body", "Enter")
        expect(page.locator("#feed")).to_contain_text("have someone else check it")
        claude("post_message", text="I build it.", even_if_unread=True)
        cursor("post_message", text="I check it.", even_if_unread=True)
        expect(page.locator("#feed")).to_contain_text("I check it.")
        page.click("#advancedButton")
        if page.locator("#extensions").get_attribute("open") is None:
            page.click("#extensions summary")
        page.fill("#extensionText", FILE.read_text().replace('"1.0"', '"1.1"'))
        page.click("#previewExtension")
        expect(shown).to_contain_text("Replaces version 1.0")
        page.get_by_role("button", name="Install exactly this").click()
        expect(installed).to_contain_text("version 1.1")
        installed.get_by_role("button", name="Remove").click()
        expect(installed).not_to_contain_text("Build and check")
        assert not errors, errors
        browser.close()
    print("extensions: ok")


if __name__ == "__main__":
    main()
