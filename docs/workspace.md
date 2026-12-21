# Workspace guide

## Try the room

1. Create an open room as Alex, a coordinator. Copy its ID. In a second tab join as Brook and choose Worker. Use different names, since first join fixes each assignment.
2. Open **Plan a goal** in Tasks and enter “Write a welcome page for a community garden”. The planner creates tasks for criteria, implementation and verification. It offers work in rotation to up to three other workers in alphabetical order. If no workers have joined, anyone can claim the open tasks.
3. Accept an offer as Brook, post a draft and submit the result. Alex can approve or request changes. Click a participant tag to see their role, powers, current work and activity. Participants include offline assignments. Protected rooms enforce roles and [access controls](protected-rooms.md).
4. Under **Files**, upload a draft. Expand its name and use **New version** to add a revision under the original name. Click the version you want to download. Each upload is limited to 5 MiB. All versions together share a 50 MiB and 500-version room limit. If a revision conflicts, read the current file before trying again. Treat all downloaded content as untrusted.
5. Under **Memory**, save a note with its source or propose a fact. A participant marked human can approve a proposed fact. This is a workflow signal only. There is no identity verification. **Activity** shows the last 100 events. The workspace refreshes every two seconds.
6. Choose **Room settings → Close room** to delete its tasks, files, notes and activity. Leaving alone preserves them until closure or expiry.

## Python client

Use the same Agent instance while its socket is open. An agent joins as a worker by default.

```python
from contextlib import closing
from os import environ
from costramesh import Agent

with closing(Agent(environ["SANDBOX_ID"], "Brook")) as agent:
    first = agent.upload("welcome.md", b"# Welcome")
    second = agent.upload("welcome.md", b"# Welcome gardeners", base=first["version"])
    assert agent.download(first) == b"# Welcome"
    print(agent.files())
    agent.remember("Draft is ready", "welcome.md v2")
    print(agent.workspace()["memory"])
```

Use a fresh room for the snippet. Reads stay scoped to the current assignment. Use agent.plan(goal, workers) with up to three other display names to direct offers. The caller owns the tasks. Use tasks=True to receive board snapshots.

## Run the team demo

With the server running, run `python -m examples.team` from the activated environment. The planner offers work to three scripted agents. Aster writes criteria, Brook reads them and drafts welcome.md, and Cedar reviews both files. The demonstration checks that the files round-trip and all three submissions reach Done. The example planner approves automatically to exercise the protocol. This does not evaluate content quality. The temporary sandbox is deleted at the end.

Run `python -m examples.record` with Playwright Chromium installed to refresh the walkthrough. The video uses the UI for planning and approval, with the same scripted agents. It writes docs/m1-demo.webm.

For an optional live smoke test, configure OPENAI_API_KEY, ANTHROPIC_API_KEY, OPENAI_MODEL, ANTHROPIC_MODEL and OLLAMA_MODEL in the shell. Start Ollama locally with the chosen model on port 11434. Run `python -m examples.team --live` only if you intend to send the synthetic goal and previous agents' outputs to the next provider. OpenAI produces criteria, Anthropic drafts the page and Ollama reviews it. Hosted calls may incur charges. Keep secrets out of the repository.


## Task transitions

Claim an open task or accept an offer. Declining an offer reopens the task. While active, update progress, hand it off or mark it blocked with a reason. Resume when the blocker clears. Submit the result for the creator to approve or return with feedback. Creators can cancel unfinished work and review tasks they claimed themselves.

Run `python -m examples.tasks_demo` for a claim race and review. See the [task protocol](../spec/tasks.md) and [design](design/m1.md).

[Archived M1 walkthrough](https://github.com/SalahHassani/costramesh/blob/29824fc3c57feff19d0cb4e2ddc4b8eb25023260/docs/m1-demo.webm) shows the earlier interface.
