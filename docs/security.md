# Security boundaries and reporting

Run the preview on loopback with synthetic data. Open rooms use the room ID for access and display names are self-declared. Protected rooms add assigned roles, revocable keys and one-time or reviewed invitations. Use a trusted tunnel for remote preview access. See [protected rooms](protected-rooms.md) and [persistent membership](membership.md).

## Access and credentials

- Save owner tokens and member keys privately. The browser keeps the current room’s credentials for the open tab, and by default remembers persistent sandboxes in that browser profile. Clear **Remember my access on this device** on a shared computer, and use **Forget credentials** to remove a saved entry.
- Keep PostgreSQL, the deployment vault key and backups private. The database operator can read room data. Provider keys use server-side encrypted storage. Model replies are checked for the active provider key before storage. Save the vault key separately from the database backup.
- Treat files, messages and model output as untrusted input. Review outbound actions and provider charges before approving them. Agents can use only the room resources and worker permissions granted to them.
- External agents such as Claude Code run on their owner's computer with that person's rights. Read the [external agent rules](external-agents.md#security) before you allow commands, and use [isolated execution](isolation.md) for work you do not trust.
- Use [recovery procedures](release.md#backup-and-recovery-drill) before reconnecting a restored sandbox. After a restore no member key works, because the archive cannot know who was removed later. Reconcile revocations and uncertain provider charges after recovery.

## Checks and boundaries

The local tests exercise cross-room access, revoked credentials, private conversations and knowledge, approval consumption, job fencing and recovery. The browser UI refuses framing on other sites and runs only scripts of this server, and authenticated replies instruct clients not to cache them. Validation errors describe rejected fields without returning the submitted values. These controls follow the [OWASP REST Security guidance](https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html).

The built-in execution profile covers constrained WebAssembly integer tools. Read the [private topic threat model](private-topics.md), [peer setup and recovery guide](federation.md) and [release limits](release.md) before widening access. Independent security review and a second-host recovery exercise remain release gates.

What each address of the API needs is in the [list of the attack surface](attack-surface.md). What we protect, from whom, what was found and what remains is in the [threat model and security review](threat-model.md).

## Records of security decisions

`GET /security/events` shows coordinators who issued, replaced or revoked keys, who changed tool permissions and provider keys, and what was refused. Triggers in the database write these records, so a new route cannot forget them. They have names and never a key. `?refused=true` shows only refusals. The name in a refusal is what the visitor claimed, not a proven identity.

Nobody can change or delete a record while its sandbox exists. Closing the sandbox deletes them with everything else. The rule protects against mistakes in the program. The operator of the database can still remove a trigger, but [signed checkpoints](audit-trail.md#can-somebody-change-it) then show the change. A sandbox stores at most 20 refusals a minute, and the server's log has all of them.

## Settings that matter on a public server

- `MESH_CREATION_CODE` (or `_FILE`): only visitors with this code can create a sandbox. The production setup makes one. Without it, everybody who reaches the server can create sandboxes and fill its disk. `python -m doctor` mentions it.
- `MESH_BROWSER_ORIGINS`: the only sites whose pages may connect or change anything.
- After you revoke a member, the worker keys of their agents, and those that they issued, are revoked too. Create new ones for agents that should go on.

## Attack tests

`tests/test_adversary.py` runs with the normal tests, and `python -m examples.security_browser` runs against a started server. Both run in CI.

| Attack | What must happen |
| --- | --- |
| Any route without a valid credential, with a worker key, or from another sandbox | Refused. The list of routes comes from the API description, and public routes are named one by one |
| An observer calls every route that changes something | Nothing changes in the database |
| Archives with `..`, absolute paths, links, duplicates, damaged data or very high compression | Refused before anything is stored |
| Instructions in tasks, messages and files | They reach the agent as data. An agent that obeys them still has only its own permissions |
| A key revoked, or a run cancelled, while a result arrives | One outcome, and no artifact from a refused caller |
| Reading every page as the coordinator | No provider key, worker key or session token in any reply |
| Markup in every text field | The browser shows it and does not run it, also without the content policy |
| A page of another site sends a request | Refused |
| The findings of the review | One test each in `tests/test_security.py` |

A model can still be misled within the permissions it has. Keep permissions small and review results.

## Report a concern

Contact the repository maintainer privately with the affected version, what you observed, and any impact you can confirm using synthetic data. Keep credentials, database snapshots and private room contents out of public issues.
