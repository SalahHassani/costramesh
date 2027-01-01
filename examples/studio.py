"""Two protected browsers exercise discovery, timeline, encrypted topics and routing."""

import json
import os

from playwright.sync_api import sync_playwright


def demo():
    url = "http://127.0.0.1:8787"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        owner = browser.new_page()
        visitor = browser.new_page(viewport={"width": 375, "height": 740})
        errors: list[str] = []

        def click(page, label):
            page.get_by_role("button", name=label, exact=True).click()

        for page, name in [(owner, "Alex"), (visitor, "Jo")]:
            page.set_default_timeout(7000)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("dialog", lambda d: d.accept())
            page.goto(url)
            page.fill("#who", name)
            page.eval_on_selector("#moreOptions", "box => box.open = true")
            page.select_option("#security", "key")
        with owner.expect_response(url + "/sandboxes") as created:
            owner.click("#create")
        room = created.value.json()
        try:
            owner.click("#advancedButton")
            owner.click("#manageKeys")
            owner.fill("#keyName", "Jo")
            owner.select_option("#keyRole", "worker")
            with owner.expect_response(url + "/invitations") as issued:
                owner.click("#inviteMember")
            visitor.fill("#invite", room["sandbox_id"])
            visitor.fill("#memberKey", issued.value.json()["invitation"])
            visitor.click("#join")
            owner.click("#exitKeys")
            owner.click("#tabwork")
            owner.fill("#title", "Trace fixture")
            owner.click("#newTask button")
            click(owner, "Claim")
            owner.click("#advancedButton")
            click(owner, "Team tools")
            owner.get_by_placeholder("Paste A2A or OASF JSON here").fill(
                '{"description":"Review code","skills":[{"name":"Python"}]}'
            )
            click(owner, "Preview import")
            owner.get_by_label("List my profile in this room").check()
            click(owner, "Publish profile")
            owner.locator("#studioPanel article").wait_for()
            with owner.expect_download() as exported:
                click(owner, "Export skills")
            card = json.loads(exported.value.path().read_text())
            assert card["skills"] == [{"name": "python"}] and card["name"] == "Alex"
            visitor.click("#advancedButton")
            click(visitor, "Team tools")
            visitor.locator("#studioPanel article", has_text="Review code").wait_for()
            click(owner, "Timeline")
            owner.locator("#studioPanel article", has_text="claim").wait_for()
            click(owner, "Private topics")
            owner.get_by_placeholder("Topic name").fill("Garden")
            owner.get_by_placeholder("Other member names, separated by commas").fill(
                "Jo"
            )
            click(owner, "Create private topic")
            secret = owner.get_by_placeholder("Topic key").input_value()
            assert len(secret) == 97
            message = "Private note about seeds"
            owner.get_by_placeholder("Private message").fill(message)
            with owner.expect_request(
                lambda r: r.method == "POST" and "/studio/circles/" in r.url
            ) as sent:
                click(owner, "Send encrypted")
            payload = sent.value.post_data
            assert (
                payload
                and message not in payload
                and secret.split(".")[1] not in payload
            )
            click(visitor, "Private topics")
            visitor.get_by_placeholder("Topic key").fill(secret[:33] + "0" * 64)
            click(visitor, "Read next 100")
            visitor.get_by_text("Cannot verify message.", exact=False).wait_for()
            visitor.get_by_placeholder("Topic key").fill(secret)
            click(visitor, "Read next 100")
            visitor.get_by_text("Alex · " + message).wait_for()
            assert visitor.eval_on_selector(
                "#studio", "e=>e.scrollWidth<=e.clientWidth"
            )
            click(visitor, "Routing lab")
            visitor.get_by_label("Reuse identical answers within each run").check()
            click(visitor, "Compare all")
            visitor.locator("#studioPanel article", has_text="adaptive").get_by_text(
                "14 units", exact=False
            ).wait_for()
            assert visitor.eval_on_selector(
                "#studio", "e=>e.scrollWidth<=e.clientWidth"
            )
            click(owner, "Retire topic")
            owner.get_by_placeholder("Topic key").wait_for(state="detached")
            assert not errors, errors
        finally:
            owner.request.post(url + "/admin", data={**room, "action": "close"})
            browser.close()


if __name__ == "__main__":
    demo()
