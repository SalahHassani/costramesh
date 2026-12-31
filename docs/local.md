# One command on your computer (M89)

`./costra start` finds Python 3.11 or 3.12, makes `.venv`, installs the pinned packages and starts the server on port 8787 (`MESH_PORT`). Data is in `.data`, the log in `.data/costra.log`.

- **Backups:** one a day while it runs, checked by restoring, seven kept in `.data/backups`. The page shows the age of the newest. They do not hold `vault.key` or `audit.key`; keep copies of those elsewhere.
- **Update:** `./costra update` backs up, copies the database, takes the newest `main`, installs and starts. If any step fails, the earlier version and the copied database come back.
- **Restore:** `./costra restore [folder]` makes a separate copy in `.data/restored-…` and prints how to start it on another port.
- **An agent for a server elsewhere:** `./costra join ADDRESS CODE` with the line from **Add an agent**.
- **An installation from before `./costra`:** stop the old server first (Ctrl+C in its terminal), then `./costra start`. It uses the same `.data` folder.
- **Problems:** `./costra doctor`. Every error names a next step.

`./costra` is for Linux and the local database, and should work on [macOS](macos.md) and in [WSL](windows.md), where it has not been tried. Use [deployment](deployment.md) for a PostgreSQL server of your own.
