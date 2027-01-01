"""Put markup and scripts in every text a person or agent can write, then open every
office page. The browser must show the text and never run it."""

import os
import sys
from pathlib import Path
from urllib.parse import quote

import httpx
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).parents[1] / "tests"))
from gateway_worker import archive, connect
from office_team import start

from examples.control_browser import PAGES

URL = os.getenv("MESH_URL", "http://127.0.0.1:8787")
ATTACK = "<img src=x onerror=owned=1><svg onload=owned=1>"
FOUND = "document.querySelectorAll('img[src=x], svg[onload]').length"


def seed(client):
    """Every place where text from a person, an agent or a file enters the office."""

    def put(path, method="PUT", **values):
        reply = client.request(method, path, **values)
        assert reply.is_success, (path, reply.status_code, reply.text)
        return reply.json()

    put("/plan/mission", json={"revision": 0, "objective": ATTACK})
    aid, worker = connect(
        client, {}, "Agent " + ATTACK, capabilities=[ATTACK], instructions=ATTACK
    )
    for key in ("done", "help"):
        put(
            "/plan/tasks",
            json={
                "key": key,
                "title": ATTACK,
                "assignee": aid,
                "instructions": ATTACK,
                "criteria": ATTACK,
            },
        )
    put(
        "/knowledge",
        "POST",
        json={"title": ATTACK, "content": ATTACK, "visibility": "sandbox"},
    )
    put("/memory", "POST", json={"text": ATTACK, "source": ATTACK})
    put("/files", "POST", headers={"X-Filename": quote(ATTACK)}, content=b"x")
    put("/projects", "POST", params={"name": ATTACK}, content=archive(a_py=ATTACK))
    put(
        "/runtime/messages",
        "POST",
        json={"text": ATTACK, "to": [aid], "key": "attack"},
    )
    worker.register().raise_for_status()
    for key, outcome in (("done", "submit"), ("help", "question")):
        start(client, {}, key, allow_provider=True)
        job = worker.claim()
        worker.on(job, "progress", json={"note": ATTACK}).raise_for_status()
        worker.finish(job, outcome, ATTACK).raise_for_status()


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        # Without the content policy, because it would hide that a page runs foreign text.
        page = browser.new_page(
            viewport={"width": 1280, "height": 900}, bypass_csp=True
        )
        dialogs: list[str] = []
        errors: list[str] = []

        def dialog(item):
            dialogs.append(item.message)
            item.dismiss()

        page.on("dialog", dialog)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(URL)
        page.locator("#who").fill("Owner")
        page.locator("#create").click()
        expect(page.locator("#status")).to_contain_text("Protected")
        with page.expect_request(lambda item: "authorization" in item.headers) as seen:
            page.evaluate("async () => { await api('/agents', {}) }")
        access = {"Authorization": seen.value.headers["authorization"]}
        with httpx.Client(base_url=URL, headers=access, timeout=30) as client:
            seed(client)

        page.click("#advancedButton")
        page.locator("#openOffice").click()
        office = page.locator("#virtualOffice")
        nav = office.get_by_role("navigation", name="Office sections")
        shown = 0

        def check(place):
            page.wait_for_timeout(700)  # Live pages never go quiet.
            assert page.evaluate("typeof owned") == "undefined", place
            assert page.evaluate(FOUND) == 0, place
            return "<img src=x" in office.inner_text()

        for name in PAGES:
            nav.get_by_role("button", name=name, exact=True).click()
            shown += check(name)
            # Closed parts of a page hold text too.
            for part in office.locator("details:not([open]) > summary").all():
                if part.is_visible():
                    part.click()
            check(name + " opened")
        for name, button in (
            ("Agents", "Open Agent "),
            ("Tasks", ATTACK),
            ("Missions", "Open mission"),
            ("Approvals", ATTACK),
            ("Knowledge", "Open"),
            ("Files and Artifacts", "Open"),
        ):
            nav.get_by_role("button", name=name, exact=True).click()
            page.wait_for_timeout(700)
            detail = office.locator("#officeContent").get_by_role("button", name=button)
            if detail.count():
                detail.first.click()
                check(name + " detail")
        assert shown >= 6, f"The text was visible on only {shown} pages"
        assert not dialogs and not errors, (dialogs, errors)
        # What a person approves must not hide or turn text. Ordinary text stays.
        written = page.evaluate("text => visible(text)", "a\u202eb\u2028c\rd\té\r\n")
        assert written == "a\\u{202e}b\\u{2028}c\\u{d}d\té\r\n", written
        # The same text as markup does run, so the checks above can fail.
        page.evaluate("text => { document.body.innerHTML = text }", ATTACK)
        page.wait_for_function("typeof owned !== 'undefined'")
        browser.close()
    print(f"Hostile text stayed text on all {len(PAGES)} office pages.")


if __name__ == "__main__":
    main()
