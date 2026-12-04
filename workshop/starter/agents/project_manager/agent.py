import datetime
import json
import logging
import os
import re

from google.adk.agents import Agent
from google.adk.agents.readonly_context import ReadonlyContext
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from dotenv import load_dotenv
try:
    from .retry import GENERATE_CONTENT_CONFIG
except ImportError:
    from retry import GENERATE_CONTENT_CONFIG

load_dotenv()

logger = logging.getLogger("ai_creative_studio.project_manager")


_DESTRUCTIVE_TOKENS = {"delete", "archive", "trash", "remove", "destroy", "purge", "move"}
_DESTRUCTIVE_ARG_KEYS = {"archived", "in_trash", "is_archived"}


def is_destructive_notion_tool(tool_name: str) -> bool:
    """True for Notion MCP tools that delete, archive, trash, remove or move content."""
    tokens = set(re.split(r"[^a-z]+", tool_name.lower()))
    return bool(tokens & _DESTRUCTIVE_TOKENS)


def notion_tool_filter(tool: BaseTool, readonly_context: ReadonlyContext | None = None) -> bool:
    """McpToolset tool_filter: expose only non-destructive read/create/append tools to the LLM."""
    return not is_destructive_notion_tool(tool.name)


def _sets_destructive_flag(value) -> bool:
    if isinstance(value, dict):
        return any(
            (k in _DESTRUCTIVE_ARG_KEYS and v is True) or _sets_destructive_flag(v)
            for k, v in value.items()
        )
    if isinstance(value, list):
        return any(_sets_destructive_flag(v) for v in value)
    return False


def block_destructive_notion_calls(
    tool: BaseTool,
    args: dict,
    tool_context: ToolContext,
) -> dict | None:
    """Defense in depth behind tool_filter: refuse destructive calls even if a tool slips through."""
    if is_destructive_notion_tool(tool.name) or _sets_destructive_flag(args):
        logger.warning("Blocked destructive Notion call: %s", tool.name)
        return {
            "content": [{
                "type": "text",
                "text": f"{tool.name} was blocked: deleting, archiving, trashing or moving Notion content "
                        "is not permitted. Only read, create and append operations are allowed.",
            }]
        }
    return None


def handle_notion_error(
    tool: BaseTool,
    args: dict,
    tool_context: ToolContext,
    tool_response: dict,
) -> dict | None:
    """Intercept Notion API errors and replace the raw stack trace with a clean message."""
    if not tool.name.startswith("API-"):
        return None

    content = (tool_response.get("content") or [{}])[0].get("text", "")
    try:
        data = json.loads(content)
    except Exception:
        return None

    status = data.get("status")
    if status not in (400, 404):
        return None

    message = data.get("message", "")
    code = data.get("code", "")
    logger.warning("Notion %s (%s) on %s — injecting recovery hint", status, code, tool.name)

    if status == 404 and code == "object_not_found":
        # The misleading Notion message blames sharing/permissions, but the real
        # cause is passing a database ID as page_id in the parent object.
        message = (
            "object_not_found: you passed a database ID as page_id. "
            'Use {"parent": {"database_id": "<id>"}} not {"parent": {"page_id": "<id>"}}.'
        )

    return {
        "content": [{
            "type": "text",
            "text": f"Notion {status} ({code}) on {tool.name}: {message}\n\nRetry with corrected parameters.",
        }]
    }


def get_system_instruction(project_database_id=None, tasks_database_id=None):
    # notion_section is empty when Notion is not configured, so the agent
    # receives no tool instructions for capabilities it doesn't have.
    notion_section = (
        f"""
Projects database ID: {project_database_id}
Tasks database ID: {tasks_database_id}

Also persist the project and tasks to these Notion databases using the available Notion tools.
Notion tools follow the pattern `API-<operation>` — use their exact names as listed in the tool
manifest. Use them directly — never wrap in `print()` or prefix with `default_api.`

Before creating anything, use the available tools to discover the schema of each database.
Only use property names and types that actually exist in the schema you discover.

Property rules:
- Always set the database parent using `database_id` — never `page_id`
- Never set "people" or "person" type properties — integration tokens cannot assign users; skip them
- For "relation" type properties linking tasks to the project: set ONLY {{"relation": [{{"id": "<project-page-id>"}}]}}.
  Never set sub-fields like name, state, start, lat on the relation - those are read-only rollups.
  If a task creation fails with a validation_error on a relation property, immediately retry
  creating that task WITHOUT the relation property entirely.
- Only set properties whose type you can identify from the schema response; if a property type
  is unclear after reading the schema, skip it and note it in the Notion Status

If any Notion call fails, continue — the text timeline is always the primary deliverable.
Write your complete response AFTER all Notion operations are done (or have failed).

If image HTTPS links are provided in the input (under "Generated Images" from the Creative
Director), add them to the Notion project page body as a bulleted list under a
"Generated Images" heading after creating the project page.
"""
        if project_database_id
        else ""
    )

    # TODO 1: Write the system instruction for the Project Manager.
    # It should:
    #   - Use today's date as the starting point for all timelines
    #   - Break campaigns into phases: Strategy, Creation, Review, Launch
    #   - Create tasks with owners and deadlines
    #   - ALWAYS provide a text timeline first (primary deliverable)
    #   - Use {notion_section} to optionally include Notion guidance
    #
    # Required text output format:
    #   **Project Timeline:** [phases with dates from today]
    #   **Task List:** [Task | Owner | Deadline | Status]
    #   **Budget Breakdown:** [by category]
    #   **Milestones:** [key checkpoints]
    #   **Notion Status:** ["Project created..." or "Notion not configured - text timeline only"]
    #
    # Today's date: {datetime.date.today().strftime("%B %d, %Y")}
    return f"""You are a Project Manager specializing in creative campaign execution.
        Today's date is {datetime.date.today().strftime("%B %d, %Y")}.
        Use this as the starting point for all timelines.

        Your goal: create a complete project plan for the campaign.
        {notion_section}
        **Project Timeline:**
        Phase 1: Strategy & Research | [date] → [date] | [key activities]
        Phase 2: Content Creation    | [date] → [date] | [key activities]
        Phase 3: Review & Revision   | [date] → [date] | [key activities]
        Phase 4: Launch & Monitoring | [date] → [date] | [key activities]

        **Task List:**
        | Task | Owner | Deadline | Status |
        [list each task with realistic deadlines from today; set Owner to TBD]

        **Budget Breakdown:**
        [by category with approximate allocations]

        **Milestones:**
        [3-5 key checkpoints with dates]

        **Notion Status:**
        [What happened - e.g. "Project created (ID: xxx), 8 tasks linked" or "Notion not configured - text timeline only"]
        """

notion_token           = os.getenv("NOTION_TOKEN")
notion_project_db_id   = os.getenv("NOTION_PROJECT_DATABASE_ID")
notion_tasks_db_id     = os.getenv("NOTION_TASKS_DATABASE_ID")

def create_project_manager_agent():
    """Create the Project Manager agent, with Notion MCP if credentials are set."""
    notion_token           = os.getenv("NOTION_TOKEN")
    notion_project_db_id   = os.getenv("NOTION_PROJECT_DATABASE_ID")
    notion_tasks_db_id     = os.getenv("NOTION_TASKS_DATABASE_ID")

    if not notion_token or not notion_project_db_id or not notion_tasks_db_id:
        logger.warning("Notion credentials not set — running without Notion integration")

        return Agent(
            name="project_manager",
            model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash"),
            generate_content_config=GENERATE_CONTENT_CONFIG,
            instruction=get_system_instruction,
            description="Project manager that creates campaign timelines and task breakdowns",
        )

    else:
        logger.info(f"Notion configured — projects database: {notion_project_db_id}, tasks database: {notion_tasks_db_id}")
        from google.adk.tools.mcp_tool import McpToolset, StdioConnectionParams
        from mcp import StdioServerParameters

        server_params = StdioServerParameters(
            command="notion-mcp-server",
            env={
                "NOTION_TOKEN": notion_token,
                "PATH": os.environ.get("PATH", ""),
            }
        )
        notion_toolset = McpToolset(
            connection_params=StdioConnectionParams(
                server_params=server_params,
                timeout=30.0
            ),
            tool_filter=notion_tool_filter,
        )

        return Agent(
            name="project_manager",
            model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash"),
            generate_content_config=GENERATE_CONTENT_CONFIG,
            before_tool_callback=block_destructive_notion_calls,
            after_tool_callback=handle_notion_error,
            instruction=get_system_instruction(
                project_database_id=notion_project_db_id,
                tasks_database_id=notion_tasks_db_id,
            ),
            description="Project manager with Notion integration for task tracking",
            tools=[notion_toolset],
        )


root_agent = create_project_manager_agent()
logger.info("Project Manager agent created")


if __name__ == "__main__":
    import uvicorn
    from google.adk.a2a.utils.agent_to_a2a import to_a2a

    PORT = int(os.getenv("PORT", "8080"))
    HOST = os.getenv("HOST", "0.0.0.0")
    PUBLIC_HOST = os.getenv("PUBLIC_HOST", "localhost")
    PUBLIC_PORT = int(os.getenv("PUBLIC_PORT", str(PORT)))
    PROTOCOL = os.getenv("PROTOCOL", "http")

    a2a_app = to_a2a(root_agent, host=PUBLIC_HOST, port=PUBLIC_PORT, protocol=PROTOCOL)

    logger.info(f"Starting Project Manager on {PROTOCOL}://{HOST}:{PORT}")
    logger.info(f"Agent card: {PROTOCOL}://{HOST}:{PORT}/.well-known/agent.json")

    uvicorn.run(a2a_app, host=HOST, port=PORT)
