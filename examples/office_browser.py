"""Browser acceptance check for the protected office and its live execution panels."""

import os

from playwright.sync_api import expect, sync_playwright


def go(page, name):
    """Open a page of the office. On a phone the pages are behind the menu button."""
    menu = page.locator("#officeMenu")
    if menu.is_visible():
        menu.click()
    nav = page.get_by_role("navigation", name="Office sections")
    nav.get_by_role("button", name=name, exact=True).click()
    expect(page.locator("#officePageTitle")).to_have_text(name)


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page(
            viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
        )
        page.goto("http://127.0.0.1:8787/")
        expect(page.locator("#security")).to_have_value("key")
        expect(page.locator("#persistent")).to_be_checked()
        page.locator("#who").fill("OfficeOwner")
        page.locator("#create").click()
        expect(page.locator("#status")).to_contain_text("Protected")

        # Seed the mission through the same authenticated API the browser uses.
        page.evaluate(
            """async () => {
                const objective = await save('/plan/mission', {
                  revision: 0, objective: 'Review a Python sample', mode: 'hybrid'
                }, 'PUT')
                const agent = await save('/agents', {
                  name:'Reviewer', shared:true, permissions:['task.execute']
                })
                await save('/plan/tasks', {
                  key:'prepare', title:'Prepare input', instructions:'Collect input.', criteria:'Input ready.'
                }, 'PUT')
                await save('/plan/tasks', {
                  key:'review', title:'Review sample', assignee:agent.id, depends_on:['prepare'],
                  instructions:'Review the sample.', criteria:'Record a review.'
                }, 'PUT')
                async function save(path,data,method='POST') {
                  const res=await api(path,{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})
                  return res.json()
                }
            }"""
        )
        page.click("#advancedButton")
        page.locator("#openOffice").click()
        office = page.locator("#virtualOffice")
        expect(
            office.get_by_role("heading", name="Review a Python sample")
        ).to_be_visible()
        expect(page.locator("#officeRail button")).to_have_count(18)
        go(page, "Tasks")
        office.locator("button", has_text="Review sample").click()
        detail = office.get_by_role("region", name="Selected task")
        expect(office.get_by_role("button", name="Needs Prepare input")).to_be_visible()
        office.get_by_role("button", name="Run assigned agent").click()
        expect(
            office.get_by_text("active worker processes", exact=False)
        ).to_be_visible()
        office.get_by_role("button", name="Start agent run").click()
        expect(detail.get_by_text("Queued", exact=True)).to_be_visible()
        page.once("dialog", lambda dialog: dialog.accept())
        office.get_by_role("button", name="Cancel run").click()
        expect(detail.get_by_text("Cancelled", exact=True)).to_be_visible()

        go(page, "Activity Timeline")
        expect(
            office.locator("#officeContent").get_by_text("Run cancelled", exact=True)
        ).to_be_visible()
        go(page, "Usage and Costs")
        office.get_by_role("tab", name="Costs and limits").click()
        expect(office.get_by_label("Workspace token ceiling")).to_have_value("100000")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()
    print(
        "Protected office defaults, mobile navigation, run control and activity passed"
    )


if __name__ == "__main__":
    main()
