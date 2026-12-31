"""Reusable missions: a goal with blanks, roles, a task graph and what proves each result.

A template describes work. It never gives an agent a permission, starts a run or contacts
a model. A person fills it in, sees the result first, and starts the agents afterwards.
"""

import re
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from agents.agent_registry import Permission, Tag
from agents.capabilities import Need
from core.work_records import event
from missions import coordination, planning, workspaces
from missions.contracts import Contract
from missions.template_library import LIBRARY
from security.access_control import protected

SCHEMA = """
create table mission_templates(
 room bigint not null references rooms on delete cascade, key text not null,
 version int not null check(version>0), author text not null, body jsonb not null,
 created timestamptz not null default clock_timestamp(), primary key(room,key,version));
"""
MAX_TEMPLATES, MAX_VERSIONS = 50, 100
BLANK = re.compile(r"\{\{ ?([a-z][a-z0-9_]{0,31}) ?\}\}")
TemplateKey = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,47}$")]
Name = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")]
StepKey = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,40}$")]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Blank(Model):
    name: Name
    label: str = Field(max_length=120, pattern=r"\S")
    default: str = Field(default="", max_length=2000)
    required: bool = True


class Role(Model):
    name: Name
    title: str = Field(max_length=80, pattern=r"\S")
    instructions: str = Field(default="", max_length=1500)
    permissions: set[Permission] = Field(default_factory=set)


class Step(Model):
    key: StepKey
    title: str = Field(max_length=200, pattern=r"\S")
    instructions: str = Field(max_length=4000, pattern=r"\S")
    criteria: str = Field(max_length=2000, pattern=r"\S")
    role: Name | None = None
    depends_on: list[StepKey] = Field(default_factory=list, max_length=25)
    capabilities: list[Tag] = Field(default_factory=list, max_length=24)
    technologies: list[Tag] = Field(default_factory=list, max_length=16)
    requires: list[Need] = Field(default_factory=list, max_length=12)
    priority: int = Field(default=0, ge=-10, le=10)
    retry_limit: int = Field(default=0, ge=0, le=3)
    reviews: int = Field(default=0, ge=0, le=3)
    code: bool = False
    contract: Contract | None = None


class Template(Model):
    title: str = Field(max_length=120, pattern=r"\S")
    description: str = Field(default="", max_length=1000)
    objective: str = Field(max_length=4000, pattern=r"\S")
    constraints: str = Field(default="", max_length=2000)
    mode: Literal["manual", "hybrid", "automatic"] = "hybrid"
    blanks: list[Blank] = Field(default_factory=list, max_length=12)
    roles: list[Role] = Field(default_factory=list, max_length=8)
    tasks: list[Step] = Field(min_length=1, max_length=25)

    @model_validator(mode="after")
    def check(self):
        names = {
            kind: [getattr(item, field) for item in items]
            for kind, field, items in (
                ("blank", "name", self.blanks),
                ("role", "name", self.roles),
                ("task", "key", self.tasks),
            )
        }
        for kind, found in names.items():
            if len(set(found)) != len(found):
                raise ValueError(f"Every {kind} needs a name of its own.")
        if missing := {item.role for item in self.tasks if item.role} - {
            *names["role"]
        }:
            raise ValueError("Unknown roles: " + ", ".join(sorted(missing)))
        if missing := used(self.model_dump(mode="json")) - {*names["blank"]}:
            raise ValueError("Blanks without a label: " + ", ".join(sorted(missing)))
        left = {item.key: set(item.depends_on) for item in self.tasks}
        if any(needed - left.keys() for needed in left.values()):
            raise ValueError("A task depends on a task that is not in the template.")
        while ready := [
            key for key, needed in left.items() if not needed & left.keys()
        ]:
            for key in ready:
                del left[key]
        if left:
            raise ValueError("The tasks wait for each other: " + ", ".join(left))
        return self


class Edit(Model):
    version: int = Field(default=0, ge=0)
    template: Template


class Draft(Model):
    title: str = Field(max_length=120, pattern=r"\S")
    description: str = Field(default="", max_length=1000)
    tasks: list[planning.TaskKey] = Field(default_factory=list, max_length=25)


class Use(Model):
    version: int | None = Field(default=None, ge=1)
    values: dict[Name, Annotated[str, Field(max_length=2000)]] = Field(
        default_factory=dict, max_length=12
    )
    roles: dict[Name, UUID | None] = Field(default_factory=dict, max_length=8)


class Start(Use):
    key: str = Field(min_length=8, max_length=100)
    revision: int = Field(ge=0)
    # New replaces the finished objective. Add keeps it and only brings in the tasks.
    place: Literal["new", "add"] = "new"
    project: UUID | None = None
    profile: workspaces.ProfileName | None = None


def used(value):
    """Names of the blanks in any text of a template."""
    if isinstance(value, str):
        return set(BLANK.findall(value))
    if isinstance(value, dict):
        value = list(value.values())
    return (
        set().union(*(used(item) for item in value))
        if isinstance(value, list)
        else set()
    )


def fill(value, values):
    """Put the answers in. An answer is never searched for more blanks."""
    if isinstance(value, str):
        return BLANK.sub(lambda found: values[found[1]], value)
    if isinstance(value, dict):
        return {name: fill(item, values) for name, item in value.items()}
    return [fill(item, values) for item in value] if isinstance(value, list) else value


def checked(model, data):
    """Filled-in text can be too long, or no longer fit where it goes."""
    try:
        return model.model_validate(data)
    except ValidationError as error:
        raise RequestValidationError(
            [{**item, "input": None, "ctx": {}} for item in error.errors()]
        ) from error


def find(db, room, key, version=None):
    if key in LIBRARY and version in (None, 1):
        return {"key": key, "version": 1, "builtin": True, **LIBRARY[key]}
    row = db.execute(
        """select version,author,created,body from mission_templates
        where room=%s and key=%s and (%s::int is null or version=%s)
        order by version desc limit 1""",
        (room, key, version, version),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Template unavailable.")
    found = dict(zip(("version", "author", "created"), row))
    return {"key": key, "builtin": False, **found, **row[3]}


def body_of(found):
    fields = Template.model_fields
    return Template.model_validate(
        {name: found[name] for name in found if name in fields}
    )


def plan(db, room, key, body):
    """The mission that this template makes with these answers. Nothing is saved."""
    found = find(db, room, key, body.version)
    template = body_of(found)
    values = {}
    for blank in template.blanks:
        value = body.values.get(blank.name, "").strip() or blank.default
        if blank.required and not value:
            raise HTTPException(422, f"Fill in: {blank.label}")
        values[blank.name] = value
    if unknown := body.values.keys() - values.keys():
        raise HTTPException(422, "Unknown blanks: " + ", ".join(sorted(unknown)))
    roles = {role.name: role for role in template.roles}
    if unknown := body.roles.keys() - roles.keys():
        raise HTTPException(422, "Unknown roles: " + ", ".join(sorted(unknown)))
    agents = {name: agent for name, agent in body.roles.items() if agent}
    for name, agent in agents.items():
        check_agent(db, room, agent, roles[name])
    filled = fill(template.model_dump(mode="json"), values)
    texts = {role["name"]: role for role in filled["roles"]}
    taken = {
        row[0]
        for row in db.execute("select key from work_tasks where room=%s", (room,))
    }
    number, prefix = 1, ""
    while any(prefix + step.key in taken for step in template.tasks):
        number += 1
        prefix = f"r{number}-"
    tasks = []
    for step in filled["tasks"]:
        role = texts.get(step.pop("role"))
        step.pop("code")
        agent = agents.get(role["name"]) if role else None
        if role and not agent:
            # Nobody has the role yet, so its instructions travel with the task.
            about = f"{role['title']}. {role['instructions']}".strip()
            step["instructions"] = f"Your role: {about}\n\n{step['instructions']}"
        step["key"] = prefix + step["key"]
        step["depends_on"] = [prefix + name for name in step["depends_on"]]
        tasks.append(checked(planning.Task, {**step, "assignee": agent}))
    given: dict[UUID, list] = {}
    for name, agent in agents.items():
        given.setdefault(agent, []).append(texts[name])
    return {
        "template": {"key": key, "version": found["version"]},
        "objective": filled["objective"],
        "constraints": filled["constraints"],
        "mode": filled["mode"],
        "roles": {
            agent: checked(
                coordination.Role,
                {
                    "role": " and ".join(item["title"] for item in items),
                    "instructions": "\n".join(item["instructions"] for item in items),
                },
            )
            for agent, items in given.items()
        },
        "tasks": tasks,
        "code": [prefix + step.key for step in template.tasks if step.code],
    }


def check_agent(db, room, agent, role):
    row = db.execute(
        "select name,config->'permissions' from agents where room=%s and id=%s and shared",
        (room, agent),
    ).fetchone()
    if not row or "task.execute" not in row[1]:
        raise HTTPException(422, "Choose a shared agent allowed to execute tasks.")
    if lacking := role.permissions - {*row[1]}:
        raise HTTPException(
            409,
            f"{row[0]} lacks permissions for the role {role.title}: "
            + ", ".join(sorted(lacking)),
        )


def begin(db, room, actor, key, body):
    """Create the whole mission or nothing. Runs start only when a person starts them."""
    earlier = db.execute(
        """select payload from work_events where room=%s and actor=%s
        and kind='mission.template_used' and payload->>'request'=%s""",
        (room, actor, body.key),
    ).fetchone()
    if earlier:
        return earlier[0]["created"]
    current = planning.mission(db, room)
    if (current["revision"] if current else 0) != body.revision:
        raise HTTPException(409, "Reload the current objective.")
    made = plan(db, room, key, body)
    if body.place == "add" and not current:
        raise HTTPException(409, "Set the sandbox objective before adding tasks.")
    if body.place == "new":
        if any(
            row["status"] not in ("completed", "cancelled")
            for row in planning.task_rows(db, room)
        ):
            raise HTTPException(
                409,
                "Finish or cancel the open tasks first, or add this to the current mission.",
            )
        mission = checked(
            planning.Mission,
            {
                "revision": body.revision,
                **{name: made[name] for name in ("objective", "constraints", "mode")},
            },
        )
        planning.save_mission(db, room, actor, mission)
    for agent, role in made["roles"].items():
        row = db.execute(
            "select revision from mission_roles where room=%s and agent=%s",
            (room, agent),
        ).fetchone()
        role.revision = row[0] if row else 0
        coordination.save_role(db, room, actor, agent, role)
    for item in coordination.order_tasks(made["tasks"], set()):
        planning.save_task(db, room, actor, item)
    without = []
    for item in made["tasks"]:
        if item.key not in made["code"]:
            continue
        if body.project and body.profile and item.assignee:
            opening = workspaces.Open(
                task=item.key, agent=item.assignee, profile=body.profile
            )
            workspaces.assign(db, room, actor, body.project, opening)
        else:
            without.append(item.key)
    created: dict[str, Any] = {
        "template": made["template"],
        "revision": body.revision + (body.place == "new"),
        "tasks": [item.key for item in made["tasks"]],
        "without_agent": [item.key for item in made["tasks"] if not item.assignee],
        "without_workspace": without,
    }
    event(
        db,
        room,
        None,
        actor,
        "mission.template_used",
        request=body.key,
        created=created,
    )
    return created


def draft(db, room, body):
    """Turn the current mission into a template. Results and agents stay behind."""
    mission = planning.mission(db, room)
    rows = {row["key"]: row for row in planning.task_rows(db, room)}
    chosen = body.tasks or [
        key for key, row in rows.items() if row["status"] != "cancelled"
    ]
    if not mission or not chosen or set(chosen) - rows.keys():
        raise HTTPException(409, "Choose tasks of the current mission.")
    if len(chosen) > 25:
        raise HTTPException(409, "A template holds up to 25 tasks. Choose fewer.")
    staff = {
        str(agent): (name, role, text, permissions)
        for agent, name, role, text, permissions in db.execute(
            """select g.id,g.name,m.role,m.instructions,g.config->'permissions' from agents g
            left join mission_roles m on m.room=g.room and m.agent=g.id
            where g.room=%s and g.shared""",
            (room,),
        )
    }
    coded = {
        task
        for (task,) in db.execute(
            "select distinct task from workspaces where room=%s", (room,)
        )
    }
    roles: dict[str, dict] = {}
    tasks = []
    for key in chosen:
        row = rows[key]
        found = staff.get(row["assignee"] or "")
        if found and row["assignee"] not in roles:
            name, role, text, permissions = found
            roles[row["assignee"]] = {
                "name": f"role_{len(roles) + 1}",
                "title": role or name,
                "instructions": (text or "")[:1500],
                "permissions": sorted(
                    {"task.review", "task.delegate"} & {*permissions}
                ),
            }
        tasks.append(
            {
                **{name: row[name] for name in Step.model_fields if name in row},
                "key": key[:40],
                "role": roles[row["assignee"]]["name"] if found else None,
                "depends_on": [
                    name[:40] for name in row["depends_on"] if name in chosen
                ],
                "code": key in coded,
            }
        )
    result = {
        "title": body.title,
        "description": body.description,
        **{name: mission.get(name, "") for name in ("objective", "constraints")},
        "mode": mission["mode"],
        "roles": list(roles.values()),
        "tasks": tasks,
    }
    result["blanks"] = [
        {"name": name, "label": name.replace("_", " ").capitalize()}
        for name in sorted(used(result))
    ]
    return checked(Template, result)


def routes(access):
    router = APIRouter(prefix="/templates")

    @router.get("")
    def catalog(authorization: str = Header()):
        with access(authorization, "read") as (db, room, _):
            protected(db, room)
            own = db.execute(
                """select distinct on (key) key from mission_templates
                where room=%s order by key,version desc""",
                (room,),
            ).fetchall()
            return [find(db, room, key) for key in [*(row[0] for row in own), *LIBRARY]]

    @router.post("/draft")
    def from_mission(body: Draft, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, _):
            protected(db, room)
            return draft(db, room, body)

    @router.get("/{key}")
    def one(
        key: TemplateKey,
        authorization: str = Header(),
        version: int | None = Query(default=None, ge=1, lt=2**31),
    ):
        with access(authorization, "read") as (db, room, _):
            protected(db, room)
            return find(db, room, key, version)

    @router.put("/{key}")
    def save(key: TemplateKey, body: Edit, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            if key in LIBRARY:
                raise HTTPException(409, "Save your version under another name.")
            latest, others = db.execute(
                """select coalesce(max(version) filter (where key=%s),0),
                  count(distinct key) filter (where key<>%s)
                from mission_templates where room=%s""",
                (key, key, room),
            ).fetchone()
            if latest != body.version:
                raise HTTPException(409, "This template changed. Reload it first.")
            if others >= MAX_TEMPLATES or latest >= MAX_VERSIONS:
                raise HTTPException(409, "Template limit reached.")
            db.execute(
                """insert into mission_templates(room,key,version,author,body)
                values(%s,%s,%s,%s,%s)""",
                (
                    room,
                    key,
                    latest + 1,
                    actor,
                    Jsonb(body.template.model_dump(mode="json")),
                ),
            )
            return {"key": key, "version": latest + 1}

    @router.delete("/{key}")
    def remove(key: TemplateKey, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, _):
            protected(db, room)
            if not db.execute(
                "delete from mission_templates where room=%s and key=%s", (room, key)
            ).rowcount:
                raise HTTPException(404, "Template unavailable.")
            return {"removed": key}

    @router.post("/{key}/preview")
    def preview(key: TemplateKey, body: Use, authorization: str = Header()):
        with access(authorization, "read") as (db, room, _):
            protected(db, room)
            return plan(db, room, key, body)

    @router.post("/{key}/start", status_code=201)
    def start(key: TemplateKey, body: Start, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            return begin(db, room, actor, key, body)

    return router
