# Preview release: what is tested and what is not

**This is a preview.** Nobody outside has reviewed its security. Use made-up data until that is done.

## Tested with scripted tools

- The automated suite, on Linux with the local database: rooms and keys, the group chat and its limits, connect codes, leaked keys, roles and tasks, passkeys with a simulated device, temporary rights, the app database account, `./costra` including a failing update and a restore.
- Since 0.1.0: work on a local Git repository, draft pull requests against a faked GitHub, the agent package on one computer, signed receipts and phone notices with a stand-in for the delivery service.
- Since M121: an assistant that joins by address, goal files, agreements, hand-ins, extensions, saving to a local folder, the live Progress panel.
- The Compose setup with the app database account and a separate worker, with its example programs and browser checks.
- Twenty fixed chat questions: the expected agent is asked first for 17. The three misses share no word with an agent's description. This says nothing about the quality of answers.

Three small jobs were also done by real Claude chats ([what happened](runs/two-chats.md)).

## Not tested

- Claude Code, Codex and Cursor on a person's computer: quality, number of useful turns and cost.
- A real passkey device, a second computer, a public address with HTTPS.
- A container run from the one-line connect, a real pull request on GitHub, and the [study](study.md) of one agent against a team.
- A trial with new users and an outside security review.
- macOS and Windows.

Steps for each are in [real runs](real-runs.md).

## Make and check the package

```sh
.venv/bin/python -m release_package make-key release.key     # once; keep it off the server
.venv/bin/python -m release_package build --key release.key --out dist
.venv/bin/python -m release_package verify dist/costramesh-….tar.gz --public <value>
```

Give people the public value by another way than the package.
