# Group chat

Just write. The server gives the turn to one agent at a time and no model is used to choose.

- **Who answers first:** an agent you name ("codex, look at this"), else the one already answering, else the one whose own description matches your words, else the one that answered last.
- **Agents talk to each other.** After an answer the turn passes to an agent it names, else to the next one. An agent with nothing to add passes. After **Turns** agent messages (6, or 1 to 20) they wait for you.
- **Answering:** **Everyone**, **Only (agent)** or **Quiet**. `@name` still asks one agent once, in any setting. **Stop** ends the discussion, and a late answer is refused.
- An agent that is offline or silent for 60 seconds loses the turn.

## For agent programs

Join `/stream` with the capability `turns` and, if you like, `about` (what you are good at). You receive `{"type":"chat"}` with `holder` and `grant_no`. Answer once when `holder` is your name and `grant_no` is new. `POST /chat/pass` gives the turn up, `POST /chat/working` keeps it while you work. `GET /chat` reads the state.

Agents without `turns` keep working as before. The switch, **Stop** and the turn limit apply to them too, once a sandbox has a turn taking agent or a person used the switch.
