"""Agents with their own protocol: A2A on another system, ACP here, and MCP clients."""

# ruff: noqa: F811

import argparse
import base64
import contextlib
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psutil  # type: ignore[import-untyped]
import pytest
from gateway_worker import WORK, Worker, archive, connect
from office_team import agent, control, start, task
from test_external_worker import desk  # noqa: F401

from bridges import mcp_agent, remote
from bridges import worker as supervisor
from bridges.runtimes import A2A, ACP, RUNTIMES, Options, parse_report
from examples.worker_check import Check

AGENT = Path(__file__).with_name("scripted_acp.py")


class Service:
    """An A2A agent with scripted answers. It keeps every request."""

    def __init__(self, version="1.0"):
        self.version = version
        self.seen: list = []
        self.answers: list = []
        self.redirect, self.auth = "", ""
        self.card: dict = {"name": "Translator", "version": "2.4.0"}
        self.raw: object = None
        self.direct: list = []
        service = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def reply(self, body, status=200):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self.reply(service.card)

            def do_POST(self):
                size = int(self.headers["Content-Length"])
                body = json.loads(self.rfile.read(size))
                if service.redirect:
                    self.send_response(307)
                    self.send_header("Location", service.redirect)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if (
                    service.auth
                    and self.headers["Authorization"] != "Bearer " + service.auth
                ):
                    self.reply({}, 401)
                    return
                service.seen.append((body, dict(self.headers)))
                if service.raw is not None:
                    answer = {"jsonrpc": "2.0", "id": body["id"], "result": service.raw}
                    self.reply(answer)
                    return
                result = service.answer(body)
                self.reply({"jsonrpc": "2.0", "id": body["id"], "result": result})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/a2a"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, body):
        old = self.version == "0.3"
        name = body["method"].rsplit("/", 1)[-1].lower()
        if self.direct:
            message = {"kind": "message", "contextId": "ctx-1", "parts": self.direct}
            return message if old else {"message": message}
        state = "working" if name.startswith("send") else self.answers[0]["state"]
        found: dict = {
            "id": "task-1",
            "contextId": "ctx-1",
            "status": {"state": state if old else self.word(state)},
        }
        if not name.startswith("send"):
            step = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
            if step.get("says"):
                found["status"]["message"] = {"parts": [self.part(step["says"])]}
            found["artifacts"] = [{"parts": step.get("parts", [])}]
        if old:
            return {"kind": "task", **found}
        return {"task": found} if name.startswith("send") else found

    @staticmethod
    def word(state):
        return "TASK_STATE_" + state.upper().replace("-", "_")

    def part(self, text):
        return (
            {"kind": "text", "text": text} if self.version == "0.3" else {"text": text}
        )

    def methods(self):
        return [body["method"] for body, _ in self.seen]


@pytest.fixture
def service():
    made = []

    def build(**values):
        made.append(Service(**values))
        return made[-1]

    yield build
    for item in made:
        item.server.shutdown()


def chosen(**values):
    base = {
        "agent_url": "",
        "a2a_version": "1.0",
        "agent_token_env": "",
        "agent_command": "",
        "allow_commands": False,
        "pass_env": [],
    }
    return argparse.Namespace(**{**base, **values})


def worker(desk, name, **values):
    options = chosen(**values)
    tool = RUNTIMES[name]()
    tool.configure(options)
    return supervisor.Worker(
        supervisor.Gateway(desk.client, desk.token),
        tool,
        desk.folder / name,
        Options("", options.allow_commands),
        extra=options.pass_env,
    )


def reported(run):
    return run["checkpoint"]["submission"]


@pytest.mark.parametrize("version", ["1.0", "0.3"])
def test_a_remote_agent_does_a_task_and_returns_files(desk, service, version):
    remote_agent = service(version=version)
    data = base64.b64encode(b"hello").decode()
    file = (
        {"kind": "file", "file": {"name": "../../out.txt", "bytes": data}}
        if version == "0.3"
        else {"raw": data, "filename": "../../out.txt", "mediaType": "text/plain"}
    )
    link = (
        {"kind": "file", "file": {"name": "big.bin", "uri": "http://127.0.0.1/x"}}
        if version == "0.3"
        else {"url": "http://127.0.0.1/x", "filename": "big.bin"}
    )
    remote_agent.answers = [
        {"state": "working", "says": "Half done"},
        {"state": "completed", "parts": [remote_agent.part("Translated"), file, link]},
    ]
    rid = desk.ask("translate", "Translate hello")
    tool = worker(desk, "a2a", agent_url=remote_agent.url, a2a_version=version)
    assert tool.run(once=True) == ""
    result = reported(desk.run(rid))
    assert result["summary"] == "Translated"
    assert "plain text" in result["limitations"] and "big.bin" in result["limitations"]
    assert [item["name"] for item in result["artifacts"]] == ["out.txt"]
    first, headers = remote_agent.seen[0]
    assert headers.get("A2A-Version") == (None if version == "0.3" else "1.0")
    assert first["method"] == ("message/send" if version == "0.3" else "SendMessage")
    sent = first["params"]["message"]["parts"][0]["text"]
    assert "Translate hello" in sent and "another system" in sent
    (state,) = desk.client.get("/gateway", headers=desk.headers).json()
    assert (state["workers"][0]["runtime"], state["workers"][0]["version"]) == (
        "a2a",
        "2.4.0",
    )


@pytest.mark.parametrize("version", ["1.0", "0.3"])
def test_a_remote_agent_may_answer_at_once(desk, service, version):
    remote_agent = service(version=version)
    link = {"url": "http://127.0.0.1/x", "filename": "big.bin"}
    remote_agent.direct = [remote_agent.part("Hallo"), link]
    rid = desk.ask("translate", "Translate hello")
    url = remote_agent.url
    worker(desk, "a2a", agent_url=url, a2a_version=version).run(once=True)
    result = reported(desk.run(rid))
    assert result["summary"] == "Hallo" and "big.bin" in result["limitations"]
    assert len(remote_agent.seen) == 1


def test_a_remote_question_continues_the_same_task(desk, service):
    remote_agent = service()
    remote_agent.answers = [{"state": "input-required", "says": "Which language?"}]
    rid = desk.ask("translate", "Translate hello")
    tool = {"agent_url": remote_agent.url}
    worker(desk, "a2a", **tool).run(once=True)
    run = desk.run(rid)
    assert (run["state"], run["checkpoint"]["reason"]) == (
        "waiting_for_human",
        "Which language?",
    )
    control(
        desk.client, desk.headers, rid, "answer", message="German"
    ).raise_for_status()
    report = {"outcome": "submit", "summary": "Hallo", "limitations": ""}
    remote_agent.answers = [{"state": "completed", "says": json.dumps(report)}]
    worker(desk, "a2a", **tool).run(once=True)
    assert reported(desk.run(rid))["summary"] == "Hallo"
    sent = [b for b, _ in remote_agent.seen if b["method"] == "SendMessage"]
    assert sent[1]["params"]["message"]["taskId"] == "task-1"


@pytest.mark.parametrize("state", ["failed", "rejected", "auth-required", "canceled"])
def test_a_remote_failure_is_a_block_with_its_reason(desk, service, state):
    remote_agent = service()
    remote_agent.answers = [{"state": state, "says": "No quota"}]
    rid = desk.ask("translate", "Translate hello")
    worker(desk, "a2a", agent_url=remote_agent.url).run(once=True)
    run = desk.run(rid)
    assert run["state"] == "failed" and "No quota" in run["checkpoint"]["reason"]


def test_a_cancelled_run_is_cancelled_on_the_other_side(desk, service):
    remote_agent = service()
    remote_agent.answers = [{"state": "working", "says": "Busy"}]
    rid = desk.ask("translate", "Translate hello")
    tool = worker(desk, "a2a", agent_url=remote_agent.url)
    register = tool.register

    def quick():
        register()
        tool.beating = 0.2

    tool.register = quick
    thread = threading.Thread(target=tool.run, args=(True,))
    thread.start()
    desk.wait(lambda: "GetTask" in remote_agent.methods())
    control(desk.client, desk.headers, rid, "cancel").raise_for_status()
    thread.join(20)
    assert not thread.is_alive()
    assert remote_agent.methods()[-1] == "CancelTask"


def test_the_token_goes_only_to_the_chosen_address(desk, service, monkeypatch):
    remote_agent, thief = service(), service()
    remote_agent.auth = "a-long-secret-token-1234"
    remote_agent.answers = [
        {"state": "completed", "says": "Token a-long-secret-token-1234"}
    ]
    monkeypatch.setenv("AGENT_TOKEN", remote_agent.auth)
    rid = desk.ask("one", "Do it")
    options = {"agent_url": remote_agent.url, "agent_token_env": "AGENT_TOKEN"}
    tool = worker(desk, "a2a", **options)
    assert "a-long-secret" not in " ".join(tool.runtime.target)
    tool.gateway.secrets += (remote_agent.auth,)
    tool.run(once=True)
    assert reported(desk.run(rid))["summary"] == "Token [removed]"
    remote_agent.redirect = thief.url
    rid = desk.ask("two", "Do it")
    worker(desk, "a2a", **options).run(once=True)
    assert desk.run(rid)["state"] == "failed" and not thief.seen


@pytest.mark.parametrize(
    "url", ["http://example.com/a2a", "https://me:pw@example.com", "file:///etc/passwd"]
)
def test_unsafe_addresses_are_refused(url):
    with pytest.raises(remote.Failure):
        remote.check_address(url)


def test_project_code_never_leaves_for_another_system(desk, service):
    client, headers = desk.client, desk.headers
    project = client.post(
        "/projects?name=App", headers=headers, content=archive(app_py="print()\n")
    ).json()["id"]
    task(client, headers, "code", desk.aid)
    client.post(
        f"/projects/{project}/workspaces",
        headers=headers,
        json={"task": "code", "agent": desk.aid, "profile": "python"},
    ).raise_for_status()
    rid = start(client, headers, "code", allow_provider=True)
    remote_agent = service()
    worker(desk, "a2a", agent_url=remote_agent.url).run(once=True)
    run = desk.run(rid)
    assert run["state"] == "failed" and "cannot get project code" in str(run)
    assert not remote_agent.seen


def test_an_acp_agent_works_within_the_answers_it_gets(desk):
    command = f"{sys.executable} {AGENT}"
    rid = desk.ask(
        "acp", "PERMISSIONS", external={"access": "write", "commands": False}
    )
    worker(desk, "acp", agent_command=command, allow_commands=True).run(once=True)
    result = reported(desk.run(rid))
    assert json.loads(result["summary"]) == {
        "edit": "yes",
        "escape": "no",
        "unplaced": "no",
        "run": "no",
        "fetch": "no",
        "leak": True,
        "terminal": True,
        "write": True,
    }
    assert [item["name"] for item in result["artifacts"]] == ["new.txt"]
    control(
        desk.client, desk.headers, rid, "revise", message="PLAIN"
    ).raise_for_status()
    worker(desk, "acp", agent_command=command, allow_commands=True).run(once=True)
    # The repeated history of the loaded session is not part of the answer.
    assert "OLD WORDS" not in reported(desk.run(rid))["summary"]


def test_a_read_only_acp_run_writes_nothing(desk):
    rid = desk.ask("acp", "Look", external={"access": "read", "commands": False})
    command = f"{sys.executable} {AGENT}"
    worker(desk, "acp", agent_command=command, allow_commands=True).run(once=True)
    result = reported(desk.run(rid))
    assert json.loads(result["summary"]) == {"write": False}
    assert "artifacts" not in result


def test_a_card_says_what_the_agent_is_and_never_what_it_may_do(desk, service):
    remote_agent = service()
    remote_agent.card |= {
        "supportedInterfaces": [
            {"url": "x", "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}
        ],
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain", "image/png"],
        "skills": [{"name": "Translate, <b>legal</b> text"}, {"name": 5}, "odd"],
    }
    tool = RUNTIMES["a2a"]()
    tool.configure(chosen(agent_url=remote_agent.url))
    assert tool.describe() == {
        "inputs": "text/plain",
        "outputs": "text/plain, image/png",
        "skills": "Translate b legal /b text",
    }
    desk.ask("a2a", "Translate")
    remote_agent.answers = [{"state": "completed", "says": "Done"}]
    worker(desk, "a2a", agent_url=remote_agent.url).run(once=True)
    found = desk.client.get("/agent-contracts", headers=desk.headers).json()
    [mine] = [item for item in found if item["runtime"]["id"] == "a2a"]
    skill = "Translate b legal /b text"
    assert mine["capabilities"]["said_by_itself"] == [skill]
    assert not any(
        "Translate" in name
        for level in ("declared", "verified", "granted", "available")
        for name in mine["capabilities"][level]
    )
    assert mine["formats"]["outputs"] == ["text/plain", "image/png"]
    assert mine["cancellation"]["how"] == "asked"
    assert mine["usage_reporting"] == {
        "tokens": False,
        "cost": None,
        "note": "What it uses is unknown, unless its worker reports it.",
    }


@pytest.mark.parametrize(
    "card,reason",
    [
        (
            {
                "supportedInterfaces": [
                    {"protocolBinding": "GRPC", "protocolVersion": "1.0"}
                ]
            },
            "offers GRPC 1.0",
        ),
        ({"protocolVersion": "0.3.0"}, "offers JSONRPC 0.3.0"),
        ({"defaultInputModes": ["audio/wav"]}, "takes no text"),
        ({"supportedInterfaces": 7}, "did not follow its protocol"),
    ],
)
def test_an_agent_that_cannot_be_spoken_to_is_found_out_first(service, card, reason):
    remote_agent = service()
    remote_agent.card = card
    tool = RUNTIMES["a2a"]()
    tool.configure(chosen(agent_url=remote_agent.url))
    with pytest.raises(RuntimeError, match=reason):
        tool.signed_in()
    assert not remote_agent.seen


@pytest.mark.parametrize(
    "answer",
    [
        {"task": 5},
        {
            "task": {
                "id": "t",
                "status": {"state": "TASK_STATE_COMPLETED"},
                "artifacts": [{"parts": 3}],
            }
        },
        {"message": "x"},
    ],
)
def test_a_malformed_answer_ends_the_run_with_a_reason(desk, service, answer):
    remote_agent = service()
    remote_agent.raw = answer
    rid = desk.ask("a2a", "Translate")
    worker(desk, "a2a", agent_url=remote_agent.url).run(once=True)
    run = desk.run(rid)
    assert run["state"] in ("failed", "ready")
    assert "did not follow its protocol" in json.dumps(run)


def test_a_remote_agent_gets_only_the_requests_its_limit_allows(desk, service):
    remote_agent = service()
    remote_agent.answers = [{"state": "working"}]
    limit = {"scope": "provider", "subject": "a2a", "requests": 2}
    desk.client.put(
        "/usage/limits", headers=desk.headers, json=limit
    ).raise_for_status()
    rid = desk.ask("a2a", "Translate")
    worker(desk, "a2a", agent_url=remote_agent.url).run(once=True)
    # The last one tells the service to stop.
    assert remote_agent.methods() == ["SendMessage", "GetTask", "CancelTask"]
    assert "only 2 requests" in json.dumps(desk.run(rid))
    [used] = desk.client.get("/usage/attempts", headers=desk.headers).json()
    assert (used["requests"], used["state"]) == (3, "unknown")


def acp(desk, name="acp", **values):
    command = f"{sys.executable} {AGENT}"
    made = worker(desk, name, agent_command=command, allow_commands=True)
    for key, value in values.items():
        setattr(made, key, value)
    return made


def test_an_acp_agent_is_asked_before_it_is_ended(desk):
    rid = desk.ask("acp", "LONG", external={"access": "write", "commands": False})
    made = acp(desk)
    done = threading.Thread(target=made.run, kwargs={"once": True})
    done.start()
    folder = desk.folder / "acp" / "runs" / rid / "work"
    desk.wait(lambda: made.jobs and next(iter(made.jobs.values())).process)
    desk.wait(lambda: "Working" in str(desk.run(rid)))
    began = time.monotonic()
    next(iter(made.jobs.values())).stop("Stopped by a person.")
    done.join(20)
    assert not done.is_alive() and time.monotonic() - began < 8
    assert (folder / "heard.txt").read_text() == "stopped in order"


def test_an_acp_agent_that_takes_too_much_is_stopped(desk):
    rid = desk.ask("acp", "HUNGRY", external={"access": "write", "commands": False})
    acp(desk, load=supervisor.Load(processes=8)).run(once=True)
    run = desk.run(rid)
    assert run["state"] == "failed" and "more than 8 processes" in json.dumps(run)
    # Children that left the group of the agent end too.
    assert not [
        item
        for item in psutil.process_iter(["cmdline"])
        if item.info["cmdline"] == ["sleep", "60"] and item.status() != "zombie"
    ]
    rid = desk.ask(
        "acp-memory", "PLAIN LONG", external={"access": "write", "commands": False}
    )
    acp(desk, load=supervisor.Load(memory=1024)).run(once=True)
    assert "of memory" in json.dumps(desk.run(rid))


def test_nonsense_from_an_acp_agent_does_not_stop_the_client(desk):
    rid = desk.ask(
        "acp", "NONSENSE PLAIN", external={"access": "write", "commands": False}
    )
    acp(desk).run(once=True)
    assert reported(desk.run(rid))["summary"] == "It works"


def test_an_acp_agent_needs_trust_and_the_right_version(monkeypatch):
    with pytest.raises(ValueError, match="cannot limit"):
        ACP().configure(chosen(agent_command=str(AGENT)))
    with pytest.raises(ValueError, match="only for claude"):
        A2A("/bin/true")
    tool = ACP()
    tool.configure(
        chosen(agent_command=f"{sys.executable} {AGENT}", allow_commands=True)
    )
    assert tool.version() == "3.2.1" and tool.signed_in()


def test_reports_are_found_in_a_longer_answer():
    job = {"permissions": [], "policy": {"access": "write"}, "context": {}}
    report = {"outcome": "blocked", "summary": "No access", "evidence": "x", "odd": 1}
    text = f"Sure.\n```json\n{json.dumps(report)}\n```"
    found = parse_report(text, job)
    assert found["outcome"] == "blocked" and found["evidence"] == []
    assert "odd" not in found
    assert parse_report('{"outcome": "hack", "summary": "x"}', job)["outcome"] == (
        "submit"
    )
    assert parse_report("  ", job) is None


def test_a_limited_credential_sees_only_its_task(desk):
    client, headers = desk.client, desk.headers
    client.put(
        "/plan/mission",
        headers=headers,
        json={"revision": 1, "objective": "The secret plan of the company"},
    ).raise_for_status()
    agent(client, headers, "Insider", WORK)
    token = client.post(
        f"/gateway/agents/{desk.aid}/credentials",
        headers=headers,
        json={"share": "task"},
    ).json()["token"]
    link = connect(client, headers, "Other")[1]
    link.token = token
    assert link.register().json()["share"] == "task"
    task(client, headers, "one", desk.aid, instructions="Translate hello")
    start(client, headers, "one", allow_provider=True)
    job = link.claim()
    assert job["context"]["instructions"] == "Translate hello"
    seen = json.dumps(job)
    assert "secret plan" not in seen and "Insider" not in seen
    assert job["context"]["teammates"] == [] and job["share"] == "task"
    link.finish(job).raise_for_status()
    (listed,) = [
        c
        for item in client.get("/gateway", headers=headers).json()
        for c in item["credentials"]
        if c["share"] == "task"
    ]
    assert listed["active"]


def test_the_contract_describes_every_worker_route(desk):
    import server
    from agents import gateway

    link = connect(desk.client, desk.headers, "Other")[1]
    found = link.send("GET", "contract").raise_for_status().json()
    told = {item["request"] for item in found["operations"].values()}
    router = gateway.routes(server.access, server.store, server.policy)
    real = {
        f"{next(iter(route.methods))} "
        + route.path.removeprefix("/gateway/worker/").replace("{rid}", "{run}")
        for route in router.routes
        if route.path.startswith("/gateway/worker/")
    }
    assert told == real - {"GET contract"}
    assert "lease" in found and found["operations"]["finish"]["schema"]
    link.token = "wrong"
    assert link.send("GET", "contract").status_code == 401
    newer = {"instance": link.instance, "runtime": "x", "protocol": 2}
    link = connect(desk.client, desk.headers, "Newer")[1]
    assert link.send("POST", "register", json=newer).status_code == 426


@pytest.mark.anyio
async def test_an_mcp_client_does_a_task(desk):
    seat = mcp_agent.Desk(supervisor.Gateway(desk.client, desk.token))
    assert seat.connect()["name"] == "Builder"
    app = mcp_agent.create_server(seat)

    async def use(tool, /, **values):
        content = await app.call_tool(tool, values)
        parts = content[0] if isinstance(content, tuple) else content
        return json.loads(parts[0].text)

    assert (await use("take_task"))["task"] is None
    rid = desk.ask("note", "Write a note")
    job = await use("take_task")
    assert job["context"]["instructions"] == "Write a note" and "lease" not in job
    with pytest.raises(Exception, match="Finish or give back"):
        await use("take_task")
    data = base64.b64encode(b"note").decode()
    await use("return_file", name="note.txt", content_base64=data)
    with pytest.raises(Exception, match="."):
        await use("finish_task", report={"outcome": "win"})
    await use("finish_task", report={"outcome": "submit", "summary": "Done"})
    result = reported(desk.run(rid))
    assert result["artifacts"][0]["name"] == "note.txt"
    with pytest.raises(Exception, match="Take another one"):
        await use("report_progress", note="Late")
    rid = desk.ask("other", "Wait")
    await use("take_task")
    control(desk.client, desk.headers, rid, "cancel").raise_for_status()
    seat.renew()
    with pytest.raises(Exception, match="cancel|stopped|longer|ended"):
        await use("finish_task", report={"outcome": "submit", "summary": "Late"})
    seat.closed.set()


@pytest.mark.parametrize("deaf", [False, True])
def test_the_worker_check_tells_good_and_bad_workers_apart(desk, capsys, deaf):
    def work(link, stop):
        link.register()
        while not stop.wait(0.05):
            if not (job := link.claim()):
                continue
            told = json.dumps(job)
            if "hello.txt" in told:
                link.upload(job, "hello.txt", b"hello").raise_for_status()
            if "Count slowly" in told:
                while not stop.wait(0.1):
                    (told_back,) = link.beat(job).json()["runs"]
                    if not deaf and not told_back["continue"]:
                        break
                continue
            if "which colour" in told and "Turquoise" not in told:
                link.finish(job, "question", "Which colour?").raise_for_status()
            else:
                link.finish(job, summary="Turquoise").raise_for_status()

    @contextlib.contextmanager
    def begin(token):
        link, stop = Worker(desk.client, token), threading.Event()
        thread = threading.Thread(target=work, args=(link, stop))
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()

    def call(method, path, **values):
        reply = desk.client.request(method, path, headers=desk.headers, **values)
        return reply.raise_for_status().json()

    check = Check(call, begin, seconds=8 if not deaf else 4)
    assert check.all() is not deaf
    assert ("FAILED  stops" in capsys.readouterr().out) is deaf
