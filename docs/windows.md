# CostraMesh on Windows, through WSL

CostraMesh does not run on Windows itself. It runs in [WSL](https://learn.microsoft.com/windows/wsl/install), which is Linux inside Windows. **Not run on Windows.**

1. In PowerShell, as administrator: `wsl --install -d Ubuntu-24.04`, then restart if asked and make your Linux user.
2. In the Ubuntu window:

   ```sh
   sudo apt update && sudo apt install -y git python3.12-venv
   git clone https://github.com/SalahHassani/costramesh.git
   cd costramesh
   ./costra start
   ```

3. Open [http://localhost:8787](http://localhost:8787/) in your Windows browser.
4. Install `claude` or `codex` **inside Ubuntu** and sign in there. The command from **Add an agent** also runs there.

Keep the folder in your Linux home, not under `/mnt/c`, where the database is slow and file rights do not work as it needs. The server stops when WSL shuts down.

## Clean install check

| Step | Expected | Result |
| --- | --- | --- |
| The steps above on a fresh WSL | The page opens in the Windows browser | not run |
| `./costra status`, `stop`, `start` | Says running, stopped, running | not run |
| Sandbox, **Add an agent**, one chat message | The agent answers (uses your plan) | not run |
| `./costra backup` and `./costra restore` | A separate copy starts | not run |

Write the Windows and Ubuntu versions and the date with each result.
