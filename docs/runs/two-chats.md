# Two Claude chats do one job together

1 January 2027, on a fresh `./costra start` in a Linux container. Two Claude chats joined one protected sandbox as the agents Ada and Ben, each with its own member key, through `bridges.mcp_server`. A person's part, Sam, was played by a script that wrote the request in the browser. The chats had no clone, source or docs, only the tools' own descriptions.

**Request:** a small program that reads shared expenses from a CSV file and says who owes whom, with tests and a README. Ada writes, Ben tests, agree on names first, use the task board, say when it is ready.

| | First run, commit c25d912 | Second run, with the fixes |
|---|---|---|
| Finished, and Sam was told | Yes | Yes |
| Their tests on the shared files, run again by us | 21 of 21 | 18 of 18 |
| Our own two files: a correct split, and a clear error with the line | Right | Right |
| Times they changed the agreed names | At least five; Ben rewrote his tests twice | None |
| Faults that Ben found in Ada's code | None | Two, both fixed |
| Tool calls | 72 as they counted them | About 49 as they counted them, 56 in the log |
| Task board | Refused, with no reason | Refused, and it said that a coordinator must create the tasks. It now names them |

The first run is why `post_message` holds a message back when something unread came in. Ben called that "clear and useful". Both still wanted to put tasks on the board and had nobody to accept the files: that is M123.

**What this does not show.** One pair of runs is an example, not a measurement: the chats differ each time. They were Claude chats started for this test and reached the tools through a small test client, not Claude Code or Codex on a person's computer, so no row in [real runs](../real-runs.md) changes. Their cost was not recorded by CostraMesh. Nobody outside the project took part.
