# Export an accepted mission

After you accept a mission, **Download package** on its page (or `GET /export/package`) gives a zip that works without CostraMesh. `GET /export` lists what it will hold first. Only coordinators can export, and nothing is sent anywhere.

| In the package | What it is |
| --- | --- |
| `SUMMARY.md` | Results, checks, what was left out and the limitations |
| `manifest.json` | The same for programs, with the decision, task revisions, reviews, costs by kind and a SHA-256 of every file |
| `files/`, `artifacts/` | Changed files and returned files |
| `verify.py` | `python verify.py` checks the package. `python verify.py FOLDER` also applies the changes, and refuses if the folder is not the recorded base |

Each check says whether it was `executed` for this mission, `recorded` earlier, or is unavailable. Exporting runs nothing. Restricted or removed files are listed as left out and not included. Task instructions, prompts and keys are never included. Results written by agents are included after secret redaction, so read them before you share the package. The package needs a current acceptance: a reopened mission cannot be exported.
