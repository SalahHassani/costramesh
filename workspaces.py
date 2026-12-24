"""Isolated coding workspaces over immutable project snapshots.

Project and workspace trees live in PostgreSQL. Agents add revisions to their own
workspace only. Checks run a fixed command on one exact revision inside a container.
A person approves a verified revision before it becomes a new project version.
"""

import difflib
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import tempfile
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

import execution_profiles
import leaks
import planning
import tool_runtime
from access_control import protected
from agent_messages import people_only
from artifact_checks import auth_tuple, authorized

SCHEMA = """
create table code_blobs(
 room bigint not null references rooms on delete cascade, sha text not null, content bytea not null,
 primary key(room,sha));
create table projects(
 room bigint not null references rooms on delete cascade, id uuid not null, name text not null,
 owner text not null, version int not null default 1, created timestamptz not null default clock_timestamp(),
 primary key(room,id), unique(room,name));
create table project_versions(
 room bigint not null, project uuid not null, version int not null, tree jsonb not null,
 digest text not null, actor text not null, workspace uuid, note text not null default '',
 created timestamptz not null default clock_timestamp(), primary key(room,project,version),
 foreign key(room,project) references projects(room,id) on delete cascade);
create table workspaces(
 room bigint not null, id uuid not null, project uuid not null, base int not null, task text not null,
 agent uuid not null, actor text not null, profile text not null, head int not null default 0,
 state text not null default 'open' check(state in ('open','approved','rejected')),
 note text not null default '', created timestamptz not null default clock_timestamp(),
 primary key(room,id),
 foreign key(room,project,base) references project_versions(room,project,version) on delete cascade,
 foreign key(room,task) references work_tasks(room,key) on delete cascade,
 foreign key(room,agent) references agents(room,id) on delete cascade);
create table workspace_revisions(
 room bigint not null, workspace uuid not null, number int not null, tree jsonb not null,
 digest text not null, author text not null, message text not null,
 created timestamptz not null default clock_timestamp(), primary key(room,workspace,number),
 foreign key(room,workspace) references workspaces(room,id) on delete cascade);
create table workspace_checks(
 room bigint not null, id uuid not null, workspace uuid not null, number int not null,
 digest text not null, profile text not null, image text not null default '', actor text not null,
 actor_digest bytea not null, execution uuid,
 state text not null default 'queued' check(state in ('queued','running','passed','failed','cancelled')),
 fence uuid, deadline timestamptz, result jsonb, created timestamptz not null default clock_timestamp(),
 primary key(room,id),
 foreign key(room,workspace,number) references workspace_revisions(room,workspace,number) on delete cascade);
create index workspace_check_due on workspace_checks(state,deadline,created);
"""
# Where each contribution comes from. A merge names the project version it brought in.
LINEAGE = """
alter table workspace_revisions add column parent int,add column base int,add column merged int;
update workspace_revisions set parent=number-1 where number>0;
alter table project_versions add column receipt jsonb;
"""
MAX_FILES = 400
MAX_FILE = 512 * 1024
MAX_TREE = 5 * 1024 * 1024
MAX_REVISIONS = 200
TIMEOUT = 120
ProfileName = Literal["python", "javascript", "typescript", "java", "cpp"]


@dataclass(frozen=True)
class Runtime:
    """A fixed command and image. Requests can never supply either one."""

    command: str
    image_setting: str
    markers: tuple[str, ...]
    verified: bool = False


RUNTIMES: dict[str, Runtime] = {
    "python": Runtime(
        "python -m unittest discover -v", "MESH_PYTHON_RUN_IMAGE", (".py",)
    ),
    "javascript": Runtime(
        "node --test", "MESH_NODE_RUN_IMAGE", (".js", ".mjs", ".cjs")
    ),
    "typescript": Runtime(
        "tsc --noEmit -p . && node --test",
        "MESH_TYPESCRIPT_RUN_IMAGE",
        (".ts", ".tsx"),
    ),
    "java": Runtime(
        "mkdir -p out && javac -d out $(find . -name '*.java') && java -cp out Tests",
        "MESH_JAVA_RUN_IMAGE",
        (".java",),
    ),
    "cpp": Runtime("make test", "MESH_CPP_RUN_IMAGE", (".c", ".cc", ".cpp", ".h")),
}


def container(profile):
    backend = os.getenv("MESH_CHECK_CONTAINER", "")
    binary = shutil.which(backend) if backend in ("docker", "podman") else None
    image = os.getenv(RUNTIMES[profile].image_setting, "")
    if not binary or not execution_profiles.IMAGE_DIGEST.fullmatch(image):
        return None
    return binary, image


def clean_path(path):
    parts = PurePosixPath(path).parts
    if (
        not path
        or len(path) > 200
        or not path.isprintable()
        or "\\" in path
        or path.startswith("/")
        or str(PurePosixPath(path)) != path
        or any(part in ("..", ".") or part.lower() == ".git" for part in parts)
    ):
        raise HTTPException(422, "The project contains an unsafe file path.")
    return path


def digest(tree):
    return hashlib.sha256(json.dumps(tree, sort_keys=True).encode()).hexdigest()


def check_tree(tree):
    if not tree or len(tree) > MAX_FILES:
        raise HTTPException(422, "A project needs between 1 and 400 files.")
    folded = {path.casefold() for path in tree}
    parents = {
        str(parent).casefold()
        for path in tree
        for parent in PurePosixPath(path).parents
        if str(parent) != "."
    }
    if len(folded) != len(tree) or folded & parents:
        raise HTTPException(422, "The project contains conflicting file paths.")


def store_blobs(db, room, contents):
    for content in contents:
        if len(content) > MAX_FILE:
            raise HTTPException(413, "A project file is larger than 512 KiB.")
    used = db.execute(
        "select coalesce(sum(octet_length(content)),0) from code_blobs where room=%s",
        (room,),
    ).fetchone()[0]
    if used + sum(map(len, contents)) > 100 * 1024 * 1024:
        raise HTTPException(413, "The code storage limit is reached.")
    names = []
    for content in contents:
        sha = hashlib.sha256(content).hexdigest()
        db.execute(
            "insert into code_blobs values(%s,%s,%s) on conflict do nothing",
            (room, sha, content),
        )
        names.append(sha)
    return names


def blobs(db, room, shas):
    return dict(
        db.execute(
            "select sha,content from code_blobs where room=%s and sha=any(%s)",
            (room, list(set(shas))),
        ).fetchall()
    )


def unpack(data):
    files: dict[str, bytes] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = [item for item in archive.infolist() if not item.is_dir()]
            if len(entries) > MAX_FILES or sum(e.file_size for e in entries) > MAX_TREE:
                raise HTTPException(413, "The project archive is too large.")
            for entry in entries:
                mode = entry.external_attr >> 16
                if stat.S_IFMT(mode) not in (0, stat.S_IFREG) or entry.flag_bits & 1:
                    raise HTTPException(422, "Links and encrypted files are refused.")
                with archive.open(entry) as source:
                    content = source.read(MAX_FILE + 1)
                path = clean_path(entry.filename)
                if len(content) > MAX_FILE or path in files:
                    raise HTTPException(422, "A file is too large or repeated.")
                files[path] = content
    except (
        zipfile.BadZipFile,
        zlib.error,
        EOFError,
        NotImplementedError,
        OSError,
        RuntimeError,
    ) as exc:
        raise HTTPException(422, "Expected a valid zip archive.") from exc
    check_tree(files)
    return files


def workspace(db, room, wid, agent=None):
    row = db.execute(
        """select w.id,w.project,w.base,w.task,w.agent,w.actor,w.profile,w.head,w.state,w.note,
            r.tree,r.digest,p.version,b.tree
        from workspaces w join workspace_revisions r on r.room=w.room and r.workspace=w.id and r.number=w.head
        join projects p on p.room=w.room and p.id=w.project
        join project_versions b on b.room=w.room and b.project=w.project and b.version=w.base
        where w.room=%s and w.id=%s and (%s::uuid is null or w.agent=%s)""",
        (room, wid, agent, agent),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Workspace unavailable.")
    names = "id project base task agent actor profile head state note tree digest project_version base_tree"
    return dict(zip(names.split(), row))


LISTED = 50


def changed_files(before, after):
    """The names and new hashes of what changed. An event lists the first of them."""
    changes = {
        path: after.get(path)
        for path in sorted({*before, *after})
        if before.get(path) != after.get(path)
    }
    return {"files": dict(list(changes.items())[:LISTED]), "changed": len(changes)}


def revise(db, room, item, tree, author, message, merged=None):
    if item["state"] != "open":
        raise HTTPException(409, "This workspace is closed.")
    if item["head"] + 1 > MAX_REVISIONS:
        raise HTTPException(409, "This workspace has reached its revision limit.")
    check_tree(tree)
    number = item["head"] + 1
    db.execute(
        """insert into workspace_revisions(room,workspace,number,tree,digest,author,message,
            parent,base,merged) values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            room,
            item["id"],
            number,
            Jsonb(tree),
            digest(tree),
            author,
            message,
            item["head"],
            merged or item["base"],
            merged,
        ),
    )
    db.execute(
        "update workspaces set head=%s where room=%s and id=%s",
        (number, room, item["id"]),
    )
    planning.event(
        db,
        room,
        item["task"],
        author,
        "workspace.changed",
        workspace=str(item["id"]),
        revision=number,
        digest=digest(tree),
        parent=item["head"],
        base=merged or item["base"],
        **({"merged": merged} if merged else {}),
        **changed_files(item["tree"], tree),
    )
    return {"revision": number, "digest": digest(tree)}


# Programs run what these files say, often as soon as somebody opens the folder.
STARTS = {
    ".circleci", ".claude", ".codex", ".cursor", ".devcontainer", ".envrc", ".gemini",
    ".github", ".gitlab-ci.yml", ".husky", ".mcp.json", ".pre-commit-config.yaml", ".vscode",
}  # fmt: skip


def runs_by_itself(path):
    return any(part.lower() in STARTS for part in PurePosixPath(path).parts)


def changes(db, room, old, new):
    paths = sorted(path for path in {*old, *new} if old.get(path) != new.get(path))
    content = blobs(
        db, room, [tree[path] for path in paths for tree in (old, new) if path in tree]
    )
    result = []
    for path in paths:
        before = content.get(old.get(path, ""), b"")
        after = content.get(new.get(path, ""), b"")
        try:
            lines = difflib.unified_diff(
                before.decode().splitlines(),
                after.decode().splitlines(),
                "a/" + path if path in old else "/dev/null",
                "b/" + path if path in new else "/dev/null",
                lineterm="",
            )
            diff = "\n".join(lines)[:40_000]
        except UnicodeError:
            diff = "Binary file changed."
        result.append(
            {
                "path": path,
                "change": "added"
                if path not in old
                else "deleted"
                if path not in new
                else "modified",
                "diff": diff,
                "runs_by_itself": runs_by_itself(path),
            }
        )
    return result


def conflicts(base, ours, theirs):
    """Paths that both sides changed since the base, to different contents."""
    return sorted(
        path
        for path in {*base, *ours, *theirs}
        if ours.get(path) != base.get(path)
        and theirs.get(path) != base.get(path)
        and ours.get(path) != theirs.get(path)
    )


OURS, THEIRS = "<<<<<<< this workspace", ">>>>>>> project version"


def merge_text(base, ours, theirs):
    """Merge three versions of a text by lines. Return the text and whether both sides clash."""
    with tempfile.TemporaryDirectory() as folder:
        paths = []
        for name, content in (("ours", ours), ("base", base), ("theirs", theirs)):
            paths.append(Path(folder, name))
            paths[-1].write_bytes(content)
        try:
            done = subprocess.run(
                [
                    "git",
                    "merge-file",
                    "-p",
                    *("-L", OURS[8:], "-L", "base", "-L", THEIRS[8:]),
                    *map(str, paths),
                ],
                capture_output=True,
                timeout=10,
                check=False,
                cwd=folder,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None, True
    if done.returncode < 0 or done.returncode > 127:
        return None, True  # A binary file, or git could not read it.
    return done.stdout, done.returncode > 0


def combine(db, room, base, ours, theirs):
    """Bring the project's newer version into a workspace.

    Returns the tree, the files merged by lines, the files with marked conflicts and those
    that need a decision because one side deleted them or they are not text."""
    tree = dict(theirs)
    merged: list[str] = []
    marked: list[str] = []
    undecided: list[str] = []
    for path in {*base, *ours}:
        if ours.get(path) != base.get(path):
            if path in ours:
                tree[path] = ours[path]
            else:
                tree.pop(path, None)
    for path in conflicts(base, ours, theirs):
        if path not in ours or path not in theirs:
            undecided.append(path)
            continue
        found = blobs(db, room, [t[path] for t in (base, ours, theirs) if path in t])
        text, clash = merge_text(
            found[base[path]] if path in base else b"",
            found[ours[path]],
            found[theirs[path]],
        )
        if text is None:
            undecided.append(path)
            continue
        tree[path] = store_blobs(db, room, [text])[0]
        (marked if clash else merged).append(path)
    return tree, merged, marked, undecided


def unresolved(db, room, item):
    """Changed files that still hold conflict marks."""
    changed = [
        path for path, sha in item["tree"].items() if sha != item["base_tree"].get(path)
    ]
    content = blobs(db, room, [item["tree"][path] for path in changed])
    return sorted(
        path
        for path in changed
        if {OURS.encode(), THEIRS.encode()}
        & {line.rstrip() for line in content[item["tree"][path]].splitlines()}
    )


def others(db, room, item):
    """Files that other open workspaces of the same project change now."""
    found = []
    for agent, task, tree, base in db.execute(
        """select a.name,w.task,r.tree,b.tree from workspaces w
        join agents a on a.room=w.room and a.id=w.agent
        join workspace_revisions r on r.room=w.room and r.workspace=w.id and r.number=w.head
        join project_versions b on b.room=w.room and b.project=w.project and b.version=w.base
        where w.room=%s and w.project=%s and w.id<>%s and w.state='open' and w.head>0
        order by w.created limit 20""",
        (room, item["project"], item["id"]),
    ):
        paths = sorted(p for p in {*tree, *base} if tree.get(p) != base.get(p))
        if paths:
            found.append({"agent": agent, "task": task, "paths": paths[:20]})
    return found


def beside(db, room, task, agent):
    """The same for the workspace of a task, for the agent that works in it."""
    row = db.execute(
        """select id from workspaces where room=%s and task=%s and agent=%s and state='open'
        order by created desc limit 1""",
        (room, task, agent),
    ).fetchone()
    return others(db, room, workspace(db, room, row[0])) if row else []


def bring_in(db, room, item, author):
    """Move a workspace to the project's current version, with marks where both changed."""
    current = project_tree(db, room, item["project"], item["project_version"])
    tree, merged, marked, undecided = combine(
        db, room, item["base_tree"], item["tree"], current
    )
    result = revise(
        db,
        room,
        item,
        tree,
        author,
        "Bring in the current version",
        merged=item["project_version"],
    )
    db.execute(
        "update workspaces set base=%s where room=%s and id=%s",
        (item["project_version"], room, item["id"]),
    )
    result |= {"merged": merged, "conflicts": marked, "kept": undecided}
    if marked:
        return result
    adopt(db, room, item, result)
    return {**result, **test_merge(db, room, item["id"])}


def test_merge(db, room, wid):
    """Lines that fit together can still be wrong together, so the tests run at once."""
    item = workspace(db, room, wid)
    if verified(db, room, item):
        return {"check": "passed"}
    try:
        with db.transaction():
            return {"check": str(queue_check(db, room, item, item["actor"]))}
    except HTTPException as error:
        return {"check": None, "not_tested": str(error.detail)}


def adopt(db, room, item, merge):
    """A result that waits for a decision is now the merged code, not what it was before.

    Reviews and tests name exact code, so those of the earlier revision stop counting."""
    import agent_runs
    import teamwork

    row = db.execute(
        """select id from agent_runs where room=%s and task=%s and agent=%s and state='verifying'
        and checkpoint->'submission'->'workspace'->>'id'=%s""",
        (room, item["task"], item["agent"], str(item["id"])),
    ).fetchone()
    if not row:
        return
    run = agent_runs.load(db, room, row[0])
    before = run["checkpoint"]["submission"]["workspace"]["revision"]
    run["checkpoint"]["submission"]["workspace"]["revision"] = merge["revision"]
    agent_runs.note(
        db,
        room,
        run,
        {
            "kind": "result_merged",
            "text": f"Revision {before} became {merge['revision']} with project version "
            f"{item['project_version']}. It needs new tests and reviews.",
        },
    )
    teamwork.request_required(db, room, run)


def delivered(db, room, run):
    """Refuse to accept a result while its code has moved on."""
    named = run["checkpoint"]["submission"].get("workspace")
    row = (
        named
        and db.execute(
            "select head from workspaces where room=%s and id=%s and state='open'",
            (room, named["id"]),
        ).fetchone()
    )
    if row and row[0] != named["revision"]:
        raise HTTPException(
            409,
            f"The code is at revision {row[0]}, and this result is about revision "
            f"{named['revision']}. Ask the agent to submit again.",
        )


def queue_check(db, room, item, actor, execution=None):
    settings = container(item["profile"])
    if not settings:
        raise HTTPException(503, "The operator has not configured this runtime.")
    auth = auth_tuple(db, room, actor)
    if not auth:
        raise HTTPException(403, "The check needs a current coordinator.")
    if (
        db.execute(
            "select count(*) from workspace_checks where room=%s and state in ('queued','running')",
            (room,),
        ).fetchone()[0]
        >= 8
    ):
        raise HTTPException(429, "Too many checks are already queued.")
    cid = uuid4()
    db.execute(
        """insert into workspace_checks(room,id,workspace,number,digest,profile,image,actor,
            actor_digest,execution) values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            room,
            cid,
            item["id"],
            item["head"],
            item["digest"],
            item["profile"],
            settings[1],
            actor,
            auth[4],
            execution,
        ),
    )
    return cid


def command(binary, image, runtime, directory, name):
    """Copy the read-only source to memory and run there, without network or privileges."""
    return [
        binary, "run", "--rm", "--name", name, "--pull=never", "--network=none", "--ipc=none",
        "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=128",
        "--memory=512m", "--memory-swap=512m", "--cpus=1", "--ulimit=nofile=256:256",
        "--user=65534:65534", "--env=HOME=/work", "--workdir=/work",
        "--tmpfs=/work:rw,exec,nosuid,nodev,size=134217728,mode=1777",
        "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=33554432",
        "--mount", f"type=bind,source={directory},destination=/input,readonly",
        "--entrypoint", "/bin/sh", image, "-c",
        "cp -r /input/. /work/ && cd /work && " + runtime.command,
    ]  # fmt: skip


def execute(profile, image, files, job):
    settings = container(profile)
    if not settings or settings[1] != image:
        return {"passed": False, "diagnostic": "The configured runtime image changed."}
    name = "costramesh-work-" + job.hex
    with (
        tempfile.TemporaryDirectory(prefix="costramesh-work-") as directory,
        tempfile.TemporaryFile() as output,
    ):
        root = Path(directory)
        for path, content in files.items():
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        for path in [root, *root.rglob("*")]:
            path.chmod(0o755 if path.is_dir() else 0o444)
        try:
            process = subprocess.Popen(
                command(settings[0], image, RUNTIMES[profile], root, name),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=execution_profiles.runtime_env(),
            )
            code = collect(process, output, settings[0], name)
        except OSError:
            return {"passed": False, "diagnostic": "The container could not start."}
        size = output.tell()
        output.seek(max(0, size - 4000))
        tail = output.read().decode(errors="replace").replace("\x00", "")
    if code is None:
        reason = "The check exceeded its time or output limit."
    elif code == 0:
        reason = "The fixed test command succeeded."
    elif code in (125, 126, 127):
        reason = "The container or toolchain could not start."
    else:
        reason = "The fixed test command failed."
    return {"passed": code == 0, "exit": code, "diagnostic": reason, "output": tail}


def collect(process, output, binary, name):
    """Stop a container that runs too long or prints too much."""
    from threading import Timer

    expired = []

    def stop():
        expired.append(True)
        # Stop the client first. The runtime cannot remove a container while its
        # attached output waits for a reader.
        process.kill()
        try:
            subprocess.run(
                [binary, "rm", "-f", name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=execution_profiles.runtime_env(),
                timeout=20,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass

    timer = Timer(TIMEOUT, stop)
    timer.start()
    try:
        size = 0
        while chunk := process.stdout.read(65536):
            size += len(chunk)
            if size > 2 * 1024 * 1024:
                stop()
                break
            output.write(chunk)
        code = process.wait()
    finally:
        timer.cancel()
        process.stdout.close()
    return None if expired else code


def claim(store, policy):
    with store.connect() as db:
        found = db.execute(
            """select r.id,c.id from workspace_checks c join rooms r on r.id=c.room
            where (c.state='queued' and not exists(
                select 1 from primary_missions h where h.room=c.room and h.halted)) or (c.state='running' and c.deadline<=clock_timestamp())
            order by c.created,c.id limit 1 for update of r skip locked"""
        ).fetchone()
        if not found:
            return False
        room, cid = found
        row = db.execute(
            """select c.state,c.actor,c.actor_digest,c.profile,c.image,r.tree,c.digest
            from workspace_checks c join workspace_revisions r on r.room=c.room
              and r.workspace=c.workspace and r.number=c.number
            where c.room=%s and c.id=%s and c.state in ('queued','running')""",
            (room, cid),
        ).fetchone()
        if not row:
            return False
        state, actor, key, profile, image, tree, expected = row
        if (
            state == "running"
            or not authorized(policy, room, auth_tuple(db, room, actor), key)
            or digest(tree) != expected
        ):
            finish(
                db,
                room,
                cid,
                "cancelled",
                {"diagnostic": "The check was interrupted or lost its authorization."},
            )
            return True
        fence = uuid4()
        db.execute(
            """update workspace_checks set state='running',fence=%s,
                deadline=clock_timestamp()+interval '4 minutes' where room=%s and id=%s""",
            (fence, room, cid),
        )
        content = blobs(db, room, tree.values())
        return (
            room,
            cid,
            fence,
            profile,
            image,
            {path: content[sha] for path, sha in tree.items()},
        )


def finish(db, room, cid, state, result):
    row = db.execute(
        """update workspace_checks set state=%s,result=%s,fence=null,deadline=null
        where room=%s and id=%s returning workspace,number,digest,execution,actor""",
        (state, Jsonb(result), room, cid),
    ).fetchone()
    task = db.execute(
        "select task from workspaces where room=%s and id=%s", (room, row[0])
    ).fetchone()[0]
    planning.event(
        db,
        room,
        task,
        row[4],
        "workspace.check." + state,
        check=str(cid),
        workspace=str(row[0]),
        revision=row[1],
        digest=row[2],
    )
    if (
        row[3]
        and db.execute(
            "select 1 from tool_executions where room=%s and id=%s and state='running'",
            (room, row[3]),
        ).fetchone()
    ):
        tool_runtime.settle(
            db,
            room,
            row[3],
            "completed",
            {
                "check": state,
                "revision": row[1],
                "digest": row[2],
                "untrusted": True,
                **result,
            },
        )


def dispatch(store, policy):
    job = claim(store, policy)
    if not isinstance(job, tuple):
        return job
    room, cid, fence, profile, image, files = job
    try:
        result = execute(profile, image, files, cid)
    except Exception:  # noqa: BLE001 - untrusted code must end with a receipt.
        result = {"passed": False, "diagnostic": "The check stopped unexpectedly."}
    with store.connect() as db:
        db.execute("select 1 from rooms where id=%s for update", (room,))
        if db.execute(
            """select 1 from workspace_checks where room=%s and id=%s and state='running'
            and fence=%s""",
            (room, cid, fence),
        ).fetchone():
            finish(db, room, cid, "passed" if result["passed"] else "failed", result)
    return True


# Agent tools. Each one works only on a workspace assigned to the calling agent.


def assigned(db, room, agent, args):
    try:
        return workspace(db, room, UUID(args["workspace"]), agent)
    except HTTPException as error:
        raise ValueError(str(error.detail)) from error


RELATED = """(w.agent=%(agent)s or exists(
    select 1 from agent_runs r where r.room=w.room and r.agent=%(agent)s
    and r.state not in ('completed','failed','cancelled') and (
      exists(select 1 from work_dependencies d where d.room=r.room and d.task=r.task
        and d.requires=w.task)
      or exists(select 1 from agent_reviews v join agent_runs s
        on s.room=v.room and s.id=v.subject_run
        where v.room=r.room and v.task=r.task and s.task=w.task)
      or exists(select 1 from agent_questions q join agent_runs s
        on s.room=q.room and s.id=q.run
        where q.room=r.room and q.task=r.task and s.task=w.task))))"""


def readable(db, room, agent, args):
    """An agent may read and test code that its current task reviews or builds on."""
    if not db.execute(
        f"select 1 from workspaces w where w.room=%(room)s and w.id=%(id)s and {RELATED}",
        {"room": room, "id": UUID(args["workspace"]), "agent": agent},
    ).fetchone():
        raise ValueError("Workspace unavailable.")
    return workspace(db, room, UUID(args["workspace"]))


def text_of(db, room, tree, path):
    if path not in tree:
        raise ValueError("That file is not in the workspace.")
    try:
        text = blobs(db, room, [tree[path]])[tree[path]].decode()
    except UnicodeError as exc:
        raise ValueError("Only UTF-8 files can be read.") from exc
    if "\x00" in text:
        raise ValueError("Only UTF-8 files can be read.")
    return text


def tool_list(db, room, agent, args):
    if "workspace" not in args:
        return [
            {
                "workspace": str(wid),
                "task": task,
                "revision": head,
                "profile": profile,
                "access": "write" if own else "read",
            }
            for wid, task, head, profile, own in db.execute(
                f"""select w.id,w.task,w.head,w.profile,w.agent=%(agent)s from workspaces w
                where w.room=%(room)s and w.state='open' and {RELATED}
                order by w.created desc limit 20""",
                {"room": room, "agent": agent},
            )
        ]
    item = readable(db, room, agent, args)
    return {
        "revision": item["head"],
        "files": sorted(item["tree"])[:200],
        "review_note": item["note"],
        "outdated": item["base"] != item["project_version"],
        "others_are_changing": others(db, room, item),
    }


def tool_read(db, room, agent, args):
    item = readable(db, room, agent, args)
    text = text_of(db, room, item["tree"], args["path"])
    start = args.get("offset", 0)
    return {
        "revision": item["head"],
        "text": text[start : start + 4500],
        "next_offset": start + 4500 if start + 4500 < len(text) else None,
    }


def save(db, room, agent, args, item, path, text):
    try:
        clean_path(path)
        tree = {name: sha for name, sha in item["tree"].items() if name != path}
        if text is not None:
            tree[path] = store_blobs(db, room, [text.encode()])[0]
        result = revise(
            db, room, item, tree, f"agent:{agent}", args.get("message", "Edit " + path)
        )
        beside_it = [o for o in others(db, room, item) if path in o["paths"]]
        if beside_it:
            names = ", ".join(f"{o['agent']} ({o['task']})" for o in beside_it[:3])
            result["warning"] = f"Also changed by {names}. Keep this change small."
        return result
    except HTTPException as error:
        raise ValueError(str(error.detail)) from error


def tool_write(db, room, agent, args):
    item = assigned(db, room, agent, args)
    if args["revision"] != item["head"]:
        raise ValueError("The workspace changed. Read its current revision first.")
    if args.get("text") is None and args["path"] not in item["tree"]:
        raise ValueError("That file is not in the workspace.")
    return save(db, room, agent, args, item, args["path"], args.get("text"))


def tool_replace(db, room, agent, args):
    item = assigned(db, room, agent, args)
    if args["revision"] != item["head"]:
        raise ValueError("The workspace changed. Read its current revision first.")
    text = text_of(db, room, item["tree"], args["path"])
    if text.count(args["old"]) != 1:
        raise ValueError("The old text must occur exactly once.")
    return save(
        db,
        room,
        agent,
        args,
        item,
        args["path"],
        text.replace(args["old"], args["new"]),
    )


def tool_sync(db, room, agent, args):
    item = assigned(db, room, agent, args)
    if args["revision"] != item["head"]:
        raise ValueError("The workspace changed. Read its current revision first.")
    if item["base"] == item["project_version"]:
        return {"revision": item["head"], "outdated": False}
    try:
        return bring_in(db, room, item, f"agent:{agent}")
    except HTTPException as error:
        raise ValueError(str(error.detail)) from error


def tool_diff(db, room, agent, args):
    item = readable(db, room, agent, args)
    parts = [
        entry["diff"] for entry in changes(db, room, item["base_tree"], item["tree"])
    ]
    return {"revision": item["head"], "diff": "\n".join(parts)[:4500]}


def tool_check(db, room, agent, args, execution):
    item = readable(db, room, agent, args)
    try:
        queue_check(db, room, item, item["actor"], execution)
    except HTTPException as error:
        raise ValueError(str(error.detail)) from error


WORKSPACE = {"type": "string", "minLength": 36, "maxLength": 36}
PATH = {"type": "string", "minLength": 1, "maxLength": 200}
REVISION = {"type": "integer", "minimum": 0}
TEXT = {"type": "string", "maxLength": 24000}
tool_runtime.BUILTINS.update(
    {
        "code.list": tool_runtime.Builtin(
            "List your workspaces, or the files in one.",
            tool_runtime.schema((), workspace=WORKSPACE),
            tool_list,
        ),
        "code.read": tool_runtime.Builtin(
            "Read part of a workspace file.",
            tool_runtime.schema(
                ("workspace", "path"),
                workspace=WORKSPACE,
                path=PATH,
                offset={"type": "integer", "minimum": 0},
            ),
            tool_read,
        ),
        "code.write": tool_runtime.Builtin(
            "Write a workspace file as a new revision. Leave out text to delete the file.",
            tool_runtime.schema(
                ("workspace", "revision", "path"),
                workspace=WORKSPACE,
                revision=REVISION,
                path=PATH,
                text=TEXT,
                message=PATH,
            ),
            tool_write,
        ),
        "code.replace": tool_runtime.Builtin(
            "Replace one exact passage in a workspace file as a new revision.",
            tool_runtime.schema(
                ("workspace", "revision", "path", "old", "new"),
                workspace=WORKSPACE,
                revision=REVISION,
                path=PATH,
                old={**TEXT, "minLength": 1},
                new=TEXT,
                message=PATH,
            ),
            tool_replace,
        ),
        "code.sync": tool_runtime.Builtin(
            "Bring the project's newest version into your workspace. Conflicts are marked.",
            tool_runtime.schema(
                ("workspace", "revision"), workspace=WORKSPACE, revision=REVISION
            ),
            tool_sync,
        ),
        "code.diff": tool_runtime.Builtin(
            "Show all changes in a workspace against its base.",
            tool_runtime.schema(("workspace",), workspace=WORKSPACE),
            tool_diff,
        ),
        "code.check": tool_runtime.Builtin(
            "Run the workspace's fixed test command in an isolated container.",
            tool_runtime.schema(("workspace",), workspace=WORKSPACE),
            tool_check,
            deferred=True,
        ),
    }
)


class Open(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task: planning.TaskKey
    agent: UUID
    profile: ProfileName


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "reject", "request_changes", "rebase", "merge"]
    digest: str = Field(min_length=64, max_length=64)
    note: str = Field(default="", max_length=2000)
    merge_read: bool = False
    without_reviews: bool = False


def project_tree(db, room, project, version):
    row = db.execute(
        "select tree from project_versions where room=%s and project=%s and version=%s",
        (room, project, version),
    ).fetchone()
    if not row:
        raise HTTPException(404)
    return row[0]


def verified(db, room, item):
    row = db.execute(
        """select id from workspace_checks where room=%s and workspace=%s and digest=%s
        and state='passed' order by created desc limit 1""",
        (room, item["id"], item["digest"]),
    ).fetchone()
    return row and row[0]


def named(db, room, author):
    """Agents have ids in the records. People see names."""
    row = (
        db.execute(
            "select name from agents where room=%s and id::text=%s", (room, author[6:])
        ).fetchone()
        if author.startswith("agent:")
        else None
    )
    return row[0] if row else author


def last_merge(db, room, wid):
    """The latest project version that was brought into this workspace."""
    return db.execute(
        "select max(merged) from workspace_revisions where room=%s and workspace=%s",
        (room, wid),
    ).fetchone()[0]


def support(db, room, item):
    """The reviews of exactly this revision, how many support it and how many it needs."""
    import agent_runs
    import teamwork

    task = agent_runs.task(db, room, item["task"])
    needed = task.get("reviews") or 0
    row = db.execute(
        """select id from agent_runs where room=%s and task=%s and agent=%s
        and checkpoint->'submission'->'workspace'->>'id'=%s
        and checkpoint->'submission'->'workspace'->>'revision'=%s
        order by created desc limit 1""",
        (room, item["task"], item["agent"], str(item["id"]), str(item["head"])),
    ).fetchone()
    found = teamwork.reviews(db, room, row[0]) if row else []
    other = bool((task.get("contract") or {}).get("other_model"))
    return found, len(teamwork.supporters(found, other)), needed


def reviewed(db, room, item, actor, body):
    """The reviews that the task needs also count for its code."""
    found, supporting, needed = support(db, room, item)
    if supporting < needed:
        if not body.without_reviews:
            raise HTTPException(
                409,
                f"This task needs {needed} independent reviews of exactly this revision. "
                f"It has {supporting}.",
            )
        if not body.note.strip():
            raise HTTPException(422, "Say why you approve it without the reviews.")
        planning.event(
            db,
            room,
            item["task"],
            actor,
            "agent.review.waived",
            workspace=str(item["id"]),
            reason=body.note,
            needed=needed,
            support=supporting,
        )
    return [str(entry["id"]) for entry in found if entry["exact"] and entry["verdict"]]


def review(db, room, wid, actor, body):
    item = workspace(db, room, wid)
    if item["state"] != "open" or item["digest"] != body.digest:
        raise HTTPException(409, "The workspace changed. Review its current revision.")
    result: dict = {}
    sealed: dict = {}
    if body.action == "rebase":
        current = project_tree(db, room, item["project"], item["project_version"])
        _, _, marked, undecided = combine(
            db, room, item["base_tree"], item["tree"], current
        )
        if clash := sorted([*marked, *undecided]):
            raise HTTPException(
                409, "Both sides changed the same lines: " + ", ".join(clash[:10])
            )
        result = bring_in(db, room, item, actor)
    elif body.action == "merge":
        # The agent resolves the marks. What it cannot see marked keeps its own version.
        result = bring_in(db, room, item, actor)
        if result["conflicts"]:
            note = "Resolve the marked conflicts in: " + ", ".join(result["conflicts"])
            body.note = f"{note}. {body.note}".strip()[:2000]
    elif body.action == "approve":
        if item["base"] != item["project_version"]:
            raise HTTPException(
                409, "The project changed. Rebase and check the workspace again."
            )
        if item["tree"] == item["base_tree"]:
            raise HTTPException(409, "The workspace has no changes.")
        if left := unresolved(db, room, item):
            raise HTTPException(409, "Conflicts remain in: " + ", ".join(left[:10]))
        check = verified(db, room, item)
        if not check:
            raise HTTPException(409, "This exact revision needs a passed check.")
        merged = last_merge(db, room, wid)
        if merged and not body.merge_read:
            raise HTTPException(
                409,
                "This code was merged with a newer project version. Read the merged result "
                "and confirm that you did.",
            )
        reviews = reviewed(db, room, item, actor, body)
        version = item["project_version"] + 1
        receipt = {
            "project": str(item["project"]),
            "version": version,
            "parent": item["project_version"],
            "workspace": str(wid),
            "revision": item["head"],
            "digest": item["digest"],
            "merged": merged,
            "task": item["task"],
            "contributor": f"agent:{item['agent']}",
            "files": {
                path: [item["base_tree"].get(path), item["tree"].get(path)]
                for path in sorted({*item["base_tree"], *item["tree"]})
                if item["base_tree"].get(path) != item["tree"].get(path)
            },
            "check": str(check),
            "reviews": reviews,
            "approved_by": actor,
        }
        db.execute(
            """insert into project_versions(room,project,version,tree,digest,actor,workspace,note,receipt)
            values(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                room,
                item["project"],
                version,
                Jsonb(item["tree"]),
                item["digest"],
                actor,
                wid,
                body.note,
                Jsonb(receipt),
            ),
        )
        db.execute(
            "update projects set version=%s where room=%s and id=%s",
            (version, room, item["project"]),
        )
        result = {"version": version, "check": check, "receipt": receipt}
        sealed = {
            "version": version,
            "revision": item["head"],
            "check": str(check),
            "receipt": hashlib.sha256(
                json.dumps(receipt, sort_keys=True).encode()
            ).hexdigest(),
        }
    elif not body.note.strip():
        raise HTTPException(422, "Explain the decision in the note.")
    state = {"approve": "approved", "reject": "rejected"}.get(body.action, "open")
    db.execute(
        "update workspaces set state=%s,note=%s where room=%s and id=%s",
        (state, body.note, room, wid),
    )
    planning.event(
        db,
        room,
        item["task"],
        actor,
        "workspace." + body.action,
        workspace=str(wid),
        digest=body.digest,
        **sealed,
    )
    return {"state": state, **result}


def assign(db, room, actor, pid, body):
    """Open a workspace of a project for one task and its agent."""
    row = db.execute(
        "select version from projects where room=%s and id=%s", (room, pid)
    ).fetchone()
    if not row:
        raise HTTPException(404)
    if not db.execute(
        """select 1 from agents g join work_tasks t on t.room=g.room and t.key=%s
        where g.room=%s and g.id=%s and g.shared and g.owner=%s""",
        (body.task, room, body.agent, actor),
    ).fetchone():
        raise HTTPException(422, "Choose a task and one of your shared agents.")
    tree = project_tree(db, room, pid, row[0])
    wid = uuid4()
    db.execute(
        """insert into workspaces(room,id,project,base,task,agent,actor,profile)
        values(%s,%s,%s,%s,%s,%s,%s,%s)""",
        (room, wid, pid, row[0], body.task, body.agent, actor, body.profile),
    )
    db.execute(
        """insert into workspace_revisions(room,workspace,number,tree,digest,author,message,base)
        values(%s,%s,0,%s,%s,%s,'Base',%s)""",
        (room, wid, Jsonb(tree), digest(tree), actor, row[0]),
    )
    planning.event(db, room, body.task, actor, "workspace.opened", workspace=str(wid))
    return {"id": wid, "base": row[0], "digest": digest(tree)}


def routes(access):
    router = APIRouter(prefix="/projects")

    @router.get("/runtimes")
    def runtimes(authorization: str = Header()):
        with access(authorization, "read") as (db, room, _):
            protected(db, room)
            return [
                {
                    "id": name,
                    "command": item.command,
                    "configured": container(name) is not None,
                    "verified": item.verified,
                    "network": "none",
                    "memory_mb": 512,
                    "processes": 128,
                    "timeout_seconds": TIMEOUT,
                }
                for name, item in RUNTIMES.items()
            ]

    def confirm(authorization):
        """Refuse before the body is read or unpacked. The change checks again."""
        with access(authorization, "mission.manage") as (db, room, _):
            protected(db, room)

    def create(authorization, name, data):
        files = unpack(data)
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            leaks.guard(db, room, name)
            shas = store_blobs(db, room, list(files.values()))
            tree = dict(zip(files, shas))
            pid = uuid4()
            if not db.execute(
                """insert into projects(room,id,name,owner) values(%s,%s,%s,%s)
                on conflict do nothing returning id""",
                (room, pid, name, actor),
            ).fetchone():
                raise HTTPException(409, "A project with that name already exists.")
            db.execute(
                """insert into project_versions(room,project,version,tree,digest,actor)
                values(%s,%s,1,%s,%s,%s)""",
                (room, pid, Jsonb(tree), digest(tree), actor),
            )
            suffixes = {PurePosixPath(path).suffix for path in tree}
            return {
                "id": pid,
                "version": 1,
                "digest": digest(tree),
                "files": len(tree),
                "languages": [
                    profile
                    for profile, runtime in RUNTIMES.items()
                    if suffixes.intersection(runtime.markers)
                ],
                "guidance": [
                    path
                    for path in (
                        "AGENTS.md",
                        "README.md",
                        "pyproject.toml",
                        "package.json",
                        "Makefile",
                    )
                    if path in tree
                ],
            }

    @router.post("", status_code=201)
    async def upload(
        request: Request,
        name: str = Query(min_length=1, max_length=80, pattern=r"\S"),
        authorization: str = Header(),
    ):
        await run_in_threadpool(confirm, authorization)
        data = bytearray()
        async for part in request.stream():
            data.extend(part)
            if len(data) > MAX_TREE:
                raise HTTPException(413, "Project archives are limited to 5 MiB.")
        return await run_in_threadpool(create, authorization, name, bytes(data))

    @router.get("")
    def listing(authorization: str = Header()):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            people_only(db, room, actor)
            return [
                dict(zip(("id", "name", "owner", "version", "digest"), row))
                for row in db.execute(
                    """select p.id,p.name,p.owner,p.version,v.digest from projects p join project_versions v
                      on v.room=p.room and v.project=p.id and v.version=p.version
                    where p.room=%s order by p.name limit 100""",
                    (room,),
                )
            ]

    @router.get("/{pid}/export")
    def export(pid: UUID, version: int = Query(ge=1), authorization: str = Header()):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            people_only(db, room, actor)
            tree = project_tree(db, room, pid, version)
            content = blobs(db, room, tree.values())
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(tree):
                archive.writestr(path, content[tree[path]])
        return Response(output.getvalue(), media_type="application/zip")

    @router.post("/{pid}/workspaces", status_code=201)
    def open_workspace(pid: UUID, body: Open, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            return assign(db, room, actor, pid, body)

    @router.get("/workspaces")
    def workspaces(authorization: str = Header()):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            people_only(db, room, actor)
            return [
                dict(
                    zip(
                        ("id", "project", "task", "agent", "base", "revision", "state"),
                        row,
                    )
                )
                for row in db.execute(
                    """select id,project,task,agent,base,head,state from workspaces
                    where room=%s order by created desc,id limit 100""",
                    (room,),
                )
            ]

    @router.get("/workspaces/{wid}")
    def detail(wid: UUID, authorization: str = Header()):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            people_only(db, room, actor)
            item = workspace(db, room, wid)
            current = project_tree(db, room, item["project"], item["project_version"])
            check = verified(db, room, item)
            _, supporting, needed = support(db, room, item)
            result = {
                key: value
                for key, value in item.items()
                if key not in ("tree", "base_tree")
            }
            return {
                **result,
                "stale": item["base"] != item["project_version"],
                "conflicts": conflicts(item["base_tree"], item["tree"], current),
                "unresolved": unresolved(db, room, item),
                "others": others(db, room, item),
                "verified_by": check,
                "merge": last_merge(db, room, wid),
                "reviews": {"support": supporting, "needed": needed},
                "changes": changes(db, room, item["base_tree"], item["tree"]),
                "history": [
                    dict(
                        zip(
                            (
                                "revision",
                                "digest",
                                "author",
                                "message",
                                "created",
                                "parent",
                                "base",
                                "merged",
                            ),
                            row,
                        )
                    )
                    for row in db.execute(
                        """select number,digest,author,message,created,parent,base,merged
                        from workspace_revisions
                        where room=%s and workspace=%s order by number""",
                        (room, wid),
                    )
                ],
                "checks": [
                    dict(
                        zip(
                            (
                                "id",
                                "revision",
                                "digest",
                                "profile",
                                "image",
                                "state",
                                "result",
                            ),
                            row,
                        )
                    )
                    for row in db.execute(
                        """select id,number,digest,profile,image,state,result from workspace_checks
                        where room=%s and workspace=%s order by created desc limit 30""",
                        (room, wid),
                    )
                ],
            }

    @router.get("/workspaces/{wid}/revisions/{number}")
    def contribution(wid: str, number: str, authorization: str = Header()):
        """One contribution: who made it, on what, and every file with its hashes."""
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            people_only(db, room, actor)
            if not number.isdecimal() or len(number) > 6:
                raise HTTPException(404, "Revision unavailable.")
            try:
                item = workspace(db, room, UUID(wid))
            except ValueError:
                raise HTTPException(404, "Workspace unavailable.") from None
            rows = {
                row[0]: row[1:]
                for row in db.execute(
                    """select number,tree,digest,author,message,created,parent,base,merged
                    from workspace_revisions where room=%s and workspace=%s and
                    number in (%s,(select parent from workspace_revisions
                      where room=%s and workspace=%s and number=%s))""",
                    (room, item["id"], int(number)) * 2,
                )
            }
            if int(number) not in rows:
                raise HTTPException(404, "Revision unavailable.")
            tree, sha, author, message, created, parent, base, merged = rows[
                int(number)
            ]
            # An accepted mission keeps only the first and the last revision.
            before = rows[parent][0] if parent in rows else None
            return {
                "workspace": item["id"],
                "project": item["project"],
                "task": item["task"],
                "revision": int(number),
                "parent": parent,
                "base": base,
                "merged": merged,
                "contributor": author,
                "name": named(db, room, author),
                "message": message,
                "created": created,
                "digest": sha,
                "files": None
                if before is None and parent is not None
                else {
                    path: [(before or {}).get(path), tree.get(path)]
                    for path in sorted({*(before or {}), *tree})
                    if (before or {}).get(path) != tree.get(path)
                },
            }

    @router.post("/workspaces/{wid}/checks", status_code=202)
    def check(wid: UUID, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            return {"id": queue_check(db, room, workspace(db, room, wid), actor)}

    @router.post("/workspaces/{wid}/review")
    def decide(wid: UUID, body: Review, authorization: str = Header()):
        with access(authorization, "mission.manage") as (db, room, actor):
            protected(db, room)
            return review(db, room, wid, actor, body)

    return router
