"""Registered tools, explicit grants, exact approvals and durable execution receipts.

Discovery only records a tool. A coordinator must enable it and grant it to an agent, a
run must select it, and a side effect needs a person's approval unless a coordinator
waived that for an automatic mission.
"""

import asyncio
import hashlib
import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
import psycopg
from fastapi import APIRouter, Header, HTTPException, Query
from jsonschema import (  # type: ignore[import-untyped]
    Draft202012Validator,
    SchemaError,
    ValidationError,
)
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field
from referencing import Registry
from referencing.exceptions import Unresolvable

from agents import agent_runs
from core import hooks, text_diff
from core.work_records import event, people_only
from missions import planning
from security import passkeys
from security.access_control import protected

SCHEMA = """
create table registered_tools(
 room bigint not null references rooms on delete cascade, id text not null, server text not null,
 name text not null, description text not null, input_schema jsonb not null, version text not null,
 side_effect boolean not null default true, enabled boolean not null default false,
 available boolean not null default true, reviewer text, primary key(room,id));
create table tool_grants(
 room bigint not null, tool text not null, agent uuid not null, version text not null,
 skip_approval boolean not null default false, actor text not null,
 created timestamptz not null default clock_timestamp(), primary key(room,tool,agent),
 foreign key(room,agent) references agents(room,id) on delete cascade);
create table tool_executions(
 room bigint not null, id uuid not null, run uuid not null, step int not null, task text not null,
 agent uuid not null, agent_revision int not null, mission_revision int not null,
 tool text not null, version text not null, input jsonb not null, input_digest text not null,
 side_effect boolean not null, approval_digest text, approver text,
 state text not null check(state in ('awaiting_approval','queued','running','completed','failed',
   'rejected','cancelled','indeterminate')),
 attempts int not null default 0, fence uuid, deadline timestamptz, output jsonb, error text,
 verification text not null default 'none', created timestamptz not null default clock_timestamp(),
 started timestamptz, finished timestamptz, primary key(room,id), unique(room,run,step),
 foreign key(room,run) references agent_runs(room,id) on delete cascade);
create index tool_execution_due on tool_executions(state,deadline,created);
"""
TIMEOUT = 25
MAX_INPUT = 32 * 1024
MAX_OUTPUT = 6000
STR = {"type": "string", "minLength": 1, "maxLength": 200}
VERSION = {"type": "integer", "minimum": 1}


@dataclass(frozen=True)
class Builtin:
    description: str
    schema: dict
    run: Callable
    side_effect: bool = False
    external: bool = False
    deferred: bool = False
    version: str = "1"


def schema(required, **properties):
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


def file_row(db, room, name, version=None):
    row = db.execute(
        """select f.id,v.version,v.content from files f join versions v using(room,id)
        where f.room=%s and f.name=%s and not f.restricted and (%s::int is null or v.version=%s)
        order by v.version desc limit 1""",
        (room, name, version, version),
    ).fetchone()
    if not row:
        raise ValueError("That shared file version is unavailable.")
    return row


def file_text(db, room, name, version=None):
    _, found, content = file_row(db, room, name, version)
    try:
        text = content.decode()
    except UnicodeError as exc:
        raise ValueError("Only UTF-8 text files can be read.") from exc
    if "\x00" in text:
        raise ValueError("Only UTF-8 text files can be read.")
    return found, text


def list_files(db, room, _agent, _args):
    return [
        {"name": name, "version": version, "bytes": size}
        for name, version, size in db.execute(
            """select f.name,v.version,octet_length(v.content) from files f join lateral(
                select version,content from versions n where n.room=f.room and n.id=f.id
                order by version desc limit 1) v on true
            where f.room=%s and not f.restricted order by f.name limit 60""",
            (room,),
        )
    ]


def read_file(db, room, _agent, args):
    version, text = file_text(db, room, args["name"], args.get("version"))
    start = args.get("offset", 0)
    part = text[start : start + 4000]
    return {
        "name": args["name"],
        "version": version,
        "text": part,
        "next_offset": start + 4000 if start + 4000 < len(text) else None,
    }


def search_files(db, room, _agent, args):
    matches: list[dict] = []
    needle = args["text"].casefold()
    for item in list_files(db, room, None, {}):
        if item["bytes"] > 512 * 1024:
            continue
        try:
            version, text = file_text(db, room, item["name"])
        except ValueError:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if needle in line.casefold():
                matches.append(
                    {
                        "name": item["name"],
                        "version": version,
                        "line": number,
                        "text": line[:200],
                    }
                )
                if len(matches) == 20:
                    return matches
    return matches


def compare_files(db, room, _agent, args):
    old = file_text(db, room, args["name"], args["old"])[1]
    new = file_text(db, room, args["name"], args["new"])[1]
    if len(old) + len(new) > 400_000:
        raise ValueError("Those versions are too large to compare.")
    diff = text_diff.unified(old, new, "old", "new")
    return {"diff": diff[:5000], "truncated": len(diff) > 5000}


def write_file(db, room, agent, args):
    name, base = args["name"], args.get("base", 0)
    if not name.isprintable() or "/" in name or "\\" in name or name in (".", ".."):
        raise ValueError("Choose a simple file name.")
    row = db.execute(
        """select f.id,max(v.version),bool_or(f.restricted) from files f join versions v using(room,id)
        where f.room=%s and f.name=%s group by f.id""",
        (room, name),
    ).fetchone()
    if row and row[2]:
        raise ValueError("That file is restricted.")
    if (row[1] if row else 0) != base:
        raise ValueError("The file changed. Read its latest version first.")
    count, size = db.execute(
        "select count(*),coalesce(sum(octet_length(content)),0) from versions where room=%s",
        (room,),
    ).fetchone()
    data = args["text"].encode()
    if count >= 500 or size + len(data) > 50 * 1024 * 1024:
        raise ValueError("The workspace storage limit is reached.")
    fid = row[0] if row else uuid4().hex
    if not row:
        db.execute(
            "insert into files(room,id,name,restricted) values(%s,%s,%s,false)",
            (room, fid, name),
        )
    db.execute(
        "insert into versions(room,id,version,author,content) values(%s,%s,%s,%s,%s)",
        (room, fid, base + 1, f"agent:{agent}", data),
    )
    stored = file_row(db, room, name)
    if stored[1] != base + 1 or stored[2] != data:
        raise ValueError("The stored file did not match the request.")
    return {"id": fid, "name": name, "version": base + 1, "verified": True}


def web_hosts():
    return {
        host.strip().lower()
        for host in os.getenv("MESH_WEB_HOSTS", "").split(",")
        if host.strip()
    }


def fetch_page(_db, _room, _agent, args):
    """Read text from an operator-approved HTTPS host. Redirects are never followed."""
    url = urlsplit(args["url"])
    if (
        url.scheme != "https"
        or (url.hostname or "").lower() not in web_hosts()
        or url.username
        or url.port not in (None, 443)
    ):
        raise ValueError("The operator has not approved that address.")
    with (
        httpx.Client(timeout=15, trust_env=False, follow_redirects=False) as client,
        client.stream("GET", args["url"]) as response,
    ):
        if response.status_code != 200:
            raise ValueError(f"The page returned status {response.status_code}.")
        kind = response.headers.get("content-type", "")
        if not kind.startswith(("text/", "application/json", "application/xml")):
            raise ValueError("Only text pages can be read.")
        data = bytearray()
        for chunk in response.iter_bytes():
            data.extend(chunk)
            if len(data) > 512 * 1024:
                raise ValueError("The page is too large.")
    text = data.decode(errors="replace").replace("\x00", "")
    if "html" in kind:
        # Each pattern reads a character once, also when a page never closes a tag.
        text = re.sub(r"(?is)<(script|style)\b.*?(?:</\1\s*>|\Z)", " ", text)
        text = re.sub(r"\s+", " ", re.sub(r"<[^<>]*>", " ", text))
    return {
        "source": args["url"],
        "retrieved": datetime.now(UTC).isoformat(),
        "sha256": hashlib.sha256(data).hexdigest(),
        "text": text[:4500],
        "untrusted": True,
    }


BUILTINS = {
    "file.list": Builtin("List shared workspace files.", schema(()), list_files),
    "file.read": Builtin(
        "Read part of a shared text file.",
        schema(
            ("name",),
            name=STR,
            version=VERSION,
            offset={"type": "integer", "minimum": 0},
        ),
        read_file,
    ),
    "file.search": Builtin(
        "Find a phrase in shared text files.", schema(("text",), text=STR), search_files
    ),
    "file.compare": Builtin(
        "Compare two versions of a shared text file.",
        schema(("name", "old", "new"), name=STR, old=VERSION, new=VERSION),
        compare_files,
    ),
    "file.write": Builtin(
        "Create a shared text file, or add a version to one. Set base to its latest version.",
        schema(
            ("name", "text"),
            name={**STR, "maxLength": 150},
            text={"type": "string", "maxLength": 12000},
            base={"type": "integer", "minimum": 0},
        ),
        write_file,
        side_effect=True,
    ),
    "web.fetch": Builtin(
        "Read a text page from an approved HTTPS host.",
        schema(("url",), url={"type": "string", "maxLength": 1000}),
        fetch_page,
        external=True,
    ),
}


def servers():
    """Operators name MCP servers. Rooms and agents can never supply an address."""
    try:
        value = json.loads(os.getenv("MESH_MCP_SERVERS", "{}"))
    except ValueError:
        return {}
    return {
        name: entry
        for name, entry in (value.items() if isinstance(value, dict) else ())
        if re.fullmatch(r"[a-z0-9-]{1,32}", name)
        and isinstance(entry, dict)
        and str(entry.get("url", "")).startswith(("https://", "http://127.0.0.1:"))
    }


async def session(server, operation):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    entry = servers()[server]
    token = os.getenv(str(entry.get("token_env", "")), "")
    headers = {"Authorization": "Bearer " + token} if token else {}
    async with asyncio.timeout(TIMEOUT):
        async with (
            httpx.AsyncClient(
                headers=headers, trust_env=False, timeout=TIMEOUT
            ) as client,
            streamable_http_client(entry["url"], http_client=client) as (
                read,
                write,
                _,
            ),
            ClientSession(read, write) as link,
        ):
            await link.initialize()
            return await operation(link)


async def definitions(link, limit=100):
    """Every page of a server's tools, up to a limit."""
    found: list[Any] = []
    cursor = None
    while len(found) < limit:
        page = await link.list_tools(cursor)
        found += page.tools
        cursor = page.nextCursor
        if not cursor or not page.tools:
            break
    return found[:limit]


def tool_version(tool):
    """Names exactly what a person looked at. Any change needs a new look."""
    description = (tool.description or "")[:1000].replace("\x00", "")
    result = [tool.outputSchema] if tool.outputSchema else []
    return canonical([description, tool.inputSchema, *result])


def discover(server):
    async def listing(link):
        return await definitions(link)

    try:
        return asyncio.run(session(server, listing))
    except Exception as exc:
        raise HTTPException(502, "The tool server did not answer.") from exc


class ToolFailed(ValueError):
    """The tool answered that it failed. Other errors leave the outcome unknown."""


def call_mcp(server, name, args, version=""):
    async def call(link):
        found = {tool.name: tool for tool in await definitions(link)}
        # The server can change a tool after a person allowed it.
        if name not in found or (version and tool_version(found[name]) != version):
            return "changed"
        try:
            # The client compares a structured answer with the tool's output schema.
            return await link.call_tool(name, args)
        except RuntimeError:
            return "unusable"

    result = asyncio.run(session(server, call))
    if result == "changed":
        raise ToolFailed("The tool changed. Discover it again and check it.")
    if result == "unusable":
        raise ValueError("The answer does not fit the tool's output schema.")
    text = "\n".join(
        item.text for item in result.content if getattr(item, "type", "") == "text"
    )
    text = text.encode(errors="replace").decode()
    token = os.getenv(str(servers().get(server, {}).get("token_env", "")), "")
    if token:
        text = text.replace(token, "[redacted]")
    if result.isError:
        raise ToolFailed("The tool reported an error: " + text[:300])
    return {"text": text.replace("\x00", "")[:4500], "untrusted": True}


def canonical(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def safe_schema(value):
    """Accept bounded schemas without external references."""
    if not isinstance(value, dict) or len(json.dumps(value)) > 16_000:
        return False
    pending: list[Any] = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            if "pattern" in item or "patternProperties" in item:
                return False
            if not str(item.get("$ref", "#")).startswith("#"):
                return False
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    try:
        Draft202012Validator.check_schema(value)
    except SchemaError:
        return False
    return True


def registry(db, room):
    """Every tool this room knows about. Listing a tool grants nothing."""
    result: dict[str, dict[str, Any]] = {
        name: {
            "id": name,
            "name": name,
            "description": tool.description,
            "version": tool.version,
            "input_schema": tool.schema,
            "server": "built-in",
            "side_effect": tool.side_effect,
            "enabled": True,
            "available": name != "web.fetch" or bool(web_hosts()),
            "environment": "https request" if tool.external else "database",
            "risk": "changes workspace files" if tool.side_effect else "read only",
        }
        for name, tool in BUILTINS.items()
    }
    known = servers()
    for row in db.execute(
        """select id,server,name,description,version,input_schema,side_effect,enabled,available
        from registered_tools where room=%s order by id""",
        (room,),
    ):
        result[row[0]] = {
            "id": row[0],
            "server": row[1],
            "name": row[2],
            "description": row[3],
            "version": row[4],
            "input_schema": row[5],
            "side_effect": row[6],
            "enabled": row[7],
            "available": row[8] and row[1] in known,
            "environment": "MCP server",
            "risk": "external side effects" if row[6] else "external read",
        }
    for item in result.values():
        item.update(
            timeout_seconds=TIMEOUT,
            max_input_bytes=MAX_INPUT,
            max_output_characters=MAX_OUTPUT,
            idempotent=not item["side_effect"],
            requires_approval=item["side_effect"],
            permission="tool grant",
        )
    return result


@hooks.provides("granted_tools")
def granted(db, room, agent):
    tools = registry(db, room)
    result = {}
    for tool, version, skip in db.execute(
        "select tool,version,skip_approval from tool_grants where room=%s and agent=%s",
        (room, agent),
    ):
        entry = tools.get(tool)
        if (
            entry
            and entry["enabled"]
            and entry["available"]
            and entry["version"] == version
        ):
            result[tool] = {**entry, "skip_approval": skip}
    return result


def offered(db, room, run):
    """Tools that are granted to the agent and selected for this run."""
    selected = set(run["settings"].get("connected_tools", []))
    return {
        name: tool
        for name, tool in granted(db, room, run["agent"]).items()
        if name in selected
    }


def describe(tools):
    return [
        {
            "tool": name,
            "description": tool["description"][:400],
            "arguments": tool["input_schema"],
            "needs_approval": tool["side_effect"],
        }
        for name, tool in tools.items()
    ]


def approval_digest(row):
    """Bind an approval to the tool, version, input, agent profile and objective."""
    return canonical([str(value) for value in row])


BOUND = "tool,version,input_digest,agent,agent_revision,mission_revision"


def propose(db, room, run, action):
    tool = offered(db, room, run).get(action.tool)
    if not tool:
        raise ValueError("That tool is not available to this run.")
    if len(json.dumps(action.arguments)) > MAX_INPUT:
        raise ValueError("The tool input is too large.")
    try:
        Draft202012Validator(tool["input_schema"], registry=Registry()).validate(
            action.arguments
        )
    except ValidationError as error:
        where = ".".join(str(part) for part in error.absolute_path) or "arguments"
        raise ValueError(f"Invalid tool input at {where}: {error.validator}.") from None
    except (RecursionError, Unresolvable):
        raise ValueError("This tool's input schema cannot be checked.") from None
    digest = canonical(action.arguments)
    if (
        tool["side_effect"]
        and db.execute(
            """select 1 from tool_executions where room=%s and task=%s and tool=%s and input_digest=%s
            and state in ('completed','indeterminate','running')""",
            (room, run["task"], action.tool, digest),
        ).fetchone()
    ):
        raise ValueError("This exact side effect was already requested for this task.")
    mission = planning.mission(db, room)
    approval = tool["side_effect"] and not (
        tool["skip_approval"] and mission["mode"] == "automatic"
    )
    xid = uuid4()
    db.execute(
        """insert into tool_executions(room,id,run,step,task,agent,agent_revision,mission_revision,
            tool,version,input,input_digest,side_effect,state)
        values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            room,
            xid,
            run["id"],
            run["step_count"],
            run["task"],
            run["agent"],
            run["agent_revision"],
            mission["revision"],
            action.tool,
            tool["version"],
            Jsonb(action.arguments),
            digest,
            tool["side_effect"],
            "awaiting_approval" if approval else "queued",
        ),
    )
    agent_runs.transition(
        db,
        room,
        run,
        "waiting_for_tool",
        pending_tool={
            "tool": action.tool,
            "execution": str(xid),
            "arguments": action.arguments,
        },
        tool_review=approval,
        tool_approved=not approval,
    )
    event(
        db,
        room,
        run["task"],
        f"agent:{run['agent']}",
        "agent.tool.review_requested" if approval else "agent.tool.queued",
        execution=str(xid),
        tool=action.tool,
        version=tool["version"],
        run=str(run["id"]),
        input_sha256=digest,
        permission="needs a person" if approval else "granted",
    )


@hooks.provides("decide_tool")
def decide(db, room, xid, actor, approve):
    """Record a person's decision against the exact stored request."""
    row = db.execute(
        f"select {BOUND} from tool_executions where room=%s and id=%s and state='awaiting_approval'",
        (room, xid),
    ).fetchone()
    if not row:
        raise HTTPException(409, "This tool request is no longer waiting.")
    db.execute(
        "update tool_executions set state=%s,approver=%s,approval_digest=%s where room=%s and id=%s",
        (
            "queued" if approve else "rejected",
            actor,
            approval_digest(row) if approve else None,
            room,
            xid,
        ),
    )


def touched(output):
    if not isinstance(output, dict) or not {"name", "version"} <= output.keys():
        return {}
    known = {"name": output["name"], "version": output["version"]}
    return {"file": output["id"], **known} if "id" in output else {"read": known}


def settle(db, room, xid, state, output=None, error=None):
    """Write the receipt, then return control to the run if it still waits for it."""
    row = db.execute(
        """update tool_executions set state=%s,output=%s,error=%s,fence=null,deadline=null,
            finished=clock_timestamp(),verification=%s
        where room=%s and id=%s returning run,tool,input,task""",
        (
            state,
            Jsonb(output) if output is not None else None,
            error,
            "confirmed"
            if isinstance(output, dict) and output.get("verified")
            else "none",
            room,
            xid,
        ),
    ).fetchone()
    run = agent_runs.load(db, room, row[0])
    event(
        db,
        room,
        row[3],
        f"agent:{run['agent']}",
        "agent.tool." + state,
        execution=str(xid),
        tool=row[1],
        run=str(run["id"]),
        **({"reason": str(error)[:400]} if error else {}),
        # Which file it read or wrote stays known after the receipt went to the archive.
        **touched(output),
    )
    pending = run["checkpoint"].get("pending_tool") or {}
    if run["state"] == "waiting_for_tool" and pending.get("execution") == str(xid):
        agent_runs.note(
            db,
            room,
            run,
            {
                "kind": "tool_result",
                "request": {"tool": row[1], "arguments": row[2]},
                "state": state,
                "result": output if output is not None else {"error": error},
            },
        )
        agent_runs.transition(db, room, run, "ready", pending_tool=None)


@dataclass(frozen=True)
class Job:
    room: int
    id: UUID
    fence: UUID
    tool: str
    server: str
    name: str
    args: dict
    agent: UUID
    version: str = ""


def claim(store, policy):
    with store.connect() as db:
        found = db.execute(
            """select r.id,x.id from tool_executions x join rooms r on r.id=x.room
            where (x.state='queued' and not exists(select 1 from primary_missions h where h.room=x.room and h.halted)) or (x.state='running' and x.deadline<=clock_timestamp())
            order by x.created,x.id limit 1 for update of r skip locked"""
        ).fetchone()
        if not found:
            return False
        room, xid = found
        row = db.execute(
            f"""select run,state,side_effect,attempts,approval_digest,input,{BOUND}
            from tool_executions where room=%s and id=%s and (state='queued'
              or (state='running' and deadline<=clock_timestamp()))""",
            (room, xid),
        ).fetchone()
        if not row:
            return False
        run = agent_runs.load(db, room, row[0])
        tool_id = row[6]
        if row[1] == "running" and row[2]:
            settle(
                db,
                room,
                xid,
                "indeterminate",
                error="The outcome is unknown. A person must check before it is repeated.",
            )
            return True
        if row[3] >= 2:
            settle(db, room, xid, "failed", error="The tool did not finish in time.")
            return True
        principal = agent_runs.authorized(db, room, run, policy)
        tool = offered(db, room, run).get(tool_id)
        automatic = planning.mission(db, room)["mode"] == "automatic"
        if (
            not principal
            or not policy.check(principal[:4], "tool.invoke", room)
            or not tool
            or tool["version"] != row[7]
            or run["state"] != "waiting_for_tool"
            or run["agent_revision"] != row[10]
            or canonical(row[5]) != row[8]
            or (
                row[2]
                and row[4] != approval_digest(row[6:])
                and not (tool["skip_approval"] and automatic and row[4] is None)
            )
        ):
            settle(db, room, xid, "failed", error="Tool authorization changed.")
            return True
        builtin = BUILTINS.get(tool_id)
        if builtin and builtin.deferred:
            # Another queue does the work and settles this receipt.
            db.execute(
                """update tool_executions set state='running',attempts=attempts+1,
                    started=clock_timestamp(),deadline=clock_timestamp()+interval '15 minutes'
                where room=%s and id=%s""",
                (room, xid),
            )
            try:
                with db.transaction():
                    builtin.run(db, room, run["agent"], row[5], xid)
            except ValueError as error:
                settle(db, room, xid, "failed", error=str(error)[:300])
            except psycopg.OperationalError:
                raise
            except Exception:  # noqa: BLE001 - one bad request must not block the queue.
                settle(
                    db, room, xid, "failed", error="The tool could not use that input."
                )
            return True
        if builtin and not builtin.external:
            db.execute(
                """update tool_executions set attempts=attempts+1,started=clock_timestamp()
                where room=%s and id=%s""",
                (room, xid),
            )
            try:
                with db.transaction():
                    output = builtin.run(db, room, run["agent"], row[5])
            except (ValueError, KeyError) as error:
                settle(db, room, xid, "failed", error=str(error)[:300])
            except psycopg.OperationalError:
                raise
            except Exception:  # noqa: BLE001 - one bad request must not block the queue.
                settle(
                    db, room, xid, "failed", error="The tool could not use that input."
                )
            else:
                settle(db, room, xid, "completed", output)
            return True
        fence = uuid4()
        db.execute(
            """update tool_executions set state='running',attempts=attempts+1,fence=%s,
                started=clock_timestamp(),deadline=clock_timestamp()+interval '60 seconds'
            where room=%s and id=%s""",
            (fence, room, xid),
        )
        return Job(
            room,
            xid,
            fence,
            tool_id,
            tool["server"],
            tool["name"],
            row[5],
            run["agent"],
            tool["version"],
        )


def dispatch(store, policy):
    job = claim(store, policy)
    if not isinstance(job, Job):
        return bool(job)
    output = error = None
    state = "completed"
    try:
        output = (
            BUILTINS[job.tool].run(None, job.room, job.agent, job.args)
            if job.tool in BUILTINS
            else call_mcp(job.server, job.name, job.args, job.version)
        )
    except ValueError as exc:
        # An MCP client error can also be a ValueError. Its outcome is unknown.
        known = job.tool in BUILTINS or isinstance(exc, ToolFailed)
        state = "failed" if known else "unknown"
        error = str(exc)[:300] if known else "The tool answer was not usable."
    except Exception:  # noqa: BLE001 - an external call may have taken effect.
        state, error = "unknown", "The tool connection failed or timed out."
    with store.connect() as db:
        db.execute("select 1 from rooms where id=%s for update", (job.room,))
        row = db.execute(
            """select side_effect from tool_executions where room=%s and id=%s
            and state='running' and fence=%s""",
            (job.room, job.id, job.fence),
        ).fetchone()
        if row:
            if state == "unknown":
                state = "indeterminate" if row[0] else "failed"
            settle(db, job.room, job.id, state, output, error)
    return True


class Enable(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool
    version: str = Field(max_length=64)
    side_effect: bool = True


class Grant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent: UUID
    version: str = Field(max_length=64)
    skip_approval: bool = False


class Checked(BaseModel):
    model_config = ConfigDict(extra="forbid")
    happened: bool
    note: str = Field(default="", max_length=400)


def checked(db, room, xid, actor, body):
    """A person looked at an action whose result is unknown. Only then may it repeat."""
    row = db.execute(
        """update tool_executions set state=%s,verification='person',error=%s
        where room=%s and id=%s and state='indeterminate' returning task,tool""",
        (
            "completed" if body.happened else "failed",
            f"{actor} checked: it {'happened' if body.happened else 'did not happen'}. "
            f"{body.note}".strip(),
            room,
            xid,
        ),
    ).fetchone()
    if not row:
        raise HTTPException(409, "This action has no unknown result any more.")
    event(
        db,
        room,
        row[0],
        actor,
        "agent.tool.checked",
        execution=str(xid),
        tool=row[1],
        happened=body.happened,
        note=body.note,
    )
    return {"state": "completed" if body.happened else "failed"}


def routes(access):
    router = APIRouter(prefix="/tools")

    @router.post("/executions/{xid}/checked")
    def looked(xid: UUID, body: Checked, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            people_only(db, room, actor)
            return checked(db, room, xid, actor, body)

    @router.get("/registry")
    def listing(authorization: str = Header()):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            people_only(db, room, actor)
            grants: dict[str, list] = {}
            for tool, agent, version, skip in db.execute(
                "select tool,agent,version,skip_approval from tool_grants where room=%s",
                (room,),
            ):
                grants.setdefault(tool, []).append(
                    {"agent": agent, "version": version, "skip_approval": skip}
                )
            return {
                "servers": sorted(servers()),
                "tools": [
                    {**tool, "grants": grants.get(name, [])}
                    for name, tool in registry(db, room).items()
                ],
            }

    @router.post("/servers/{server}/discover")
    def find(server: str, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, _):
            protected(db, room)
        if server not in servers():
            raise HTTPException(404, "The operator has not configured that server.")
        tools = discover(server)[:100]
        with access(authorization, "mission.manage") as (db, room, actor):
            db.execute(
                "update registered_tools set available=false where room=%s and server=%s",
                (room, server),
            )
            found = []
            for tool in tools:
                if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", tool.name) or not all(
                    safe_schema(item)
                    for item in (tool.inputSchema, tool.outputSchema)
                    if item is not None
                ):
                    continue
                tid = f"mcp.{server}.{tool.name}"
                description = (tool.description or "")[:1000].replace("\x00", "")
                version = tool_version(tool)
                # A changed definition loses its approval and every grant that named it.
                db.execute(
                    """insert into registered_tools(room,id,server,name,description,input_schema,version)
                    values(%s,%s,%s,%s,%s,%s,%s) on conflict(room,id) do update set
                      enabled=registered_tools.enabled and registered_tools.version=excluded.version,
                      description=excluded.description,input_schema=excluded.input_schema,
                      version=excluded.version,available=true""",
                    (
                        room,
                        tid,
                        server,
                        tool.name,
                        description,
                        Jsonb(tool.inputSchema),
                        version,
                    ),
                )
                found.append(tid)
            event(
                db,
                room,
                None,
                actor,
                "tools.discovered",
                server=server,
                count=len(found),
            )
            return {"found": found}

    @router.put("/registry/{tool}")
    def enable(tool: str, body: Enable, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            if body.enabled:
                passkeys.require_here(db, room, actor, authorization)
            if not db.execute(
                """update registered_tools set enabled=%s,side_effect=%s,reviewer=%s
                where room=%s and id=%s and version=%s returning id""",
                (body.enabled, body.side_effect, actor, room, tool, body.version),
            ).fetchone():
                raise HTTPException(409, "Reload the tool before changing it.")
            if not body.enabled:
                db.execute(
                    "delete from tool_grants where room=%s and tool=%s", (room, tool)
                )
            event(
                db,
                room,
                None,
                actor,
                "tool.enabled" if body.enabled else "tool.revoked",
                tool=tool,
            )
            return {"enabled": body.enabled}

    @router.put("/registry/{tool}/grants")
    def grant(tool: str, body: Grant, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            # A tool is one more right of an agent, also where it skips the approval.
            passkeys.require_here(db, room, actor, authorization)
            entry = registry(db, room).get(tool)
            if not entry or not entry["enabled"] or entry["version"] != body.version:
                raise HTTPException(409, "Enable the current tool version first.")
            if not db.execute(
                "select 1 from agents where room=%s and id=%s and shared and owner=%s",
                (room, body.agent, actor),
            ).fetchone():
                raise HTTPException(422, "Grant tools to one of your shared agents.")
            db.execute(
                """insert into tool_grants(room,tool,agent,version,skip_approval,actor)
                values(%s,%s,%s,%s,%s,%s) on conflict(room,tool,agent) do update set
                  version=excluded.version,skip_approval=excluded.skip_approval,actor=excluded.actor""",
                (room, tool, body.agent, body.version, body.skip_approval, actor),
            )
            event(
                db, room, None, actor, "tool.granted", tool=tool, agent=str(body.agent)
            )
            return {"granted": True}

    @router.delete("/registry/{tool}/grants/{agent}")
    def revoke(tool: str, agent: UUID, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            db.execute(
                "delete from tool_grants where room=%s and tool=%s and agent=%s",
                (room, tool, agent),
            )
            event(
                db, room, None, actor, "tool.grant_revoked", tool=tool, agent=str(agent)
            )
            return {"granted": False}

    @router.get("/executions")
    def receipts(
        authorization: str = Header(),
        run: UUID | None = None,
        limit: int = Query(default=50, ge=1, le=100),
    ):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            people_only(db, room, actor)
            columns = (
                "id,run,step,task,agent,mission_revision,tool,version,input,input_digest,"
                "side_effect,state,approver,output,error,verification,attempts,created,started,finished"
            )
            return [
                dict(zip(columns.split(","), row))
                for row in db.execute(
                    f"""select {columns} from tool_executions where room=%s
                    and (%s::uuid is null or run=%s) order by created desc,id limit %s""",
                    (room, run, run, limit),
                )
            ]

    return router
