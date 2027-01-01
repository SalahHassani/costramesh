"""A person follows a three-task job to the end from the Chat place (M128)."""

import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from examples.team_browser import assistant

URL = os.getenv("MESH_URL", "http://127.0.0.1:8787")
SHOTS = os.getenv("MESH_SHOTS")


def run(browser, width):
    page = browser.new_page(viewport={"width": width, "height": 844})
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(URL)
    page.fill("#mission", "Write the garden notice")
    page.fill("#who", "Sam")
    page.click("#create")
    claude = assistant(page, "claude")
    titles = ["Find the date", "Write the notice", "Check the notice"]
    claude("suggest_tasks", items=[{"title": t, "doer": "claude"} for t in titles])
    page.click("#tabreview")
    page.get_by_role("button", name="Add the ticked tasks").click()
    page.click("#tabchat")
    box = page.locator("#liveBox")
    expect(page.locator("#live")).to_be_visible()
    # The conversation has more room than the panel beside it.
    chat, panel = page.locator("#chat"), page.locator("#live")
    assert chat.bounding_box()["width"] >= panel.bounding_box()["width"]
    # Closed on a phone, open on a wide screen.
    assert box.evaluate("box => box.open") == (width > 760)
    if width <= 760:
        box.locator("summary").click()
    claude("note", text="Looking for the date in the minutes")
    expect(box).to_contain_text("Reported by the agent")
    expect(box).to_contain_text("Looking for the date in the minutes")
    for title in titles:
        [task] = [t for t in claude("tasks") if t["title"] == title]
        claude(
            "change_task",
            action="accept",
            task_id=task["id"],
            revision=task["revision"],
        )
        expect(box).to_contain_text("Working: " + title)
        claude(
            "hand_in",
            task_id=task["id"],
            revision=task["revision"] + 1,
            summary=title + " is done.",
            checks=[{"name": "read again", "result": "passed"}],
        )
    expect(box).to_contain_text("Checks: read again passed")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if SHOTS:
        page.screenshot(path=Path(SHOTS) / f"live-{width}.png")
    page.reload()
    expect(page.locator("#liveBody")).to_contain_text("Checks: read again passed")
    assert not errors, errors
    page.close()


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        run(browser, 1280)
        run(browser, 390)
        browser.close()
    print("live: ok")


if __name__ == "__main__":
    main()
