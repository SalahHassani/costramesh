"""Why an agent cannot work, and what a person does about it.

A wrong setting and something that is only not running need different actions, so each
finding says which it is. No value of a key is read into an answer."""

from uuid import UUID

import httpx
from cryptography.exceptions import InvalidTag
from fastapi import APIRouter, Header, HTTPException
from pydantic import ValidationError

from agents import agent_registry, worker_status
from core import limits
from core.work_records import people_only
from security import vault
from security.access_control import protected

OLLAMA = "http://127.0.0.1:11434/api/tags"
# The worst finding names the state.
STATES = ("misconfigured", "paused", "unavailable")
HOSTED = ("openai", "anthropic")


def ollama_models():
    """The names of the local models, or None when Ollama does not answer."""
    try:
        with httpx.Client(timeout=2, trust_env=False, follow_redirects=False) as client:
            answer = client.get(OLLAMA).raise_for_status().json()
        return [str(item["name"]) for item in answer["models"]]
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return None


def diagnose(db, room, aid):
    row = db.execute(
        "select name,shared,paused,config from agents where room=%s and id=%s",
        (room, aid),
    ).fetchone()
    if not row:
        raise HTTPException(404)
    name, shared, paused, config = row
    found: list[dict[str, str]] = []

    def add(kind, text, fix):
        found.append({"kind": kind, "text": text, "fix": fix})

    try:
        agent_registry.Profile.model_validate(
            {**config, "name": name, "shared": shared}
        )
    except ValidationError as error:
        # Names of the settings only. A value may hold something private.
        wrong = sorted({str(item["loc"][0]) for item in error.errors() if item["loc"]})
        add(
            "misconfigured",
            "These settings are not valid: "
            + (", ".join(wrong) or "the profile")
            + ".",
            "Open Edit profile, correct them and save.",
        )
    if paused:
        add("paused", "The agent is paused.", "Press Resume agent.")
    if not shared:
        add(
            "misconfigured",
            "It is not shared with this sandbox.",
            "Its owner shares it under Edit profile.",
        )
    if "task.execute" not in config.get("permissions", ()):
        add(
            "misconfigured",
            "It may not work on tasks.",
            "Give it the permission to work on tasks under Edit profile.",
        )
    provider = config.get("provider")
    if provider == "external":
        external(db, room, aid, add)
    elif provider != "deterministic":
        native(db, room, aid, config, add)
    if provider != "external" and not worker_status.capacity(db)["ready"]:
        add(
            "unavailable",
            "No worker process of this installation is running.",
            "Start CostraMesh again with ./costra start, and look at ./costra status.",
        )
    kinds = {item["kind"] for item in found}
    state = next((kind for kind in STATES if kind in kinds), "ready")
    return {"agent": str(aid), "name": name, "state": state, "findings": found}


def external(db, room, aid, add):
    issued, live, seen = db.execute(
        """select
          exists(select 1 from gateway_credentials where room=%(room)s and agent=%(agent)s),
          exists(select 1 from gateway_credentials where room=%(room)s and agent=%(agent)s
            and revoked is null and expires>clock_timestamp()),
          exists(select 1 from gateway_workers w join gateway_credentials c
            on c.room=w.room and c.id=w.credential where w.room=%(room)s and w.agent=%(agent)s
            and c.revoked is null and c.expires>clock_timestamp()
            and w.heartbeat>clock_timestamp()-interval '45 seconds')""",
        {"room": room, "agent": aid},
    ).fetchone()
    if not issued:
        add(
            "misconfigured",
            "It was never connected.",
            "Press Connect on the agent and run the command on the computer with the program.",
        )
    elif not live:
        add(
            "misconfigured",
            "Its worker key has expired or was withdrawn.",
            "Press Connect on the agent to make a new key.",
        )
    elif not seen:
        add(
            "unavailable",
            "Its program was not seen in the last 45 seconds.",
            "Start the worker again on its computer. Its settings need no change.",
        )


def native(db, room, aid, config, add):
    provider, model = config.get("provider"), config.get("model")
    if not model:
        add("misconfigured", "No model is named.", "Enter a model under Edit profile.")
    if provider in HOSTED:
        stored = db.execute(
            """select ciphertext from agent_credentials
            where room=%s and agent=%s and provider=%s""",
            (room, aid, provider),
        ).fetchone()
        if not stored:
            add(
                "misconfigured",
                "No service key is saved for it.",
                "Save the key of the model service here.",
            )
        else:
            context = vault.agent_context(room, aid, provider)
            try:
                vault.unseal(vault.root_key(False), stored[0], context)
            except (InvalidTag, ValueError, HTTPException):
                add(
                    "misconfigured",
                    "The saved service key cannot be opened. This happens when the "
                    "vault key of the installation changed, for example after a restore.",
                    "Save the key of the model service again.",
                )
        refused = last_refused(db, room, aid)
        if refused == "busy":
            add(
                "unavailable",
                "The model service refused the last request because of its rate limit or "
                "the credit of the account.",
                "Wait and start the run again. If it stays, look at the limits and the "
                "credit at the service.",
            )
        elif refused:
            add(
                "misconfigured",
                "The model service refused the last request.",
                "Check the model name and the service key.",
            )
    elif provider == "ollama":
        if config.get("max_output_tokens", 512) >= limits.ollama_context():
            add(
                "misconfigured",
                "Its answers may be longer than the window of the local model.",
                "Lower the maximum output, or raise MESH_OLLAMA_CONTEXT.",
            )
        models = ollama_models()
        if models is None:
            add(
                "unavailable",
                "Ollama does not answer on the computer of CostraMesh.",
                "Start Ollama. The settings need no change.",
            )
        elif model and model not in models and f"{model}:latest" not in models:
            add(
                "misconfigured",
                f"Ollama has no model named {model}.",
                f"Run: ollama pull {model}, or choose another model.",
            )


def last_refused(db, room, aid):
    """ "busy" or "refused" when every model refused the newest request of this agent.

    A profile or key that was changed since then has not been refused yet."""
    row = db.execute(
        """select s.receipt,r.agent_revision=a.revision
          and r.credential_digest is not distinct from sha256(c.ciphertext)
        from agent_run_steps s join agent_runs r on r.room=s.room and r.id=s.run
        join agents a on a.room=r.room and a.id=r.agent
        left join agent_credentials c on c.room=a.room and c.agent=a.id
        where r.room=%s and r.agent=%s
        and s.state<>'running' order by s.started desc limit 1""",
        (room, aid),
    ).fetchone()
    attempts = (row[0] or {}).get("attempts") if row and row[1] else None
    if not attempts or any(item["state"] != "rejected" for item in attempts):
        return None
    busy = all(item.get("status") == "429" for item in attempts)
    return "busy" if busy else "refused"


def routes(access):
    router = APIRouter(prefix="/agents")

    @router.get("/{aid}/check")
    def check(aid: UUID, authorization: str = Header()):
        with access(authorization, "read") as (db, room, actor):
            protected(db, room)
            people_only(db, room, actor)
            if not db.execute(
                "select 1 from agents where room=%s and id=%s and (shared or owner=%s)",
                (room, aid, actor),
            ).fetchone():
                raise HTTPException(404)
            return diagnose(db, room, aid)

    return router
