"""Import standing instructions from a file: check, edit, apply or discard it."""

import os
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

URL = os.getenv("MESH_URL", "http://127.0.0.1:8787")
STORED = """async()=>(await (await api('/agents')).json())[0].instructions"""
SAVED_ELSEWHERE = """async()=>{
 const agent=(await (await api('/agents')).json())[0]
 const {id,name,shared,permissions,provider,model,revision}=agent
 await api('/agents/'+id,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(
  {name,shared,permissions,provider,model,revision,instructions:'Saved by another window.'})})
}"""


def main():
    with tempfile.TemporaryDirectory() as folder, sync_playwright() as pw:
        files = {
            "AGENTS.md": b"# Rules\r\nCite <b>sources</b>.\r\n@include secret.md\r\n",
            "big.txt": b"x" * 8001,
            "picture.md": b"\xff\xfe\x00\x01",
            "empty.md": b" \n",
        }
        for name, raw in files.items():
            Path(folder, name).write_bytes(raw)
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page(viewport={"width": 390, "height": 844})
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        sent: list[str] = []
        page.on(
            "request",
            lambda request: (
                sent.append(request.post_data or "")
                if request.method == "POST" and request.url.endswith("/agents")
                else None
            ),
        )
        page.goto(URL)
        page.locator("#who").fill("Owner")
        page.locator("#create").click()
        expect(page.locator("#status")).to_contain_text("Protected")
        page.click("#advancedButton")
        page.locator("#openOffice").click()
        page.locator("#officeMenu").click()
        page.get_by_role("navigation", name="Office sections").get_by_role(
            "button", name="Agents", exact=True
        ).click()
        content = page.locator("#officeContent")
        content.locator("summary", has_text="Add an agent").click()
        field = content.get_by_label("Standing instructions", exact=True)
        pick = content.get_by_label("Import from a text file")
        preview = content.get_by_label("File content, edit before you apply it")
        field.fill("Typed by hand.")
        for name, reason in (
            ("big.txt", "8000 are allowed"),
            ("picture.md", "not UTF-8"),
            ("empty.md", "it is empty"),
        ):
            pick.set_input_files(Path(folder, name))
            expect(content.get_by_text(reason)).to_be_visible()
            expect(field).to_have_value("Typed by hand.")
        pick.set_input_files(Path(folder, "AGENTS.md"))
        literal = "# Rules\nCite <b>sources</b>.\n@include secret.md\n"
        expect(preview).to_have_value(literal)
        content.get_by_role("button", name="Discard").click()
        expect(field).to_have_value("Typed by hand.")
        pick.set_input_files(Path(folder, "AGENTS.md"))
        preview.fill("Edited before use.")
        # A wrong second file leaves the edited text of the first one alone.
        pick.set_input_files(Path(folder, "picture.md"))
        expect(content.get_by_text("not UTF-8")).to_be_visible()
        expect(preview).to_have_value("Edited before use.")
        content.get_by_role("button", name="Add after what is there").click()
        expect(field).to_have_value("Typed by hand.\n\nEdited before use.")
        assert not sent  # Nothing leaves before the agent is saved.
        content.get_by_label("Name", exact=True).fill("Importer")
        content.get_by_role("button", name="Add agent", exact=True).click()
        expect(content.get_by_role("heading", name="Importer")).to_be_visible()
        assert len(sent) == 1 and "Edited before use." in sent[0]
        assert "secret.md" not in sent[0]
        # Somebody else saves first: nothing is overwritten and the typed text stays.
        content.get_by_role("button", name="Edit profile").click()
        editor = page.locator("details", has_text="Edit agent").first
        editor.locator("summary").first.click()
        draft = editor.get_by_label("Instructions", exact=True)
        draft.fill("My unsaved draft.")
        page.evaluate(SAVED_ELSEWHERE)
        editor.get_by_role("button", name="Save profile").click()
        expect(page.get_by_text("Nothing was overwritten")).to_be_visible()
        expect(draft).to_have_value("My unsaved draft.")
        assert page.evaluate(STORED) == "Saved by another window."
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()
