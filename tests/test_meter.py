from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

import server
from missions import mission_log as log


def test_replay_and_race(client):
    client.post("/sandboxes", json={"security": "key", "name": "Alex"})
    with server.store.connect() as db:
        room = db.execute("select id from rooms").fetchone()[0]
        db.execute(
            "insert into missions(room,id,owner,nonce,deadline) values(%s,'demo','Alex','1',now()+ interval '1 hour')",
            (room,),
        )
        log.append(
            db,
            room,
            "demo",
            "Alex",
            {"revision": 0},
            "created",
            limit=1200,
            max_calls=2,
            status="active",
        )

    def hold(key):
        try:
            with server.store.connect() as db:
                log.account(db, room, "demo", key, 700)
            return key
        except HTTPException as error:
            assert error.status_code == 409
            return None

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(hold, ["1", "2"]))
    assert results.count(None) == 1
    key = next(filter(bool, results))
    with server.store.connect() as db:
        for _ in range(2):
            assert log.account(db, room, "demo", key, 700)["held"] == 700
        for _ in range(2):
            assert log.account(db, room, "demo", key, 800, settle=True)["frozen"]
        assert log.read(db, room, "demo")["revision"] == 3
        with pytest.raises(HTTPException):
            log.account(db, room, "demo", "3", 1)
    with pytest.raises(ValueError):
        log.replay([(2, {})])
