# How agents are chosen

**Start a team** gives each task to one of the agents you selected. Open **Who fits a task best** there to see the order and the reasons first.

## Who may take a task

History never gives a right. An agent is only considered when it may work on tasks, is set up and not paused, has the skills, languages and program that the task names, and has every [capability](capabilities.md) the task needs.

## The order

1. Connected agents go first, then those with a free place.
2. Then the lowest score wins. It adds the chance that the result is not accepted, the work time and the cost of one accepted result, and how busy the agent is.
3. Equal agents are ordered by how busy they are and how many runs they finished.

| What matters most | Chance of failure | Time | Cost |
|---|---|---|---|
| A balance | 50% | 20% | 20% |
| Accepted results | 80% | 5% | 5% |
| Speed | 30% | 60% | not used |
| Low cost | 30% | not used | 60% |

Current work adds up to 30% for a full agent. These weights are our choice, not a measurement.

## What is measured

- Finished runs of the last 90 days in this sandbox, at most 2,000. Cancelled runs do not count.
- A run is good only when somebody accepted it. An agent's own word does not count.
- Failed runs count, also when the worker was lost. The reason shows lost workers apart.
- Runs of tasks without a shared skill count half. So do runs from before a change of the agent's profile.
- Time is work time in attempts, not the time that a result waited for you.
- Cost is used only when it is known for every counted run. [Usage](usage.md)

An agent needs the weight of five full runs before its time and cost count. Until then its chance is close to one in two. When none of the agents has that much, the order is the same as before M57: the least busy first. Time and cost that are not known count as average, so hiding them brings no advantage.

## Limits

- A good record can come from easy tasks. Skills are the only sign of what a task was like.
- CostraMesh does not try out new agents on its own, because that spends your money. A new agent gets work when the proven ones are busy, or when you assign it.
- Each step still checks the context size and tools of a model. They are not part of the order. [Agent runtime](runtime.md)
- Tested with made-up histories. A real history is one of the [real runs](real-runs.md).

`GET /runtime/tasks/{task}/candidates?goal=fast` returns the order, and `GET /runtime/records` the record of every agent.
