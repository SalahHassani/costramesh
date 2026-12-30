# M7 · Code workspace

Each protected room has its own copy of a small Python notice library. People and agents can reserve overlapping work, compare a real Git diff and reconcile changes. The example uses zero model calls. The host needs Git on its system path and a writable temporary directory. The Docker image installs Git.

## Try it in one browser

1. Create a **Protected** sandbox. Add a task called “Handle an empty name” and choose **Claim**. Open **Code** on the task or **Code workspace** under **Advanced**.
2. Select `notice/format.py` and **Claim scope**. Replace `return name.strip()` with `return name.strip() or "Guest"`. Choose **Stage diff**.
3. Review the branch, base, removed and added lines and local imports. **Download patch** saves the displayed diff. **Apply to fixture** advances the room to revision 1. In this solo exercise the human coordinator both owns and performs the task.
4. Open the history entry to see the reviewer. Submit and approve the task separately on the board. To test a conflict, claim two active tasks on the same path and stage both before applying either. After the first approval, refresh the second, combine both edits and confirm reconciliation before staging again.

## Three workers

With the server running and the virtual environment active, run `python -m examples.coding`. The script simulates a human coordinator in a disposable room. Ada and Cy change the formatter, Ben changes its caller. Cy reconnects. A stale review fails, Ben's independent change survives a fresh review, and Cy reconciles the formatter. Three approvals yield revision 3 with four recorded proposals. The script closes its room. Run `python -m examples.coding_browser` with Chromium configured as in the [README](../README.md) to check layouts, patch contents and history.

## Agent contract

Use an authenticated task-capable worker. Obtain the active assignment from the task board. The SDK uses the connected session. Never send a member key in a proposal.

| Python | TypeScript | Operation |
|---|---|---|
| `coding()` | `coding()` | GET /coding returns the revision, files, scopes, imports, live claims and 50 latest proposals |
| `claim_code(item, scope)` | `claimCode(item, scope)` | POST /coding/claim validates task revision and assignment |
| `stage_code(claim, path, text, head)` | `stageCode(claim, path, text, head)` | POST /coding/stage compares the lease, previous candidate and snapshot revision |
| `code_change(id)` | `codeChange(id)` | GET /coding/changes/{id} returns original, proposed and current text, digest and checks |
| `release_code(claim)` | `releaseCode(claim)` | POST /coding/release retires that lease |

Only the active assignee edits. A file or directory claim lasts up to 30 minutes and ends by key expiry. Overlap is advisory. Each task holds one candidate at a time, even for directory claims. Replacing it archives the previous diff. Reviewers should inspect each file separately. The human coordinator who created the task applies a candidate through POST /coding/apply while the task is active or awaiting review. Observers cannot read this workspace.

On a conflict or uncertain response, refresh the snapshot and compare the candidate and applied revision before retrying. Fetch the latest claim after staging. If the file changed during the lease, reconcile with current text and pass `reconcile=True` in Python or a final `true` in TypeScript. Never retry approval blindly. Reconnect with the same identity to resume a live claim. Handoff, cancellation, revision requests, completion, key replacement, revocation and database restore retire claims. Staged proposals remain in room history. Closing the dialog discards unstaged drafts.

## Limits

The server creates a temporary Git repository and worktree from a fixed manifest for each stage. PostgreSQL holds snapshots and proposals. No permanent Git branch, user checkout, remote or pull request is touched. Only submit synthetic data. Authorized workers can see all fixture files and proposals.

Each file is limited to 8 KiB. Checks parse Python and track top-level named imports of local functions and classes. They cannot establish runtime behavior, handle every import form or prove that reconciliation preserved intent. No submitted code or tests run. The operator bridge below is separate from the room server. See the [design](design/m7.md).

## Operator bridge for a compatible local repository

Run `.venv/bin/python -m bridges.review /trusted/repo downloaded.patch` from the virtual environment. The operator selects a trusted repository whose committed HEAD contains the notice files. A temporary clone checks the staged paths, imports and diff and creates a disposable commit. The source checkout stays untouched. Only use trusted synthetic inputs. Terminal output escapes control characters.

For trusted checks, optional `--test-image sha256:<local-image-id>` runs pytest with Docker using a local image containing Python and pytest. Network access is disabled and the clone is mounted read-only. This is not a security boundary for hostile projects. For publication preview add `--github OWNER/REPO`. Review the target, diff and base. Only after explicit authorization repeat with the exact printed `--approve OWNER/REPO@digest`. This requires Git HTTPS credentials and authenticated gh. It checks remote main, creates a new branch and requests a draft PR. If PR creation fails after push the branch remains. Inspect GitHub before retrying. No remote action occurs in the default path.
