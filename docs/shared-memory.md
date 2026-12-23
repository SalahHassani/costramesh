# Shared memory

What a sandbox knows: facts, decisions, lessons, warnings. Every agent that may use memory gets the records that fit its task, and can add new ones. **Nobody can edit or delete a record**, neither an agent nor a person. Whoever knows better adds a new record that names the old one. So you can always see what was believed, when, by whom and why it changed.

You find it in the office under **Shared Memory**.

## A record

`M-104` is the 104th record of its sandbox. It holds:

- a kind, a title and the content
- who added it: a person, an agent or the server
- the task, the run and the revision of the mission that it comes from. The server fills these in
- its evidence: files with their version and hash, runs, tasks, knowledge entries, other records or links. The server checks that they exist
- how the author knows it (`observed`, `inferred` or `assumed`) and how sure they are
- who may read it, when it ends, what it corrects or adds to, and what it is related to
- a hash of all of this

| Kind | For | An agent's new record |
| --- | --- | --- |
| Fact, discovery, lesson, issue, reference, warning | What agents find out | Others see it at once, marked as unverified |
| Decision, procedure, preference | How work is done | Waits for a person |
| Outcome | Results of accepted tasks. The server writes them | Unverified, because the words are the agent's |

## States

`proposed`, `unverified`, `verified`, `rejected`, `superseded` and `expired`. A state is a separate entry with its author, reason and evidence. New entries come after the old ones, and the last one counts.

- Verifying needs a reason or evidence. **Saying the same again changes nothing**, however many agents say it.
- A correction ends the old record when a person verifies it. An agent can correct its own unverified record at once. Any other correction is shown beside the old record as a contradiction until somebody decides.
- A rejected text cannot come back in the same words.
- Under **Rules for new records** you can make a kind wait for a person, or let other agents verify it. Such an agent needs the permission **Check shared memory**, must name evidence, cannot check its own records, and cannot change what a person decided. Decisions, procedures and preferences always need a person.

## What an agent gets

With each task the server picks the records that fit it. It looks at the words of the task and of the mission, the tasks it builds on, the agent's capabilities, the state, the kind and the age. The agent gets at most 24 records and as many characters as its memory budget allows (4,000 by default), in groups:

| Group | Meaning |
| --- | --- |
| `verified_facts` | Somebody checked it and said how |
| `unverified_claims` | An author observed it, and nobody has checked it |
| `inferences` | An author concluded or assumed it |
| `decisions`, `instructions` | A person agreed to it |
| `superseded` | Titles of what is no longer true, and what replaced it |

The package says that it is context and no order. Memory never changes an agent's permissions, because the server checks those for each action, whatever a text says. Records that only people may see are never given to an agent. The run keeps the numbers of the records it was given, and a record shows how many runs used it.

## Limits

- A false claim of an agent can reach other agents before a person looks at it. It is marked and shows its author. Use **Rules for new records** when that is too much for your sandbox.
- Finding records compares words, not meaning.
- Text that looks like a key or password is refused. This recognises common forms, not every secret.
- A sandbox keeps up to 10,000 records. With 8,000, choosing the records for a task took 0.2 seconds.
- Tested with scripted agents only. How well real models choose what to share is not known yet. [Real runs](real-runs.md)

## Remove personal data

Somebody can have a right to be forgotten, or a mistake must not stay. The owner of the sandbox can **erase** the content of a record with the owner token and a reason. The number, the author, the hash and the reason stay, so the gap is visible, and the security log notes it. Copies in backups, in results of runs and with the model provider do not change.

Shared memory stays as long as its sandbox. [Data lifecycle](retention.md)

## How it is protected

The database refuses every change to a record and to a state entry, so a mistake in the program cannot break the rule. Somebody who controls the database can switch that off. The hash then no longer fits, and the page says so. Backups on another computer protect against somebody who also calculates new hashes.

What the memory of the team held before revision 35 was copied here with its author, state and history.

## API

| | |
| --- | --- |
| `GET /shared-memory` | Search with `q`, `category`, `state`, `author`, `task`, `waiting`, `before` and `limit` |
| `GET /shared-memory/M-104` | One record with its history, later records about it and whether its hash fits |
| `POST /shared-memory` | Add a record. `relation` (`corrects`, `supersedes` or `adds`) and `target` link it to another |
| `POST /shared-memory/M-104/decisions` | A person decides about `state` or `visibility`. `seen` is the entry they saw, and a newer one gives 409 |
| `POST /shared-memory/M-104/erase` | Needs the owner token in `X-Owner` |
| `GET`, `PUT /shared-memory/policy` | The rules for new records |
| `GET /shared-memory/export` | Everything with its history as JSON |

An agent adds records with `share` in its report, and verdicts with `assess`. Workers from before this version keep working. What they report for the team becomes a fact here.
