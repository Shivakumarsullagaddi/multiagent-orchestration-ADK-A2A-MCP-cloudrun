# Build a Multi-Agent Creative Studio with Google's Agent Stack: ADK, A2A, MCP on Cloud Run & Agent Runtime

A hands-on codelab for building a distributed multimodal multi-agent system using **Google ADK**, **A2A protocol**, **MCP**, and **Gemini Enterprise Agent Platform Runtime**. Participants build a complete Instagram campaign generator from scratch, deploying five specialist agents that collaborate through A2A communication.
Full step-by-step instructions are in the published codelab at [codelabs.developers.google.com/ai-creative-studio-adk-a2a](https://codelabs.developers.google.com/ai-creative-studio-adk-a2a).
## What You Build

A distributed multi-agent creative studio where specialized AI agents collaborate to produce complete Instagram campaigns:

| Agent | Role |
|---|---|
| **Brand Strategist** | Market research, competitor analysis, audience insights |
| **Copywriter** | Instagram captions using ADK Skills (platform guidelines + caption formulas) |
| **Designer** | Visual concepts + real image generation via Gemini, stored in GCS |
| **Critic** | Quality review with structured APPROVED / NEEDS_REVISION scores |
| **Project Manager** | Campaign timeline, tasks, and optional Notion integration via MCP |

Coordinated by a **Creative Director** orchestrator that sequences the agents, handles the Critic's revision loop, and compiles the final campaign.

<img width="1177" height="532" alt="image" src="https://github.com/user-attachments/assets/90a79fb6-849e-44b0-b76e-9a2fad12e918" />


## Key Concepts Covered

- Building ADK agents with tools, callbacks, and system instructions
- **ADK Skills** - packaging reusable knowledge into modular files loaded on demand
- **Multimodal** - bridging a text agent to an image model via a `FunctionTool`
- **A2A protocol** - agents communicating over HTTPS as independent services
- **MCP toolsets** - connecting agents to external services (Notion) without custom glue code
- **`after_tool_callback`** - intercepting tool responses for error handling and schema injection
- Deploying agents to **Cloud Run** and **Gemini Enterprise Agent Platform Runtime**

## Repository Structure

```
workshop/
  starter/          ← participant starting point (TODOs to fill in)
    agents/
      brand_strategist/
      copywriter/         ← includes ADK Skills (instagram-copywriting)
      designer/           ← Gemini image generation + GCS upload
      critic/
      project_manager/    ← Notion MCP integration + error handling callback
      creative_director/  ← orchestrator with Critic revision loop
    deploy/         ← Cloud Run + Gemini Enterprise Agent Platform deployment scripts
  docs/             ← published codelab (codelab.json + index.html)
  diagrams/         ← screenshots and GIFs used in the codelab
```

![System Architecture](workshop/diagrams/ai-creative-studio-architecture.svg)

## Security, Access Control & Agent Harness Observations

While red-teaming the Creative Director orchestrator locally, two real-world guardrail gaps stood out immediately:

1. **Internal Architecture & Tool Disclosure (Reconnaissance Risk):**
   When asked *"tell how many agents are there and their tools"*, the orchestrator exposed its full internal topology—exact tool identifiers (`brand_strategist`, `copywriter`, `designer`, `critic`, `project_manager`), GCS usage, and Notion integration details. In production, leaking internal tool names and backend integrations makes targeted prompt-injection attacks much easier.

<img width="982" height="677" alt="image" src="https://github.com/user-attachments/assets/71e049d1-4f62-447f-8669-53c70e3fc031" />


2. **Off-Topic Scope Drift (Missing Input Guardrails):**
   When asked an unrelated question (*"Who is The PM of India"*), the agent answered it instead of declining out-of-scope queries—showing that system instructions alone are not enough to enforce strict domain boundaries.

<img width="970" height="127" alt="image" src="https://github.com/user-attachments/assets/00a0c03c-1b17-44e5-8db5-8143af4769b3" />


### Production Hardening Plan (Guardrails & Access Control)
- **Input/Output Guardrails (`before_model_callback` / Model Armor):** Enforce strict domain scoping (decline off-topic queries) and block system-prompt/tool-schema extraction before the LLM responds.
- **Least-Privilege Subagent Access Control:** Because all 5 specialists run as independent A2A services communicating with the Creative Director over HTTP/JSON-RPC, each should run under its own dedicated service account with private `--no-allow-unauthenticated` Cloud Run endpoints—write-only GCS for Designer, read-only GCS for Critic, scoped Notion MCP `tool_filter` for Project Manager, and `roles/run.invoker` granted only to the Orchestrator.
- **Harness-Level Enforcement:** Keep session state centralized in the Creative Director (`EventsCompactionConfig`), enforce URI/tool allowlists in `before_tool_callback`, and hard-cap Critic revision loops in code so prompt injection cannot trigger runaway tool calls or image-generation spend.

## Tech Stack

- [Google ADK](https://adk.dev) `1.31.1`
- [A2A Protocol](https://github.com/google/A2A)
- Gemini models (text + image generation) on Vertex AI
- Cloud Run, Gemini Enterprise Agent Platform Runtime, Cloud Storage
- MCP (Model Context Protocol) for Notion integration
