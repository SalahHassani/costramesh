from test_membership import create, key_join


def test_browser_and_authenticated_response_headers(client):
    page = client.get("/").raise_for_status()
    assert "frame-ancestors 'none'" in page.headers["Content-Security-Policy"]
    assert page.headers["X-Frame-Options"] == "DENY"
    assert (
        client.get("/mission_workspace.js").headers["X-Content-Type-Options"]
        == "nosniff"
    )
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers, _ = key_join(ws, room, "Owner", room["api_key"], True)
        response = client.get("/workspace", headers=headers).raise_for_status()
        assert response.headers["Cache-Control"] == "no-store"


def test_invalid_requests_omit_submitted_secrets(client):
    body_value = "synthetic-pending-membership-value"
    response = client.post(
        "/membership/requests/12345678-1234-1234-1234-123456789012/status",
        json={"api_key": body_value * 8},
    )
    assert response.status_code == 422
    assert response.headers["Cache-Control"] == "no-store"
    assert body_value not in response.text
    assert response.json()["detail"][0]["loc"] == ["body", "api_key"]

    header_value = "synthetic-provider-header-value"
    response = client.put(
        "/agents/12345678-1234-1234-1234-123456789012/credential",
        headers={
            "Authorization": "Bearer synthetic-session",
            "X-Provider-Key": header_value * 160,
        },
    )
    assert response.status_code == 422
    assert header_value not in response.text
    assert response.json()["detail"][0]["loc"] == ["header", "x-provider-key"]
