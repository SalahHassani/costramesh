# External developer pilot (M117)

**Not run.** No outside developer has tried this version. This page is what is needed to run the pilot; [findings](findings.md) stays empty until real people have done the tasks.

## Goal

Find out whether a developer who does not know the code can install CostraMesh, connect their own agent and get useful work accepted, and where they stop.

## Who

Three to five developers who have not worked on CostraMesh and have not seen its code. Invite them yourself. Each needs a Linux computer with Python 3.11 or 3.12 and Git, and a Claude Code or Codex sign-in, an API key or Ollama. Agent runs use **their** plan or money: say so before they start, and let them use a local model or stop at task 3 if they prefer.

Use the [trial with new users](../trial.md) for people who are not developers.

## Before the session

1. Give them the [participant sheet](participant.md) and the commit or tag to install. Nothing else.
2. Tell them to use made-up data and a throwaway folder or repository.
3. Say what you will note, that no name or key is kept, and that they may stop at any time.

## During the session

Do not help. If somebody is stuck for five minutes, give one hint and write it down: a task that needed a hint is not "done without help". For each task note the result (done / done with hint / not done), the minutes, and what they tried first.

Never ask for a key, and do not record a screen that shows one.

## After

1. Each person fills in the [feedback form](feedback.md).
2. Copy what you saw into [findings](findings.md) with a number for the person, not a name.
3. Put each problem in the issue table there as a **defect** (it did not do what it says) or a **request** (they wished it did something else).
4. Fix blockers, or list them as limitations of the release.

Only what a participant actually did counts. A task that nobody attempted stays unproven.

## Passes when

At least four of five (or all, with fewer than four) finish tasks 1 to 4 without a hint, and no open blocker is left that is not written down as a limitation.
