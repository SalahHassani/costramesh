"""Answer twenty questions while the server is slow, answers arrive out of order, requests
get lost and buttons are pressed twice. Nothing typed may be lost and nothing sent twice."""

import os
import random
import sys
from pathlib import Path

import httpx
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).parents[1] / "tests"))
from gateway_worker import WORK, connect
from office_team import control, mission, start, task

URL = os.getenv("MESH_URL", "http://127.0.0.1:8787")
ROUNDS = 20


def main():
    chance = random.Random(76)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(URL)
        page.locator("#who").fill("Owner")
        page.locator("#create").click()
        expect(page.locator("#status")).to_contain_text("Protected")
        with page.expect_request(lambda item: "authorization" in item.headers) as seen:
            page.evaluate("async () => { await api('/agents', {}) }")
        access = {"Authorization": seen.value.headers["authorization"]}
        sent: list[str] = []
        lose = False

        def control_call(route):
            nonlocal lose
            if lose:
                lose = False
                route.abort()
                return
            sent.append(route.request.post_data_json["message"])
            route.continue_()

        # Each read waits for another random time, so later ones overtake earlier ones.
        page.evaluate(
            """() => { const plain = window.fetch; let n = 7
              window.fetch = async (url, options) => {
                const answer = await plain(url, options)
                if (!options?.method || options.method === 'GET') {
                  n = (n * 48271) % 2147483647
                  const hold = (window.until || 0) - performance.now()
                  await new Promise(done => setTimeout(done, Math.max(hold, n % 700)))
                }
                return answer } }"""
        )
        page.route("**/runtime/runs/*/control", control_call)
        with httpx.Client(base_url=URL, headers=access, timeout=30) as client:
            mission(client, {})
            aid, worker = connect(client, {}, "Ada", WORK)
            worker.slots = 2
            worker.register().raise_for_status()
            # One task stays in work, and its reports reach the page while a person types.
            task(client, {}, "busy", aid)
            start(client, {}, "busy", allow_provider=True)
            busy = worker.claim()

            def ask(number):
                """Four tasks ask five questions each, so a draft may not outlive its own."""
                key = f"task{number // 5}"
                if number % 5 == 0:
                    if number:
                        worker.finish(worker.claim()).raise_for_status()
                    task(client, {}, key, aid, title=f"Question {number // 5}")
                    runs.append(
                        start(client, {}, key, allow_provider=True, max_steps=10)
                    )
                worker.finish(
                    worker.claim(), outcome="question", summary=f"Which one, {number}?"
                ).raise_for_status()

            runs: list[str] = []
            page.click("#advancedButton")
            page.locator("#openOffice").click()
            office = page.locator("#virtualOffice")
            content = office.locator("#officeContent")
            decision = content.get_by_role("region", name="Selected decision")
            office.locator("nav").get_by_role(
                "button", name="Approvals", exact=True
            ).click()
            for number in range(ROUNDS):
                if number == ROUNDS // 2:
                    page.set_viewport_size({"width": 390, "height": 844})
                ask(number)
                title = f"Question {number // 5}"
                content.get_by_role("button", name=title).click()
                box = decision.get_by_label("Answer")
                expect(
                    decision.get_by_text(f"Which one, {number}?").first
                ).to_be_visible()
                expect(box).to_have_value("")
                text = f"Answer {number} for this question"
                box.click()
                for place, letter in enumerate(text):
                    page.keyboard.type(letter)
                    if place % 8 == 5:
                        worker.on(
                            busy, "progress", json={"note": f"Part {number}.{place}"}
                        ).raise_for_status()
                    page.wait_for_timeout(chance.randint(0, 40))
                expect(box).to_have_value(text)
                button = decision.get_by_role("button", name="Send answer")
                if number % 3 == 0:
                    lose = True
                    button.click()
                    expect(office.locator("#officeError")).not_to_be_empty()
                    expect(box).to_have_value(text)
                button.dblclick()
                expect(content.get_by_role("button", name=title)).to_have_count(
                    0, timeout=15000
                )
                assert sent.count(text) == 1, (text, sent)
            # The decision is drawn again in the middle of an answer. The text, the cursor
            # and the focus stay, so nothing typed after that is lost.
            ask(ROUNDS)
            content.get_by_role("button", name=f"Question {ROUNDS // 5}").click()
            box = decision.get_by_label("Answer")
            expect(box).to_be_visible()
            page.wait_for_timeout(1500)
            page.evaluate("window.until = performance.now() + 2500")
            old = box.element_handle()
            content.get_by_role("button", name=f"Question {ROUNDS // 5}").click()
            box.click()
            page.keyboard.type("Too ")
            page.wait_for_function("box => !box.isConnected", arg=old)
            page.wait_for_timeout(300)
            page.keyboard.type("late")
            expect(box).to_have_value("Too late")
            expect(office.locator("#officeError")).to_be_empty()
            # Somebody else answers the last one while a draft is open here.
            control(client, {}, runs[-1], "answer", message="First").raise_for_status()
            expect(decision.get_by_label("Answer")).to_have_count(0, timeout=15000)
        assert len(sent) == ROUNDS, sent
        assert not errors, errors
        browser.close()
    print(f"approvals: {ROUNDS} slow and reordered rounds ok")


if __name__ == "__main__":
    main()
