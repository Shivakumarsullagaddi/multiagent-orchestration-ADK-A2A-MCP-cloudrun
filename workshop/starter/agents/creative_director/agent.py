import logging
import os

from dotenv import load_dotenv
from google.adk.agents import Agent
from google.adk.agents.remote_a2a_agent import RemoteA2aAgent
from google.adk.plugins.logging_plugin import LoggingPlugin
from google.adk.tools import FunctionTool
from google.adk.tools.agent_tool import AgentTool
try:
    from .retry import RETRY_CONFIG
    from .display_image_tool import display_image
    from .get_image_links_tool import get_image_links
    from .a2a_auth import build_a2a_httpx_client
    from .guardrails import after_model_callback, before_model_callback, before_tool_callback
except ImportError:
    from retry import RETRY_CONFIG
    from display_image_tool import display_image
    from get_image_links_tool import get_image_links
    from a2a_auth import build_a2a_httpx_client
    from guardrails import after_model_callback, before_model_callback, before_tool_callback

try:
    from .prompt import SYSTEM_INSTRUCTION_TEMPLATE
except ImportError:
    from prompt import SYSTEM_INSTRUCTION_TEMPLATE  # direct execution fallback

load_dotenv()

logger = logging.getLogger("ai_creative_studio.creative_director")
logger.setLevel(logging.INFO)


def create_creative_director():
    """
    Create the Creative Director orchestrator.
    Reads specialist URLs from environment variables at runtime.
    """
    # Read specialist URLs from environment
    copywriter_url = os.getenv("COPYWRITER_AGENT_URL")
    designer_url = os.getenv("DESIGNER_AGENT_URL")
    strategist_url = os.getenv("STRATEGIST_AGENT_URL")
    critic_url = os.getenv("CRITIC_AGENT_URL")
    pm_url = os.getenv("PM_AGENT_URL")

    available_agents_list = []
    agent_tools = [
        FunctionTool(func=display_image),
        FunctionTool(func=get_image_links),
    ]

    if strategist_url:
        available_agents_list.append(
            "- **brand_strategist**: Researches market trends, competitors, and audience insights"
        )
        strategist_agent = RemoteA2aAgent(
            name="brand_strategist",
            description="Brand strategist for market research and competitive insights",
            agent_card=f"{strategist_url}/.well-known/agent.json",
            httpx_client=build_a2a_httpx_client(strategist_url),
        )
        agent_tools.append(AgentTool(agent=strategist_agent))

    if copywriter_url:
        available_agents_list.append(
            "- **copywriter**: Writes Instagram captions, hooks, hashtags, and CTAs"
        )
        copywriter_agent = RemoteA2aAgent(
            name="copywriter",
            description="Instagram copywriter for engaging captions, hashtags, and CTAs",
            agent_card=f"{copywriter_url}/.well-known/agent.json",
            httpx_client=build_a2a_httpx_client(copywriter_url),
        )
        agent_tools.append(AgentTool(agent=copywriter_agent))

    if designer_url:
        available_agents_list.append(
            "- **designer**: Creates visual concepts and generates campaign images stored in GCS"
        )
        designer_agent = RemoteA2aAgent(
            name="designer",
            description="Visual designer for campaign concepts and AI-generated images",
            agent_card=f"{designer_url}/.well-known/agent.json",
            httpx_client=build_a2a_httpx_client(designer_url),
        )
        agent_tools.append(AgentTool(agent=designer_agent))

    if critic_url:
        available_agents_list.append(
            "- **critic**: Reviews captions and generated images with structured APPROVED / NEEDS_REVISION scores"
        )
        critic_agent = RemoteA2aAgent(
            name="critic",
            description="Quality critic for reviewing posts and visuals with structured scores",
            agent_card=f"{critic_url}/.well-known/agent.json",
            httpx_client=build_a2a_httpx_client(critic_url),
        )
        agent_tools.append(AgentTool(agent=critic_agent))

    if pm_url:
        available_agents_list.append(
            "- **project_manager**: Builds campaign timelines, deliverables, and optional Notion tracking"
        )
        pm_agent = RemoteA2aAgent(
            name="project_manager",
            description="Project manager for campaign timelines, deliverables, and Notion tracking",
            agent_card=f"{pm_url}/.well-known/agent.json",
            httpx_client=build_a2a_httpx_client(pm_url),
        )
        agent_tools.append(AgentTool(agent=pm_agent))

    available_agents_text = (
        "\n".join(available_agents_list)
        if available_agents_list
        else "No specialist agents configured. Set agent URLs in environment variables."
    )

    system_instruction = SYSTEM_INSTRUCTION_TEMPLATE.format(
        available_agents=available_agents_text
    )

    from google.genai import types

    safety_settings = [
        types.SafetySetting(
            category=types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
            threshold=types.HarmBlockThreshold.BLOCK_MEDIUM_AND_ABOVE,
        ),
        types.SafetySetting(
            category=types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT,
            threshold=types.HarmBlockThreshold.BLOCK_MEDIUM_AND_ABOVE,
        ),
        types.SafetySetting(
            category=types.HarmCategory.HARM_CATEGORY_HARASSMENT,
            threshold=types.HarmBlockThreshold.BLOCK_MEDIUM_AND_ABOVE,
        ),
        types.SafetySetting(
            category=types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT,
            threshold=types.HarmBlockThreshold.BLOCK_MEDIUM_AND_ABOVE,
        ),
    ]

    generation_config = types.GenerateContentConfig(
        max_output_tokens=20000,
        temperature=0.2,
        safety_settings=safety_settings,
        http_options=types.HttpOptions(
            retry_options=RETRY_CONFIG,
            timeout=120_000,  # 120 second timeout for model calls
        ),
    )

    model_name = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")

    agent = Agent(
        name="creative_director",
        model=model_name,
        description="Creative Director orchestrator that coordinates specialist agents",
        instruction=system_instruction,
        tools=agent_tools,
        generate_content_config=generation_config,
        before_model_callback=before_model_callback,
        before_tool_callback=before_tool_callback,
        after_model_callback=after_model_callback,
    )

    from google.adk.apps import App
    from google.adk.apps.app import EventsCompactionConfig
    from google.adk.apps.llm_event_summarizer import LlmEventSummarizer
    from google.adk.models import Gemini

    compaction_config = EventsCompactionConfig(
        summarizer=LlmEventSummarizer(llm=Gemini(model_id=model_name)),
        compaction_interval=3,
        overlap_size=1,
    )
    app = App(
        name="creative_director",
        root_agent=agent,
        events_compaction_config=compaction_config,
        plugins=[LoggingPlugin()],
    )
    return agent, app


root_agent, root_app = create_creative_director()