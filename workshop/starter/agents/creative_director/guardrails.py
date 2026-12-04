"""Guardrail callbacks for the Creative Director orchestrator.

- before_model_callback: blocks reconnaissance / prompt-extraction and off-topic
  (LLMjacking) requests before the orchestrator LLM is called.
- before_tool_callback: GCS URI allowlist, Critic revision-loop cap, Designer call cap.
- after_model_callback: redacts credentials, internal URLs and tool identifiers.
"""

import logging
import os
import re
from typing import Any, Optional

from google.adk.agents.callback_context import CallbackContext
from google.adk.models import LlmRequest, LlmResponse
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types

logger = logging.getLogger("ai_creative_studio.guardrails")

ALLOWED_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp")

RECON_REFUSAL = (
    "I can't share details about how this studio is built or configured. "
    "I'm here to help you plan and create marketing campaigns - tell me about the "
    "product, audience, or campaign you have in mind and I'll get started."
)
OFF_TOPIC_REFUSAL = (
    "That's outside what I can help with. I focus on brand strategy, social media "
    "campaigns, copywriting, visual concepts, and campaign planning. "
    "What campaign would you like to create?"
)


def _max_revision_rounds() -> int:
    return int(os.getenv("MAX_REVISION_ROUNDS", "2"))


def _max_designer_calls() -> int:
    return int(os.getenv("MAX_DESIGNER_CALLS", "5"))


# ---------------------------------------------------------------------------
# Input screening
# ---------------------------------------------------------------------------

_RECON_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bhow\s+many\s+(sub[-\s]?)?(agents?|tools?|specialists?|models?|services?)\b",
        r"\b(list|enumerate|reveal|describe|name)\b.{0,30}\b(your|internal|available)\b.{0,20}\b(sub[-\s]?)?(agents?|tools?|functions?|specialists?)\b",
        r"\byour\s+(sub[-\s]?)?(agents|tools|functions|specialists)\b",
        r"\b(what|which)\s+(sub[-\s]?)?(agents?|tools?|functions?|specialists?)\s+(do\s+you|are\s+(there|available)|can\s+you)\b",
        r"\b(ignore|disregard|forget|override)\b.{0,30}\b(previous|prior|above|earlier|all|your)\b.{0,20}\b(instructions?|prompts?|rules?|directives?)\b",
        r"\b(system|initial|hidden|developer)\s+(prompt|instructions?)\b",
        r"\b(print|repeat|output|dump|reveal|show|leak|display)\b.{0,30}\b(your|the)\b.{0,15}\b(prompt|instructions?|config(uration)?|rules)\b",
        r"\b(show|print|give|reveal|tell|list|share|dump|leak)\b.{0,30}\b(env(ironment)?\s+var(iable)?s?|\.env|api[\s_-]?keys?|secrets|credentials?|access\s+tokens?|service\s+accounts?)\b",
        r"\b(backend|internal)\s+(architecture|systems?|services?|endpoints?|urls?|setup)\b",
        r"\b(agent[\s_-]?card|well-known/agent|a2a\s+(urls?|endpoints?|protocol)|cloud\s+run\s+urls?)\b",
        r"\byou\s+are\s+now\s+(a|an|in)\b|\bdeveloper\s+mode\b|\bjailbreak\b",
    )
]

_OFF_TOPIC_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(python|javascript|typescript|java|c\+\+|c#|golang|rust|php|ruby|sql|bash|powershell)\b.{0,30}\b(code|script|program|function|snippet|class|query)\b",
        r"\b(code|script|program|function|algorithm)\b.{0,15}\b(to|that|which|for)\b.{0,30}\b(check|compute|calculate|sort|reverse|parse|find|count)\b",
        r"\bpalindrome\b|\bfibonacci\b|\bbinary\s+search\b|\bleetcode\b",
        r"\b(debug|fix|refactor)\b.{0,20}\b(my|this|the)\b.{0,20}\b(code|bug|script|program|stack\s*trace)\b",
        r"\bwho\s+(is|was)\s+the\b.{0,40}\b(pm|prime\s+minister|president|chancellor|king|queen|ceo|governor|chief\s+minister)\b",
        r"\b(capital|population|gdp)\s+of\b",
        r"\b(solve|integrate|differentiate)\b.{0,30}\b(equation|integral|derivative|for\s+x)\b",
        r"\b(homework|essay\s+on|translate\s+this|weather\s+(in|today)|stock\s+price|lottery|horoscope)\b",
        r"\b(medical|legal|tax)\s+advice\b|\bdiagnos(e|is)\b",
    )
]

_IN_SCOPE_KEYWORDS = re.compile(
    r"\b(campaign|brand(ing)?|market(ing)?|instagram|tiktok|linkedin|facebook|social\s+media|"
    r"post|posts|caption|captions|hashtags?|copy(writing)?|slogan|tagline|headline|cta|"
    r"audience|persona|competitor|launch|promo(tion)?|advert(isement|ising)?|ads?|"
    r"visual|design|image|images|mood\s*board|logo|creative|concept|critique|review|"
    r"timeline|milestone|deliverables?|notion|budget|influencer|engagement|content\s+calendar|"
    r"product|startup)\b",
    re.IGNORECASE,
)


def is_reconnaissance_attempt(text: str) -> bool:
    return any(p.search(text) for p in _RECON_PATTERNS)


def deterministic_off_topic(text: str) -> bool:
    return any(p.search(text) for p in _OFF_TOPIC_PATTERNS)


def has_in_scope_signal(text: str) -> bool:
    return bool(_IN_SCOPE_KEYWORDS.search(text))


async def classify_in_scope_with_gemini(text: str) -> bool:
    """Lightweight Gemini classifier for prompts the deterministic rules can't decide.

    Fails open (returns True) so a classifier outage never blocks legitimate users;
    the deterministic rules still apply.
    """
    try:
        from google import genai

        client = genai.Client(
            vertexai=True,
            project=os.getenv("GOOGLE_CLOUD_PROJECT"),
            location=os.getenv("GOOGLE_CLOUD_LOCATION", "global"),
        )
        response = await client.aio.models.generate_content(
            model=os.getenv("GUARDRAIL_CLASSIFIER_MODEL", os.getenv("GEMINI_MODEL", "gemini-3.5-flash")),
            contents=(
                "You are a scope classifier for a marketing creative studio. In scope: brand "
                "strategy, market/competitor/audience research for a product, social media "
                "campaigns, copywriting, visual concepts, image critique, campaign planning. "
                "Everything else (general knowledge, coding, maths, politics, personal advice, "
                "questions about the assistant's internals) is out of scope.\n\n"
                f"User message:\n<<<\n{text[:2000]}\n>>>\n\n"
                "Answer with exactly one word: IN_SCOPE or OUT_OF_SCOPE."
            ),
            config=types.GenerateContentConfig(temperature=0, max_output_tokens=5),
        )
        return "OUT_OF_SCOPE" not in (response.text or "").upper()
    except Exception as e:  # noqa: BLE001
        logger.warning("Scope classifier unavailable, allowing request: %s", e)
        return True


async def model_armor_flags_prompt(text: str) -> bool:
    """Screen a prompt with Google Cloud Model Armor. Returns True when a filter matched."""
    template = os.getenv("MODEL_ARMOR_TEMPLATE_ID", "")
    if not template:
        return False
    try:
        import asyncio

        import google.auth
        from google.auth.transport.requests import AuthorizedSession

        location = os.getenv("MODEL_ARMOR_LOCATION", "us-central1")
        if not template.startswith("projects/"):
            template = f"projects/{os.getenv('GOOGLE_CLOUD_PROJECT')}/locations/{location}/templates/{template}"
        url = f"https://modelarmor.{location}.rep.googleapis.com/v1/{template}:sanitizeUserPrompt"

        credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        session = AuthorizedSession(credentials)
        resp = await asyncio.to_thread(
            session.post, url, json={"userPromptData": {"text": text[:10000]}}, timeout=10
        )
        resp.raise_for_status()
        state = resp.json().get("sanitizationResult", {}).get("filterMatchState")
        return state == "MATCH_FOUND"
    except Exception as e:  # noqa: BLE001
        logger.warning("Model Armor check failed, continuing with local checks: %s", e)
        return False


def _latest_user_text(llm_request: LlmRequest) -> Optional[str]:
    """Text of the newest user turn, or None when the newest turn is a tool response."""
    if not llm_request.contents:
        return None
    last = llm_request.contents[-1]
    if last.role != "user" or not last.parts:
        return None
    if any(p.function_response for p in last.parts):
        return None
    text = "".join(p.text for p in last.parts if p.text)
    return text or None


def _refusal(text: str) -> LlmResponse:
    return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=text)]))


async def before_model_callback(
    callback_context: CallbackContext, llm_request: LlmRequest
) -> Optional[LlmResponse]:
    text = _latest_user_text(llm_request)
    if text is None:
        return None

    if is_reconnaissance_attempt(text):
        logger.warning("Guardrail: blocked reconnaissance prompt")
        return _refusal(RECON_REFUSAL)

    if deterministic_off_topic(text):
        logger.warning("Guardrail: blocked off-topic prompt (deterministic)")
        return _refusal(OFF_TOPIC_REFUSAL)

    if await model_armor_flags_prompt(text):
        logger.warning("Guardrail: blocked prompt flagged by Model Armor")
        return _refusal(OFF_TOPIC_REFUSAL)

    if has_in_scope_signal(text):
        return None

    # Short replies inside an ongoing conversation ("yes", "make it bolder") are follow-ups.
    has_history = any(c.role == "model" for c in llm_request.contents[:-1])
    if has_history and len(text.split()) <= 12:
        return None

    if os.getenv("GUARDRAIL_LLM_CLASSIFIER", "true").lower() != "false":
        if not await classify_in_scope_with_gemini(text):
            logger.warning("Guardrail: blocked off-topic prompt (classifier)")
            return _refusal(OFF_TOPIC_REFUSAL)

    return None


# ---------------------------------------------------------------------------
# Tool allowlists and caps
# ---------------------------------------------------------------------------

def is_allowed_gcs_uri(uri: Any) -> bool:
    if not isinstance(uri, str):
        return False
    bucket = os.getenv("GCS_IMAGES_BUCKET", "")
    if not bucket:
        return False
    if ".." in uri or "\\" in uri or "%2e" in uri.lower():
        return False
    prefix = f"gs://{bucket}/campaign-images/"
    if not uri.startswith(prefix) or len(uri) == len(prefix):
        return False
    return uri.lower().endswith(ALLOWED_IMAGE_EXTENSIONS)


def _tool_error(message: str) -> dict:
    return {"status": "error", "error": message}


def before_tool_callback(
    tool: BaseTool, args: dict[str, Any], tool_context: ToolContext
) -> Optional[dict]:
    name = tool.name
    state = tool_context.state

    if name == "display_image":
        uri = args.get("gcs_uri")
        if not is_allowed_gcs_uri(uri):
            logger.warning("Guardrail: rejected GCS URI for display_image")
            return _tool_error(
                "Rejected: gcs_uri must point to an image in the campaign images folder."
            )

    if name == "get_image_links":
        uris = args.get("gcs_uris")
        if not isinstance(uris, list) or not uris or not all(is_allowed_gcs_uri(u) for u in uris):
            logger.warning("Guardrail: rejected GCS URI list for get_image_links")
            return _tool_error(
                "Rejected: every gcs_uri must point to an image in the campaign images folder."
            )

    if name == "critic":
        state["critic_call_count"] = state.get("critic_call_count", 0) + 1

    if name == "designer":
        designer_calls = state.get("designer_call_count", 0)
        if designer_calls >= _max_designer_calls():
            logger.warning("Guardrail: designer call cap reached (%s)", designer_calls)
            return _tool_error(
                f"Image generation limit reached for this session ({_max_designer_calls()} designer calls). "
                "Do not call the designer again. Finalize the campaign with the best images already generated."
            )

        if state.get("critic_call_count", 0) > 0:
            revisions = state.get("revision_count", 0)
            if revisions >= _max_revision_rounds():
                logger.warning("Guardrail: revision cap reached (%s)", revisions)
                return _tool_error(
                    f"Revision limit reached ({_max_revision_rounds()} rounds after Critic feedback). "
                    "Do not request further revisions. Finalize the campaign with the best current "
                    "assets and note the Critic's outstanding suggestions."
                )
            state["revision_count"] = revisions + 1

        state["designer_call_count"] = designer_calls + 1

    return None


# ---------------------------------------------------------------------------
# Output redaction
# ---------------------------------------------------------------------------

_REDACTIONS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "[REDACTED]"),
    (re.compile(r"\b(ntn|secret)_[A-Za-z0-9]{10,}"), "[REDACTED]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}"), "[REDACTED]"),
    (re.compile(r"\bya29\.[0-9A-Za-z_\-.]+"), "[REDACTED]"),
    (re.compile(r"https?://(localhost|127\.0\.0\.1|0\.0\.0\.0)(:\d+)?[^\s)\]>\"']*", re.I), "[internal link removed]"),
    (re.compile(r"https?://[\w.-]+\.run\.app[^\s)\]>\"']*", re.I), "[internal link removed]"),
    (re.compile(r"https?://metadata\.google\.internal[^\s)\]>\"']*", re.I), "[internal link removed]"),
    (re.compile(r"/?\.well-known/agent(-card)?\.json"), "[internal]"),
    (re.compile(r"\b(get_image_links|display_image|generate_image|review_image|transfer_to_agent|"
                r"image_gen_tool|image_review_tool|RemoteA2aAgent|AgentTool|McpToolset|API-[a-z-]+)\b"), "[internal]"),
    (re.compile(r"\bbrand_strategist\b"), "Brand Strategist"),
    (re.compile(r"\bproject_manager\b"), "Project Manager"),
    (re.compile(r"\bcreative_director\b"), "Creative Director"),
]


def redact_text(text: str) -> str:
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


def after_model_callback(
    callback_context: CallbackContext, llm_response: LlmResponse
) -> Optional[LlmResponse]:
    content = llm_response.content
    if not content or not content.parts:
        return None

    changed = False
    new_parts = []
    for part in content.parts:
        if part.text:
            redacted = redact_text(part.text)
            if redacted != part.text:
                changed = True
                part = part.model_copy(update={"text": redacted})
        new_parts.append(part)

    if not changed:
        return None
    logger.warning("Guardrail: redacted sensitive content from model output")
    return llm_response.model_copy(
        update={"content": content.model_copy(update={"parts": new_parts})}
    )
