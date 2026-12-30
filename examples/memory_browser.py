"""Use the Shared Memory page as a person: add, correct, decide, hide, erase and export."""

import os

from playwright.sync_api import expect, sync_playwright

from examples.office_browser import go

URL = os.getenv("MESH_URL", "http://127.0.0.1:8787")
FACT = "Browsers and external workers sign in with JWT."


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page(viewport={"width": 1360, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(URL)
        page.locator("#who").fill("Keeper")
        page.locator("#create").click()
        expect(page.locator("#status")).to_contain_text("Protected")
        page.evaluate(
            """async fact => {
                const send = async (path, data, method = 'POST') => (await api(path, {
                  method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)
                })).json()
                await send('/plan/mission', {revision: 0, objective: 'Describe the sign-in'}, 'PUT')
                await send('/shared-memory', {category: 'fact', title: 'Sign-in', content: fact})
                await send('/shared-memory', {category: 'procedure', title: 'Release steps',
                  content: 'Run the checks, then tag.'})
                await send('/shared-memory', {category: 'warning', title: '<img src=x onerror=alert(1)>',
                  content: '<script>window.hurt=1</script>'})
            }""",
            FACT,
        )
        page.click("#advancedButton")
        page.locator("#openOffice").click()
        office = page.locator("#virtualOffice")
        go(page, "Shared Memory")
        detail = office.get_by_role("region", name="Selected record")
        expect(office.get_by_text("3 records")).to_be_visible()
        expect(office.get_by_text("1 need a decision")).to_be_visible()

        # A record shows its origin, and a correction leaves the first one as it was.
        office.locator("[data-memory=M-1]").click()
        expect(detail).to_contain_text(FACT)
        expect(detail).to_contain_text("by the rules")
        detail.get_by_text("Correct it or add to it").click()
        detail.get_by_label("Title").fill("Sign-in of browsers")
        detail.get_by_label("What everybody here should know").fill(
            "Browsers use sessions. External workers use JWT."
        )
        detail.get_by_label("Link to the evidence").fill("https://example.org/auth")
        detail.get_by_label("How you checked it").fill("I read the module.")
        detail.get_by_role("button", name="Add to shared memory").click()
        expect(detail).to_contain_text("Corrects M-1")
        expect(detail).to_contain_text("✓ Verified")
        expect(
            detail.get_by_role("link", name="https://example.org/auth")
        ).to_be_visible()
        detail.get_by_role("button", name="Corrects M-1").click()
        expect(detail).to_contain_text("Superseded")
        expect(detail).to_contain_text(FACT)
        page.screenshot(path=os.getenv("SHOT", "/tmp/shared-memory.png"))

        # What steers agents waits in the queue for a decision with a reason.
        office.get_by_role("combobox", name="State").select_option("waiting")
        office.locator("[data-memory=M-2]").click()
        detail.get_by_role("button", name="Agree, agents may follow it").click()
        expect(office.locator("#officeError")).to_contain_text("Say how you know it")
        detail.get_by_label("Reason or evidence").fill("The team agreed.")
        detail.get_by_role("button", name="Agree, agents may follow it").click()
        expect(detail).to_contain_text("✓ Verified")
        expect(office.get_by_text("No record fits these filters.")).to_be_visible()

        # Foreign text stays text.
        office.get_by_role("combobox", name="State").select_option("")
        office.get_by_role("combobox", name="Kind").select_option("warning")
        office.locator("[data-memory=M-3]").click()
        expect(detail).to_contain_text("<script>window.hurt=1</script>")
        detail.get_by_role("button", name="Hide it from agents").click()
        expect(detail).to_contain_text("People only")
        detail.get_by_text("Erase the content").click()
        detail.get_by_label("Reason", exact=True).fill("Only a test")
        detail.get_by_label("Owner token").fill(page.evaluate("owner"))
        page.once("dialog", lambda dialog: dialog.accept())
        detail.get_by_role("button", name="Erase for good").click()
        expect(detail).to_contain_text("The content was erased.")

        office.get_by_role("combobox", name="Kind").select_option("")
        office.get_by_label("Search").fill("jwt")
        expect(office.locator("[data-memory]")).to_have_count(2)
        with page.expect_download() as saved:
            office.get_by_role("button", name="Export").click()
        assert "superseded" in saved.value.path().read_text()
        # On a phone the details follow the list and nothing is cut off.
        page.set_viewport_size({"width": 390, "height": 844})
        wide = page.evaluate(
            "document.querySelector('#officeContent').scrollWidth-document.querySelector('#officeContent').clientWidth"
        )
        assert wide <= 1, f"{wide} pixels too wide"
        assert not errors and page.evaluate("window.hurt") is None, errors
        browser.close()
    print("Shared memory works in the browser.")


if __name__ == "__main__":
    main()
