"""Browser acceptance check for the primary mission and live activity."""

import os

from playwright.sync_api import expect, sync_playwright


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page(
            viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
        )
        page.goto("http://127.0.0.1:8787/")
        page.locator("#who").fill("WorkspaceOwner")
        page.eval_on_selector("#moreOptions", "box => box.open = true")
        page.locator("#security").select_option("key")
        page.locator("#create").click()
        page.click("#advancedButton")
        page.locator("#openMissionWorkspace").click()
        desk = page.locator("#missionWorkspace")
        desk.get_by_label("Objective", exact=True).fill("Prepare a release brief")
        desk.get_by_label("Output language", exact=True).fill("de")
        desk.get_by_role("button", name="Save objective").click()
        expect(desk.get_by_label("Objective", exact=True)).to_have_value(
            "Prepare a release brief"
        )
        desk.get_by_role("button", name="Tasks", exact=True).click()
        desk.get_by_text("New task", exact=True).click()
        desk.get_by_label("Task key", exact=True).fill("brief")
        desk.get_by_label("Task title", exact=True).fill("Draft brief")
        desk.get_by_label("Task instructions", exact=True).fill(
            "Summarize the milestone."
        )
        desk.get_by_label("Completion criteria", exact=True).fill(
            "Include the release date."
        )
        desk.get_by_role("button", name="Add task").click()
        desk.get_by_role("button", name="Claim brief").click()
        desk.get_by_label("Result or blocker").fill("The brief is ready.")
        desk.get_by_role("button", name="Complete brief").click()
        expect(desk.get_by_text("The brief is ready.", exact=True)).to_be_visible()
        desk.get_by_role("button", name="Activity").click()
        expect(desk.get_by_text("Completed a task", exact=True)).to_be_visible()
        desk.get_by_role("button", name="Usage").click()
        expect(desk.get_by_text("Charged tokens", exact=True)).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()
    print("Mobile mission setup, task review, activity and usage passed")


if __name__ == "__main__":
    main()
