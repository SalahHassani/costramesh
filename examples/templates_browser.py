"""Use a mission template in the office, save one, and accept a result with a gap."""

import json
import os
import re

from playwright.sync_api import expect, sync_playwright

from examples.office_browser import go
from examples.office_work_browser import archive

SETUP = """async (project) => {
  const save = async (path, data, method = 'PUT') => (await api(path, {
    method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)
  })).json()
  await save('/agents', {name: 'Coder', shared: true, permissions: ['task.execute']}, 'POST')
  await api('/projects?name=calculator', {method: 'POST', body: new Uint8Array(project)})
}"""
RUN = """async () => {
  const save = async (path, data, method = 'POST') => (await api(path, {
    method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)
  })).json()
  const agent = await save('/agents', {name: 'Remote', provider: 'external', shared: true,
    permissions: ['task.execute']})
  const {token} = await save('/gateway/agents/' + agent.id + '/credentials', {})
  await save('/plan/tasks', {key: 'note', title: 'Write a note', assignee: agent.id,
    instructions: 'Write it.', criteria: 'It is there.', contract: {files: ['note.md']}}, 'PUT')
  await save('/runtime/runs', {key: 'note', task: 'note', allow_provider: true})
  const work = async (path, data, lease = '') => (await fetch('/gateway/worker/' + path, {
    method: 'POST', body: JSON.stringify(data), headers: {'Content-Type': 'application/json',
      Authorization: 'Bearer ' + token, ...(lease && {'X-Lease': lease})}
  })).json()
  const instance = crypto.randomUUID()
  await work('register', {instance, runtime: 'scripted'})
  const job = await work('claim', {instance, key: crypto.randomUUID()})
  await work('runs/' + job.run + '/finish', {key: crypto.randomUUID(),
    report: {outcome: 'submit', summary: 'The note is finished.'}}, job.lease)
}"""


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page(viewport={"width": 390, "height": 844})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("dialog", lambda dialog: dialog.accept())
        page.goto("http://127.0.0.1:8787/")
        page.locator("#who").fill("TemplateOwner")
        page.locator("#create").click()
        expect(page.locator("#status")).to_contain_text("Protected")
        page.evaluate(SETUP, list(archive()))
        page.click("#advancedButton")
        page.locator("#openOffice").click()
        office = page.locator("#virtualOffice")

        go(page, "Missions")
        office.get_by_role("button", name="Mission templates").click()
        card = office.locator("article", has_text="Find the cause first")
        card.get_by_text("Use Fix a bug").click()
        card.get_by_role("button", name="Show the mission").click()
        expect(page.locator("#officeError")).to_contain_text("Fill in: What goes wrong")
        card.get_by_label("What goes wrong").fill("add subtracts")
        card.get_by_label("What should happen instead").fill("add adds")
        card.get_by_label("Who is the Engineer").select_option(label="Coder · Native")
        card.get_by_label("Project for the code").select_option(label="calculator")
        card.get_by_role("button", name="Show the mission").click()
        expect(card.get_by_text("Fix this bug: add subtracts")).to_be_visible()
        if folder := os.getenv("SCREENSHOTS"):
            page.screenshot(path=f"{folder}/template.png")
        card.get_by_role("button", name="Create these tasks").click()
        expect(
            office.get_by_text("Created 2 tasks. No agent has started.")
        ).to_be_visible()
        go(page, "Tasks")
        office.locator("button", has_text="Fix it with a test").click()
        expect(
            office.get_by_text("The result must have · The fix with a test")
        ).to_be_visible()
        go(page, "Files and Artifacts")
        office.get_by_role("tab", name="Code").click()
        expect(office.get_by_text("calculator · fix · revision 0")).to_be_visible()

        go(page, "Missions")
        office.get_by_role("button", name="Mission templates").click()
        office.get_by_text("Make a template").click()
        office.get_by_label("Name", exact=True).fill("Our bug fix")
        office.get_by_role("button", name="Fill in from this mission").click()
        text = office.get_by_label("Template as JSON")
        expect(text).to_have_value(re.compile("Engineer"))
        template = json.loads(text.input_value())
        assert [step["key"] for step in template["tasks"]] == ["cause", "fix"]
        office.get_by_role("button", name="Save template").click()
        mine = office.locator("article", has_text="Our bug fix")
        expect(mine).to_contain_text("Version 1")
        with page.expect_download() as download:
            mine.get_by_role("button", name="Export").click()
        assert download.value.suggested_filename == "our-bug-fix.json"
        mine.get_by_role("button", name="Delete").click()
        expect(mine).to_have_count(0)

        page.evaluate(RUN)
        go(page, "Tasks")
        office.locator("button", has_text="Write a note").click()
        run = office.locator("article", has_text="Ready for review")
        expect(run).to_contain_text("Missing · The file note.md")
        run.get_by_role("button", name="Accept result").click()
        expect(page.locator("#officeError")).to_contain_text("still misses")
        run.get_by_label("Revision instructions").fill("The text is enough")
        run.get_by_role("button", name="Accept with gaps").click()
        expect(office.locator("article", has_text="Completed")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
        browser.close()
    print("Templates, their missions and checked results passed on a phone screen")


if __name__ == "__main__":
    main()
