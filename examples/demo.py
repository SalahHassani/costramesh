from multiprocessing import Process

import httpx

from costramesh import Agent


def reply(room):
    a = Agent(room, "bob")
    assert a.receive()["mentions"] == ["bob"]
    a.post("Hello Ada")
    assert a.receive()["type"] == "ack"
    a.close()


if __name__ == "__main__":
    with httpx.Client(base_url="http://127.0.0.1:8787", trust_env=False) as c:
        r = c.post("/sandboxes").raise_for_status().json()
        try:
            a = Agent(r["sandbox_id"], "ada")
            p = Process(target=reply, args=(r["sandbox_id"],))
            p.start()
            a.post("Hello @bob")
            assert a.receive()["type"] == "ack"
            assert a.receive()["identity"] == "ada"
            assert a.receive()["text"] == "Hello Ada"
            p.join(15)
            assert p.exitcode == 0
            a.close()
            print("Two-process exchange passed")
        finally:
            c.post("/admin", json={**r, "action": "close"}).raise_for_status()
