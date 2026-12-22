import asyncio

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from app.mcp_server import mcp


def run(coro):
    return asyncio.run(coro)


async def _call(name, args=None):
    async with Client(mcp) as client:
        return (await client.call_tool(name, args or {})).data


def test_tools_are_registered():
    async def names():
        async with Client(mcp) as client:
            return {tool.name for tool in await client.list_tools()}

    assert run(names()) == {
        "add_job",
        "list_jobs",
        "get_job",
        "update_status",
        "add_note",
        "followups_due",
        "pipeline_stats",
        "update_profile",
    }


def test_agent_workflow_through_tools(sample_jd):
    run(_call("update_profile", {"skills": ["Python", "n8n"], "years_experience": 3}))
    added = run(
        _call("add_job", {"jd_text": sample_jd, "company": "MCP 公司", "title": "AI 工程師"})
    )
    assert added["match_score"] is not None
    assert "Python" in added["matched_required"]

    listed = run(_call("list_jobs"))
    assert listed[0]["company"] == "MCP 公司"
    assert "jd_text" not in listed[0]  # compact by design

    run(_call("update_status", {"job_id": added["id"], "status": "applied"}))
    detail = run(_call("get_job", {"job_id": added["id"], "include_jd": True}))
    assert detail["status"] == "applied"
    assert detail["jd_text"].startswith("職務名稱")
    assert detail["jd_truncated"] is False


def test_illegal_transition_is_a_readable_tool_error(sample_jd):
    added = run(_call("add_job", {"jd_text": sample_jd}))
    with pytest.raises(ToolError, match="不能從 saved 改成 offer"):
        run(_call("update_status", {"job_id": added["id"], "status": "offer"}))
    with pytest.raises(ToolError, match="not found"):
        run(_call("get_job", {"job_id": 999}))


def test_interview_prep_prompt_uses_compact_card(sample_jd):
    added = run(_call("add_job", {"jd_text": sample_jd, "company": "面試公司"}))

    async def prompt():
        async with Client(mcp) as client:
            return await client.get_prompt("interview_prep", {"job_id": added["id"]})

    text = run(prompt()).messages[0].content.text
    assert "面試公司" in text
    assert "公司福利" not in text
