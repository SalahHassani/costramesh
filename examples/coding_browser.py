"""Review a patch on desktop and mobile in a disposable room."""

import os

from playwright.sync_api import sync_playwright


def demo():
    url = "http://127.0.0.1:8787"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page()
        page.set_default_timeout(6000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("dialog", lambda d: d.accept())
        page.goto(url)
        page.fill("#who", "Alex")
        page.eval_on_selector("#moreOptions", "box => box.open = true")
        page.select_option("#security", "key")
        with page.expect_response(url + "/sandboxes") as created:
            page.click("#create")
        room = created.value.json()

        def click(label):
            page.get_by_role("button", name=label, exact=True).click()

        try:
            page.click("#tabwork")
            page.fill("#title", "Title fallback")
            page.click("#newTask button")
            click("Claim")
            click("Code")
            click("Claim scope")
            editor = page.get_by_label("Python source")
            editor.fill(
                editor.input_value().replace("name.strip()", 'name.strip() or "Guest"')
            )
            click("Stage diff")
            page.locator("#codeBody pre").first.wait_for()
            for width in (1280, 375):
                page.set_viewport_size({"width": width, "height": 800})
                assert page.eval_on_selector(
                    "#codeDesk", "e=>e.scrollWidth<=e.clientWidth"
                )
            with page.expect_download() as download:
                click("Download patch")
            assert "Guest" in download.value.path().read_text()
            click("Apply to fixture")
            page.locator("#codeHead", has_text="Revision 1").wait_for()
            page.locator("#codeBody button", has_text="r1").click()
            page.get_by_text("Applied by Alex", exact=False).wait_for()
            assert not errors, errors
            print("Verified mobile and desktop review, patch and history.")
        except Exception:
            print(errors, page.locator("#codeError").inner_text())
            raise
        finally:
            page.request.post(url + "/admin", data={**room, "action": "close"})
            browser.close()


if __name__ == "__main__":
    demo()
