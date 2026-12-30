"""Run a mission from the control centre: decide in the inbox, follow the graph, read the
monitor. Then open every page on a desktop and on a phone."""

import os
import sys
from pathlib import Path

import httpx
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).parents[1] / "tests"))
from gateway_worker import WORK, archive, connect
from office_team import control, start, task

URL = os.getenv("MESH_URL", "http://127.0.0.1:8787")
SHOTS = os.getenv("MESH_SCREENSHOT")
PAGES = [
    "Overview",
    "Missions",
    "Tasks",
    "Agents",
    "Conversations",
    "Shared Memory",
    "Knowledge",
    "Files and Artifacts",
    "Execution Monitor",
    "Activity Timeline",
    "Approvals",
    "Audit Trail",
    "Workers and Infrastructure",
    "Usage and Costs",
    "Agent Capabilities",
    "Permissions",
    "Integrations",
    "Settings",
]
TABS = [
    "Overview",
    "Task Graph",
    "Agents",
    "Conversation",
    "Files",
    "Shared Memory",
    "Execution Trace",
    "Usage",
    "Reviews",
]


def seed(client):
    """A mission in the middle of its work, with something in every state."""
    client.put(
        "/plan/mission",
        json={
            "revision": 0,
            "objective": "Publish the visitor guide of the community garden",
            "constraints": "Two languages. No paid services.",
            "mode": "hybrid",
        },
    ).raise_for_status()
    rights = [*WORK, "task.review", "memory.recall", "memory.keep"]
    team = {
        name: connect(client, {}, name, rights) for name in ("Ada", "Ben", "Cy", "Dee")
    }
    for name, (_, worker) in team.items():
        worker.runtime = "codex" if name == "Ben" else "claude-code"
        if name != "Dee":  # Dee has a key that nobody uses.
            worker.register().raise_for_status()
    ada, ben, cy = (team[name] for name in ("Ada", "Ben", "Cy"))
    plan: tuple[tuple[str, str, str | None, list[str]], ...] = (
        ("facts", "Collect the opening hours and rules", ada[0], []),
        ("photos", "Choose the photos", ben[0], []),
        ("draft", "Write the guide", ada[0], ["facts"]),
        ("translate", "Translate the guide", ben[0], ["draft"]),
        ("layout", "Set the pages", cy[0], ["draft", "photos"]),
        ("print", "Order the print", None, ["translate", "layout"]),
        ("map", "Draw the map", cy[0], []),
    )
    for key, title, who, needs in plan:
        task(client, {}, key, who, title=title, depends_on=needs)

    def work(key, worker, accept=False, **report):
        rid = start(client, {}, key, allow_provider=True)
        job = worker.claim()
        if report.get("outcome", "submit") == "submit":
            worker.upload(job, key + ".md", b"# " + key.encode()).raise_for_status()
        worker.finish(job, **report).raise_for_status()
        if accept:
            control(client, {}, rid, "accept").raise_for_status()

    learned = {
        "category": "fact",
        "title": "Opening hours",
        "content": "The garden is open from 9 to 18.",
    }
    work("facts", ada[1], True, summary="Hours and rules collected", share=[learned])
    work("photos", ben[1], summary="Six photos chosen, all with permission")
    work("map", cy[1], outcome="question", summary="Which paths are closed in winter?")
    start(client, {}, "draft", allow_provider=True)
    job = ada[1].claim()
    ada[1].on(
        job, "progress", json={"note": "Writing the second chapter"}
    ).raise_for_status()
    client.put(
        "/usage/limits", json={"scope": "mission", "tokens": 5000, "warn_percent": 60}
    ).raise_for_status()
    client.post(
        "/projects",
        params={"name": "website"},
        content=archive(index_py="print('garden')\n"),
    ).raise_for_status()
    return team


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page(
            viewport={"width": 1440, "height": 960},
            device_scale_factor=2 if SHOTS else 1,
        )
        errors: list[str] = []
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

        def shot(name):
            if SHOTS:
                page.wait_for_timeout(400)
                page.screenshot(path=Path(SHOTS) / f"{name}.png")

        # A new sandbox says what to do first, and this one says what is going on.
        page.click("#advancedButton")
        page.locator("#openOffice").click()
        office = page.locator("#virtualOffice")
        nav = office.get_by_role("navigation", name="Office sections")
        content = office.locator("#officeContent")
        expect(nav.get_by_role("button")).to_have_count(len(PAGES))
        expect(
            content.get_by_role("heading", name="Publish the visitor")
        ).to_be_visible()
        for label, value in (
            ("Running tasks", "1"),
            ("Pending approvals", "2"),
            ("Budget", "%"),
        ):
            expect(content.locator(".officeMetric", has_text=label)).to_contain_text(
                value
            )
        expect(content.get_by_text("A usage limit is near")).to_be_visible()
        expect(content.get_by_text("Writing the second chapter")).to_be_visible()
        shot("control-overview")

        # The inbox: who asks, why, and what each answer does.
        nav.get_by_role("button", name="Approvals", exact=True).click()
        content.get_by_role("button", name="Draw the map").click()
        decision = content.get_by_role("region", name="Selected decision")
        expect(decision.get_by_text("Which paths are closed").first).to_be_visible()
        expect(decision.get_by_text("If you do not")).to_be_visible()
        shot("control-approvals")
        decision.get_by_label("Answer").fill("The one along the pond.")
        decision.get_by_role("button", name="Send answer").click()
        expect(content.get_by_role("button", name="Draw the map")).to_have_count(0)
        content.get_by_role("button", name="Choose the photos").click()
        decision.get_by_role("button", name="Accept result").click()
        expect(content.get_by_text("Nothing waits for a decision.")).to_be_visible()

        # The mission: its graph, and a task beside the graph.
        nav.get_by_role("button", name="Missions", exact=True).click()
        content.get_by_role("button", name="Open mission").click()
        tabs = content.get_by_role("tablist")
        for name in TABS:
            tabs.get_by_role("tab", name=name, exact=True).click()
            expect(tabs.get_by_role("tab", name=name, exact=True)).to_have_attribute(
                "aria-selected", "true"
            )
            page.wait_for_timeout(400)
            expect(office.locator("#officeError")).to_be_empty()
            assert content.inner_text().strip(), name
        # Tabs work with the arrow keys.
        page.keyboard.press("Home")
        page.keyboard.press("ArrowRight")
        page.keyboard.press("Enter")
        graph = content.get_by_role("region", name="Task graph")
        expect(graph.locator(".officeNode")).to_have_count(7)
        expect(graph.locator("path")).to_have_count(6)
        graph.get_by_role("button", name="Set the pages").click()
        side = content.get_by_role("region", name="Selected task")
        expect(side.get_by_role("button", name="Needs Write the guide")).to_be_visible()
        shot("control-graph")
        side.get_by_role("button", name="Needs Write the guide").click()
        expect(side.get_by_role("heading", name="Write the guide")).to_be_visible()
        side.get_by_role("button", name="Close").click()
        expect(side).to_be_hidden()

        # Every page opens without an error, on a desktop and on a phone.
        for width, name in ((1440, "desktop"), (390, "phone")):
            page.set_viewport_size({"width": width, "height": 900})
            for place in PAGES:
                if width < 700:
                    office.get_by_role("button", name="Menu").click()
                nav.get_by_role("button", name=place, exact=True).click()
                expect(office.locator("#officePageTitle")).to_have_text(place)
                page.wait_for_timeout(500)
                expect(office.locator("#officeError")).to_be_empty()
                assert content.evaluate("n => n.scrollWidth <= n.clientWidth + 1"), (
                    f"{place} is wider than a {name}"
                )
                shot(f"{name}-{place.lower().replace(' ', '-')}")
        nav_state = office.get_by_role("button", name="Menu")
        nav_state.click()
        expect(nav_state).to_have_attribute("aria-expanded", "true")
        assert not errors, errors
        browser.close()
    print(f"The control centre works on all {len(PAGES)} pages, on two screen sizes.")


if __name__ == "__main__":
    main()
