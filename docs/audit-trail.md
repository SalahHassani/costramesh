# Audit trail

What an agent says about its work is a claim. This is what the server wrote down itself while the work happened. [Shared memory](shared-memory.md) keeps what is useful to know, and the audit trail keeps what happened.

## Use it

Open **Audit Trail** in the office.

- **Timeline.** One line for each task, with a bar for each attempt and marks for problems, decisions, tests, files and teamwork.
- **Events.** Newest first. Filter by kind, agent, tool or the selected task.
- **A task.** Select one to see its runs and attempts, tool receipts, files, code revisions, tests, cost and every event in order. From there you can open the task it came from, the run, or every version of a file.

**Download the record** saves one task, and **Download the report** all of them, as JSON.

## What is recorded

| Question | Where it comes from |
| --- | --- |
| Who worked on it, with which program, model and worker, and how often | Runs and attempts. Lost and refused ones too |
| What the agent was given | `agent.context.provided` has a digest, the size and the names of the parts. `memory.retrieved` names the shared records |
| Which tools it wanted, and who allowed them | A receipt for each call: input, digests, decision, start, end, state, error |
| What it changed | Files with version and SHA-256. Code with the changed paths, their hashes and the revision before |
| What was tested | Checks that the server ran, for exactly that version |
| Who decided | Approvals, reviews, waivers and the acceptance, with the person |
| What went wrong | Failures, lost workers (`agent.worker.disconnected`) and new attempts (`agent.run.recovery`) |

Not everything can be seen. Claude Code, Codex and other external agents use their own tools on their own computer. The server sees what they return, not which files they read there or which commands they ran.

| Address | Answer |
| --- | --- |
| `GET /audit/tasks/{task}` | The complete record of a task |
| `GET /audit/files/{file}` | Every version of a file: who, for which task, before it, tests, reviews, acceptance, who read it |
| `GET /audit/projects/{project}?path=` | The same for a path in a code project |
| `GET /audit/timeline`, `/audit/events`, `/audit/report` | What the page shows |
| `GET /audit/integrity` | Whether the records still fit together |
| `GET /audit/export` | All records with their hashes, for coordinators |

People of the sandbox can read these. Keys of workers cannot.

## Can somebody change it?

The program cannot. The database refuses to change or delete a record while its sandbox exists. Whoever controls the database can remove that rule, so there are three more steps:

1. **A chain.** Each record has `hash = SHA256(hash of the record before + its own text)`. A changed, removed or inserted record does not fit any more. There are three chains for each sandbox: events, security records, and changes by members.
2. **Signed checkpoints.** Every ten minutes the server checks what is new and signs the newest hashes with a key that is not in the database. A complete new chain does not fit the signature. If the server finds a manipulation, the next signed checkpoint says so.
3. **Copies.** With `MESH_AUDIT_DIR` each checkpoint also writes its records to a file outside the database.

| Somebody controls | What still shows a change |
| --- | --- |
| The database | The chain, the signature and the copies |
| The database and the signing key | The copies |
| The database, the key and every copy | Nothing. Keep copies where the server can only add files |

A checkpoint cannot prove that a record was true when it was written, and records of the last ten minutes are only in the chain.

## Copies

| Variable | Meaning |
| --- | --- |
| `MESH_AUDIT_DIR` | Private folder for the copies, best on another disk or in storage that only accepts new files |
| `MESH_AUDIT_KEY` | Signing key, 32 bytes in base64. `_FILE` works too. Without `DATABASE_URL` the server makes `audit.key` beside the database folder |
| `MESH_AUDIT_KEEP_DAYS` | Days that copies of a removed sandbox stay. `0`, the default, keeps them |

The [production setup](deployment.md) sets the first two. Copies are not encrypted, because their use is to be read later without CostraMesh. Treat them like the sandbox itself.

```sh
python -m audit_chain key audit_key                      # a new key. Note the public key it prints
python -m audit_chain check /copies --public-key KEY     # needs no database
python -m audit_chain verify .data/postgres --copies /copies   # stop the application first
```

`check` reads a file, a folder or a download of **the signed records**. A `branch` in its answer means that an older database came back in between, which is normal after a restore. All commands end with 1 when something does not fit.

## Private data

- Text that looks like a credential is replaced before an event is stored. This finds common forms, not every secret.
- Environment variables are never recorded. Prompts and files are not copied into events. A digest shows later whether a text was the same.
- The input of a tool is in its receipt. Above 2000 characters the record shows only its size.
- Full inputs and outputs can go to an archive after a while, see [data lifecycle](retention.md#archive-old-history). The events stay.
- To erase the details of one event, for example a name in a reason, send its number with the owner token. Its digest stays, so the chain still fits, and the erasure is recorded. Copies that the server can reach are changed too:

```sh
curl -X POST https://mesh.example.org/audit/events/1234/erase -H "Authorization: Bearer …" \
  -H "X-Owner: …" -H "Content-Type: application/json" -d '{"reason": "Personal data"}'
```

Records from before this version were linked at the upgrade. For them the chain shows only that nothing changed since then.
