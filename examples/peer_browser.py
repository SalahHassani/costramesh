"""Pair, publish, pull and withdraw through two isolated browser contexts."""

import os

from playwright.sync_api import sync_playwright

from examples.federation import pair


def demo():
    with pair() as sites, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        left = browser.new_page()
        right = browser.new_page(viewport={"width": 375, "height": 740})
        codes = []
        for page, site in zip((left, right), sites, strict=True):
            page.on("dialog", lambda d: d.accept())
            page.on("pageerror", lambda e: print(e))
            page.set_default_timeout(8000)
            page.goto(site.url)
            page.fill("#who", "Alex")
            page.eval_on_selector("#moreOptions", "box => box.open = true")
            page.select_option("#security", "key")
            page.click("#create")
            page.click("#advancedButton")
            page.click("#openPeers")
            page.get_by_text("Create pairing code", exact=True).click()
            codes.append(page.get_by_label("My pairing code").input_value())
        for page, code in zip((left, right), reversed(codes), strict=True):
            page.get_by_label("Peer pairing code").fill(code)
            page.get_by_text("Pair rooms", exact=True).click()
            page.get_by_text("Peer configured", exact=True).wait_for()
        left.click("#exitPeers")
        left.click("#advancedButton")
        left.click("#openDesk")
        left.click("#brief button")
        left.get_by_label("Decision reason").fill("Private venue check")
        left.get_by_text("Use B", exact=True).click()
        left.get_by_text("Verify draft", exact=True).click()
        left.get_by_text("Share with peer", exact=True).click()
        left.get_by_text("Approve this version", exact=True).click()
        withdraw = left.get_by_text("Withdraw version 1", exact=True)
        withdraw.wait_for()
        right.get_by_text("Sync from peer", exact=True).click()
        right.get_by_text("10:00 local time", exact=False).wait_for()
        assert "Private venue" not in right.inner_text("#peerDesk")
        assert right.locator("#peerDesk").evaluate("d=>d.scrollWidth<=d.clientWidth")
        withdraw.click()
        withdraw.wait_for(state="hidden")
        right.get_by_text("Sync from peer", exact=True).click()
        right.get_by_text("No notices received.", exact=True).wait_for()
        browser.close()
        print("Desktop and mobile pairing, review, transfer and withdrawal passed")


if __name__ == "__main__":
    demo()
