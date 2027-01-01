# Extensions

An extension is one JSON file, at most 64 KiB, that adds a way of working to a sandbox. **It holds no code, and the server runs none of it.** Three ship in [`examples/extensions`](../examples/extensions): Build and check, Research with sources, and Review a document.

The owner opens **Advanced**, then **Extensions**, chooses or pastes a file, reads what it adds and presses **Install exactly this**. The confirmation names the SHA-256 of the text that was shown. A new version shows what changed and asks again. Removing takes away its roles, commands, templates and tool grants, and keeps finished work.

## The file

| Field | Holds |
|---|---|
| `id`, `version`, `title`, `author` | Required. The same `id` replaces the installed one |
| `roles` | `name`, `title`, `instructions`. Agents read them with the `extensions` tool |
| `templates` | [Mission templates](missions.md) with a `key` |
| `commands` | `name` such as `/build`, and `text`. It fills the message box and never sends |
| `tools` | `url` of an MCP server and tool `names` |

Unknown fields are refused, and so is a file that holds a key. Two installed extensions cannot have the same command.

**Roles and commands are instructions to agents.** Read them like instructions from the author of the file. They give no right.

**Tools** work only for an address that the operator already put into `MESH_MCP_SERVERS`, so a file cannot make the server contact a new address. They arrive disabled: enabling, granting and approving stay as they are, per agent. A key for a tool belongs in the server's settings or the vault, never in the file.
