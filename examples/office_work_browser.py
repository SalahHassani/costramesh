"""Use the office screens for agent messages, tool access and coding workspaces."""

import io
import os
import zipfile

from playwright.sync_api import expect, sync_playwright


def archive():
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as target:
        target.writestr("calc.py", "def add(a, b):\n    return a - b\n")
    return output.getvalue()


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page(viewport={"width": 390, "height": 844})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto("http://127.0.0.1:8787/")
        page.locator("#who").fill("WorkOwner")
        page.locator("#create").click()
        expect(page.locator("#status")).to_contain_text("Protected")
        page.evaluate(
            """async () => {
                const save = async (path, data, method = 'PUT') => (await api(path, {
                  method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)
                })).json()
                await save('/plan/mission', {revision: 0, objective: 'Fix the calculator', mode: 'hybrid'})
                const agent = await save('/agents', {
                  name: 'Coder', shared: true, permissions: ['task.execute', 'agent.message']
                }, 'POST')
                await save('/plan/tasks', {
                  key: 'fix', title: 'Fix add', assignee: agent.id,
                  instructions: 'Correct the sum.', criteria: 'Tests pass.'
                })
            }"""
        )
        page.locator("#openOffice").click()
        office = page.locator("#virtualOffice")
        nav = office.get_by_role("navigation", name="Office sections")

        nav.get_by_role("button", name="Conversations", exact=True).click()
        office.get_by_text("Write to agents").click()
        office.get_by_label("Send to").select_option("selected")
        office.get_by_label("Coder").check()
        office.get_by_label("Type").select_option("instruction")
        office.get_by_label("Message to agents").fill("Keep the function name.")
        office.get_by_role("button", name="Send to agents").click()
        expect(office.get_by_text("To Coder (pending)")).to_be_visible()

        nav.get_by_role("button", name="Agents", exact=True).click()
        office.get_by_role("button", name="Open Coder").click()
        office.get_by_text("What it can do").click()
        expect(office.get_by_text("No finished runs in the last 90 days.")).to_be_visible()
        skill = office.locator("details article", has_text="Work on tasks")
        expect(skill).to_contain_text("Not verified")
        skill.get_by_text("Record a check").click()
        skill.get_by_label("What you saw").fill("Finished a small task")
        skill.get_by_role("button", name="It works", exact=True).click()
        expect(skill).to_contain_text("Verified")
        expect(skill).to_contain_text("Finished a small task")

        office.get_by_text("Memory", exact=True).click()
        office.get_by_text("Add a memory").click()
        office.get_by_label("What to remember").fill("The tests need Python 3.12")
        office.get_by_role("button", name="Remember", exact=True).click()
        fact = office.locator("details article", has_text="The tests need Python 3.12")
        expect(fact).to_contain_text("Assumed")
        fact.get_by_role("button", name="It is true").click()
        expect(fact).to_contain_text("checked by")
        fact.get_by_role("button", name="It is wrong").click()
        expect(fact).to_contain_text("Rejected")

        nav.get_by_role("button", name="Tools", exact=True).click()
        reader = office.locator("article", has_text="Read part of a shared text file.")
        reader.get_by_text("Change access").click()
        reader.get_by_role("button", name="Allow agent").click()
        expect(reader.get_by_role("button", name="Remove Coder")).to_be_visible()
        nav.get_by_role("button", name="Execution", exact=True).click()
        office.get_by_text("Queue work").click()
        expect(office.get_by_label("file.read")).to_be_visible()
        nav.get_by_role("button", name="Tools", exact=True).click()
        reader.get_by_role("button", name="Remove Coder").click()
        expect(reader.get_by_role("button", name="Remove Coder")).to_have_count(0)

        nav.get_by_role("button", name="Projects", exact=True).click()
        office.get_by_text("Add a project").click()
        office.get_by_label("Project name").fill("calculator")
        office.get_by_label("Zip archive").set_input_files(
            {"name": "c.zip", "mimeType": "application/zip", "buffer": archive()}
        )
        office.get_by_role("button", name="Upload project").click()
        with page.expect_download() as download:
            office.get_by_role("button", name="Download version 1").click()
        assert download.value.suggested_filename == "calculator-v1.zip"
        office.get_by_text("Give an agent a workspace").click()
        office.get_by_role("button", name="Open workspace").click()
        expect(office.get_by_text("No changes yet.")).to_be_visible()
        office.get_by_role("button", name="Approve changes").click()
        expect(page.locator("#officeError")).to_contain_text("no changes")
        office.get_by_label("Review note").fill("Not needed")
        office.get_by_role("button", name="Reject workspace").click()
        expect(office.get_by_text("Review note · Not needed")).to_be_visible()
        expect(office.get_by_role("button", name="Approve changes")).to_be_hidden()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors, errors
        browser.close()
    print("Agent messages, tool access and coding workspaces passed on a phone screen")


if __name__ == "__main__":
    main()
