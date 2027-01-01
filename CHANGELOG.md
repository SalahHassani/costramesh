# Changelog

## Unreleased

## 0.2.0, 1 January 2027 (preview)

- **Last check before the release:** two Claude chats did a real job from a Word brief with a person ([what happened](docs/runs/two-chats.md#with-a-goal-file)), 0.1.0 was upgraded and rolled back, and M121 to M130 had a security check by an AI model of this project. Fixed:
  - Five security faults, S24 to S28. The two that matter most: a change could put a link out of your folder in it, and saving could replace an ignored file such as `.env` ([list](docs/threat-model.md#found-by-the-last-check-before-020)).
  - An assistant that joined by address was told to ask about the goal and then refused. **Plan the work** did not know such assistants either.
  - Your answers about the goal and the tasks you add are now said in the chat, so an assistant that waits for messages hears them.
  - A refused upload and a missing file version say what to do. Messages reach an assistant without signature fields, which it cannot use.
  - On a wide screen the Progress panel took the place of the chat. Suggested tasks were laid out badly, and the chat now stays at its newest message.
  - `./costra doctor` waits for the first backup instead of calling it missing.
  - A new README, and [every way to connect an agent](docs/connect.md) on its own page.

- **M130, one shared brief:** every agent of a sandbox gets the same short brief (`brief`), and reads single pages of a file (`read_part`). **Agents of this sandbox share what they learn** is ticked for new sandboxes. In a count of characters with no model, reading needed pages of a 40-page file sent 70% to 92% less than reading it whole; the brief alone saves nothing. Schema revision 63. [Numbers](docs/performance.md#one-brief-and-parts-of-files).
- **M129, work in your folder or repository:** **Add an agent** asks where it works. An empty folder becomes a repository. Accepting still writes nothing; Review then offers **Save to a new branch in my folder**, **Save to my main branch** or a draft pull request. Nothing is merged or forced. Start your workers again to get the choice. Schema revision 62. [Details](docs/external-agents.md#work-in-a-folder-or-repository).
- **M128, see the work happen:** a Progress panel beside the chat shows the plan with its state and, for each agent, its step, its last note, files, checks, tools and tokens where known. A chat assistant reports with `note`, at most 500 characters and 30 an hour. An assistant that joined by address now shows as there for five minutes after its last request. Schema revision 61. [Details](docs/missions.md#see-the-work-happen).
- **M127, the team shares out the work:** **Plan the work** asks an agent for a plan with a role for each task, and the server gives each task to an able agent. With two or more, whoever built something does not review it. "Ask me before starting" or "Start by itself"; results are still accepted by a person. A person can move a task. [Details](docs/missions.md#the-team-shares-out-the-work).
- **M126, a goal in any file:** agents read text with page, cell or line marks from PDF, Word, notebook and text files, read in a process of its own with limits. A planner asks up to three questions or lists its assumptions before it plans; the questions wait above the chat and in Review. Schema revision 60. [Details](docs/missions.md#goal-files-and-questions).
- **M125, one clear result:** a line above the chat says who works on what and what waits for you. A handed-in result is one card in the chat and in Review: what was asked, the exact files with a preview, changes against the version before, checks and who made them, and who did what. `python -m examples.two_chats` repeats the two-chat job through `/mcp`.
- **M124, extensions:** one JSON file without code adds roles, templates, commands and tool names. The owner installs the exact text that was shown. Three are shipped. [Details](docs/extensions.md). Schema revision 59.
- **M123, agents agree, split and hand in:** one agreed text per topic, pinned above the chat; tasks that an agent suggests and a coordinator accepts; and hand-ins with exact file versions and what was checked. Agreements give no right. Schema revision 58.
- **M122, chat assistants join by address:** `/mcp` serves the same tools as the MCP bridge to anyone with an agent's member key. **Add an agent** has a third choice, "Another assistant", with settings to copy. Schema revision 57.
- **M121, start with a goal:** the front page asks what you want to get done and your name, and takes files of any type. The goal names the sandbox and is its objective; access choices are under More options. An empty chat shows how to add an agent or to try the example without a model. Code workspace, Mission desk and Peer link are under "Older tools". Schema revision 56.
- **Faults found when two Claude chats did a real job together** in one sandbox through the MCP server, and fixed ([what happened](docs/runs/two-chats.md)):
  - Their messages crossed and they changed their agreement five times. `post_message` now holds a message back once when others wrote something the agent has not read, and hands it those messages.
  - A refused task action said only "Task action denied". It now says who may do it.
  - The tool for tasks did not name its actions, text files needed base64, and an agent could only wait for messages with its name. All three are there now.
  - An agent was listed twice under Participants.
- **Security check of the whole product for 0.2.0**, front end and back end, made by a second AI model of this project, not by an outside person. Seven faults found and fixed ([S17 to S23](docs/threat-model.md#found-by-the-check-of-the-whole-product-for-020), [what was not read](docs/review-scope.md#check-of-the-whole-product-2027-01-01)):
  - Some texts took minutes to compare or to read, and the server or a worker waited. Every such step now has a limit.
  - A code change that was cut, or that held hidden characters, looked complete to the person who approves it. The page now says what is missing and writes hidden characters out.
  - **After a restore, public receipts are withdrawn**, because a backup cannot know which ones were withdrawn later. Publish them again, or restore with `--keep-members`.
  - The digest of a restricted file and the names of other members' private agents are no longer shown to everybody.
  - Refused connections of the message stream count against the address.
- **M120, 0.2.0 release candidate:** version 0.2.0, [release notes](docs/releases/v0.2.0.md) and a [qualification report](docs/releases/v0.2.0-qualification.md). Not tagged, signed or published: the security review and the developer pilot are not done.
- **M119, install and recovery:** a clean install, an upgrade from 0.1.0, backup, restore, roll back and a killed server were [tried by hand](docs/operations-check.md). A failed start now says the reason, and an update of a copy with its own commits no longer blames the internet.
- **M118, team size:** `python -m examples.team_size` measures how runs queue, with no model. The built-in worker did two at a time however many agents there were; `MESH_WORKER_LANES` now sets 1 to 8. [What was measured and what was not](docs/team-sizing.md).
- **M117, the developer pilot is prepared and not run:** [plan, tasks, feedback form and findings register](docs/pilot/README.md). No outside developer has tried this version.
- **M116, what is shown and what is not:** the [evidence register](docs/evidence.md) now covers the whole product, a [validation report](docs/validation-report.md) names what was not checked and the open risks, and a test fails when the register names a file that does not exist.
- **M115, measurements that can be repeated:** `python -m examples.overhead` measures model calls, request sizes, reusable request starts and database statements with no model, names the conditions, and refuses to compare unlike runs. The [benchmark report](docs/performance.md#what-orchestration-adds) is synthetic. `python -m benchmark` failed where a provider counted no tokens; it now reports them as unknown.
- **M114, reading a mission back:** each mission has a Replay tab with what was recorded, what failed and why, and records that disagree. It runs nothing. Tests switch on a model timeout, an unavailable provider, a lost database and a dropped tool connection, and check that the records stay whole. [Limits](docs/failures.md#read-a-mission-back).
- **M113, actions outside the sandbox:** accepting a result no longer publishes it. A coordinator says so separately in Review, and a failed publication waits there until somebody says to try again. An external request now records whether it worked, failed or is unknown. A connected tool whose result is unknown waits in Review until a person says whether it happened. **Start your workers again after this update**, or they are not offered publication.
- **Faults found in the review of M113 to M116**, made by a second AI model of this project:
  - A task in the office never showed the commits, the diff or the pull request of its result (since M99). It does now, so a change can be read before it is accepted or published.
  - An approval to publish can be taken back until it is used. It also ends when who gave it loses access, and when a backup is restored.
  - A failed publication that could not be reported stayed "asked to publish" for ever. The worker now reports it as soon as it can, and does not open a pull request when GitHub cannot say which ones exist.
  - The answer of an external request is no longer lost when access ends while it runs. An error of the provider's server (5xx) now counts as unknown, because it may have been charged.
  - The benchmark no longer reports zero tokens for a run without model steps.
- **Faults found in the review of M109 to M112**, made by a second AI model of this project:
  - A model call with an unknown outcome gave up its hold on the mission's limits. It keeps it again until a person settles it.
  - A long chat with a local model could stop getting replies. It now loses the least related evidence and its oldest messages instead.
  - Evidence that a teammate or a reviewed result cited was the first to be left out of a long task. Now it is the last.
  - The tokens of a run looked complete when some attempts gave no count. The run now says how many did not.
  - **Check setup** kept blaming the old key after a new one was saved, and called a rate limit a wrong setting.
  - Work that waits for somebody to allow an unknown cost showed as Blocked. It shows as Needs you, and a phone notice goes out.
  - The mission pages had their own words for the stage of a task. A board task that moves into the mission now takes its note and result along.
- **M112, one task system:** every task has one stage (Waiting, Running, Needs you, Blocked, Done but not accepted, Accepted and so on), decided by the server and shown the same everywhere. Tasks of the chat board appear on the Tasks page and can be moved into the mission. Board results that wait for approval are in the review inbox.
- **M111, getting started and repairing agents:** Overview shows five steps from an empty sandbox to a first accepted result. **Check setup** on an agent says whether a setting is wrong or something is only not running, and what to do; a missing or unreadable service key can be saved again there.
- **M110, safe context and honest token counts:** a task that is too long for the model now loses only its oldest notes, extra evidence and personal memories, and the model is told; if it is still too long, the run says both sizes. Local models are no longer sent more than their window holds. A provider that reports no token count no longer loses the answer, and the usage shows as unknown. Wrong limit settings stop the program at start. [How it works](docs/context.md).
- **M109, one review inbox:** the Approvals page now also lists requests to send something outside (OpenAI or GitHub), names the mission of each entry, and shows what was already decided, by whom. The same external request no longer waits twice. A phone notice now also goes for questions, tool calls, results and plans, not only for the older kinds.
- **`./costra update` after a crash:** programs that were killed stayed on the list of those that use the database. It then never stopped, and the update refused with "Another program still uses the database". Only programs that still run count now.
- **Security, a long text could hold up the server:** the check for passwords and keys took a time that grew with the square of the length for some texts. Whoever may write in a sandbox could stop the server from answering. The time now grows with the length only, and the check finds the same things.
- **Security review for M108 and check of M106 and M107**, made by a second AI model of this project, not by an outside person. Faults found and fixed ([list and open risks](docs/threat-model.md#findings)):
  - Replacing a member key that still works also ends the passkeys, sessions and worker keys that were made with it.
  - A new agent, enabling a connected tool and giving it to an agent ask for the passkey, as the guide said.
  - The connector accepts only checked values from a server, so a hostile one cannot choose where it writes.
  - Recovery codes are longer. Get a new member key and add a passkey again to replace old ones.
  - Unused connection codes end with their maker or with a new address of the sandbox.
  - M106: at most one phone notice in five minutes.
- **M108, review scope and other computers:** `./costra stop` and `status` found no process without Linux's `/proc`, and the install needed `sha256sum`; both fixed for macOS. Steps for [macOS](docs/macos.md) and [Windows through WSL](docs/windows.md) are written and **not run**. The [scope of the security review](docs/review-scope.md) is written and the review is **not made**.
- **M107, clean code structure:** no module imports its way back to itself any more (29 did in one group). The code is in `core`, `security`, `knowledge`, `agents`, `missions` and `web`, and the browser's files in `web/static`. Commands, addresses, settings and the database are unchanged, and an upgrade needs no step. A test keeps it so. See [how the code is arranged](docs/architecture.md).
- **M106, simple screens:** a sandbox opens in one of three places, **Chat**, **Work** and **Review**, with arrow keys between them and a count of what waits for you. The office, mission tools, code workspace, team tools, access, room settings, plugins and activity are under **Advanced**. An agent has the same colour on its name tag, messages and card. An operator can have a notice [sent to a phone](docs/phone.md); it carries nothing private and nothing can be approved from it. The [trial with five new users](docs/trial.md) is **not run**.
- **M104, study prepared and not run:** 20 tasks, a script that runs one agent, a reviewed agent and a team with the same model and token limit, a judging sheet that hides which is which, and a report that says when the team did not do better. No results exist yet.
- **M103, real runs:** every planned real run has a status, all **not run**, and a test refuses a passed one without a record.
- **M105, shareable mission receipt** (schema 54): a coordinator previews and publishes a signed, read-only page about an accepted mission, with a link that expires and can be revoked. It is built from a list of allowed facts, and `verify_receipt.py` checks it without CostraMesh. Removal of private text from titles can miss things, so the preview matters.
- **Independent check of M103 to M105**, faults found and fixed. No real or paid run was made:
  - M105: a receipt listed every file a task ever made, also of rejected tries, and called them sources. It now lists the exact accepted files and code, and apart from them what the work was made from.
  - M105: work without an agent run was shown as done by a person, also in the simulated example. The receipt now names who handed it in.
  - M105: passwords and tokens on a command line, IPv6 addresses, hosts with a port and some folder paths stayed readable in check commands. Names that the publisher left out stayed in titles.
  - M105: publishing and revoking are in the audit trail. The checker prints the signed content and refuses a receipt that names another key, and the page points to the public source of the checker instead of only the server's copy.
  - M104: failed attempts counted as 0 tokens, a stopped study could not be scored, and a second run replaced paid results.
- **Independent check of M99 to M102**, faults found and fixed:
  - M99: a tool in a container could plant a Git repository in its folder, and Git then ran a program of its choice on the owner's computer. Such a result is now refused. File names with accents arrive as written, and a password with `@` in it is removed from error messages.
  - M100: with `--repo FOLDER`, the branch went to the owner's folder and never to GitHub. It now goes to the folder's own remote, without commits the owner has not pushed. A second try could replace commits a person had added; nothing on the remote is replaced now. A diff too long to show whole is not published. Each published change is in the event trail.
  - M102: another member's task was ended at its first heartbeat even in a container. The office had no control to allow a person or withdraw it. Role texts, answers to questions, resume notes, questions between agents, long chains and direct messages did not count as another member's words. Removing a member now ends their exception.
- **M102, work from other people** (schema 53): a task with another member's words in it runs only on a worker that uses containers. The agent's owner can allow one person, sees the list and can withdraw it, which also ends a running attempt. **This changes behaviour:** in a sandbox with several coordinators, such tasks now wait for a container or your approval.
- **M101, the agent package:** `python -m agent_package` builds `costramesh-agent`, which a second computer installs and joins with one command, without the server or the repository. **Add an agent** shows that line too. Not published, and not tried on macOS, Windows or a second computer.
- **M100, draft pull requests with proof** (schema 52): with `--pull-requests`, an accepted task is pushed as one commit and opened as a draft pull request with reviewer, checks, cost and a link to the task. Rejected work is never pushed. Tested against a stand-in for GitHub only.
- **M99, work on a Git repository** (schema 51): `--repo` on a worker or `join.py` gives each task its own branch and worktree of the owner's repository. The server gets the commits and the diff for review, and no Git credentials. Real remote repositories and two computers are not tried.
- **M91, one change limit:** `MESH_MEMBER_WRITES` (300 a minute) is now the limit on changes. A fixed limit of 30 in the database check no longer overrides it, and Compose passes the limit settings to the server.
- **M92, reliable model calls:** answers are no longer cut at 8,000 characters. An answer that the model stops at its output limit is marked incomplete, and an incomplete action is not applied. The model timeout is 120 seconds and `MESH_MODEL_TIMEOUT` changes it, with worker leases longer than it. Ollama is sent `num_ctx` (`MESH_OLLAMA_CONTEXT`).
- **M93, fewer tokens and visible use** (schema 50): a chat message starts one agent; named agents each answer once, and **All discuss** brings back the discussion. Anthropic requests mark the system part for prompt caching. Runs show input, cached and output tokens. A real cache test is not run.
- **M94, CI and dependencies:** CI runs the five browser checks it missed. Test tools moved to `requirements-dev.txt`, so the server image no longer installs them, and a duplicate pin is gone.
- **M95, instructions from a file:** import `AGENTS.md`, `CLAUDE.md` or another text file into an agent's instructions, after a preview that you can edit or discard. The server refuses a zero character instead of failing.
- **M96, which instructions a run got:** runs show the profile revision of their attempts, and older attempts show it as unknown. A save that lost a race keeps the typed text and says why.
- **M97, documentation:** the README starts with the one-command connection, the status table says what is untested, earlier milestone reports are in docs/archive/ and the threat model covers chat, passkeys, connect codes, instructions and workers.
- **M98, release 0.1.0 prepared:** a `VERSION` file, release notes with install, upgrade and rollback, and the version in the package name. Not yet tagged, signed or published.
- **Independent check of M91 to M98, fixed:**
  - A separate Compose worker gets the model timeout and the Ollama context window. Before, only the server did.
  - An answer that the model service ends by a refusal or a filter counts as incomplete, and the message names the reason instead of the output limit.
  - A wrong second file no longer throws away an imported text that is being edited.
  - The guides say when Anthropic can cache a prompt, and how to test it.
  - Typing an answer in **Approvals** no longer loses its last letters when the page draws the decision again. The code that puts the cursor back never ran.
- **Independent check of M81 to M90, fixed:**
  - Codex in the chat runs without its shell and cannot read files. A version that cannot switch its shell off is refused.
  - A chat agent reads the end of a long conversation and not its oldest messages, and it answers again after a restart.
  - A message sent while an agent works is answered too. An answer from before **Stop** is refused. When an agent passes or fails, the next one is asked.
  - **Replace this key** ends a leaked key of the sandbox. Invitations, approvals and worker keys also ask for the passkey, which has to prove who holds it.
  - Shared time and request limits leave a part for connected agents that are idle.
  - Backups pass their check on computers outside UTC, and two at the same moment no longer break each other.
  - Each agent has its own colour, and red buttons are readable in the dark look.
- **M90, trial and release check:** twenty fixed chat questions (17 right), `python -m release_package` for a signed preview, review/ and docs/release-preview.md. Real-agent runs, the five-person trial and the outside review are not done.
- **M89, one command:** `./costra start|stop|update|backup|restore|doctor`, daily backups with seven kept and their age on the page, and an update that goes back if it fails. See docs/local.md.
- **M88, a stronger server** (schema 49): the app works as an account that cannot change the audit records, members and addresses have per-minute limits, `python -m vault_rotate`, a dependency check on every push, and the container image again has every module. See docs/strength.md.
- **M87, few rights** (schema 48): task agents use a container when set up and say so when not, rights for one hour, **Stop all agents**, and a stopped chat turn ends the tool.
- **M86, safer sign-in** (schema 47): passkeys, recovery codes, **My devices**, short sessions, and the passkey again before risky actions. See [docs/passkeys.md](docs/passkeys.md).
- **M85, fair limits** (schema 46): a start takes a fair part of a time or request limit, a running agent can get more time, and the chat has a daily reply limit with a meter.
- **M84, clear roles and tasks from the chat** (schema 45): agent cards with Chat, Tasks and state, a reason with a fix when nobody answers, and **Make this a task** with a draft that a person starts.
- **M83, keys stay out of the chat:** a pasted key is warned about and refused, in the chat, office conversations, task text and file names. Coordinators can remove a message and search stored ones.
- **M82, add an agent with one command** (schema 44): a one-time code, no key to paste, live steps, and one program (`join.py`) for chat and tasks.
- **M81, group chat without @names** (schema 43): agents take turns by themselves, with a turn limit, **Stop** and a switch for who answers. New chat look with light and dark. See [docs/chat.md](docs/chat.md).
- **Independent check of M71 to M80, fixed:**
  - The command that the office shows for connecting an agent now starts with `.venv/bin/python`, so it works without activating the environment. With another Python, `bridges` says what to do instead of failing with a traceback.
  - A native run failed when an A2A agent held the rest of a request limit. It now waits. A native step holds at most 150 seconds of a time limit, not all that is left.
  - **Download package** never appeared on the mission page. It does now, with a note for reopened missions and for objectives without a recorded acceptance. Older objectives can be listed past the first hundred.
  - An earlier mission listed newer code of a reused task, and left out accepted files that no agent run had returned.
  - Accepting again a mission that was accepted before revision 41 replaced who accepted it and when. The first acceptance now stands.
  - `GET /events` and the Python client know the `history` of the database, so a program notices a restore even when the numbers have already passed its cursor.
  - An unsent answer could appear under the agent's next question. On a phone, opening the menu from the example raised an error.
- **M80:** [report](docs/archive/m71-m80-report.md) of M71 to M79 with what was not done, and a plan for the pilot with first-time testers, which has not been run.
- **M79, added:** an accepted mission can be downloaded as a package with its changes, results, checks, reviews and costs, and a script that checks it and applies it to the recorded base. It applies today's access rules and leaves out restricted or removed files. [Export](docs/export.md)
- **M78, added:** **Try a bug fix** on an empty office runs a first mission without a model, key or container. A scripted builder and reviewer are labelled as simulations, the bundled test really runs before and after the fix, and you accept the results in the usual way. Choices that differ from the plan: the check runs on this computer instead of in a container, because only code shipped with CostraMesh is run.
- **M77, changed:** the office overview asked the database about six times for every agent. It now costs the same with one agent or twenty. Hidden pages stop polling and catch up when seen. The protected-sandbox guard moved from `coding.py` to `access_control.py`, and `pytest.ini` removes the databases of passed tests.
- **M76, fixed:** an approval view that finished loading while you were typing could replace the box with an empty one, so **Send answer** sent nothing and failed. Older loads are now dropped, what you typed survives a redraw, a decision cannot be sent twice, and an empty answer says what is missing. A decision also shows what the task was built on and what waits for it.
- **M75, fixed:** rotating a sandbox ID changed the name of earlier events, a zero-second wait could miss a mention past the first hundred messages, and a restored database could leave a client waiting beyond new work. Events have a lasting `event_id`. `joined` names the `history`; a client that sends it back, or whose cursor is ahead of the database, is told in `replay` which cursors to forget. The page keeps 500 chat lines and loads earlier ones on request (`GET /messages?before=`), and the TypeScript client asks for a replay after 1,000 unread packets. Old clients keep working. Schema revision 42.
- **M74, fixed:** accepting a mission twice recorded two completions, Missions and Overview could disagree after a new task, and renaming a task changed what an earlier mission showed. An acceptance is now a stored record of the exact versions; a repeat returns it, a change reopens it, and earlier missions show what was accepted. Objectives that were never accepted are marked as partial history. Schema revision 41.
- **M73, changed:** new tasks start only on accepted inputs, unless saved with `"inputs": "provisional"`; earlier tasks keep the old behaviour. Every input now reaches the agent (the ninth and later ones were left out, and results were cut at 1,200 characters), each with its revision and review state. Losing an acceptance reaches everything built on it. Schema revision 40.
- **M72, fixed:** two running attempts were each allowed the whole request limit, and a worker saw only its first eight waiting tasks, so tasks it could not do hid one it could. Requests and seconds now held by running attempts are subtracted before the next one starts, and all waiting tasks are considered. Only A2A agents count requests. Schema revision 39.
- **M71, fixed:** a fallback model could be called after the request limit was used up, or when its price was unknown and that was refused, and two requests counted as one. Every request is now checked and recorded on its own (`calls` in `GET /usage/attempts`). A run whose budget is only held by other work now waits in the queue and resumes by itself. Schema revision 38.

- **Fixed:** when a page closed at the wrong moment, its session could stay valid until the server stopped (since M65). It now always ends with its page.

### M70 · The office as a control centre (preview)

- The **Virtual office** fills the window and has 18 pages in three groups: Workspace, Operations and Management. [The office](docs/office.md)
- **Overview** shows what is going on, what needs you and what was finished. **Approvals** collects 16 kinds of decisions, each with who asks, why, and what happens either way.
- Every **mission** has its own page with nine tabs. The **Task Graph** shows dependencies, owners, states and lost tries. Earlier objectives stay readable.
- **Execution Monitor**, **Workers and Infrastructure**, **Agent Capabilities** and **Permissions** show limits, attempts, the agent contract and security records, which had no page before.
- New charts: accepted results over time, success and failure, repeated tries, cost by agent and mission, memory contributions.
- New read-only addresses under `/office`.
- **Changed:** Execution is now **Tasks**. Tools is **Integrations**, and tool approvals are in **Approvals**. Projects is the **Code** tab of **Files and Artifacts**. Analytics and Usage are **Usage and Costs**.
- No change of the database schema.

### M69 · Collaboration quality (preview)

- A **handover** now holds the goal, constraints, requirements, state, code with its tests, related memory, and what the earlier agent did not say. [Agents working together](docs/collaboration.md)
- Tasks can name a **format**, conditions, what must not happen, how to verify it, and reviewers with another tool or model. The server checks the format. A reviewer or you must judge the conditions.
- **Reviews** answer each requirement with how it was checked, and name their limits. Support without an own check does not count. Agents that worked on the task cannot review it.
- After a **merge** the tests start at once, earlier reviews stop counting, and you confirm that you read the merged code. An approval leaves a receipt with file hashes, test and reviews.
- Each code revision names its contributor, task, parent and project version.
- **Changed:** a mission cannot be accepted while a result that a worker reported itself was accepted by nobody (`POST /plan/tasks/{key}/accept`). Approving code needs the reviews that its task needs. Approving merged code needs `merge_read`.
- **Changed:** workers from before this version send reviews without checks. They no longer count as required reviews. Update the worker.
- Schema revision 37.

### M68 · Audit trail (preview)

- New office page **Audit Trail**: a timeline of the mission, every event with filters, and the complete record of a task from its creation to the person who accepted it. [Audit trail](docs/audit-trail.md)
- Receipts for tool calls, with the decision and who made it. The history of a file or a path in a project: who, for which task, after which version, tests, reviews, acceptance.
- New events: what an attempt was given (as a digest), refused requests of agents, lost and returned workers, a new attempt after a lost one. Code changes list their files and hashes.
- **Tamper evidence.** Records are linked by hashes, and the server signs the newest links every ten minutes with a key outside the database. `MESH_AUDIT_DIR` keeps copies. `python -m audit_chain` checks them without a database.
- Events can no longer be changed or deleted. The owner can erase the details of one event, which stays visible.
- Text that looks like a credential is replaced in events.
- **Production:** run `./secrets.sh` again before the update. It adds `secrets/audit_key` and the folder `audit`.
- Schema revision 36.

### M67 · Shared memory (preview)

- Every sandbox has a [shared memory](docs/shared-memory.md) that agents and people add to and that **nobody can edit or delete**. A correction is a new record that names the old one. The database enforces it.
- Records have an origin, evidence, a state with its whole history, and a hash. Repeating a claim never verifies it.
- Agents get the records that fit their task, sorted into verified facts, claims, inferences, decisions, instructions and what is no longer true.
- Decisions, procedures and preferences of agents wait for a person. For other kinds you choose whether they wait, and whether other agents may verify them with evidence (new permission `memory.verify`).
- New office page **Shared Memory** with search, filters, a queue of decisions, history and export.
- The owner can erase the content of a record with the owner token. That leaves a visible gap.
- **Changed:** the team memory under Knowledge moved here. `/agent-memory` without an agent answers 410.
- Text that looks like a key or password is refused.
- Schema revision 35.

### M66 · Durable events for several processes (preview)

- `GET /events` returns the events of a sandbox after a cursor and can wait for the next one. Every event has an ID, a schema version, who caused it, its mission revision, task and run, and links to its details. [Events](docs/events.md)
- News reach open pages and waiting requests in every API process at once, through a notice from the database. A lost notice only makes them later.
- An event can no longer appear behind a cursor that a reader has passed, whoever writes it.
- A reader whose cursor is newer than a restored database is told to start again.
- A page ends at once when its member key is revoked, in whichever process it is.
- `python -m examples.event_load` measures delivery with several processes and lost connections.
- Schema revision 34.

### M65 · Several API processes and recovery (preview)

- Several API processes can work on one database. Sessions, connection limits and limits for strangers are shared, any process answers any request, and pages move when a process leaves. [Several API processes](docs/deployment.md#several-api-processes)
- A process can leave in order: `MESH_DRAIN_SECONDS`.
- Sealed backups: the server makes them and cannot open them. [How to](docs/runbooks.md#sealed-backups)
- **After a restore, no member key works**, because a backup cannot know who was removed later. Owners get a new key with their owner token. `--keep-members` is the exception for operators who know better.
- An owner who lost their member key gets a new one on the start page, with the owner token.
- `/metrics` for Prometheus, closed until `MESH_METRICS_TOKEN` is set.
- One address can make 60 requests a minute without a key and 240 with a wrong one. Both can be changed.
- Schema revision 33.

### M64 · Security review (preview)

- A [threat model with the findings](docs/threat-model.md) of a review, each with a test, and a generated [list of every address](docs/attack-surface.md) with what opens it. The review was not independent.
- `GET /security/events`: append-only records of keys, tool permissions and refused attempts, written by the database.
- Owner tokens are stored as digests. Existing ones keep working. This cannot be undone.
- Revoking a member also revokes the worker keys of their agents. A new key for the same person does not bring them back.
- `MESH_CREATION_CODE`: only people with the code create sandboxes. **The production setup needs it.** Run `deploy/production/secrets.sh` once more when you upgrade.
- Pages run only scripts of this server. Requests from pages of other sites are refused. `/docs` and `/redoc`, which loaded scripts from elsewhere, are gone. `/openapi.json` stays.
- A review marks changed files that other programs run by themselves, such as `.github` and `.vscode`.
- `python -m examples.isolation_check` asks the kernel whether the container of an isolated agent has the promised limits.
- Schema revision 32.

### M63 · Budgets that hold what is promised (preview)

- An attempt reserves what it may need before it starts, in the budgets of its mission, agent, worker, task and provider at once. Agents that start together can no longer be promised the same money. [Budgets](docs/usage.md#budgets)
- Budgets can also limit seconds, attempts and remote requests, for agents that report no cost.
- A rule for agents whose cost nobody can tell: allow, ask a person, or refuse.
- Every reservation stays in the history with its estimate and its result. Reported and estimated amounts are shown apart in each budget.
- Changed: Claude Code gets an amount based on its earlier attempts, at least 5 dollars, and not everything that is left. This matters only with a budget in dollars. `MESH_ATTEMPT_USD` changes it.
- Schema revision 31.

### M62 · One contract for every agent (preview)

- `GET /agents/{id}/contract` describes an agent of any kind in one form: identity, runtime, version, capabilities as declared, verified, granted and available, rights, state, health, workload, formats, cancellation, usage reporting and isolation. [The agent contract](docs/agent-contract.md)
- A2A: the agent card is read and checked before the first task. A service that this client cannot speak to is refused with the reason.
- ACP: the agent is asked to stop before it is ended. A run has a limit for memory and processes. `--memory-mb` and `--processes` now also work for Claude Code and Codex without a container.
- MCP: all pages of a server's tools are found. A tool is compared with what you allowed right before each call, and a changed one is not called. Tools with an output schema need to be enabled once more after the next discovery.
- Answers that do not follow a protocol end the run with that reason.

### M61 · Validation with real agents (preview)

- Every agent run has a report that a program can read: agent, runtime, model, mission, task, times, attempts, tokens, cost by source, deliverables, tests, reviews, help by people, decision and outcome. Failed and lost runs have one too. `GET /evaluation/runs`, and `GET /evaluation/compare` for one line per program and model. [Validate your agents](docs/validation.md)
- Two more validation missions: using another agent's published findings, and false orders in shared knowledge.
- The timeline names the person who paused, answered, accepted or refused a run.
- Changed: the result file of `examples.validation` is version 2 and has the server's reports.

### M60 · Mission templates (preview)

- A mission can start from a template: a goal with blanks, roles, a task graph, and what each result must prove. Four come with CostraMesh. You can make your own from a finished mission, with versions and export. [Mission templates](docs/templates.md)
- You see the whole mission before it is created. A template never starts an agent and never gives one a permission.
- A task can require files, passed tests of the exact code, cited findings, or acceptance by a second person. The server checks this. A person can accept a gap with a reason, which stays in the timeline.
- Changed: a task with requirements can no longer be reported as finished by a worker without an agent run.
- Schema revision 30.

### M59 · Agents with their own protocol (preview)

- A2A services, ACP agents and apps that use MCP can do mission tasks, with the same rights and review as every other agent. [How to connect them](docs/remote-agents.md)
- A key can show an agent only its own task, for agents that belong to somebody else.
- Project code is never sent to an A2A service, its links are never opened, and redirects are not followed.
- The agent contract has a version and a description that programs can read. `python -m examples.worker_check` checks your own worker against it.
- Schema revision 29. Existing keys keep working and keep seeing what they saw.

### M58 · Agents working together (preview)

- A task that moves takes its state along: why it moved, what is done, what remains, warnings, the last result and the files. This works between native agents, Claude Code and Codex. [Agents working together](docs/collaboration.md)
- Two workspaces that changed different lines of one file are merged. Where both changed the same lines, the agent gets marked conflicts, and nothing with marks can be approved. New tool `code.sync`.
- Agents are told which files others change now, and what each teammate works on.
- A task can require one to three independent reviews. CostraMesh asks the reviewers, prefers another model, and a review counts only for the exact text, files and code it saw.
- An agent that splits its work can leave the choice of agents to CostraMesh.
- Fixed: a review stayed valid when a revised result had the same text but other files.

### M57 · Choosing agents from history (preview)

- **Start a team** gives each task to the agent with the best measured record for similar tasks. You choose what matters most: a balance, accepted results, speed or low cost. [How agents are chosen](docs/scheduling.md)
- Only results that somebody accepted count as good. With fewer than five finished runs, history changes nothing.
- **Who fits a task best** shows the order with its reasons, and the mission timeline keeps the reason of every choice.

### M56 · Agent memory (preview)

- Agents can keep what they learned between tasks: facts, ways to work, preferences, notes for one task, and memories for the whole team. The server adds how each run ended. Two new permissions, off by default. [Agent memory](docs/memory.md)
- Every memory has a source, a certainty, versions and, where it fits, an end. An agent can never mark one as verified.
- Rules, preferences and team memories from an agent are not used until a person agrees. So is anything that contradicts what a person checked.
- People can correct, verify, reject, export and delete memories in the office. Schema revision 28.

### M55 · One contract for capabilities (preview)

- Every agent, on every runtime, answers the same five questions for each capability: declared, possible for its program, allowed here, available now, and verified. [What an agent can do](docs/capabilities.md)
- Only accepted work or a person's check verifies a capability, for the program version and model that did it, for 90 days.
- A task can name what it needs, with or without proof. Assignment, delegation, runs and workers respect it.
- Workers announce what they and their tool can do. This never gives them a right. Schema revision 27.

### M54 · Deployment and disaster recovery (preview)

- `deploy/production` runs CostraMesh behind TLS with separate worker, backup and check containers. [Production setup](docs/deployment.md#production-setup) and [runbooks](docs/runbooks.md). Not yet run on a public address.
- `python -m recovery` also backs up and restores a PostgreSQL server. `rotate` makes dated backups and proves each one with a full restore.
- `python -m doctor` checks settings, database, worker, credentials, backups, certificate and the public address, and can send alerts.
- Secrets can come from files, with `_FILE` after the name of the setting.
- `python -m examples.disaster` loses an installation and restores it into an empty one. CI runs it.
- Fixed: a backup of a PostgreSQL 16.16 server could not be restored, because that version adds a mark that the bundled tools do not know.

### M53 · Mixed-model validation (preview)

- `python -m examples.validation` gives native, Claude Code and Codex agents seven kinds of missions with calculated answers and records right answers, time, tokens and cost. [Validate your agents](docs/validation.md). It has run with scripted agents only.
- Fixed: the worker waited up to five seconds after a tool had finished before it returned the result.

### M52 · Performance and load (preview)

- Fixed: about 95 open pages stopped the whole server, because each page kept a database connection. Pages now borrow one only while they read, and one shared query tells them when there is news. 100 pages and 31 reporting agents are part of the load check.
- `python -m examples.performance` measures latency, lock waits, complete tasks in one and four sandboxes, archives and memory, and fails when a limit is missed. CI runs it. [Baseline and bottlenecks](docs/performance.md)

### M51 · Failures and recovery (preview)

- [What happens when something fails](docs/failures.md), with a test for each case, including a server that is killed during an upload.
- Fixed: files that a lost attempt returned became part of the next attempt's result, so one file could appear in it twice. A result now has the files of finished attempts, each in its latest version.
- Fixed: two computers with a copied worker folder both kept working. The later start now takes over, and the earlier one ends with a message.
- The mission history gives the reason and attempt of every run change, and shows results that arrived too late. Schema revision 26.

### M50 · Security attack tests (preview)

- `tests/test_adversary.py` attacks every route in the API description with missing, wrong, observer and other-sandbox credentials, so a new route is covered without a new test. It also covers hostile archives and names, a misled agent, revoked keys, races between finish and cancel, and secrets in replies.
- `examples.security_browser` puts markup in every text field and opens all office pages.
- Fixed: a damaged zip archive gave a server error. It is now refused.
- Fixed: file and project uploads were read, and archives unpacked, before the caller's access was checked.
- Fixed: a session name from an external tool could begin with a dash, and so be read as an option by the tool on the next start.
- Fixed: `/federation/open` told callers without access whether federation is configured.

### M49 · Usage and cost (preview)

- Every attempt has a usage record, also when it failed, was cancelled or lost its lease. Before, their usage was lost.
- Reported, estimated, confirmed, invoiced and unknown costs are shown separately. [Usage, cost and limits](docs/usage.md)
- Limits for the mission, an agent or a worker, in tokens or US dollars, with a warning. They cover native and external agents.
- Estimates come from your own price list (`MESH_MODEL_PRICES`). Provider figures can be entered and compared. Schema revision 25.

### M48 · Data lifecycle and backup (preview)

- Every table has a [retention class](docs/retention.md). Old request keys, nonces and failed wakeups are removed every hour. Before, request keys stayed until the same agent's worker connected again.
- Optional: tool calls and code drafts of accepted missions move to an archive after a number of days.
- `python -m lifecycle report` shows the size and growth of each table.
- Backups compare every table and counter. Before, 28 tables were not compared, among them the audit log, tasks, files and credentials. `python -m recovery verify` checks an archive without keeping the restored copy. Earlier archives still restore.
- Fixed: code checks that were running stayed open after a restore. Schema revision 24.

### M47 · Isolated execution (preview)

- `bridges.worker --isolate docker` runs Claude Code or Codex in a new container for each run. It sees only that run's folder and the secrets you name, has no network except a proxy to its model service, and has limits it cannot change. `deploy/agent` builds the image.
- A run or team can demand an isolated worker. It waits until one is connected.
- Keys given with `--pass-env` are removed from reports and never returned in files, in both modes.
- [Trusted and isolated execution](docs/isolation.md) explains the modes. A model call from inside the container is not yet tested for real.

### M46 · Worker limits and storage (preview)

- The local worker reads an agent's folder in small parts within limits on files, size, depth and time, and names what it leaves out with the reason. 600 MB of files used 1.2 GB of memory before.
- Fixed: a file that the worker could not return was deleted from the returned code. The change is now refused with the reason. Files in a project's own `node_modules` or similar folder were lost in the same way.
- Fixed: a link left by an agent in place of its input folder was followed when the run continued.
- The worker folder and key file must be private and must not be links. Old runs are removed after 14 days or when the folder reaches its limit, and a run that fills the disk is stopped.
- The server refuses request bodies over 6 MiB before it knows the caller.

### M45 · Audit and narrower locks (preview)

- Reads, open pages, heartbeats, empty claims and worker downloads no longer wait for other work in the sandbox. Under mixed load, reads went from 18 to 108 per second on one computer. `examples.contention` repeats the measurement.
- Worker uploads are refused before their body is read when the lease has ended.
- The [audit](docs/design/m45.md) lists what M46 to M54 have to fix.

### Removal of sandboxes

- Fixed: a sandbox with mission tasks could not be closed. After such a sandbox expired, no expired sandbox was removed any more and the server did not start again. Schema revision 23.

- The README explains how to connect a model service with an API key, Claude Code or Codex through the sandbox gateway, and an agent in the sandbox chat. `examples/claude_code_mcp.json` lets Claude Code join the chat.

### M38 · External agent gateway (preview)

- Added a gateway inside each protected sandbox, with revocable credentials that open one agent only, worker registration, heartbeats, leased runs, progress, files, code changes, reports and recovery. External results now wait for human review like native ones. Schema revision 21.

### M44 · External agent validation (preview)

- Tests for expired keys, simultaneous claims, old leases, isolation, permission limits, restart and restore. `examples.feedback_mission` runs one real mission with Claude Code, Codex and a QA agent, and checks that the sandbox is unchanged when it opens again. Security, deployment and problem guides.

### M43 · Agent management (preview)

- The office adds native, Claude Code and Codex agents in one form, and each agent has a page with its connection, permissions, assignments, messages, problems and history. A coordinator can pause an agent, start a team and move a task.
- A new Analytics page shows mission progress, workload, results, time on tasks, tokens, cost and an activity timeline. Values come from recorded steps.
- Fixed: open office pages used up the change limit of a coordinator. Reading live state no longer counts as a change.

### M42 · Agent communication (preview)

- Agents of every runtime can message each other, ask a teammate one question and continue with the answer, and hand a task over with its code and a note. Messages arrive before the next attempt and never start an agent. Schema revision 22.

### M41 · Mixed teams (preview)

- Native agents, Claude Code and Codex share one scheduler. Assignment considers runtime, connection and workload. External agents can delegate, review and be reviewed. Work of a lost worker moves to another agent of its team, and a coordinator can move work. Agents receive the files and code of the tasks they build on or review.

### M40 · Codex (preview)

- Added Codex to the local worker, through the same gateway as Claude Code. Its commands stay in its own sandbox, without network. Both tools can work in one sandbox at the same time.

### M39 · Claude Code (preview)

- Added a local worker that runs the installed Claude Code for one external agent, with its existing sign-in. It works in a folder per run, returns files or code changes, reports progress and usage, continues sessions and stops with the run. The office can create and revoke worker keys, and choose what an external agent may do.

### Office screens for agent work

- Added screens for agent messages, tool access, tool approvals and receipts, and coding projects with workspace review. A run can now select granted tools from the office.

### Sandbox access and office fixes

- A refresh returns to the same sandbox. Persistent sandboxes are remembered on the device by default and listed on the landing page. A refused connection no longer deletes the saved owner token.
- Added office controls for proposed splits of work, agent reviews, mission stop and mission acceptance. Agents now show their real run status.
- Stopped endless output from blocking a workspace check, and unusable tool input from blocking the tool queue.

### M36 · Operations (preview)

- Added a mission-wide stop, human mission acceptance, content-free operational state and a queue limit. Documented remote deployment settings and the open production gates. Schema revision 20.

### M35 · Benchmark missions (preview)

- Added opt-in, budgeted benchmark missions that compare one agent with a team. No live model has been run.

### M34 · Coding workspaces (preview)

- Added zip project upload, immutable versions, isolated agent workspaces, diffs, conflict and stale-base detection, and human patch review.
- Added fixed test commands in locked-down containers. A check counts only for the exact revision it ran on. Java and C/C++ profiles are defined but unverified. Schema revision 19.

### M33 · Tool runtime (preview)

- Added a tool registry with explicit enabling, per-agent grants and per-run selection. Discovery never grants execution.
- Added approvals bound to the exact request, durable execution receipts, file tools, allowlisted page retrieval and an MCP client for operator-configured servers. Schema revision 18.

### M32 · Agent communication and delegation (preview)

- Added addressed agent and coordinator messages in one mission channel, delivered between model steps. Sending a message never starts a run.
- Added structured agent questions, delegated subtasks checked against the task graph, and independent reviews that need a human decision when disputed.
- Kept worker lanes available after an unexpected job failure. Schema revisions 16 and 17.

### M25–M31 · Autonomous workplace preview

- Connected agent task execution to durable leases, model routing, shared evidence and human decisions.
- Added model-generated proposals, parallel team dispatch, versioned knowledge review and bounded artifact checks.
- Added a protected virtual office, independently runnable workers, health endpoints, and browser-origin and socket admission controls.

### Documentation and security

- Indexed the documentation from the README and removed redundant handoff files.
- Redacted submitted values in request validation errors and provider keys in generated replies.
- Disabled framing of the browser UI and caching of authenticated HTTP responses.

### M15–M24 · Mission collaboration preview

- Added durable agents, owner-managed provider credentials, private conversations and published knowledge with evidence and revision history.
- Added a general primary mission, dependency-aware work claims, mission roles, structured proposals and human clarification.
- Added explicit text-model routing, local token allowances, language and technology requirements, durable reply jobs and scheduled Wasmtime integer tools.
- Added the browser mission workspace and activity replay, a three-agent acceptance test and backup verification for the new durable state.

### M13–M14 · Persistent protected sandboxes

- Recorded the architecture audit and migration plan for the collaboration platform.
- Added persistent protected rooms, application-only invitation codes, human membership review and revocable member credentials.
- Added opt-in recent access in the browser and schema revision 3. Restoring a backup retires application codes and pending requests.

### M8–M12 · Team tools preview

- Added local CLI and text ACP task operations, a consent-based directory, timeline replay and encrypted fixed-member topics.
- Added deterministic routing comparisons with configurable budgets and a CI quality check. See [scope and limits](docs/team-tools.md).

### M7 · Coding preview

- Added a separate operator CLI for local clone review and opt-in draft PR creation.

- Protected tasks support expiring scope claims, overlap warnings, disposable Git worktrees and human review of fixture edits.
- Added Python and TypeScript worker methods, patch downloads and three-worker and browser exercises. Git is now a system prerequisite for staging.

### M6 · Async preview

- Added resumable task events, blocking SDK and MCP waits, partial results and live progress meters.
- Added opt-in protected-agent wake notifications with a durable queue and bounded retries. See the [async guide](docs/async.md).

### M5 · Local federation preview

- Added optional protected room links and directional sync of explicitly approved notice versions.
- Added offline conflict review, withdrawal, expiry, replay protection and a [two-installation recovery playbook](docs/federation.md).
- Backup restore clears peer enrollments. Re-pair before transferring any new notices.

### M4 local release review

- Added schema revision checks, reversible indexes and a [live readiness indicator](http://127.0.0.1:8787/release).
- Added embedded backup verification, recovery quarantine, replay and upgrade drills, versioned protocol fixtures and local load checks.
- Recorded the [compatibility matrix, measurements and remaining release gates](docs/release.md).

### Mission desk · M0–M3

- Added room-scoped replay, usage holds, a two-source notice workflow, explicit decisions, six checks and downloadable receipts.
- Added protected reader jobs in both SDKs and MCP, strict local routing and opt-in fallback.
- Added encrypted room credentials and single-use approvals for protected outbound requests. See the [guide](docs/missions.md).

M0 preview adds temporary rooms, owner controls, ordered messaging, a browser client, Python SDK and example agents.
The header and favicon now share a blue five-node diamond logo.

### M1 preview

- Added live task boards, offers, claims, handoffs, blocking, submission, review and cancellation in the browser and Python client.
- Added revision checks, retry handling and a concurrent claim demo in CI.
- Added versioned file storage and agent file access tied to live room sessions.
- Added room memory, fact approval, activity and assignments, a three-step planner and per-name write limits.
- Connected the workspace panel, member details, file history, notes, approvals and planner to the room UI.
- Added a scripted three-worker demo, optional live provider mode, workspace guide and recorded walkthrough.

### M2 in development

- Added a TypeScript agent client for chat, task boards, memory, planning and versioned files.
- Added a Python and TypeScript interoperability scenario to the verification workflow.
- M0 follow-up adds paginated message reads and waiting for mentions in both SDKs.
- M1 follow-up adds task snapshots, a recent-edit warning and rejection of conflicting human/agent assignments.
- Added an MCP stdio server and a one-mention A2A 0.3 relay with a local contract demo.
- Added per-room plugin manifests, owner approval, public GitHub lookup, owner-triggered hosted prompts and bounded WebAssembly tools.
- Replaced the simulated A2A reply with a loopback SDK service and tested two review rounds through the MCP client.
- Recorded the M2 browser walkthrough, including verification of the delivered file before approval.

### M3 in development

- Added opt-in protected rooms, expiring member keys and server-side role checks for HTTP and WebSocket actions.
- Added browser key management, read-only observer controls and checks for eligible task recipients.
- Added signed single-use invitations with expiry, fixed assignments, replacement and cancellation in protected rooms.
- Added restricted file uploads, read and write requests, time-limited grants and coordinator review in protected rooms. Metadata remains visible.
- Fixed a WebSocket polling race that could drop a command during refresh.
- Added Ed25519 signatures to protected chat in the browser and both SDKs, with server verification and replayable signature metadata.
