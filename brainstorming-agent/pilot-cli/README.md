# Three scripted conversations

On 13 December 2026 we ran the same three scenarios with a plain GPT chat, a plain Claude chat, and Brainstorming Agent. These were scripted CLI runs, not evaluations of the providers’ web interfaces.

[Protocol and prompts (Czech)](protokol.md) · [GPT chat](chat.json) · [Claude chat](claude.json) · [Agent](agent.json)

| Scenario | GPT-6 Astra | Claude Opus 5.5 | Agent with GPT-6 Astra |
| --- | ---: | ---: | ---: |
| Student app: pick the first option after “I don’t know” | 4 | 4 | 3 |
| Book loans: change Python to TypeScript | 3 | 3 | 2 |
| Weekend project: distinguish “not yet” from a request to stop | 3 | 3 | 2 |
| **Total model calls** | **10** | **10** | **7** |

Count one call per completed chat turn and the length of each turn’s `calls` array for the agent. The seven conversational inputs were the same. For the last turn of each conversation the chat received a request for a summary, while the app handled `/staci` locally. In the GPT log, `/staci` represents the actual request stored in `stop_message`.

- **What the film shows.** In scenario 1, Claude’s “Možné jádro (MVP)” became “Jádro (MVP)” in the final summary. Reminders were still on the list. This is one specific example; in the other two scenarios the chat explicitly distinguished suggestions from decisions.
- **One failed check.** The agent passed 34 of 35 automatic checks. A text check flagged the word “Python” in a decision to use TypeScript *instead of* Python. The recorded state links the superseded and replacement decisions.
- **Scope.** Each setup completed each scenario once. The totals exclude [three incomplete GPT attempts](prerusene.json) and an abandoned run with a different Claude model. This small comparison does not establish a quality or speed advantage.

The public Claude transcript preserves the scripted messages, answers, model names and call counts. Local paths, account and session metadata, raw CLI initialization and diagnostic output are omitted. The earlier [November records](../pilot-codex) are separate from these results and support offline replay in the app.
