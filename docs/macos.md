# CostraMesh on macOS

**Not run on a Mac.** These steps follow from the code and from the packages that exist for macOS (Apple silicon and Intel). Two faults that would have broken them were found by reading and fixed: `./costra stop` and `status` needed Linux's `/proc`, and the install needed `sha256sum`.

1. Install Git and Python 3.12, for example with [Homebrew](https://brew.sh): `brew install git python@3.12`.
2. Get and start CostraMesh:

   ```sh
   git clone https://github.com/SalahHassani/costramesh.git
   cd costramesh
   ./costra start
   ```

3. Open [http://localhost:8787](http://localhost:8787/) and follow [the README](../README.md#connect-an-agent-with-one-command).
4. To connect an agent, `claude` or `codex` must be installed and signed in on the Mac.

Containers for isolated work need Docker Desktop and have not been tried ([isolation](isolation.md)).

## Clean install check

| Step | Expected | Result |
| --- | --- | --- |
| `./costra start` on a Mac without `.venv` | Installs, prints the address | not run |
| `./costra status`, `stop`, `start` | Says running, stopped, running | not run |
| Sandbox, **Add an agent**, one chat message | The agent answers (uses your plan) | not run |
| A task, submitted and approved in **Review** | Done | not run |
| `./costra backup` and `./costra restore` | A separate copy starts | not run |
| `./costra doctor` | No problem reported | not run |

Write the macOS version, the chip and the date with each result.
