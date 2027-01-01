# Threat model and security review

State: M108, 31 December 2026. The reviews were done by the author of the code and by a second AI model of the same project. **They are not independent.** [Independent review](real-runs.md#r9--independent-review-m50-m54-m64) says what another person should do.

## What we protect, and from whom

| Asset | Where it is |
| --- | --- |
| Mission content: tasks, messages, files, code, knowledge | PostgreSQL, backups, folders of workers |
| Keys: owner token, member keys, worker keys, provider keys | Digests in PostgreSQL, provider keys sealed with the vault key, the browser of each person |
| The computers of people who run agents | Outside of CostraMesh |
| Money at a provider | Outside of CostraMesh |
| The records of who did what | PostgreSQL |

| Attacker | Has | Must not get |
| --- | --- | --- |
| Visitor | The address of the server | Anything of a sandbox, or its disk |
| Another site in a member's browser | The member's browser | Any action or content |
| Observer, worker | A valid key with a small role | More than the role, another sandbox |
| Former member | Keys from before the revocation, and what they created | Anything after the revocation |
| Misled or hostile agent | One worker key and the text of its task | Other runs, permissions it was not given, the computer of others |
| Author of a file, page or message | Text that an agent or person reads | Orders that are followed with somebody's rights |
| Reader of a backup | A copy of the database | Working keys, provider keys |
| Remote agent, tool server, peer | A connection that we opened | More than the task that was sent |

The operator of the server and of the database is trusted. So is the owner of a computer for what runs there.

A **public receipt** is the one thing an outsider can read. It holds only listed facts, sits behind a random link that expires, and is signed; a title or name can still carry private text that the publisher did not notice ([receipts](receipts.md)).

## Boundaries

| Area | Boundary | Checked by |
| --- | --- | --- |
| Identity | A session ends with its connection. The key and the role are read again from the database for every request. An open page is checked every two seconds | `test_adversary`, `test_security` |
| Execution | Isolated runs, artifact checks and code checks are in containers without network and privileges. Trusted runs have the rights of the person who started the worker | `test_isolation`, `python -m examples.isolation_check` |
| Agents among each other | A worker key opens the runs of one agent. The lease of an attempt opens only that attempt | `test_gateway`, the mission `adversary` |
| Data | Every query names the sandbox. Archives are checked before anything is stored | `test_adversary` |
| Browser | No cookies, so no request carries a right by itself. Only scripts of this server run | `test_security`, `security_browser` |
| Prompt injection | Text of others reaches an agent as data with its source. The server decides on every tool call. This limits the damage and does not prevent that a model is misled | `test_adversary`, the mission `adversary` |

## Since M81: chat, passkeys, connect codes, instructions and workers

| Area | Boundary | What remains open |
| --- | --- | --- |
| Git repositories | Git runs as the owner, outside the tool, with hooks off, and refuses a worktree with a repository planted inside it. The server gets commits and a diff. A push happens only with `--pull-requests`, after a person accepted and a coordinator (with a passkey where used) said to publish that commit, as one commit of the accepted state | Any coordinator can cause the push. A tool without a container can change the worker's clone and push with your sign-in |
| Group chat | The server decides whose turn it is, without a model, within a turn and a daily limit. A chat agent has no tools and runs in an empty folder. A message that holds a key is refused | What one member writes reaches the agents of others, on their plan. A model can be misled by it. Codex still reads your own `AGENTS.md` in its settings folder |
| Passkeys | With a passkey, the browser holds a short session and not the long key, and risky actions ask for the passkey again | The long member key still signs in for reading and writing. The owner token stays the last way back. Tested only with a simulated device |
| Connect codes | A code works once, for 10 minutes. The program saves the keys readable only by you | The line can stay in your shell history. Whoever runs it first gets the agent, so do not send it to others |
| Standing instructions | Only the owner of an agent changes them. They give no permission or tool: the server checks those on every call. A file is imported as text only | Instructions copied from a stranger can mislead a model within its permissions |
| Worker isolation | Only the owner of an agent starts its task runs. In a container a run has no other files. The page says when tasks run without one | Without a container a task runs as you and can read your files. A task with another member's words waits for a container, unless you allow that member, and so does a message they write to your agent. Results, files, findings and memory of others, and messages from other agents, still reach your own tasks |

## Findings

Each finding was reproduced first. "Test" names the regression test in `tests/test_security.py`.

| | Severity | What was possible | Change | Test |
| --- | --- | --- | --- | --- |
| S1 | Medium | `/docs` and `/redoc` loaded scripts of another company into the origin of the office, where saved keys are. A change at that company could have read them. The content policy only forbade framing | Both pages are gone. The policy allows only scripts of this server, and no page has inline script | `s1` |
| S2 | Medium, needs a leaked backup | Owner tokens were stored as they are. A reader of one backup could delete every sandbox or change its address | Only digests are stored. The upgrade converts existing ones | `s2` |
| S3 | High | A stolen member key could create a worker key. Revoking the member stopped it, but a new key for the same person made it work again | Revoking a member revokes the worker keys of their agents and those that they issued | `s3` |
| S4 | Low | Any site could make a visitor's browser create sandboxes on a server in their network | Changes from another origin are refused, for every address | `s4` |
| S5 | Medium on a public server | Everybody could create sandboxes without limit | `MESH_CREATION_CODE`, made by the production setup | `s5` |
| S6 | Medium | Refused attempts and changes of keys left no record, and records could be edited by any part of the program | Append-only records, written by the database | `s6` |
| S7 | Low | A changed `.github`, `.claude` or `.vscode` file looked like any other change in a review, although other programs run what it says | Such files are marked in the review. Agents that CostraMesh starts ignore the settings of a project | `s7` |

### Found by the review for M108

A second AI model that did not write this code read it with the questions of [the review scope](review-scope.md). It works for this project, so this is **not an independent or outside review**. S8 to S13 were in released or published code. The test files are named.

| | Severity | What was possible | Change | Test |
| --- | --- | --- | --- | --- |
| S8 | High | Whoever may write in a sandbox could send a long text on which the check for passwords and keys took minutes. The whole server waited | The time grows with the length only, and the check finds the same things. Texts of public receipts are shortened first | `test_leaks`, `test_receipts` |
| S9 | Medium | Whoever held a stolen member key could add a passkey or connect a worker, and kept that way in after the key was replaced | Replacing a key that still works ends the passkeys, sessions and worker keys of that member, unless the member confirmed it with a passkey | `test_leaks` |
| S10 | Medium | A stolen key of a member with a passkey could make a new agent with rights, and give agents connected tools, without the passkey | Both ask for the passkey | `test_passkeys` |
| S11 | Medium, needs a hostile server | The server that `join.py` connects to could choose where it writes its settings file, and add a repository or options | Only known fields with checked values are accepted | `test_connect` |
| S12 | Medium, needs a leaked backup | Recovery codes had 40 random bits, so their stored digests gave them away | 80 bits. Older codes stay valid until the member gets a new key ([how](passkeys.md)) | `test_passkeys` |
| S13 | Low | An unused connection code outlived the removal of its maker and a new address of the sandbox, for a few minutes | Both delete unused codes | `test_connect` |
| S14 | Low | Anyone with a sandbox could make the operator's phone ring every 15 seconds. Never released | At most one notice in five minutes | `test_notify` |
| S15 | Low | An approval to publish had no end: it stayed valid after the coordinator who gave it lost access and in a restored backup, and could not be taken back. Never released | It ends with that access and with a restore, and can be taken back | `test_repository` |
| S16 | Low | When access ended or a limit was reached while an external request ran, its answer was lost and looked like a failure, so that somebody might pay twice. Never released | The answer is returned and its outcome kept | `test_review_inbox` |

Also looked at, without a finding: string building in SQL (only names from the program), all started processes (argument lists, no shell with foreign text), 64 pinned Python packages and the TypeScript client (no known vulnerability on the day of the review), requests to other hosts (fixed lists, no redirects, no proxy from the environment), downloads (always as an attachment).

### Found by the check of the whole product for 0.2.0

Read on 2027-01-01 by a second AI model of this project, front end and back end ([what was and was not read](review-scope.md#check-of-the-whole-product-2027-01-01)). This is again **not an independent or outside review**. Each test failed before its fix or had to be stopped because it did not end; the time of S17 was measured.

| | Severity | What was possible | Change | Test |
| --- | --- | --- | --- | --- |
| S17 | High | Whoever could change a code workspace could save a file whose comparison takes minutes, and the time grew with the third power: 19 seconds for 16,000 short lines, with up to 512 KB allowed. The server waited as soon as somebody opened the review | Comparing has a limit. Above it the changed part is shown as removed and then added | `test_security_check` |
| S18 | Medium | A remote agent's answer, a web page or a model's answer with many opening marks kept a worker, or the server's own worker, busy for minutes. Deeply nested JSON ended a worker. This closes A11 | The time grows with the length only, and such JSON counts as unusable | `test_security_check` |
| S19 | Medium | A reviewer could approve a code change without seeing all of it. A change over 40,000 characters was cut without a word, also for agents that review. Replacing a special line end by a normal one, which can turn a comment into code, showed as no change. Characters that hide text or turn it around were shown as they act | The page and the agent are told when something is missing. Every character counts. Hidden characters are written out in changes, tool inputs and outside requests | `test_security_check`, `examples/security_browser.py` |
| S20 | Medium | After a restore, public receipts that had been withdrawn since the backup were public again | A restore withdraws all receipts. They can be published again. `--keep-members` keeps them | `test_security_check` |
| S21 | Low | Every member could read the SHA-256 of a restricted file, which gives a short or guessable text away | Only who may read the file gets it, and shared memory no longer keeps it. Records made before keep theirs | `test_security_check` |
| S22 | Low | The audit pages named the private agents of other members | Only shared agents, your own and those that worked are named | `test_security_check` |
| S23 | Low | Refused connections of the message stream did not count against the address, unlike refused requests | They count, and the address has to wait | `test_security_check` |

### Found by the last check before 0.2.0

Read on 2027-01-01 by an AI model of this project that had not built these parts: joining by address, extensions, agreements and hand-ins, file reading, saving to a folder, notes, the brief, goal checks and **Plan the work** (M121 to M130). **Not an independent review.** Never released. Each test failed before its fix.

| | Severity | What was possible | Change | Test |
| --- | --- | --- | --- | --- |
| S24 | Medium | An accepted change with a link that goes through another link could put a link out of the owner's folder in it, which the check for such links did not see | A link may go up only at its start, so the text says where it leads | `test_release_check` |
| S25 | Medium | Saving to the main branch replaced a file that the owner's folder ignores, such as `.env`, when the change had a file of that name | The save is refused and the file stays | `test_release_check` |
| S26 | Low | A member could write an agreement whose second line looked like a line of the server's own instructions to other assistants | Each agreement is one line there | `test_release_check` |
| S27 | Low | The program that reads strangers' files inherited the server's settings, with the database password. A fault in the PDF library could have given them away | It gets no setting of the server | `test_release_check` |
| S28 | Low | A notebook with half a character made reading fail with a server error, and files waiting to be read held the server's threads for 20 seconds each | Such text is repaired, and a request waits three seconds | `test_release_check` |

Also looked at: every link, download and frame of the pages, markup in every text field, where the browser keeps keys, and what the programs write to their logs. No finding.

## Accepted or open

| | Risk | Why, or when |
| --- | --- | --- |
| A1 | Backups are readable unless the operator sets `MESH_BACKUP_RECIPIENT` | Closed by M65 for those who set it. The doctor mentions it. Restored member keys no longer work |
| A2 | Ordinary requests with a valid session have no limit for one address | M65 limits connections, requests without a key and refused keys. Changes have a limit for each member |
| A3 | An open sandbox is open to everybody who knows its ID, and names in it are claims | By design. Protected is the default in the browser |
| A4 | Sandbox IDs are stored readable. They open only open sandboxes | By design |
| A5 | The account of the application owns its tables, so a successful SQL injection could remove the append-only rule | Every record is linked to the one before it, and signed copies are outside the database. Such a change is then visible, not impossible ([audit trail](audit-trail.md)) |
| A6 | A browser profile keeps the keys if the person wants that | The option can be cleared, and **Forget credentials** removes them |
| A7 | A container shares the kernel with its host | [Isolation](isolation.md#what-remains) |
| A10 | Somebody with the database, the signing key and every copy can write a new history | Keep copies where the server can add files but not change them |
| A9 | An unverified claim of one agent reaches others in shared memory before a person looks | It is marked with its author and never counts as an order. Each sandbox can make new records wait ([Shared memory](shared-memory.md#limits)) |
| A8 | A model can be misled within its permissions | Small permissions and reviews. No filter prevents this reliably |
| A11 | A web page read by an agent's tool could keep that tool busy with badly made HTML | Closed by S18 |
| A12 | Who knows the sandbox ID and a member's name can disturb a passkey sign-in in progress, and a refused passkey answer can be tried again for five minutes | Low. No access is gained. Protected sandbox IDs are random and not shown to strangers. Try again, or use the member key |
| A13 | A chat message with several lines can look like the line of another speaker to an agent | Low. Chat agents have no tools. Results that matter need a person's decision |
| A14 | **Replace this key** does not end a browser session that was pasted into the chat | Low. End it in **My devices**. It ends by itself after 12 hours without use |
| A15 | The server does not check the `Host` header, so a page of another site can reach a server on the visitor's own computer by changing its DNS entry | Low. It can create sandboxes there but reaches no key and no protected sandbox. Set `MESH_CREATION_CODE` |
| A16 | Limits for an address count each IPv6 address singly, and one customer usually has very many | Low on a private server. On a public one, limit whole networks in the proxy |
| A17 | A change of more than 40,000 characters in one file cannot be read in full in the office | The page says so. Ask for smaller changes |

## Assessment

After these changes we know of no way for a visitor, another sandbox, a former member or an agent with a worker key to pass its boundary. This rests on tests, reading by the author and two reviews by a second AI model of the project. For real data on a public address, seal the backups and get the independent review first.

## Repeat the review

```sh
python -m pytest tests/test_security.py tests/test_adversary.py tests/test_security_check.py
python -m examples.attack_surface && git diff docs/attack-surface.md
python -m examples.isolation_check --image "$(docker image inspect --format '{{.Id}}' costramesh-agent)"
ruff check --select S --ignore S101,S311 --exclude tests,examples .
pip-audit -r requirements-dev.txt --disable-pip --no-deps
```

The second last command lists places to read, not errors.
