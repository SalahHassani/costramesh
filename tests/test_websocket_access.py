import pytest
from starlette.websockets import WebSocketDisconnect

from security.websocket_access import Admission, normalize_origin


def test_browser_origins_and_native_clients(client, monkeypatch):
    room = client.post("/sandboxes").raise_for_status().json()

    def join(headers):
        with client.websocket_connect("/stream", headers=headers) as ws:
            ws.send_json({"sandbox_id": room["sandbox_id"], "name": "Viewer"})
            return ws.receive_json()["type"]

    assert join({"origin": "http://testserver"}) == "joined"
    assert join({}) == "joined"
    with pytest.raises(WebSocketDisconnect) as denied:
        join({"origin": "https://unrelated.example"})
    assert denied.value.code == 1008

    monkeypatch.setenv("MESH_BROWSER_ORIGINS", "https://workspace.example")
    assert join({"origin": "https://workspace.example"}) == "joined"
    with pytest.raises(WebSocketDisconnect):
        join({"origin": "http://testserver"})


def test_socket_capacity_and_origin_normalization():
    gate = Admission(total=2, per_peer=1)
    assert gate.acquire("first")
    assert not gate.acquire("first")
    assert gate.acquire("second")
    assert not gate.acquire("third")
    gate.release("first")
    assert gate.acquire("third")
    assert normalize_origin("https://WORKSPACE.example") == (
        "https",
        "workspace.example",
        443,
    )
    for invalid in (
        "null",
        "https://workspace.example/path",
        "https://workspace.example:0",
    ):
        assert normalize_origin(invalid) is None
