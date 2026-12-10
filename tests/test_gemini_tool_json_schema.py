"""Gemini tool declarations must accept standard JSON Schema.

The REST ``parameters`` field only takes Google's OpenAPI subset, so a tool
whose schema carries ``additionalProperties`` or ``$schema`` (as most MCP
servers emit) failed the whole request with HTTP 400. Tool schemas are sent
through ``parametersJsonSchema`` instead, which takes full JSON Schema.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models.gemini.google_gemini_bot import GoogleGeminiBot  # noqa: E402

MCP_SCHEMA = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "type": "object",
    "properties": {
        "query": {"type": "string"},
        "options": {
            "type": "object",
            "properties": {"limit": {"type": "integer"}},
            "additionalProperties": False,
        },
    },
    "required": ["query"],
    "additionalProperties": False,
}


def _declarations(tools):
    bot = GoogleGeminiBot.__new__(GoogleGeminiBot)
    converted = bot._convert_tools_to_gemini_rest_format(tools)
    return converted[0]["functionDeclarations"]


def test_an_mcp_schema_is_sent_verbatim_as_json_schema():
    decl = _declarations([{"name": "search", "description": "d", "input_schema": MCP_SCHEMA}])[0]

    assert decl["parametersJsonSchema"] == MCP_SCHEMA
    assert "parameters" not in decl


def test_the_openai_tool_format_goes_the_same_way():
    tool = {"type": "function", "function": {"name": "search", "parameters": MCP_SCHEMA}}
    decl = _declarations([tool])[0]

    assert decl["parametersJsonSchema"] == MCP_SCHEMA
    assert "parameters" not in decl


def test_a_tool_without_parameters_sends_no_schema():
    decl = _declarations([{"name": "now", "description": "d", "input_schema": {}}])[0]

    assert decl == {"name": "now", "description": "d"}
