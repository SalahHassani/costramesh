"""Connect an external agent from the office, on a phone screen, with a scripted tool."""

import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from examples.office_browser import go

URL = os.getenv("MESH_URL", "http://127.0.0.1:8787")
CLI = Path(__file__).parents[1] / "tests" / "scripted_cli.py"
SETUP = """async () => {
  const save = async (path, data, method = 'PUT') => (await api(path, {
    method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)
  })).json()
  await save('/plan/mission', {revision: 0, objective: 'Prepare the notes'})
}"""
TASK = """async () => {
  const agent = (await (await api('/agents', {})).json())[0]
  await api('/plan/tasks', {
    method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({
      key: 'notes', title: 'Write notes', assignee: agent.id,
      instructions: 'WRITE the notes.', criteria: 'A file exists.'
    })
  })
}"""


MEMBER = """async () => {
  await api('/keys', {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-Owner': owner},
    body: JSON.stringify({name: 'Friend', human: true, role: 'coordinator'})
  })
}"""


def look(page, name):
    """Nothing may be wider than the phone. Optionally keep a screenshot."""
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    wide = "node => node.scrollWidth <= node.clientWidth"
    assert page.locator("#officeContent").evaluate(wide)
    if folder := os.getenv("MESH_SCREENSHOT"):
        page.screenshot(path=Path(folder) / f"{name}.png")


def main():
    with sync_playwright() as pw, TemporaryDirectory() as folder:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page(viewport={"width": 390, "height": 844})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("dialog", lambda dialog: dialog.accept())
        page.goto(URL)
        page.locator("#who").fill("Owner")
        page.locator("#create").click()
        expect(page.locator("#status")).to_contain_text("Protected")
        page.evaluate(SETUP)
        page.click("#advancedButton")
        page.locator("#openOffice").click()
        office = page.locator("#virtualOffice")
        go(page, "Agents")
        office.get_by_text("Add an agent").click()
        office.get_by_label("Name", exact=True).fill("Local Claude")
        expect(office.get_by_label("Service", exact=True)).to_be_hidden()
        office.get_by_role("button", name="Add agent").click()
        expect(office.get_by_text("Runs on", exact=True)).to_be_visible()
        expect(
            office.get_by_role("definition").get_by_text("Claude Code")
        ).to_be_visible()
        page.evaluate(TASK)
        with page.expect_response(re.compile("/credentials$")) as issued:
            office.get_by_role("button", name="Create worker key").click()
        token = issued.value.json()["token"]
        expect(office.get_by_text("--url " + URL)).to_be_visible()
        assert token not in office.inner_text()
        # An agent on another system is offered a key that shows only its task.
        office.get_by_label("Tool on your computer").select_option("a2a")
        expect(office.get_by_text("--agent-url")).to_be_visible()
        expect(office.get_by_label("What it may see")).to_have_value("task")
        with page.expect_response(re.compile("/credentials$")):
            office.get_by_role("button", name="Create worker key").click()
        expect(office.get_by_text("sees only its task")).to_be_visible()
        go(page, "Tasks")
        office.get_by_text("Queue work").click()
        expect(office.get_by_label("Let it change files")).to_be_checked()
        office.get_by_label("Authorize the configured").check()
        office.get_by_role("button", name="Start agent run").click()
        expect(office.locator("article", has_text="notes")).to_contain_text("Queued")
        subprocess.run(
            [sys.executable, "-m", "bridges.worker", "claude", "--once"]
            + ["--binary", str(CLI), "--root", folder, "--url", URL],
            env={**os.environ, "MESH_WORKER_TOKEN": token},
            check=True,
            timeout=60,
        )
        run = office.locator("article", has_text="Ready for review")
        with page.expect_download() as download:
            run.get_by_role("button", name="Download notes.md").click()
        assert download.value.suggested_filename == "notes.md"
        run.get_by_role("button", name="Accept result").click()
        expect(office.locator("article", has_text="Completed")).to_be_visible()
        go(page, "Agents")
        expect(office.get_by_text("claude-code · 9.9.9")).to_have_count(1)
        office.get_by_role("button", name="Open Local Claude").click()
        expect(
            office.get_by_role("heading", name="Activity in 30 days")
        ).to_be_visible()
        look(page, "agent")
        office.get_by_role("button", name="Pause agent").click()
        office.get_by_role("button", name="Resume agent").click()
        expect(office.get_by_role("button", name="Pause agent")).to_be_visible()
        go(page, "Usage and Costs")
        for title in (
            "Mission progress",
            "Workload",
            "Results",
            "Time on tasks",
            "Tokens",
            "Cost",
            "Agent activity",
        ):
            expect(
                office.get_by_role("heading", name=title, exact=True)
            ).to_be_visible()
        expect(office.get_by_text("1 of 1 tasks completed")).to_be_visible()
        office.locator(".chartLane i").first.hover()
        expect(office.locator(".chartTip")).to_contain_text("notes")
        look(page, "analytics")
        office.get_by_role("tab", name="Costs and limits").click()
        expect(office.get_by_text("Reported by tools")).to_be_visible()
        expect(office.get_by_text("$0.01 reported")).to_be_visible()
        office.get_by_label("Most US dollars").fill("0.0125")
        office.get_by_role("button", name="Save limit").click()
        expect(office.get_by_text("80%")).to_be_visible()
        office.get_by_label("Provider", exact=True).fill("Example")
        office.get_by_label("First day").fill("2026-01-01")
        office.get_by_label("Last day").fill("2036-01-01")
        office.get_by_label("US dollars", exact=True).fill("0.02")
        office.get_by_role("button", name="Add figure").click()
        expect(office.get_by_text("confirmed $0.02")).to_be_visible()
        look(page, "usage")
        # The owner allows one person to do without a container, sees it and withdraws it.
        page.evaluate(MEMBER)
        go(page, "Agents")
        office.get_by_label("Allow one person").select_option("Friend")
        office.get_by_role("button", name="Allow without a container").click()
        expect(office.get_by_text("Friend may do without a container")).to_be_visible()
        look(page, "exception")
        office.get_by_role("button", name="Withdraw for Friend").click()
        expect(office.get_by_text("Friend may do without a container")).to_have_count(0)
        for left in (1, 0):
            office.get_by_role("button", name="Revoke access").first.click()
            expect(office.get_by_role("button", name="Revoke access")).to_have_count(
                left
            )
        assert not errors, errors
        browser.close()
    print("External agent connection passed on a phone screen")


if __name__ == "__main__":
    main()
