"""Generate a fresh protected-room fixture using the pinned pre-M4 source."""

import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import psycopg

import recovery
import schema
from core.local_db import local
from server import StorageBackend

BASELINE = "9ab8ea50695afde8f7be62a124d684f3fb690a86"

SEED = """
from fastapi.testclient import TestClient
import server

with TestClient(server.app) as c:
    room=c.post("/sandboxes",json={"security":"key","name":"Alex"}).raise_for_status().json()
    with c.websocket_connect("/stream") as ws:
        ws.send_json({"sandbox_id":room["sandbox_id"],"name":"Alex","human":True,"api_key":room["api_key"]})
        h={"Authorization":ws.receive_json()["authorization"]}
        c.post("/files",headers={**h,"X-Filename":"notice.txt"},content=b"demo").raise_for_status()
        state=c.post("/missions",headers=h,json={"key":"first"}).raise_for_status().json()
        path="/missions/"+state["id"]
        for cmd in [{"action":"choose","selected":"B","reason":"Confirmed"},{"action":"verify"}]:
            state=c.post(path,headers=h,json={**cmd,"revision":state["revision"]}).raise_for_status().json()
        assert state["status"]=="accepted"
"""


def main():
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        data = root / "db"
        names = subprocess.check_output(
            ["git", "ls-tree", "--name-only", BASELINE], text=True
        ).splitlines()
        for name in names:
            if name.endswith(".py"):
                (root / name).write_bytes(
                    subprocess.check_output(["git", "show", BASELINE + ":" + name])
                )
        runtime = root / "runtime"
        runtime.mkdir(mode=0o700)
        env = {
            "PATH": os.environ["PATH"],
            "HOME": tmp,
            "PG_LOCAL_DIR": str(data),
            "XDG_RUNTIME_DIR": str(runtime),
        }
        subprocess.run(
            [sys.executable, "-c", SEED], cwd=root, env=env, check=True, timeout=60
        )
        with local(data) as url:
            with psycopg.connect(url) as db:
                before = recovery.inventory(db)
                assert before["versions"] == before["missions"] == 1
                assert db.execute("select to_regclass('mesh_schema')").fetchone() == (
                    None,
                )
            backend = StorageBackend()
            for _ in range(2):
                backend.setup(url)
                with backend.connect() as db:
                    assert db.execute(
                        "select revision from mesh_schema"
                    ).fetchone() == (schema.VERSION,)
                    assert recovery.inventory(db) == before
                    assert db.execute("select security from rooms").fetchone() == (
                        "key",
                    )
                    assert db.execute(
                        "select count(*) from member_keys"
                    ).fetchone() == (1,)
            print(
                "M3 protected room, file and accepted mission survived migration and repeated setup"
            )


if __name__ == "__main__":
    main()
