from concurrent.futures import ThreadPoolExecutor

import pytest

from missions.git_fixture import FILES, build, overlaps


def test_three_disposable_branches():
    paths = ["notice/format.py", "notice/render.py", "notice/format.py"]

    def stage(i):
        p = paths[i]
        return build(FILES, p, FILES[p] + f"# worker {i}\n", str(i))

    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(stage, range(3)))
    assert len({r["base"] for r in results}) == 1
    assert len({r["branch"] for r in results}) == 3
    for i, r in enumerate(results):
        assert f"+# worker {i}" in r["diff"]
        assert not any(d["missing"] for d in r["dependencies"])
    assert overlaps("notice/", paths[0]) and not overlaps(paths[0], paths[1])
    assert build(FILES, paths[0], "# missing\n", "test")["dependencies"][0]["missing"]
    for path in ["../secret", "/tmp/x", ".git/config", "notice/../notice/format.py"]:
        with pytest.raises(ValueError):
            build(FILES, path, "x", "test")


def send(ws, action, item=None, value=""):
    from uuid import uuid4

    key = uuid4().hex
    item = item or {}
    ws.send_json(
        {
            "action": action,
            "key": key,
            "id": item.get("id", ""),
            "revision": item.get("revision", 0),
            "value": value,
        }
    )
    while True:
        reply = ws.receive_json()
        if reply.get("key") == key:
            assert reply["type"] == "ack", reply
            return reply["id"]


def test_coding_review(client):
    from test_room import key_join

    def create():
        return client.post(
            "/sandboxes", json={"security": "key", "name": "Admin"}
        ).json()

    room = create()
    other = create()
    with (
        client.websocket_connect("/stream") as a,
        client.websocket_connect("/stream") as b,
        client.websocket_connect("/stream") as c,
        client.websocket_connect("/stream") as d,
    ):
        h, _ = key_join(a, room, "Admin", room["api_key"], True)
        auth = {**h, "X-Owner": room["owner"]}
        outsider, _ = key_join(c, other, "Admin", other["api_key"], True)

        def issue(ws, name, role):
            token = client.post(
                "/keys", headers=auth, json={"name": name, "role": role}
            ).json()["api_key"]
            return key_join(ws, room, name, token)[0]

        worker = issue(b, "Worker", "worker")
        observer = issue(d, "Guest", "observer")
        assert client.get("/coding", headers=observer).status_code == 403

        def board(tid):
            return next(
                t for t in client.get("/tasks", headers=h).json() if t["id"] == tid
            )

        def command(name, headers=worker, **kwargs):
            return client.post("/coding/" + name, headers=headers, json=kwargs)

        tid = send(a, "create", value="Test")
        send(b, "claim", board(tid))
        item = board(tid)
        path = "notice/format.py"

        def claim():
            return (
                command("claim", task=tid, revision=item["revision"], scope="notice/")
                .raise_for_status()
                .json()
            )

        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(claim) for _ in range(2)]
            first, second = [j.result() for j in jobs]
        assert first == second
        lease = {"task": tid, "lease": first["lease"]}
        assert command("release", outsider, **lease).status_code == 409

        def stage(text, previous=None):
            return (
                command(
                    "stage", **lease, head=0, path=path, text=text, previous=previous
                )
                .raise_for_status()
                .json()
            )

        def apply(change, headers=h):
            return command(
                "apply",
                headers,
                **lease,
                head=0,
                candidate=change["id"],
                digest=change["digest"],
            )

        bad = stage("def renamed(): pass\n")
        assert apply(bad).status_code == 409
        good = stage(FILES[path] + "# reviewed\n", bad["id"])
        assert apply(bad).status_code == 409
        assert apply(good, worker).status_code == 403
        assert (
            client.get("/coding/changes/" + good["id"], headers=outsider).status_code
            == 404
        )
        assert apply(good).json()["head"] == 1
        assert apply(good).status_code == 409
        assert command("release", **lease).status_code == 409
        assert not client.get("/coding", headers=h).json()["claims"]
        claim()
        send(b, "handoff", board(tid), "Admin")
        assert not client.get("/coding", headers=h).json()["claims"]
        send(a, "accept", board(tid))
        assert command(
            "claim", h, task=tid, revision=board(tid)["revision"], scope=path
        ).is_success
        send(a, "cancel", board(tid))
        assert not client.get("/coding", headers=h).json()["claims"]
        tid = send(a, "create", value="Next")
        send(b, "claim", board(tid))
        item = board(tid)
        old = claim()
        import server

        with server.store.connect() as db:
            db.execute("update code_leases set expires=now()")
        assert claim()["lease"] != old["lease"]
        assert command("release", task=tid, lease=old["lease"]).status_code == 409
        client.post(
            "/keys/revoke", headers=auth, json={"name": "Worker"}
        ).raise_for_status()
        assert not client.get("/coding", headers=h).json()["claims"]
