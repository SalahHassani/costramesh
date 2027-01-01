"""Owner issues a read-only key and revokes a live browser session."""

import os

from playwright.sync_api import sync_playwright


def demo():
    url = "http://127.0.0.1:8787"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        owner = browser.new_page()
        visitor = browser.new_page(viewport={"width": 375, "height": 740})
        for page, name in [(owner, "Alex"), (visitor, "Jo")]:
            page.set_default_timeout(6000)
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
            owner.select_option("#keyRole", "observer")
            with owner.expect_response(url + "/invitations") as issued:
                owner.on("dialog", lambda d: d.accept())
                owner.click("#inviteMember")
            visitor.fill("#invite", room["sandbox_id"])
            visitor.fill("#memberKey", issued.value.json()["invitation"])
            visitor.click("#join")
            visitor.get_by_text("Protected · observer · Jo").wait_for()
            assert visitor.is_disabled("#send")
            visitor.click("#tabwork")
            assert visitor.is_hidden("#newTask")
            assert visitor.is_hidden("#upload")
            visitor.click("#tabchat")
            owner.click("#exitKeys")
            owner.fill("#body", "Read-only test")
            owner.click("#send")
            visitor.get_by_text("Read-only test").wait_for()
            visitor.locator("#feed time").filter(has_text="Signed").wait_for()
            visitor.click("#tabwork")
            owner.click("#tabwork")
            with owner.expect_file_chooser() as picker:
                owner.click("#restrictedUpload")
            picker.value.set_files(
                {
                    "name": "report.txt",
                    "mimeType": "text/plain",
                    "buffer": b"test report",
                }
            )
            visitor.get_by_text("report.txt · v1").click()
            assert visitor.get_by_text("Download v1").count() == 0
            visitor.get_by_text("Request read", exact=True).click()
            visitor.fill("#reason", "Review the report")
            visitor.click("#requestForm .primary")
            visitor.click("#tabwork")
            owner.click("#tabreview")
            owner.click("#approvalCount")
            owner.locator("#approvals").get_by_text("Review the report").wait_for()
            owner.locator("#approvals").get_by_text("Approve", exact=True).click()
            with visitor.expect_download() as downloaded:
                visitor.get_by_text("Download v1").click()
            assert downloaded.value.path().read_bytes() == b"test report"
            owner.locator("#approvals").get_by_text("Revoke", exact=True).click()
            visitor.get_by_text("Download v1").wait_for(state="detached")
            visitor.get_by_text("Request read", exact=True).wait_for()
            owner.click("#advancedButton")
            owner.click("#manageKeys")
            owner.fill("#keyName", "Jo")
            owner.click("#revokeKey")
            visitor.wait_for_selector("#home")
            assert visitor.input_value("#memberKey") == ""
            print("Protected browser access and live revocation passed")
        finally:
            owner.request.post(url + "/admin", data={**room, "action": "close"})
            browser.close()


if __name__ == "__main__":
    demo()
