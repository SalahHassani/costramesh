"""Hand a task over, review it and accept it as a person, with conditions to judge."""

import os
from uuid import uuid4

import httpx
from playwright.sync_api import expect, sync_playwright

from examples.office_browser import go

URL = os.getenv("MESH_URL", "http://127.0.0.1:8787")
SETUP = """async () => {
  const send = async (path, data, method = 'POST') => (await api(path, {
    method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)
  })).json()
  await send('/plan/mission', {revision: 0, objective: 'Prepare the notes', mode: 'hybrid'}, 'PUT')
  const made = {}
  for (const name of ['Ada', 'Ben', 'Cy']) {
    const id = (await send('/agents', {name, shared: true, provider: 'external',
      permissions: ['task.execute', 'task.review', 'agent.message']})).id
    made[name] = {id, token: (await send(`/gateway/agents/${id}/credentials`, {})).token}
  }
  return made
}"""
START = """async agents => {
  const send = async (path, data) => (await api(path, {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)})).json()
  await send('/runtime/team', {key: 'team', tasks: ['notes'], agents, allow_provider: true})
}"""


class Worker:
    def __init__(self, token):
        self.http = httpx.Client(
            base_url=URL + "/gateway/worker/",
            headers={"Authorization": "Bearer " + token},
        )
        self.instance = str(uuid4())
        about = {"instance": self.instance, "runtime": "fixture", "version": "1.0"}
        self.http.post(
            "register", json={**about, "environment": {"host": "test"}, "slots": 1}
        ).raise_for_status()

    def work(self, name="", content=b"", **report):
        answer = self.http.post(
            "claim", json={"instance": self.instance, "key": uuid4().hex}
        )
        job = answer.raise_for_status().json()
        lease, path = {"X-Lease": job["lease"]}, f"runs/{job['run']}/"
        if name:
            self.http.put(
                path + "artifacts",
                headers={**lease, "X-Filename": name},
                content=content,
            ).raise_for_status()
        report = {"outcome": "submit", "summary": "Done", **report}
        usage = {"model": "fixture", "input_tokens": 1200, "output_tokens": 80}
        self.http.post(
            path + "finish",
            headers=lease,
            json={"key": uuid4().hex, "report": report, "usage": usage},
        ).raise_for_status()
        return job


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
        agents = page.evaluate(SETUP)
        workers = {name: Worker(entry["token"]) for name, entry in agents.items()}

        # A person says what done means.
        page.click("#advancedButton")
        page.locator("#openMissionWorkspace").click()
        plan = page.locator("#missionWorkspace")
        plan.get_by_role("button", name="Tasks", exact=True).click()
        plan.get_by_text("New task", exact=True).click()
        for label, text in (
            ("Task key", "notes"),
            ("Task title", "Write the notes"),
            ("Task instructions", "Write them as a table."),
            ("Completion criteria", "The table has every meeting."),
            ("What must be true, one condition per line", "Every row has a date"),
            ("What must not happen, one per line", "A phone number appears"),
        ):
            plan.get_by_label(label, exact=True).fill(text)
        plan.get_by_role("combobox", name="Format of the result").select_option("csv")
        plan.get_by_role("combobox", name="Assigned agent").select_option("Ada")
        plan.get_by_role("button", name="Add task").click()
        expect(plan.get_by_text("Write the notes")).to_be_visible()
        page.locator("#closeMissionWorkspace").click()

        # Ada hands over without saying what remains. Ben delivers. Cy reviews.
        page.evaluate(START, [entry["id"] for entry in agents.values()])
        workers["Ada"].work(
            outcome="handoff",
            handoff={"to": agents["Ben"]["id"], "note": "Yours", "done": "Two rows"},
        )
        workers["Ben"].work("notes.csv", b"date,topic\n2027-01-02,Garden\n")

        page.click("#advancedButton")
        page.locator("#openOffice").click()
        office = page.locator("#virtualOffice")
        go(page, "Tasks")
        office.get_by_text("Taken over from Ada").click()
        expect(office.get_by_text("did not say: what remains")).to_be_visible()
        expect(office.get_by_text("Found · A result in the format csv")).to_be_visible()
        waiting = office.get_by_text("Not checked yet · ")
        expect(waiting).to_have_count(2)
        office.get_by_role("button", name="Accept result").first.click()
        expect(page.locator("#officeError")).to_contain_text("Every row has a date")

        office.get_by_role("combobox", name="Reviewer").select_option("Cy")
        office.get_by_role("button", name="Ask for a review").click()
        expect(office.get_by_text("Agent review · in progress")).to_be_visible()
        checks = [
            {"id": "criteria", "result": "met", "how": "Counted the rows"},
            {"id": "C1", "result": "met", "how": "Read each row"},
            {"id": "F1", "result": "not_checked", "how": ""},
        ]
        verdict = {"verdict": "supports", "confidence": "medium", "checks": checks}
        workers["Cy"].work(verdict=verdict, limitations="I know no phone numbers")
        expect(office.get_by_text("Could not check · I know no phone")).to_be_visible()
        expect(office.get_by_text("Read each row")).to_be_visible()
        expect(office.get_by_text("Found · Every row has a date")).to_be_visible()
        expect(waiting).to_have_count(1)
        # One condition is left, and a person vouches for it.
        vouch = office.get_by_label("I checked these conditions myself")
        vouch.check()
        office.get_by_role("button", name="Accept result").first.click()
        expect(vouch).to_have_count(0)
        accepted = page.evaluate(
            "async()=>(await (await api('/plan/tasks',{})).json()).find(t=>t.key==='notes').accepted"
        )
        assert accepted == "Owner" and not errors, (accepted, errors)
        browser.close()
    print("Handover, conditions, review and acceptance work in the browser.")


if __name__ == "__main__":
    main()
