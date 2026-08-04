from __future__ import annotations

import json
from copy import deepcopy
from typing import Any

from openai import AsyncOpenAI

from app.config import Settings
from app.services.decisioning import AGENT_INSTRUCTIONS
from app.services.mcp_client import MCPToolClient


TERMINAL_TOOLS = {"record_ai_decision", "create_human_review"}
EVALUATION_TOOLS = {
    "get_transaction_context",
    "record_ai_decision",
    "create_human_review",
}
SERVER_MANAGED_ARGUMENTS = {"model_name", "mcp_tool_calls"}


class LLMConfigurationError(RuntimeError):
    pass


class PaymentDecisionAgent:
    """A real LLM agent that discovers and invokes tools through MCP."""

    def __init__(self, mcp_client: MCPToolClient, settings: Settings):
        self.mcp_client = mcp_client
        self.settings = settings

    def _require_credentials(self) -> None:
        if not self.settings.llm_is_configured():
            raise LLMConfigurationError(
                "LLM_API_KEY is not configured. Open the project's .env file, "
                "replace PASTE_YOUR_API_KEY_HERE, and restart Docker Compose."
            )

    @staticmethod
    def _response_tool(tool: dict[str, Any]) -> dict[str, Any]:
        schema = deepcopy(tool.get("input_schema") or {"type": "object"})
        properties = schema.setdefault("properties", {})
        required = list(schema.get("required") or [])

        # The application injects these audit fields; the model should not generate them.
        for field in SERVER_MANAGED_ARGUMENTS:
            properties.pop(field, None)
            if field in required:
                required.remove(field)
        schema["required"] = required

        return {
            "type": "function",
            "name": tool["name"],
            "description": tool.get("description") or "",
            "parameters": schema,
            "strict": False,
        }

    async def _tools(self) -> list[dict[str, Any]]:
        discovered = await self.mcp_client.list_tools()
        selected = [tool for tool in discovered if tool["name"] in EVALUATION_TOOLS]
        names = {tool["name"] for tool in selected}
        missing = EVALUATION_TOOLS - names
        if missing:
            raise RuntimeError(f"MCP server is missing required tools: {sorted(missing)}")
        return [self._response_tool(tool) for tool in selected]

    async def evaluate_exception(self, row_id: str) -> dict[str, Any]:
        self._require_credentials()
        tools = await self._tools()
        client = AsyncOpenAI(
            api_key=self.settings.llm_api_key,
            base_url=self.settings.llm_base_url,
            timeout=self.settings.llm_timeout_seconds,
        )

        prompt = (
            "Evaluate the payment exception for transaction_row_id "
            f"{row_id}. Follow the required MCP workflow exactly."
        )
        response = await client.responses.create(
            model=self.settings.llm_model,
            instructions=AGENT_INSTRUCTIONS,
            input=prompt,
            tools=tools,
            tool_choice="required",
            parallel_tool_calls=False,
        )

        tool_trace: list[str] = []
        context_retrieved = False

        for _round in range(self.settings.llm_max_tool_rounds):
            calls = [item for item in response.output if item.type == "function_call"]
            if not calls:
                raise RuntimeError(
                    "The LLM returned no MCP tool call. The agent requires a tool-driven decision."
                )

            # A terminal decision must be generated after the model has received the
            # context tool output, not in the same batch as the context request.
            context_available_at_round_start = context_retrieved
            outputs: list[dict[str, Any]] = []
            for call in calls:
                name = call.name
                if name not in EVALUATION_TOOLS:
                    result: Any = {"error": f"Tool is not allowed in this workflow: {name}"}
                else:
                    try:
                        arguments = json.loads(call.arguments or "{}")
                    except json.JSONDecodeError as exc:
                        result = {"error": f"Invalid JSON arguments: {exc}"}
                    else:
                        if name in TERMINAL_TOOLS and not context_available_at_round_start:
                            result = {
                                "error": "Call get_transaction_context, receive its output, then select a terminal action in the next round."
                            }
                        else:
                            tool_trace.append(name)
                            if name in TERMINAL_TOOLS:
                                arguments["model_name"] = self.settings.llm_model
                                arguments["mcp_tool_calls"] = tool_trace.copy()
                            try:
                                result = await self.mcp_client.call(name, arguments)
                            except Exception as exc:
                                result = {"error": f"MCP tool execution failed: {exc}"}
                            else:
                                if name == "get_transaction_context":
                                    context_retrieved = True
                                if name in TERMINAL_TOOLS:
                                    return result

                outputs.append(
                    {
                        "type": "function_call_output",
                        "call_id": call.call_id,
                        "output": json.dumps(result, default=str),
                    }
                )

            response = await client.responses.create(
                model=self.settings.llm_model,
                instructions=AGENT_INSTRUCTIONS,
                previous_response_id=response.id,
                input=outputs,
                tools=tools,
                tool_choice="required",
                parallel_tool_calls=False,
            )

        raise RuntimeError(
            f"The LLM did not reach a terminal MCP tool within "
            f"{self.settings.llm_max_tool_rounds} rounds."
        )
