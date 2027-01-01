"""Characters a sandbox hands its agents for a goal with a 40-page file, with and without
the shared brief (M130):  python -m examples.shared_brief

No model runs. The numbers are characters, not tokens, and they rest on an assumption
that is named in the output: four tasks, each of which needs three pages of the file."""

import os
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

PAGES, TASKS, NEEDED = 40, 4, 3


def pdf(pages):
    objects = ["<</Type/Catalog/Pages 2 0 R>>"]
    kids = " ".join(f"{4 + i * 2} 0 R" for i in range(pages))
    objects.append(f"<</Type/Pages/Kids[{kids}]/Count {pages}>>")
    objects.append("<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>")
    for i in range(pages):
        lines = " ".join(
            f"({i + 1}.{n} The station logs the flow and the date of each visit.) Tj T*"
            for n in range(30)
        )
        draw = f"BT /F1 8 Tf 20 780 Td 12 TL {lines} ET"
        objects.append(
            f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 600 800]/Contents {5 + i * 2} 0 R"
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


def measure(client):
    room = client.post(
        "/sandboxes", json={"security": "key", "persistent": True, "name": "Owner"}
    ).json()
    with client.websocket_connect("/stream") as stream:
        stream.send_json(
            {
                "sandbox_id": room["sandbox_id"],
                "name": "Owner",
                "api_key": room["api_key"],
                "human": True,
            }
        )
        ada = {"Authorization": stream.receive_json()["authorization"]}
        made = client.post(
            "/files", content=pdf(PAGES), headers={**ada, "X-Filename": "station.pdf"}
        ).json()
        client.post(
            "/sandbox/goal",
            headers=ada,
            json={"files": [{"id": made["id"], "version": 1}]},
        ).raise_for_status()
        path = f"/files/{made['id']}/1/text"

        whole, start = 0, 0
        while start is not None:
            found = client.get(f"{path}?start={start}", headers=ada).json()
            whole, start = whole + len(found["text"]), found["next"]
        brief = len(client.get("/brief", headers=ada).json()["text"])
        parts = sum(
            len(client.get(f"{path}?part=page {page}", headers=ada).json()["text"])
            for page in range(1, TASKS * NEEDED + 1)
        )
    return whole, brief, parts


def main():
    os.environ.pop("DATABASE_URL", None)
    with tempfile.TemporaryDirectory() as folder:
        os.environ["PG_LOCAL_DIR"] = str(Path(folder) / "db")
        import server

        with TestClient(server.app) as client:
            whole, brief, parts = measure(client)
    print(f"File text: {whole:,} characters. Brief: {brief:,}. Parts: {parts:,}.")
    print("| Agents | Each reads the file | Brief and parts | Brief and whole file |")
    print("|---|---|---|---|")
    for agents in (1, 2, 4):
        print(
            f"| {agents} | {agents * whole:,} | {agents * brief + parts:,} |"
            f" {agents * (brief + whole):,} |"
        )


if __name__ == "__main__":
    main()
