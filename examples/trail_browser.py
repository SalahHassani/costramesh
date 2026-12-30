"""Use the Audit Trail page as a person, after an agent has lost a try and delivered."""

import json
import os
from pathlib import Path
from uuid import uuid4

import httpx
from playwright.sync_api import expect, sync_playwright

from examples.office_browser import go

URL = os.getenv("MESH_URL", "http://127.0.0.1:8787")
SETUP = """async () => {
  const send = async (path, data, method = 'POST') => (await api(path, {
    method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)
  })).json()
  await send('/plan/mission', {revision: 0, objective: 'Prepare the notes'}, 'PUT')
  const agent = (await send('/agents', {name: 'Builder', shared: true, provider: 'external',
    permissions: ['task.execute', 'knowledge.read']})).id
  for (const [key, title, needs] of [['notes', 'Write the notes', []],
      ['check', '<img src=x onerror=window.hurt=1>', ['notes']]])
    await send('/plan/tasks', {key, title, assignee: agent, depends_on: needs,
      instructions: 'Write them.', criteria: 'A file exists.'}, 'PUT')
  return (await send(`/gateway/agents/${agent}/credentials`, {})).token
}"""
START = """async () => (await (await api('/runtime/runs', {method: 'POST',
  headers: {'Content-Type': 'application/json'},
  body: JSON.stringify({key: 'one', task: 'notes', allow_provider: true})})).json()).id"""
ACCEPT = """async run => {
  const now = await (await api('/runtime/runs/' + run, {})).json()
  await api(`/runtime/runs/${run}/control`, {method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({action: 'accept', version: now.version})})
}"""


def work(page, token):
    """The first process stops without a word. The second one delivers a file."""
    run = None
    worker = httpx.Client(
        base_url=URL + "/gateway/worker/", headers={"Authorization": "Bearer " + token}
    )
    instance = str(uuid4())
    job: dict = {}
    for _ in range(2):
        about = {"instance": instance, "runtime": "fixture", "version": "1.0"}
        worker.post(
            "register", json={**about, "environment": {"host": "test"}, "slots": 1}
        ).raise_for_status()
        run = run or page.evaluate(START)
        answer = worker.post("claim", json={"instance": instance, "key": uuid4().hex})
        job = answer.raise_for_status().json()
    lease = {"X-Lease": job["lease"]}
    path = f"runs/{job['run']}/"
    worker.put(
        path + "artifacts",
        headers={**lease, "X-Filename": "notes.md"},
        content=b"# Notes",
    ).raise_for_status()
    report = {"outcome": "submit", "summary": "Done"}
    usage = {"model": "fixture", "input_tokens": 1200, "output_tokens": 80}
    worker.post(
        path + "finish",
        headers=lease,
        json={"key": uuid4().hex, "report": report, "usage": usage},
    ).raise_for_status()
    return run


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page(viewport={"width": 1360, "height": 1000})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(URL)
        page.locator("#who").fill("Owner")
        page.locator("#create").click()
        expect(page.locator("#status")).to_contain_text("Protected")
        page.evaluate(ACCEPT, work(page, page.evaluate(SETUP)))

        page.click("#advancedButton")
        page.locator("#openOffice").click()
        office = page.locator("#virtualOffice")
        go(page, "Audit Trail")
        expect(office.get_by_text("records fit together")).to_be_visible()
        lines = office.get_by_role("list", name="Timeline of tasks")
        expect(lines.locator(".trailBar.state-interrupted")).to_have_count(1)
        expect(lines.locator("[data-task=check]")).to_contain_text("needs notes")

        # From the task to its attempts, the file and the person who accepted it.
        detail = office.get_by_role("region", name="Selected task")
        lines.locator("[data-task=notes]").click()
        expect(detail).to_contain_text("Accepted by")
        expect(detail).to_contain_text("The worker restarted.")
        expect(detail).to_contain_text("notes.md")
        expect(detail).to_contain_text("By Owner")
        expect(detail).to_contain_text("Attempt lost, another one may start")
        detail.get_by_role("button", name="All versions").click()
        expect(detail.get_by_text("1, the first")).to_have_count(2)
        with page.expect_download() as saved:
            detail.get_by_role("button", name="Download the record").click()
        record = json.loads(saved.value.path().read_text())
        assert record["outcome"] == "accepted" and record["retries"] == 1
        if folder := os.getenv("MESH_SCREENSHOT"):
            page.screenshot(path=Path(folder) / "trail.png")

        # Filters, and foreign text that stays text.
        office.get_by_role("combobox", name="Show").select_option("problems")
        expect(office.locator(".trailEvent.bad").first).to_be_visible()
        expect(office.get_by_text("Task created", exact=True)).to_have_count(1)
        office.get_by_role("combobox", name="Show").select_option("tools")
        expect(office.get_by_text("No event fits these filters.")).to_be_visible()
        lines.locator("[data-task=check]").click()
        expect(detail).to_contain_text("<img src=x")
        expect(detail).to_contain_text("Not started")

        page.set_viewport_size({"width": 390, "height": 844})
        wide = "node => node.scrollWidth - node.clientWidth"
        assert page.locator("#officeContent").evaluate(wide) <= 1
        assert not errors and page.evaluate("window.hurt") is None, errors
        browser.close()
    print("The audit trail works in the browser.")


if __name__ == "__main__":
    main()
