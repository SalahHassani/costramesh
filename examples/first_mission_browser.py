"""A newcomer's path at phone width and by keyboard: try the example and accept it."""

import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

URL = os.getenv("MESH_URL", "http://127.0.0.1:8787")
SHOTS = os.getenv("MESH_SHOTS")


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page(viewport={"width": 390, "height": 844})
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(URL)
        page.locator("#who").fill("Owner")
        page.locator("#create").click()
        expect(page.locator("#status")).to_contain_text("Protected")
        page.click("#advancedButton")
        page.locator("#openOffice").click()
        content = page.locator("#officeContent")

        def press(name):
            content.get_by_role("button", name=name, exact=True).press("Enter")

        def shot(name):
            if SHOTS:
                page.screenshot(path=Path(SHOTS) / f"{name}.png", full_page=True)

        press("Try a bug fix")
        expect(content.get_by_text("Next: Start the example")).to_be_visible()
        shot("example-before")
        press("Start the example")
        # Coming back later shows the same next step.
        expect(content.get_by_text("Next: Accept: Fix the order total")).to_be_visible()
        page.reload()
        expect(page.locator("#status")).to_contain_text("Protected")
        page.click("#advancedButton")
        page.locator("#openOffice").click()
        press("Continue the example")
        press("Accept: Fix the order total")
        press("Accept: Check the fix independently")
        press("Accept the mission")
        expect(content.get_by_text("Done. You accepted")).to_be_visible()
        shot("example-done")
        with page.expect_download() as download:
            press("Download the reviewed package")
        assert download.value.suggested_filename == "costramesh-mission.zip"
        # The mission page offers it too, and lists the accepted files.
        page.locator("#virtualOffice").get_by_role("button", name="Menu").click()
        page.locator("#virtualOffice nav").get_by_role(
            "button", name="Missions", exact=True
        ).click()
        expect(
            content.get_by_role("button", name="Download package", exact=True)
        ).to_be_visible()
        # A receipt is previewed, published and then readable without signing in.
        press("Share a receipt")
        press("Show what will be public")
        preview = page.frame_locator("iframe.officePreview")
        expect(preview.get_by_role("heading", name="Signature")).to_be_visible()
        press("Publish this receipt")
        link = content.locator(".officeReceipt a")
        expect(link).to_be_visible()
        outsider = browser.new_context().new_page()
        outsider.goto(link.inner_text())
        expect(outsider.get_by_role("heading", name="Cost")).to_be_visible()
        press("Revoke")
        expect(content.locator(".officeReceipt")).to_contain_text("revoked")
        gone = outsider.reload()
        assert gone and gone.status == 404
        press("Open mission")
        content.get_by_role("tab", name="Files", exact=True).press("Enter")
        expect(content.get_by_role("button", name="Download example-")).to_have_count(3)
        assert not errors, errors
        browser.close()
    print("first mission: ok")


if __name__ == "__main__":
    main()
