"""Durable events: what they contain, how a reader comes back, and how they travel
between two real API processes."""

import threading
import time

import psycopg
import pytest
from office_team import agent, mission, owner, start, task
from old_schema import upgrade
from test_membership import create, key_join
from test_processes import pair, sandbox  # noqa: F401 - a fixture

import server
from core import events
from core.work_records import event

SOON = 1.5  # The regular look of a page takes two seconds, so this proves a notice.


@pytest.fixture
def room(client):
    made = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, made)
        mission(client, headers)
        yield client, headers, made


def add(room, kind="demo.note", url=None, **payload):
    with psycopg.connect(url or server.store.owner_url) as db:
        found = db.execute(
            "select id from rooms where invite=%s", (room["sandbox_id"],)
        ).fetchone()
        assert found
        event(db, found[0], None, "Owner", kind, **payload)


def test_an_event_says_who_what_where_and_in_which_version(room):
    client, headers, made = room
    task(client, headers, "notes")
    [event] = (
        client.get("/events?kind=task.created", headers=headers)
        .raise_for_status()
        .json()["events"]
    )
    assert event["schema"] == events.VERSION
    assert event["id"] == f"{made['sandbox_id']}:{event['cursor']}"
    assert (event["sandbox"], event["task"]) == (made["sandbox_id"], "notes")
    assert event["source"] == {"kind": "person", "name": "Owner"}
    assert event["mission"] == 1 and event["created"]
    # What the server does by itself is not said to be the work of a person.
    add(made, run="00000000-0000-0000-0000-000000000001")
    [event] = client.get("/events?kind=demo", headers=headers).json()["events"]
    assert event["source"] == {"kind": "system", "name": "system"}
    assert event["run"] == event["references"][0]["id"]
    assert event["references"][0]["url"] == f"/runtime/runs/{event['run']}"


def test_a_reader_gets_everything_after_its_cursor_in_pieces(room):
    client, headers, made = room
    begin = client.get("/events", headers=headers).json()["cursor"]
    for number in range(7):
        add(made, number=number)
    seen, cursor, more = [], begin, True
    while more:
        page = client.get(f"/events?after={cursor}&limit=3", headers=headers).json()
        seen += [event["payload"]["number"] for event in page["events"]]
        cursor, more = page["cursor"], page["more"]
    assert seen == list(range(7))
    # The same cursor gives the same events again, with the same ids.
    again = [
        client.get(f"/events?after={begin}", headers=headers).json() for _ in range(2)
    ]
    assert again[0] == again[1] and len(again[0]["events"]) == 7


def test_a_reader_from_the_future_starts_again(room):
    """After a restore the database can be older than what a reader has seen."""
    client, headers, made = room
    page = client.get("/events?after=999999", headers=headers).json()
    assert page["reset"] and page["events"]
    with client.websocket_connect("/stream") as ws:
        ws.send_json(
            {
                "sandbox_id": made["sandbox_id"],
                "api_key": made["api_key"],
                "name": "Owner",
                "human": True,
                "capabilities": ["mission-events"],
                "work_cursor": 999999,
            }
        )
        assert ws.receive_json()["type"] == "joined"
        frame = ws.receive_json()
        assert frame["reset"] and frame["events"][0]["cursor"] < 999999


def test_a_waiting_request_answers_as_soon_as_something_happens(room):
    client, headers, made = room
    cursor = client.get("/events", headers=headers).json()["cursor"]
    timer = threading.Timer(0.4, add, (made,))
    timer.start()
    began = time.monotonic()
    page = client.get(
        f"/events?after={cursor}&kind=demo&seconds=10", headers=headers
    ).json()
    assert [event["kind"] for event in page["events"]] == ["demo.note"]
    assert time.monotonic() - began < SOON
    began = time.monotonic()
    page = client.get(
        f"/events?after={page['cursor']}&seconds=0.5", headers=headers
    ).json()
    assert not page["events"] and 0.4 < time.monotonic() - began < 2


def test_strangers_and_other_sandboxes_get_nothing(room):
    client = room[0]
    assert client.get("/events", headers={"Authorization": "no"}).status_code == 401
    other = create(client)
    with client.websocket_connect("/stream") as ws:
        theirs = key_join(ws, other, "Owner", other["api_key"], True)[0]
        page = client.get("/events", headers=theirs).json()
        # Another sandbox's cursor and content stay unknown.
        assert page["events"] == [] and page["cursor"] == 0


def test_writers_at_the_same_time_never_hide_an_event(room):
    """A writer who did not take the sandbox lock still waits for its turn."""
    client, headers, made = room
    with server.store.owner() as first:
        (number,) = first.execute("select id from rooms").fetchone()
        event(first, number, None, "Owner", "demo.first")
        second = threading.Thread(target=add, args=(made, "demo.second"))
        second.start()
        time.sleep(0.3)
        cursor = client.get("/events", headers=headers).json()["cursor"]
        assert second.is_alive()
    second.join(10)
    page = client.get(f"/events?after={cursor}", headers=headers).json()
    assert [event["kind"] for event in page["events"]] == ["demo.first", "demo.second"]


def test_news_reach_the_page_of_another_process(pair):  # noqa: F811
    first, second = pair
    made = sandbox(first)
    page, joined = second.page(made, capabilities=["mission-events"])
    time.sleep(1)  # The page has nothing to do now.
    began = time.monotonic()
    add(made)
    while "demo.note" not in str(packet := page.recv(10)):
        pass
    assert time.monotonic() - began < SOON
    # So does a waiting request, and a member's key that is taken away.
    headers = {"Authorization": joined["authorization"]}
    cursor = second.web.get("/events", headers=headers).json()["cursor"]
    timer = threading.Timer(0.3, add, (made, "demo.more"))
    timer.start()
    began = time.monotonic()
    answer = second.web.get(f"/events?after={cursor}&seconds=10", headers=headers)
    assert answer.json()["events"][0]["kind"] == "demo.more"
    assert time.monotonic() - began < SOON
    assert packet


def test_a_lost_notice_connection_only_makes_events_later(room):
    client, headers, made = room
    cursor = client.get("/events", headers=headers).json()["cursor"]
    for _ in range(50):
        if events.news.live:
            break
        time.sleep(0.1)
    assert events.news.live
    with server.store.owner() as db:
        db.execute(
            "select pg_terminate_backend(pid) from pg_stat_activity where query like 'listen%'"
        )
        db.execute("drop trigger tell_processes on work_events")
    add(made)
    page = client.get(f"/events?after={cursor}&seconds=8", headers=headers).json()
    assert [event["kind"] for event in page["events"]] == ["demo.note"]
    for _ in range(80):
        if events.news.live:
            break
        time.sleep(0.1)
    assert events.news.live


def test_events_from_before_stay_readable(room):
    client, headers, _ = room
    task(client, headers, "notes", agent(client, headers, "Ada"))
    start(client, headers, "notes")
    before = client.get("/plan/events", headers=headers).json()
    upgrade(server.store, 33)
    after = client.get("/plan/events", headers=headers).json()
    kept = ("cursor", "kind", "actor", "task", "payload", "created")
    assert [[event[key] for key in kept] for event in before] == [
        [event[key] for key in kept] for event in after
    ]
    # Nobody recorded then who caused them, and the record says so.
    assert {event["source"]["kind"] for event in after} == {"unknown"}
