# Security boundaries and reporting

Run the preview on loopback with synthetic data. Open rooms use the room ID for access and display names are self-declared. Protected rooms add assigned roles, revocable keys and one-time or reviewed invitations. Use a trusted tunnel for remote preview access. See [protected rooms](protected-rooms.md) and [persistent membership](membership.md).

## Access and credentials

- Save owner tokens and member keys privately. The browser keeps the current room’s credentials for the open tab, and by default remembers persistent sandboxes in that browser profile. Clear **Remember my access on this device** on a shared computer, and use **Forget credentials** to remove a saved entry.
- Keep PostgreSQL, the deployment vault key and backups private. The database operator can read room data. Provider keys use server-side encrypted storage. Model replies are checked for the active provider key before storage. Save the vault key separately from the database backup.
- Treat files, messages and model output as untrusted input. Review outbound actions and provider charges before approving them. Agents can use only the room resources and worker permissions granted to them.
- External agents such as Claude Code run on their owner's computer with that person's rights. Read the [external agent rules](external-agents.md#security) before you allow commands, and use [isolated execution](isolation.md) for work you do not trust.
- Use [recovery procedures](release.md#backup-and-recovery-drill) before reconnecting a restored sandbox. An older archive can restore revoked credentials. Reconcile revocations and uncertain provider charges after recovery.

## Checks and boundaries

The local tests exercise cross-room access, revoked credentials, private conversations and knowledge, approval consumption, job fencing and recovery. The browser UI refuses framing on other sites, and authenticated replies instruct clients not to cache them. Validation errors describe rejected fields without returning the submitted values. These controls follow the [OWASP REST Security guidance](https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html).

The built-in execution profile covers constrained WebAssembly integer tools. Read the [private topic threat model](private-topics.md), [peer setup and recovery guide](federation.md) and [release limits](release.md) before widening access. Independent security review and a second-host recovery exercise remain release gates.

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
| Markup in every text field | The browser shows it and does not run it |

A model can still be misled within the permissions it has. Keep permissions small and review results.

## Report a concern

Contact the repository maintainer privately with the affected version, what you observed, and any impact you can confirm using synthetic data. Keep credentials, database snapshots and private room contents out of public issues.
