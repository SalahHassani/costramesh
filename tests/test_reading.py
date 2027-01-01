"""M126: a goal in any file, and questions when it is unclear."""

import io
import json
import zipfile

from test_membership import create, key_join
from test_planning import spec

from knowledge import reading

WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def pdf(*pages):
    """A small valid PDF with one line of text on each page."""
    objects = ["<</Type/Catalog/Pages 2 0 R>>"]
    kids = " ".join(f"{4 + i * 2} 0 R" for i in range(len(pages)))
    objects.append(f"<</Type/Pages/Kids[{kids}]/Count {len(pages)}>>")
    objects.append("<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>")
    for i, text in enumerate(pages):
        draw = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET" if text else ""
        objects.append(
            f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 200]/Contents {5 + i * 2} 0 R"
            "/Resources<</Font<</F1 3 0 R>>>>>>"
        )
        objects.append(f"<</Length {len(draw)}>>stream\n{draw}\nendstream")
    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode()
    table = "".join(f"{at:010d} 00000 n \n" for at in offsets)
    return (
        out
        + (
            f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n{table}"
            f"trailer<</Size {len(objects) + 1}/Root 1 0 R>>\nstartxref\n{len(out)}\n%%EOF"
        ).encode()
    )


def docx(xml):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", xml)
    return out.getvalue()


def paragraphs(*texts):
    body = "".join(f"<w:p><w:r><w:t>{t}</w:t></w:r></w:p>" for t in texts)
    return f'<w:document xmlns:w="{WORD}"><w:body>{body}</w:body></w:document>'


def test_one_file_of_each_type():
    assert reading.read("a.md", b"# Goal\nBuild it")["text"] == "# Goal\nBuild it"
    long = reading.read("a.py", b"x = 1\n" * 150)["text"]
    assert "[lines 1-100]" in long and "[lines 101-150]" in long
    book = {
        "cells": [
            {"cell_type": "markdown", "source": ["Load it"]},
            {
                "cell_type": "code",
                "source": "print(1)",
                "outputs": [{"output_type": "stream", "text": ["1\n"]}],
            },
        ]
    }
    text = reading.read("n.ipynb", json.dumps(book).encode())["text"]
    assert "[cell 2, code]\nprint(1)\noutput:\n1" in text
    assert "Sell tea" in reading.read("g.docx", docx(paragraphs("Sell tea")))["text"]
    found = reading.read("g.pdf", pdf("Count the birds", ""))
    assert "[page 1]\nCount the birds" in found["text"]
    assert "page 2" in found["note"] and "scanned" in found["note"]
    for name, data in (("p.png", b"\x89PNG"), ("s.txt", b"\x00\x01")):
        assert reading.read(name, data)["status"] == "unreadable"
    assert reading.read("broken.pdf", b"%PDF-1.4 nothing")["status"] == "failed"


def test_bombs_and_slow_files_end():
    entity = (
        '<!DOCTYPE d [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;">]>'
        + paragraphs("&b;")
    )
    for xml in (entity, entity.encode("utf-16")):
        found = reading.read("e.docx", docx(xml))
        assert found["status"] == "unreadable" and "entities" in found["note"]
    bomb = docx(b" " * (reading.PART + 10))
    assert len(bomb) < 100_000
    assert reading.read("z.docx", bomb)["status"] == "unreadable"
    assert reading.read("slow.pdf", pdf("x"), seconds=0.001)["status"] == "failed"
    cut = reading.read("big.txt", b"y" * (reading.CHARS + 5))
    assert len(cut["text"]) == reading.CHARS and "Shortened" in cut["note"]


def upload(client, who, name, data, **headers):
    return client.post(
        "/files", content=data, headers={**who, "X-Filename": name, **headers}
    )


def test_a_goal_given_as_pdf_reaches_a_plan(client):
    room = create(client)
    with (
        client.websocket_connect("/stream") as owner,
        client.websocket_connect("/stream") as worker,
    ):
        ada, _ = key_join(owner, room, "Owner", room["api_key"], True)
        key = client.post(
            "/keys", json={"name": "Bot"}, headers={**ada, "X-Owner": room["owner"]}
        ).json()["api_key"]
        bot, _ = key_join(worker, room, "Bot", key, False)
        agent = client.post(
            "/agents",
            headers=ada,
            json={
                "name": "Planner",
                "provider": "external",
                "shared": True,
                "permissions": ["task.plan"],
            },
        ).json()
        client.put(
            f"/agents/{agent['id']}/worker",
            headers={**ada, "X-Worker-Key": key},
            json={"name": "Bot"},
        ).raise_for_status()
        made = upload(client, ada, "brief.pdf", pdf("Count the birds")).json()
        client.post(
            "/sandbox/goal",
            headers=ada,
            json={"files": [{"id": made["id"], "version": 1}]},
        ).raise_for_status()

        # The scripted planner reads the goal, asks, and may not plan until answered.
        path = f"/files/{made['id']}/1/text"
        read = client.get(path, headers=bot).json()
        assert "Count the birds" in read["text"] and read["next"] is None
        assert client.get(path, headers=bot).json() == read  # kept, not read again
        asked = {"questions": ["Which birds?"], "assumptions": ["Only this garden."]}
        client.post("/plan/goal-check", headers=bot, json=asked).raise_for_status()
        plan = {"key": "p", "rationale": "Count", "tasks": [spec("count")]}
        assert client.post("/plan/proposals", headers=bot, json=plan).status_code == 409
        [check] = client.get("/plan/goal-check", headers=ada).json()
        settle = f"/plan/goal-check/{check['mission_revision']}"
        assert (
            client.post(settle, headers=bot, json={"assume": True}).status_code == 403
        )
        assert client.post(settle, headers=ada, json={}).status_code == 422
        client.post(
            settle, headers=ada, json={"answers": ["Sparrows"]}
        ).raise_for_status()
        client.post("/plan/proposals", headers=bot, json=plan).raise_for_status()
        assert client.get("/plan/goal-check", headers=bot).json()[0]["state"] == (
            "answered"
        )


def test_a_restricted_file_is_read_by_nobody_without_access(client):
    room = create(client)
    with (
        client.websocket_connect("/stream") as owner,
        client.websocket_connect("/stream") as worker,
    ):
        ada, _ = key_join(owner, room, "Owner", room["api_key"], True)
        key = client.post(
            "/keys", json={"name": "Bot"}, headers={**ada, "X-Owner": room["owner"]}
        ).json()["api_key"]
        bot, _ = key_join(worker, room, "Bot", key, False)
        made = upload(
            client, ada, "secret.pdf", pdf("Hidden"), **{"X-Restricted": "true"}
        )
        path = f"/files/{made.json()['id']}/1/text"
        assert client.get(path, headers=ada).json()["status"] == "ok"
        assert client.get(path, headers=bot).status_code == 403
