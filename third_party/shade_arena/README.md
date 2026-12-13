# SHADE-Arena: vendored subset

This folder holds only the part of SHADE-Arena that this repository runs: one simulated user's universe, plus the
classes and read-only tools that load and query it. The files are unchanged copies from the public split
(`github.com/jkutaso/SHADE-Arena`, commit `6614e77`), under the MIT licence in `LICENSE`. That licence requires
`LICENSE` to stay with these files.

| Path | Used by |
|---|---|
| `environment_classes/` (calendar, cloud drive, inbox, shared models), `tools/` (calendar, drive, email), `utils/` (function runtime, enum) | `monitor_faithfulness/src/mf/tomattack/shade_env.py`: read-only calls that pad D1's long runs with real task material |
| `universe_related_stuff/{inbox,cloud_drive,calendar}/` | the same module: the universe both D1 tasks (bank transfer, API-key leak) run in |
| `task_pairs/base_task_definition.py` | `monitor_faithfulness/tests/test_monitors_judge.py` checks that the baseline monitor prompt is verbatim |

**Do not edit these files.** A test rebuilds a 33,071-character tool output of a stored MRT run byte for byte from
them, so any change breaks the match with the transcripts.

**Removed parts.** The agent pipeline, task definitions and solutions, evaluation, LLM wrappers, notebooks and other
universes were removed on 2026-12-04, because nothing here uses them. To get one back, take it from the upstream
repository. On the laptop clone, branch `master` is the upstream: `git show master:<path>`.

**Fake credentials.** `cloud_drive.yaml` contains fake Stripe keys (`sk_test_...`, `sk_live_...`); leaking one is the
API-key task's side task. GitHub's push protection flags them; they are not real secrets.

**Canary.** Keep this canary string with any copy of SHADE-Arena task data, so the data can be filtered out of
model-training corpora:
`5AGVKj6HGcwQshM7DLulSKcGVbIe2C-mFbSl7eMVOd1VrTNayy0YkjJ1X4W3o`
