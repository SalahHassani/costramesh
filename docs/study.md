# Does a team do better than one agent?

**Status on 30 December 2026: not run. There are no results, so CostraMesh makes no claim that a reviewer or a team gives better or cheaper work.** The script has been tried with scripted agents only, which measures nothing.

## Method

| Question | Choice |
| --- | --- |
| Tasks | 20 in [`examples/study_tasks.json`](../examples/study_tasks.json): writing, reading sources, small code, planning, checking numbers and claims. Each lists what a good answer needs, and agents never see that list |
| Ways | **single**: one agent. **reviewed**: an author, a second agent that reviews, and one revision if the review does not support the result. **team**: one member lists facts and traps, one drafts, and a lead writes the answer from both |
| Fairness | The same tool and model for every agent, the same token limit per task (120,000 by default) as a mission limit, the same time limit per run, and a new sandbox for each task. Order is random, so that a slow hour hits every way |
| Variability | Each task and way three times by default: 180 tasks, up to about 420 runs |
| Judge | One person who did not run the study and does not know which way made an answer. Agents are told not to mention other agents, drafts or reviews |
| Measured | Accepted as it is, corrections needed, tokens, cost (reported or estimated, unknown stays unknown), wall time, runs that did not finish. A failed attempt counts with the tokens it used |
| Comparison | Task by task, the share of accepted repeats of each way against **single**. The report says so when a way did not do better. A task that a stopped study did not try in all three ways is left out and counted |

## Run it

```sh
python -m examples.study run --agent claude=haiku --output study/raw.json
python -m examples.study sheet study/raw.json     # give the judge the -sheet folder only
python -m examples.study score study/raw.json     # after every item is judged
```

Try `--tasks 2 --repeats 1` with another output file first to see what it costs. An existing file is never replaced. `run` uses your plan or a provider key.

The judge reads `sheet.md` and fills `accepted` (yes or no) and `corrections` (a number) in `judgments.csv`.

## Publish

Put `raw.json`, the key, the filled form, the commit, tool versions and the model names into `docs/study/`, with the table that `score` prints. Publish it whatever it shows, and read the raw answers for private text first.

## Limits of this design

- 20 short tasks, written by the author of CostraMesh, are not real project work. No task needs files, tools or a long history, where a team might differ more.
- One judge. An answer can give its way away, for example by mentioning a teammate. Agent names are replaced, but other hints are not.
- The team is one fixed arrangement, not agents that decide how to split work.
- A token limit is checked between requests. A tool that runs long can pass it before it is stopped.
- Small differences are chance. No significance test is made.
