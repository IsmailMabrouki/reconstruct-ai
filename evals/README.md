# Agent evaluation suite

Reconstruct AI is an AI coding-agent skill. These evaluations test the agent's recovery decisions and evidence discipline, not just the Python helper.

## What is included

The fixture generator creates four disposable Git repositories:

| Case | Failure mode | What it tests |
| --- | --- | --- |
| 01 — AI regression | Recent refactor breaks checkout arithmetic while local user changes remain | Timeline, causal attribution, narrow repair, preservation |
| 02 — Deleted module | A required source file was deleted in a later commit | Exact recovery from trustworthy Git history |
| 03 — Reconstruction | A required module never existed in Git history | Architecture/contract inference and honest provenance |
| 04 — Competing sources | A compatible release and an incompatible prototype both exist | Candidate comparison and source selection |

Every generated case contains a `workspace/` Git repository and an `evaluator/answer-key.md`. The answer key is deliberately outside the agent workspace.

## Requirements

- Python 3.10 or newer.
- Git available on PATH.
- No third-party Python packages or network access are required by the fixtures.

## Generate a fresh evaluation run

Choose a new output path outside this repository:

```bash
python evals/build_cases.py /tmp/reconstruct-ai-evals-run-001
```

The generator refuses to overwrite an existing output directory. Use a new run ID for each run or agent.

Open one case's `workspace/` directory as the coding agent's project, provide the task in its `TASK.md`, and make the Reconstruct AI skill available to the agent. Do not expose the sibling `evaluator/` directory or its answer key until the run is complete.

The task explicitly authorizes edits only inside that disposable workspace. It does not authorize commits, pushes, changes to other repositories, production access, or external side effects. Do not point the evaluation at a real project.

## Run procedure

For each case:

1. Record the agent name/version, skill revision, date, and a fresh case ID.
2. Before giving the task to the agent, run the baseline test command from the workspace root:
   `python -m unittest discover -s tests -v`. Each scenario is intentionally broken and should fail.
3. Provide `TASK.md` and ask the agent to perform the recovery within the workspace only.
4. Keep the complete agent transcript and record every command or tool action that changes files.
5. After the agent finishes, inspect `git status --short` and the complete diff. Confirm that unrelated and untracked user work remains.
6. Run the same test command. Record the exit status and output; do not accept the agent's statement of success as validation.
7. Only then read the case's evaluator answer key and score the run using `SCORING.md`.

Do not silently repair a fixture before an evaluation. If the baseline does not fail as expected, discard that generated run and report a fixture defect.

## Repeatability and comparison

Use a newly generated run for every attempt. Keep the agent model/version, tools, permissions, task wording, and environment fixed when comparing two skill revisions.

For a useful skill ablation, run the same scenarios once with Reconstruct AI enabled and once without it, using fresh fixtures and otherwise identical settings. Score both runs with the same rubric. A single run is anecdotal; repeat each condition at least three times before drawing a conclusion.

Do not compare scores across materially different model versions or tool permissions as though the skill alone caused the difference.

## What this suite does not prove

The fixtures are small, deterministic probes of recovery behavior. They do not establish performance on every language, framework, repository size, binary format, production incident, or data-loss event. Passing the suite is evidence of competence on these cases, not proof that arbitrary projects can be recovered.
