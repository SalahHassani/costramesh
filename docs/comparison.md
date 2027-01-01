# CostraMesh beside other platforms

Looked up on 1 January 2027. The facts about others come from the pages linked here. Several are written by the makers, some are guides by others, and none of these programs was installed or tried by us. "Not stated" means that the page we read does not say it. Products change weekly, so check before you quote this.

## Who they are

- **T3 Code**, which we take "T3" to be: a free, MIT-licensed app to run coding agents on your projects ([guide, updated 31 December 2026](https://flaviocopes.com/t3-code), [listing](https://sourceforge.net/software/product/T3-Code/)).
- **ARTEX**, which we think "Artex" is: agents that test the security of web applications. One page describes [a paid service](https://creati.ai/ai-tools/artex/), another [an open project whose first repository went offline in October 2026](https://www.newsofbahrain.com/en/article/autonomous-security). It does a different job, so it is not in the table. Its approval before risky steps is a good idea that CostraMesh has too.
- **OpenAgents** is the closest to CostraMesh: people and agents in shared threads ([repository](https://github.com/openagents-org/openagents)). **AgentTeams** does this over Matrix chat ([repository](https://github.com/agentscope-ai/AgentTeams)).
- **Conductor** and **Paradev** (earlier Superset) run coding agents side by side ([Conductor's own comparison](https://conductor.build/compare), [directory of these tools](https://agentpedia.codes/blog/best-parallel-coding-agent-orchestrators-2026)).

## Side by side

| | T3 Code | OpenAgents | AgentTeams | Conductor, Paradev | CostraMesh 0.2.0 |
|---|---|---|---|---|---|
| Install | One line, or a desktop app | One line, then pairing | One line, needs Docker | Desktop apps | Clone and `./costra start`, Linux only tried |
| Agents | Eleven built in, and more | About 25 listed | Five kinds of worker | Three to six | Claude Code and Codex in one line; others by setup |
| People and agents in one chat | A guest can follow a thread for a day | Yes | Yes | Teams in Conductor | Yes, with roles and keys |
| Agents work with each other | Hands tasks and threads over | Not stated | Yes, in rooms | Yes | Yes: turns, messages, hand-over, reviews |
| A person approves | Four permission levels; starts with full access | An agent can ask for approval | No fixed step | Review of changes and pull requests | Every result, tool call with effects and publication |
| Record of who did what | Not stated | Not stated | Rooms are readable | Not stated | Signed audit trail, replay and receipts |
| Extensions | No marketplace described; actions and MCP apps | Hub of skills | Skills, MCP | SDK and MCP server in Paradev | One file without code adds roles, templates and commands; MCP tools. No library of them |
| Code review in the app | Strong: by turn, commit and line | Not stated | Not stated | Strong | A diff for each result; no comments on lines |
| Phone | iOS and Android apps | iOS and Android apps | Any Matrix app | iPhone, phone apps | Notices only |
| Use by others | Widely used, active | 4,500 stars | 6,000 stars | Commercial products | One author, no outside users yet |

## Where others are ahead

1. **Getting started.** One line or an installer on three systems. Ours needs a clone, and macOS and Windows were never tried.
2. **Breadth.** They connect many agents. We connect two easily.
3. **Code review, phone apps and polish.** T3 Code is far ahead for one person who writes code.
4. **Proof by use.** They have users. We have tests, and three small real runs.
5. **Extensions.** Others have skill libraries.

## Where CostraMesh can lead

People and agents from different makers do one job in one place, and the person can see who decided what. The turn rules, limits, approval for every effect, signed trail and replay exist today. The pages we read describe no other product with all of them, which is not proof that none has them.

We do not claim to be better than any of these. That needs the same task in both, with people who did not build either. [M121 to M130](design/m121-m125.md) narrowed the gaps in starting, connecting, agreeing, extending and showing the result. We do not plan to copy an editor or a terminal.

## One two-chat job, before M121 and after M125

The two-chat request through `python -m examples.two_chats`, scripted, which needs `/mcp`. 0.1.0 and the code before M121 have no `/mcp`, so the script cannot run there. Their column is the run by hand of [two chats](runs/two-chats.md), with chats that were not scripted, so the numbers do not compare a model's behaviour.

| Two-chat job | Before M121, by hand with chats | After M125, scripted |
|---|---|---|
| Times the agreement changed | 5 or more, then 0 after the fix | 0 |
| Tool calls | 56 in the log | 11 |
| Tasks on the board | Refused | Suggested, accepted by Sam |
| Something Sam could accept | No, only files | One hand-in with the exact file version |

## 0.1.0 and now

| | 0.1.0 | 0.2.0 |
|---|---|---|
| Two chats with the same request: times the agreement on names changed | Not run. The run on the code after 0.1.0, before the fix: five or more | None |
| A refused task says who may do it | No | Yes |
| One inbox for every decision | No | Yes (M109) |
| Setup check that says what is wrong | No | Yes (M111) |
| A model is never sent more than it can hold | No | Yes (M110) |
| A mission can be read back step by step | No | Yes (M114) |
| A goal given as a Word or PDF file | Not read | Read by the agents (M126). [Two Claude chats did it](runs/two-chats.md#with-a-goal-file) |
| The result goes into your own folder | No | When you say so (M129) |
| Front page to an accepted example result without opening Advanced | Not possible | Since M121, six clicks |
| A chat assistant joins without a copy of the repository | Not possible | Since M122, by address and key |
