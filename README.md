# Brainstorming Agent

**[▶ Watch the two-minute demo](https://jandub-code.github.io/Brainstorming-Agent/)** · [Download MP4](https://raw.githubusercontent.com/JanDub-code/Brainstorming-Agent/main/docs/demo.mp4) · [Project report (PDF, Czech)](docs/report.pdf) · [Run locally](#run-locally) · [Experiment data](brainstorming-agent/pilot-cli)

[![Play the demo: The AI suggests. We decide.](docs/preview.jpg)](https://jandub-code.github.io/Brainstorming-Agent/)

**Who agreed to build reminders?** Nina asked for a simple app for students. By the end of one chat, a suggestion had become a core feature without anyone agreeing to it.

Brainstorming Agent keeps **decisions, suggestions and open questions** separate. Nina can switch from web to mobile without losing her budget or deadline. Before deciding how often to sync exam dates, she has a more important question to answer: will the school grant access to its calendar?

The [video](https://jandub-code.github.io/Brainstorming-Agent/) follows a fictional student through a scripted replay of the working prototype. It has English narration and captions, with the original Czech interface. The live application runs locally; the page hosts the demo only.

## How it works

The model proposes a change. The application checks evidence and dependencies before updating the plan. You can edit or reject suggestions, branch from an earlier point in the conversation, and export a PDF brief based on the saved state.

- **[Application and tests](brainstorming-agent/)** · Python, Streamlit and the Codex CLI.
- **[Conversation flow](brainstorming-agent/vizualizace/workflow.svg)** · Exploration and assumption checks in the same conversation, inspired by [grill-me](https://www.aihero.dev/skills-grill-me).
- **[Project report](docs/report.pdf)** · The report refers to an earlier Czech technical walkthrough. The final presentation is the two-minute English demo above.

## What we measured

Across three scripted scenarios, each plain chat made ten model calls, including three final summaries. The agent made seven: it built all three briefs from saved decisions without calling the model again.

| Setup | Conversation | Final summaries | Total |
| --- | ---: | ---: | ---: |
| [Plain chat · GPT-6 Astra](brainstorming-agent/pilot-cli/chat.json) | 7 | 3 | 10 |
| [Plain chat · Claude Opus 5.5](brainstorming-agent/pilot-cli/claude.json) | 7 | 3 | 10 |
| [Brainstorming Agent · GPT-6 Astra](brainstorming-agent/pilot-cli/agent.json) | 7 | 0 | 7 |

One completed run per scenario and setup. This compares model calls, **not** task completion time or user preference. See the [protocol and limitations](brainstorming-agent/pilot-cli/README.md) and the [earlier replay data](brainstorming-agent/pilot-codex).

## Run locally

Use Python 3.11 or later. Run the following from the repository root:

```sh
cd brainstorming-agent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt pytest
python -m pytest -q
python -m streamlit run app.py
```

On Windows use `python` and activate the environment with `.venv\Scripts\Activate.ps1`. Run Streamlit from the **brainstorming-agent** directory so it loads the project settings.

Open [localhost:8501](http://127.0.0.1:8501). The offline tests, **Laboratoř** and saved **Porovnání B a C** examples do not call a live model. Live conversation requires an authenticated Codex CLI in your PATH (`codex login status`). Messages and conversation state are sent to the model. Keep the server local.

---

**Jan Dub & René Mrákava** · Artificial Intelligence · Semester project, 2026
