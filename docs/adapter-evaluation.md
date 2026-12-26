# Cursor and Gemini CLI capture decision for 0.8.0

**Defer both adapters.** Neither has a verified missed deliverable or a volunteer to validate capture in the artikeep evidence reviewed. Adding another hook that reads file contents needs a demonstrated benefit. No new hooks, agent identifiers or support guarantees ship in this release.

## Demand and evidence

A review of the repository's issues, PRs and comments for each product name found [the integration proposal](https://github.com/aquahitt/artikeep/issues/17) and [the evaluation request](https://github.com/aquahitt/artikeep/issues/52). Neither includes a concrete loss report or a tester commitment. The artikeep project archive search yielded no additional evidence. The existing opencode adapter covers the original one-agent milestone.

| Candidate | Missed files reported by artikeep users | Pilot testers | What we cannot infer |
|---|---|---|---|
| Cursor | No specific example found | None identified | Frequency of untracked reports versus edits already in git |
| Gemini CLI | No specific example found | None identified | Whether users still generate documents in this CLI during migration |

This is a gap in the evidence. There was no user survey or telemetry. We cannot rank expected recoveries per user from these sources.

## Feasibility

| Question | Cursor editor | Gemini CLI |
|---|---|---|
| Version evidence | [Cursor 1.7](https://cursor.com/changelog/1-7) introduced beta hooks. The [current hooks reference](https://cursor.com/docs/agent/hooks) redirects to the [Agents Window reference](https://docs.grok.com/build/agents-window/hooks). The terminal has a different event contract. There is no verified artikeep-compatible build yet. | [Gemini CLI 0.26.0](https://github.com/google-gemini/gemini-cli/discussions/17812) enabled hooks by default. [Google is replacing Gemini CLI](https://geminicli.com/) and describes transitional access. No successor compatibility is assumed. |
| Candidate paths | Collect absolute paths from `afterFileEdit` by conversation and generation. Extract explicit local paths from `afterAgentResponse`. Recheck on completed `stop`. | Filter [AfterTool](https://geminicli.com/docs/hooks/reference/) to successful [write_file and replace](https://geminicli.com/docs/reference/tools/) operations. Read `tool_input.file_path`, resolve against the session working directory and cross-check `AfterAgent.prompt_response` for explicit paths. |
| Finality | An edit can be intermediate. Recheck existence and git status at turn completion. A separate shell-created file can be invisible unless the reply mentions it. | A successful tool can write a scratch file. A final response alone does not prove a file exists. Shell output may go unmentioned here too. |
| Privacy | Edits may contain old and new text. Keep only candidate paths, scoped IDs and completion state. Avoid prompts, thoughts, edits and raw event logs. Reject ambiguous workspace attribution. | Tool arguments can include entire documents. Do not retain arguments, responses, prompts or environment variables. [Google's hook guidance](https://geminicli.com/docs/hooks/best-practices/) also calls out synchronous latency and sensitive logging. |
| Maintenance | Pin an editor build for a pilot. Verify the measured event order, multi-root behavior and stop status on each update. Test CLI support separately. | Revalidate tool names, errors and final-response shape on supported builds. The product transition creates an additional migration cost. |

## Synthetic test inputs

These are reduced field projections for design review, without private logs or file bodies. They are not validated wire payloads. Each example is an independent scenario.

```json
{"hook_event_name":"afterFileEdit","conversation_id":"demo","generation_id":"turn-1","workspace_roots":["/demo"],"file_path":"/demo/report.md"}
```

```json
{"hook_event_name":"AfterTool","session_id":"demo","cwd":"/demo","tool_name":"write_file","tool_input":{"file_path":"/demo/report.md"},"tool_response":{}}
```

| Follow-up condition for either scenario | Expected capture |
|---|---|
| Successful completion, untracked nonempty report under 20 MiB, named in final reply | One local item in the demo project, one version |
| Same event redelivered or same path also seen in final reply | No duplicate item or version |
| Later completed turn changes the report bytes | One additional version of that item |
| Tracked README, excluded directory, oversized file, missing source or failed operation | Skip with the specific reason, no new item |
| Project attribution is ambiguous | Do not attach the file to an unrelated project |

## Reopening the decision

Ask for a concrete example of a missed result, the host build and surface, and a volunteer able to run a synthetic test. Compare actual misses and successful recoveries before picking a candidate. For Gemini CLI, first confirm whether the reported workflow still uses that CLI. A successor needs its own evaluation.

If one is selected, use [#17](https://github.com/aquahitt/artikeep/issues/17) to track a reversible install and uninstall that preserve existing hooks, capture and replay of the cases above, gallery source filtering, and doctor checks for registration and last save. Verify with synthetic data on the named build before claiming support. No candidate was selected in #52.
