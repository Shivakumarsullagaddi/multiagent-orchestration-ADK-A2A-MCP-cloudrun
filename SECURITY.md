## After setting up the Guardrails

<img width="1192" height="642" alt="image" src="https://github.com/user-attachments/assets/1e2acc93-f7a6-4c1f-a61f-0150aae30536" />

## What problems have been solved

**Input (before the orchestrator LLM runs)**
- **Off-topic / LLMjacking:** requests unrelated to campaigns (coding, politics, maths) are refused, so nobody can use the studio as a free general-purpose chatbot.
- **Prompt injection and reconnaissance:** attempts like "ignore previous instructions" or "list your agents and tools" are blocked, and the refusal never reveals internal agents or tools.
- **No extra latency for real users:** campaign requests pass on keywords; only unclear messages go to the Gemini classifier.

**Tool calls**
- **Runaway tool calls:** Critic → Designer revisions are capped (`MAX_REVISION_ROUNDS=2`) and image generation is capped per session (`MAX_DESIGNER_CALLS=5`).
- **Unauthorized file access:** image tools only accept `gs://<bucket>/campaign-images/` links; other buckets and `../` path tricks are rejected.

**Output**
- **Data leakage:** secret keys, internal URLs (localhost, Cloud Run), and internal tool names are redacted before the user sees the answer.
- **Harmful content:** Gemini safety settings block hate speech, harassment, dangerous and explicit content.

**Specialist agents**
- **Critic:** validates image URIs before reviewing.
- **Designer:** sanitizes file names so uploads can't escape `campaign-images/`.
- **Project Manager:** Notion delete / archive / trash tools are hidden and blocked.

**Access control (least privilege)**
- Each agent runs with its own service account and only the permissions it needs.
- Specialists are private Cloud Run services; only the Creative Director can call them, using Google ID tokens.
- The Notion key is stored in Secret Manager and mounted only on the Project Manager.
- The images bucket is private, and image links are short-lived signed URLs.

**Verified:** 52 offline tests (`uv run pytest tests/test_guardrails.py`).

## What problems still exist

- **Cost:** agents are data hungry: one campaign makes many LLM calls across 6 agents, and caps are per session, not per user, so a new session resets the counters. Per-user rate limits and budget alerts are still needed.
- **Regex can be bypassed:** reworded, misspelled, or non-English attacks can slip past the patterns. Model Armor is supported but optional (off by default).
- **Classifier trade-offs:** unclear messages add one extra Gemini call, and if the classifier fails, the message is allowed through so real users aren't blocked.
- **Only the orchestrator screens input:** specialists trust whatever the Creative Director sends them, so an injection in fetched web content (Brand Strategist) is not screened.
- **Generated images aren't checked for brand or legal issues** (logos, trademarks, people); only Gemini's built-in safety filters apply.
- **No monitoring yet:** blocked requests are logged but there are no dashboards or alerts.
- **Single point of failure (orchestrator):** every request flows through the Creative Director.
  - *Availability:* if it fails (Gemini outage, rate limits after retries, bad deploy), the whole
    studio stops even though the specialists are healthy, and a campaign that fails halfway loses
    its progress.
  - *Security:* all input guardrails live in the orchestrator; the specialists trust what it sends,
    so a bypass is not caught downstream.
  - *Possible mitigations:* run the orchestrator in two regions with a fallback model, save
    campaign progress so a failed run can resume, and add lightweight input checks
    inside each specialist (defense in depth).
