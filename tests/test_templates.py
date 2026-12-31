"""Mission templates, and results that must prove what their task asks for."""

# ruff: noqa: F811

import contextlib
import copy

import pytest
from gateway_worker import archive
from office_team import agent, control, events, mission, owner, start, task
from test_membership import create, key_join
from test_mixed_team import Team
from test_workspaces import call, desk, open_workspace, run_agent  # noqa: F401

from missions import templates
from missions.template_library import LIBRARY

SMALL: dict = {
    "title": "Greeting",
    "objective": "Greet {{who}}",
    "blanks": [{"name": "who", "label": "Who"}],
    "roles": [{"name": "host", "title": "Host", "instructions": "Be kind to {{who}}."}],
    "tasks": [
        {
            "key": "write",
            "title": "Greet {{who}}",
            "instructions": "Write to {{ who }}",
            "criteria": "Polite",
            "role": "host",
        },
        {
            "key": "send",
            "title": "Check",
            "instructions": "Check it",
            "criteria": "Checked",
            "depends_on": ["write"],
            "contract": {"files": ["{{who}}.md"]},
        },
    ],
}


class Crew(Team):
    def __init__(self, client, headers, room):
        super().__init__(client, headers)
        self.room = room


@pytest.fixture
def team(client):
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        headers = owner(ws, room)
        mission(client, headers, mode="hybrid")
        yield Crew(client, headers, room)


@contextlib.contextmanager
def person(team, name, role):
    key = team.client.post(
        "/keys",
        headers={**team.headers, "X-Owner": team.room["owner"]},
        json={"name": name, "role": role, "human": True, "hours": 1},
    ).json()["api_key"]
    with team.client.websocket_connect("/stream") as ws:
        yield key_join(ws, team.room, name, key, True)[0]


def put(team, key="greeting", version=0, **changes):
    return team.client.put(
        f"/templates/{key}",
        headers=team.headers,
        json={"version": version, "template": {**copy.deepcopy(SMALL), **changes}},
    )


def use(team, key="greeting", action="start", **values):
    body = {"values": {"who": "Ada"}, **values}
    if action == "start":
        body = {"key": "request-1", "revision": 1, **body}
    return team.client.post(
        f"/templates/{key}/{action}", headers=team.headers, json=body
    )


def accept(team, rid, **values):
    return control(team.client, team.headers, rid, "accept", **values)


@pytest.mark.parametrize("key", LIBRARY)
def test_every_built_in_template_makes_a_valid_mission(team, key):
    template = templates.Template.model_validate(LIBRARY[key])
    values = {blank.name: f"Text for {blank.name}" for blank in template.blanks}
    made = use(
        team,
        key,
        values=values,
        roles={role.name: team.claude for role in template.roles},
    ).raise_for_status()
    assert made.json()["without_agent"] == []
    tasks = {item["key"]: item for item in team.get("/plan/tasks")}
    assert set(tasks) == {step.key for step in template.tasks}
    assert "{{" not in str(tasks) + str(team.get("/plan/mission"))
    assert all(item["status"] == "waiting" for item in tasks.values())
    # Nothing starts without a person.
    assert team.get("/runtime/runs") == [] and team.claude_worker.claim() is None
    # A review of its own work is no use, so no template asks the author for one.
    assert any(item["reviews"] for item in tasks.values())


def test_a_template_becomes_a_mission_with_roles(team):
    put(team).raise_for_status()
    seen = use(team, action="preview", roles={"host": team.claude})
    seen = seen.raise_for_status().json()
    assert seen["objective"] == "Greet Ada" and len(seen["tasks"]) == 2
    assert team.get("/plan/tasks") == []
    made = use(team, roles={"host": team.claude}).raise_for_status().json()
    assert made["tasks"] == ["write", "send"] and made["without_agent"] == ["send"]
    assert team.get("/plan/mission")["objective"] == "Greet Ada"
    (role,) = team.get("/plan/roles")
    assert (role["role"], role["instructions"]) == ("Host", "Be kind to Ada.")
    tasks = {item["key"]: item for item in team.get("/plan/tasks")}
    assert tasks["write"]["instructions"] == "Write to Ada"
    assert tasks["send"]["contract"]["files"] == ["Ada.md"]
    assert tasks["send"]["depends_on"] == ["write"]
    # The same request again changes nothing, and the old revision is refused.
    assert use(team).json() == made and len(team.get("/plan/tasks")) == 2
    assert use(team, key="greeting", revision=1).json() == made
    again = use(team, key="greeting")
    assert again.json() == made


def test_more_work_joins_a_mission_under_new_keys(team):
    put(team).raise_for_status()
    use(team).raise_for_status()
    second = {"action": "start", "revision": 2}
    refused = team.client.post(
        "/templates/greeting/start",
        headers=team.headers,
        json={"key": "request-2", "revision": 2, "values": {"who": "Bo"}},
    )
    assert refused.status_code == 409 and "Finish or cancel" in refused.text
    del second["action"]
    made = team.client.post(
        "/templates/greeting/start",
        headers=team.headers,
        json={"key": "request-2", "values": {"who": "Bo"}, "place": "add", **second},
    )
    assert made.raise_for_status().json()["tasks"] == ["r2-write", "r2-send"]
    assert team.get("/plan/mission")["objective"] == "Greet Ada"
    tasks = {item["key"]: item for item in team.get("/plan/tasks")}
    assert tasks["r2-send"]["depends_on"] == ["r2-write"]
    # Nobody has the role yet, so the task says what the role is.
    assert tasks["r2-write"]["instructions"].startswith("Your role: Host. Be kind")


def test_answers_are_text_and_not_templates(team):
    put(team, tasks=SMALL["tasks"][:1]).raise_for_status()
    sly = "{{who}} {{secret}} \\1"
    made = use(team, action="preview", values={"who": sly}).raise_for_status().json()
    assert made["objective"] == "Greet " + sly
    missing = use(team, action="preview", values={"who": "  "})
    assert missing.status_code == 422 and "Fill in: Who" in missing.text
    assert use(team, action="preview", values={"who": "a", "x": "b"}).status_code == 422
    long = use(team, action="preview", values={"who": "a" * 300})
    assert long.status_code == 422 and "a" * 300 not in long.text


def test_a_template_never_gives_permissions(team):
    roles = [{"name": "host", "title": "Host", "permissions": ["task.plan"]}]
    put(team, roles=roles).raise_for_status()
    before = team.get("/agents")
    refused = use(team, roles={"host": team.claude})
    assert refused.status_code == 409
    assert "Claude lacks permissions for the role Host: task.plan" in refused.text
    assert team.get("/agents") == before and team.get("/plan/tasks") == []
    assert team.get("/plan/mission")["revision"] == 1
    idle = agent(team.client, team.headers, "Idle", ["knowledge.read"])
    assert use(team, roles={"host": idle}).status_code == 422
    assert use(team, roles={"nobody": team.claude}).status_code == 422


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"objective": "Greet {{someone}}"}, "Blanks without a label: someone"),
        ({"roles": []}, "Unknown roles: host"),
        ({"tasks": [SMALL["tasks"][1]]}, "not in the template"),
        (
            {"tasks": [{**SMALL["tasks"][0], "depends_on": ["write"]}]},
            "wait for each other: write",
        ),
        ({"tasks": [SMALL["tasks"][0]] * 2}, "Every task needs a name"),
        ({"tasks": [{**SMALL["tasks"][0], "assignee": "x"}]}, "Extra inputs"),
        ({"tasks": []}, "at least 1"),
    ],
)
def test_broken_templates_are_refused(team, changes, reason):
    refused = put(team, **changes)
    assert refused.status_code == 422 and reason in refused.text


def test_versions_stay_and_belong_to_one_sandbox(team, client):
    put(team).raise_for_status()
    assert put(team).status_code == 409
    put(team, version=1, title="Second").raise_for_status()
    assert team.get("/templates/greeting")["title"] == "Second"
    assert team.get("/templates/greeting?version=1")["title"] == "Greeting"
    old = use(team, action="preview", version=1).raise_for_status().json()
    assert old["template"] == {"key": "greeting", "version": 1}
    assert put(team, key="bug-fix").status_code == 409
    keys = [item["key"] for item in team.get("/templates")]
    assert keys == ["greeting", *LIBRARY]
    room = create(client)
    with client.websocket_connect("/stream") as ws:
        other = key_join(ws, room, "Owner", room["api_key"], True)[0]
        found = client.get("/templates", headers=other).raise_for_status().json()
        assert [item["key"] for item in found] == [*LIBRARY]
        assert client.get("/templates/greeting", headers=other).status_code == 404
    delete = {"method": "DELETE", "url": "/templates/greeting", "headers": team.headers}
    client.request(**delete).raise_for_status()
    assert client.request(**delete).status_code == 404


def test_a_finished_mission_becomes_a_template(team):
    put(team).raise_for_status()
    use(team, roles={"host": team.claude}).raise_for_status()
    rid = start(team.client, team.headers, "write", allow_provider=True)
    team.claude_worker.finish(team.claude_worker.claim(), summary="Private result")
    accept(team, rid).raise_for_status()
    made = (
        team.client.post(
            "/templates/draft", headers=team.headers, json={"title": "Again"}
        )
        .raise_for_status()
        .json()
    )
    assert "Private result" not in str(made) and team.claude not in str(made)
    assert made["roles"][0]["title"] == "Host"
    assert [step["role"] for step in made["tasks"]].count("role_1") == 1
    body = {"version": 0, "template": made}
    team.client.put(
        "/templates/again", headers=team.headers, json=body
    ).raise_for_status()
    part = {"title": "Part", "tasks": ["send"]}
    made = team.client.post("/templates/draft", headers=team.headers, json=part)
    assert made.raise_for_status().json()["tasks"][0]["depends_on"] == []
    part["tasks"] = ["gone"]
    refused = team.client.post("/templates/draft", headers=team.headers, json=part)
    assert refused.status_code == 409


def test_code_tasks_get_a_workspace_at_the_start(team):
    project = team.client.post(
        "/projects?name=App", headers=team.headers, content=archive(app_py="x = 1\n")
    ).json()["id"]
    values = {"bug": "It fails", "expected": "It works"}
    made = use(
        team,
        "bug-fix",
        values=values,
        roles={"engineer": team.claude},
        project=project,
        profile="python",
    )
    assert made.raise_for_status().json()["without_workspace"] == []
    (desk,) = team.get("/projects/workspaces")
    assert (desk["task"], desk["agent"]) == ("fix", team.claude)
    missing = {"key": "request-2", "revision": 2, "place": "add", "values": values}
    made = team.client.post(
        "/templates/bug-fix/start", headers=team.headers, json=missing
    )
    assert made.raise_for_status().json()["without_workspace"] == ["r2-fix"]


def test_only_people_who_run_the_mission_change_templates(team, client):
    with person(team, "Reader", "observer") as reader:
        assert client.get("/templates", headers=reader).status_code == 200
        body = {"version": 0, "template": SMALL}
        for method, path, data in (
            ("PUT", "/templates/mine", body),
            ("DELETE", "/templates/mine", None),
            ("POST", "/templates/draft", {"title": "x"}),
            ("POST", "/templates/bug-fix/start", {"key": "request-1", "revision": 1}),
        ):
            reply = client.request(method, path, headers=reader, json=data)
            assert reply.status_code == 403


def test_a_result_without_its_files_is_not_accepted(team):
    contract = {"files": ["report*.md", "data/*.csv"], "evidence": 1}
    task(team.client, team.headers, "build", team.claude, contract=contract)
    rid = start(team.client, team.headers, "build", allow_provider=True)
    job = team.claude_worker.claim()
    assert job["context"]["acceptance_contract"]["files"] == contract["files"]
    team.claude_worker.upload(job, "report-1.md", b"x").raise_for_status()
    team.claude_worker.finish(job, summary="All files are there").raise_for_status()
    assert team.run(rid)["contract"] == [
        {"text": "The file report*.md", "met": True, "by": "server"},
        {"text": "The file data/*.csv", "met": False, "by": "server"},
        {"text": "1 cited findings", "met": False, "by": "server"},
    ]
    refused = accept(team, rid)
    assert refused.status_code == 409
    assert "still misses: The file data/*.csv, 1 cited findings" in refused.text
    assert accept(team, rid, without_contract=True).status_code == 422
    accept(team, rid, without_contract=True, message="Not needed").raise_for_status()
    (waived,) = events(team.client, team.headers, "agent.contract.waived")
    assert waived["payload"]["missing"] == ["The file data/*.csv", "1 cited findings"]
    assert waived["payload"]["reason"] == "Not needed"


@pytest.mark.parametrize("late", [False, True])
def test_tests_must_have_passed_for_the_exact_code(desk, monkeypatch, late):
    client, headers, ada, project = desk
    contract = {"tests": True, "files": ["calc.py"]}
    task(client, headers, "fix", ada, revision=1, contract=contract)
    wid = open_workspace(client, headers, ada, project)
    edit = {"workspace": wid, "path": "calc.py"}
    steps = [
        call("code.replace", revision=0, old="a - b", new="a + b", **edit),
        call("code.check", workspace=wid),
        call("code.replace", revision=1, old="a + b", new="b + a", **edit),
    ]
    run_agent(client, headers, ada, monkeypatch, *(steps if late else steps[:2]))
    (run,) = client.get("/runtime/runs", headers=headers).json()
    reply = control(client, headers, run["id"], "accept")
    assert reply.status_code == (409 if late else 200)
    # The file was changed in both cases. Only the newest code was never tested.
    assert ('still misses: Passed tests of this exact code"' in reply.text) is late


def test_somebody_else_accepts_when_the_task_says_so(team, client):
    contract = {"second_person": True}
    task(team.client, team.headers, "build", team.claude, contract=contract)
    rid = start(team.client, team.headers, "build", allow_provider=True)
    team.claude_worker.finish(team.claude_worker.claim()).raise_for_status()
    waive = {"without_contract": True, "message": "I am sure"}
    refused = accept(team, rid, **waive)
    assert refused.status_code == 409 and "Somebody other" in refused.text
    with person(team, "Mia", "coordinator") as mia:
        control(client, mia, rid, "accept").raise_for_status()
    assert team.run(rid)["checkpoint"]["reviewer"] == "Mia"


def test_nobody_reports_a_contract_task_as_done(team):
    client, headers = team.client, team.headers
    for name, contract in (
        ("open", {"files": ["a.md"]}),
        ("strict", {"second_person": True}),
    ):
        task(client, headers, name, contract=contract)
        job = client.post(f"/plan/claim?key={name}", headers=headers).json()
        reply = client.post(
            f"/plan/tasks/{name}/result",
            headers=headers,
            json={"lease": job["lease"], "outcome": "completed", "result": "Done"},
        )
        assert reply.status_code == (200 if name == "open" else 409)
    (done,) = events(client, headers, "task.completed")
    assert done["payload"]["unproven"] == ["files"]
