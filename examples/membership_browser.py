"""Exercise persistent membership with two independent browser contexts."""

import os

from playwright.sync_api import expect, sync_playwright


def main():
    url = "http://127.0.0.1:8787"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        owner_context = browser.new_context(
            permissions=["clipboard-read", "clipboard-write"]
        )
        owner = owner_context.new_page()
        owner.goto(url)
        owner.locator("#who").fill("Owner")
        owner.eval_on_selector("#moreOptions", "box => box.open = true")
        owner.locator("#security").select_option("key")
        owner.locator("#persistent").check()
        owner.locator("#rememberAccess").check()
        owner.locator("#create").click()
        expect(owner.locator("#status")).to_contain_text("coordinator")

        owner.click("#tabreview")
        owner.locator("#membershipReview").click()
        owner.locator("#copyMembershipCode").click()
        expect(owner.locator("#membershipError")).to_have_text(
            "Invitation code copied."
        )
        code = owner.evaluate("navigator.clipboard.readText()")
        member = browser.new_context().new_page()
        member.goto(url)
        member.locator("#who").fill("Member")
        member.get_by_text("Request access with an invitation code").click()
        member.locator("#enrollmentCode").fill(code)
        member.locator("#requestAccess").click()
        expect(member.locator("#pendingState")).to_contain_text("Waiting")
        member.reload()
        member.locator("#rememberAccess").check()
        member.locator("#checkAccess").click()
        expect(member.locator("#pendingState")).to_contain_text("Waiting")
        expect(member.locator("#room")).to_be_hidden()

        owner.locator("#reloadMembership").click()
        owner.locator("#membershipList").get_by_role("button", name="Approve").click()
        expect(owner.locator("#membershipList")).to_have_text("No pending requests.")
        member.locator("#checkAccess").click()
        expect(member.locator("#status")).to_contain_text("worker")

        owner.locator("#exitMembership").click()
        owner.locator("#tabchat").click()
        owner.locator("#body").fill("Membership browser check")
        owner.locator("#send").click()
        expect(member.locator("#feed")).to_contain_text("Membership browser check")
        member.reload()
        expect(member.locator("#status")).to_contain_text("worker")
        expect(member.locator("#feed")).to_contain_text("Membership browser check")
        member.locator("#leave").click()
        member.locator("#resumeSandbox").click()
        expect(member.locator("#status")).to_contain_text("worker")

        owner.click("#advancedButton")
        owner.locator("#roomSettings").click()
        owner.once("dialog", lambda dialog: dialog.accept())
        owner.locator('[data-action="close"]').click()
        expect(owner.locator("#home")).to_be_visible()
        browser.close()
    print("Persistent browser access, two-person approval and replay passed")


if __name__ == "__main__":
    main()
