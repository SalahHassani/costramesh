"""Two assistants agree, suggest work and hand it in; a person accepts it (M123)."""

import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

URL = os.getenv("MESH_URL", "http://127.0.0.1:8787")
SHOTS = os.getenv("MESH_SHOTS")


def assistant(page, name):
    """Add an assistant in the page and return a function that calls its tools."""
    page.click("#startAssistant")
    page.fill("#agentName", name)
    page.click("#connectGo")
    expect(page.locator("#connectByAddress")).to_be_visible()
    key = page.locator("#mcpKey").inner_text()
    page.click("#exitConnect")

    def call(tool, **arguments):
        reply = page.request.post(
            URL + "/mcp",
            data={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": tool, "arguments": arguments},
            },
            headers={
                "Authorization": "Bearer " + key,
                "Accept": "application/json, text/event-stream",
            },
        )
        result = reply.json()["result"]
        assert not result.get("isError"), result
        # A list comes as one part for each entry.
        parts = [json.loads(part["text"]) for part in result["content"]]
        return parts[0] if len(parts) == 1 else parts

    return call


def run(browser, width):
    page = browser.new_page(viewport={"width": width, "height": 844})
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(URL)
    page.fill("#mission", "Write the garden notice")
    page.fill("#who", "Sam")
    page.click("#create")
    claude, cursor = assistant(page, "claude"), assistant(page, "cursor")
    # Who joined by address is asked for the plan, and hears each decision in the chat.
    claude("tasks")
    cursor("tasks")
    page.click("#planWork button")
    expect(page.locator("#planWork")).to_contain_text("for a plan")
    expect(page.locator("#feed")).to_contain_text("please plan the work for the goal")
    claude("ask_about_goal", questions=["Which day?"])
    page.locator("#goalCheck input").fill("Saturday")
    page.locator("#goalCheck").get_by_role("button", name="Send answers").click()
    expect(page.locator("#feed")).to_contain_text("Which day? Answer: Saturday")
    made = claude("propose_agreement", topic="Who does what", text="claude writes")
    cursor("agree", agreement_id=made["id"], revision=1)
    expect(page.locator("#agreements")).to_contain_text("agreed by claude, cursor")
    claude(
        "suggest_tasks",
        items=[{"title": "Write the notice", "doer": "claude", "role": "writer"}],
    )
    expect(page.locator("#reviewCount")).to_have_text("1")
    page.click("#tabreview")
    page.get_by_role("button", name="Add the ticked tasks").click()
    expect(page.locator("#suggestions")).to_be_empty()
    expect(page.locator("#feed")).to_contain_text("I added 1 of your 1 suggested")
    task = claude("tasks")
    claude(
        "change_task", action="accept", task_id=task["id"], revision=task["revision"]
    )
    file = claude("upload_file", name="notice.txt", text="Bring gloves.")
    claude(
        "hand_in",
        task_id=task["id"],
        revision=task["revision"] + 1,
        summary="The notice is ready.",
        files=[{"id": file["id"], "version": 1}],
        checks=[{"name": "date is on it", "result": "passed"}],
    )
    waiting = page.locator("#waiting")
    expect(waiting).to_contain_text("Said by claude · date is on it: passed")
    expect(waiting.get_by_role("button", name="notice.txt · version 1")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if SHOTS:
        page.screenshot(path=Path(SHOTS) / f"handin-{width}.png")
    waiting.get_by_text("Look at the result").click()
    expect(waiting).to_contain_text("Bring gloves.")
    expect(waiting).to_contain_text("Write the garden notice")
    waiting.get_by_role("button", name="Approve").click()
    expect(page.locator("#reviewCount")).to_be_hidden()
    page.click("#tabchat")
    latest = page.locator("#latestResult")
    expect(latest).to_contain_text("Accepted result: writer: Write the notice")
    if SHOTS:
        page.screenshot(path=Path(SHOTS) / f"result-{width}.png")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors, errors
    page.close()


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        run(browser, 1280)
        run(browser, 390)
        browser.close()
    print("team: ok")


if __name__ == "__main__":
    main()
