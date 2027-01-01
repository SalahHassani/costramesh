# Validation report for v0.2.0

State on 2027-01-01, for the code up to M119. It says what was checked, how, and what was not. The claims and their proof are in the [evidence register](evidence.md).

**In short:** the behaviour is checked by automated tests and scripted browser runs in one Linux container. **Nobody has used this version for real work yet**, no real model or provider ran, and no review from outside this project was made.

| Area | Checked by | Not checked |
| --- | --- | --- |
| Installation and start | Tests of `./costra`, and a start from a fresh copy in the Linux container | macOS, Windows (WSL), a computer that never had Python or Git set up |
| Update from an earlier version | Database upgrade tests from old schemas | An update of a long-used installation |
| Backup and restore | Tests with a local database, including a sealed backup and its key | The two-deployment drill (`python -m examples.disaster`, needs Docker), a restore on a second computer |
| Missions and tasks | Tests and browser checks with scripted agents | Real work, and whether people understand the screens |
| Agents working together | Tests with scripted agents and programs that stand in for Claude Code, Codex and Ollama | Any real tool or model |
| Permissions and approvals | Tests, including attempts without the right and stolen or replayed keys | A real passkey device |
| Outside actions | Local Git repositories, stand-ins for GitHub and OpenAI | A real GitHub repository or provider |
| Failure and recovery | Injected faults and a killed server process | Real network loss, two computers, many hours of load |
| Performance | Load and overhead scripts on one computer ([performance](performance.md)) | A remote database, real network delay, years of history |
| Containers | Container tests skip where no Docker runs, as in the latest run | See the [runs](evidence.md#runs) for when they last ran |

## What only people, devices or credits can show

Every one of these is listed with its steps in [real runs](real-runs.md), and all are **not run**. Testing by hand is planned after the release.

- Whether an agent with a real model does useful work, what it costs, and whether a team does better than one agent.
- Whether a new person gets to a first accepted result without help (the pilot, M117).
- Behaviour on a second computer, a public server and a real network.
- Passkeys on a phone, laptop or security key.

## Limits of the evidence

- Scripted agents answer the way the test wrote them. They show that CostraMesh handles an answer, not that a model would give it.
- A stand-in for GitHub or a provider accepts what the code sends because both were written from the same reading of their rules. The real service may refuse it.
- All runs were on one computer, so faults that need distance or different machines do not show.
- Measurements without a model are synthetic.

## Known risks

Open and accepted risks are numbered in [the threat model](threat-model.md#accepted-or-open) (A1 to A17). The ones that matter most before others rely on it:

- A model can be misled within the permissions it has (A8), and an unchecked claim of one agent can reach others (A9).
- The account that runs the application owns its tables (A5), so the append-only records depend on the signed copies kept elsewhere (A10).
- Backups are readable unless the operator sets `MESH_BACKUP_RECIPIENT` (A1).
- Publishing writes to a repository in the owner's name. Any coordinator of the sandbox can decide it.

## Independent review

Not made. The code was read by AI models of this project, M113 to M116 included, which is not independent. [Review scope](review-scope.md) names what an outside reviewer should read, including what was only partly read, and now also the publication decision, the records of outside actions and the replay (M113, M114).

## Repeat it

On Linux with Python 3.12 and a user that is not root:

```sh
pip install -r requirements-dev.txt
env -i PATH="$PATH" HOME="$HOME" python -m pytest -q     # proxy variables make tests fail
ruff check . && ruff format --check . && mypy .
./costra start                                           # in a fresh copy
```

The browser checks are the `examples/*_browser.py` files; each says at its top what it needs. The workflow in `.github/workflows/test.yml` runs the tests and the example programs on every push.
