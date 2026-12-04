# AI Creative Studio: Workshop

## Build a Multi-Agent Creative Studio with Google's Agent Stack: ADK, A2A, MCP on Cloud Run & Agent Runtime

This directory contains all the materials for the hands-on workshop codelab.

### Directory Structure

```
workshop/
├── diagrams/               # Screenshots and GIFs used in the codelab
├── starter/                # Starter code given to participants
│   ├── agents/             # Agent stubs with TODO comments
│   └── deploy/             # Deployment scripts
└── docs/                   # Published codelab (codelab.json + index.html)
```

### What Participants Build

A distributed multimodal multi-agent system for Instagram campaign generation:

| Agent | Platform | Role |
|---|---|---|
| Brand Strategist | Cloud Run | Market research with Google Search |
| Copywriter | Cloud Run | Instagram captions using ADK Skills |
| Designer | Cloud Run | Visual concepts + real image generation via Gemini |
| Critic | Cloud Run | Quality review and structured feedback |
| Project Manager | Cloud Run | Timeline, tasks, and Notion sync via MCP |
| Creative Director | Gemini Enterprise Agent Platform Runtime | Orchestrator that routes tasks via A2A |

### Workshop Details

| | |
|---|---|
| **Duration** | ~2.5 hours |
| **Level** | Intermediate |
| **Environment** | GCP Cloud Shell |
| **Topics** | Google ADK, ADK Skills, A2A Protocol, MCP, Multimodal, Cloud Run, Gemini Enterprise Agent Platform Runtime |

### Prerequisites for Participants

- Google Cloud project with billing enabled
- Owner or Editor IAM role
- (Optional) Notion account for MCP integration

### Starter Code

The `starter/` directory contains the code participants start from:

- Agent files have numbered `# TODO` comments guiding participants through each implementation step
- Deploy scripts are fully functional; participants only implement agent logic
- Pre-written infrastructure includes retry config, error handling callbacks, and MCP toolset setup

### Production Guardrails & Least-Privilege Deployment

- `starter/agents/creative_director/guardrails.py` screens prompts (blocks reconnaissance and off-topic/LLMjacking requests), allowlists GCS URIs, caps Critic revision rounds (`MAX_REVISION_ROUNDS`, default 2) and Designer calls (`MAX_DESIGNER_CALLS`, default 5), and redacts secrets and internal URLs from output. Set `MODEL_ARMOR_TEMPLATE_ID` to also screen prompts with Model Armor.
- Specialists deploy **private** (`--no-allow-unauthenticated`), each with its own service account. Only `creative-director-sa` holds `roles/run.invoker` on them, and the orchestrator sends Google ID tokens (`creative_director/a2a_auth.py`). The Notion key (`notion-api-key` secret) is mounted only on `project-manager`.
- Deployment order from `starter/`:
  1. `bash deploy/setup_least_privilege_iam.sh` (Cloud Shell, or Git Bash on Windows with `MSYS_NO_PATHCONV=1`)
  2. `uv run python deploy/deploy_all_specialists.py`
  3. `bash deploy/setup_least_privilege_iam.sh` again, which binds the Notion secrets and private services created in step 2
  4. `uv run python deploy/deploy_orchestrator.py` (runs as `creative-director-sa`)
- To call the private specialists from local `adk web`, run the IAM script with `LOCAL_DEV_USER=<your email>` and set `A2A_INVOKER_SERVICE_ACCOUNT=creative-director-sa@<project>.iam.gserviceaccount.com` in `.env`.
- Run guardrail tests offline with `uv run pytest tests/test_guardrails.py` from `starter/`.

### Published Codelab

The official codelab is published at [codelabs.developers.google.com/ai-creative-studio-adk-a2a](https://codelabs.developers.google.com/ai-creative-studio-adk-a2a).

The `docs/` directory is the GitHub Pages source. Commit changes there to publish updates.
