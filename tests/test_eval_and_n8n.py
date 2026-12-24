import json
import re
from pathlib import Path

from app.main import app
from scripts.run_eval import DEFAULT_CASES, evaluate

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / "n8n" / "workflows").glob("*.json"))


def test_rules_extraction_quality_gate():
    """Regression guard for the dictionary/rules layer (the LLM-free floor)."""
    report = evaluate(json.loads(DEFAULT_CASES.read_text()), client=None, token_budget=1500)
    assert report["f1"] >= 0.9
    assert report["years_accuracy"] == 1.0
    injection = next(d for d in report["details"] if d["id"] == "injection-zh")
    assert "rust" not in injection["extra"]


def _routes() -> set[tuple[str, str]]:
    # The OpenAPI document is the public contract n8n depends on.
    return {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        for method in operations
    }


def test_n8n_workflows_are_wired_and_call_real_endpoints():
    assert len(WORKFLOWS) == 6
    routes = _routes()
    for path in WORKFLOWS:
        workflow = json.loads(path.read_text())
        names = [node["name"] for node in workflow["nodes"]]
        assert len(names) == len(set(names)), path.name
        for source, outputs in workflow["connections"].items():
            assert source in names
            targets = [t["node"] for branch in outputs["main"] for t in branch]
            assert set(targets) <= set(names), path.name

        for node in workflow["nodes"]:
            url = node["parameters"].get("url", "")
            if "JOBTRAIL_API_URL" not in url:
                continue
            api_path = re.sub(r"\{\{\s*\$json\.(\w+)\s*\}\}", r"{\1}", url.split("}}", 1)[1])
            api_path = api_path.replace("{id}", "{job_id}").split("?", 1)[0]
            assert (node["parameters"]["method"], api_path) in routes, f"{path.name}: {api_path}"
            assert node["parameters"]["sendHeaders"], "API calls must send X-API-Key"


def test_discord_messages_disable_mentions():
    for path in WORKFLOWS:
        for node in json.loads(path.read_text())["nodes"]:
            if "DISCORD_WEBHOOK_URL" in node["parameters"].get("url", ""):
                assert "allowed_mentions" in node["parameters"]["jsonBody"]


def test_gmail_workflow_privacy_settings():
    workflow = json.loads((ROOT / "n8n" / "workflows" / "04_gmail_replies.json").read_text())
    assert workflow["active"] is False  # stays off until the user connects Google
    settings = workflow["settings"]
    assert settings["saveDataSuccessExecution"] == "none"
    assert settings["saveDataErrorExecution"] == "none"
    assert settings["saveManualExecutions"] is False

    nodes = {node["name"]: node for node in workflow["nodes"]}
    gmail = [n for n in nodes.values() if "gmail.googleapis.com" in n["parameters"].get("url", "")]
    assert len(gmail) == 2
    for node in gmail:
        assert node["parameters"]["method"] == "GET"  # read-only calls
        assert node["parameters"]["nodeCredentialType"] == "googleOAuth2Api"
    assert "format=metadata" in nodes["讀取寄件者與主旨"]["parameters"]["url"]

    code = nodes["只保留追蹤網域"]["parameters"]["jsCode"]
    assert "under(domain, domains)" in code  # unwatched senders are dropped inside n8n
    assert "under(domain, skip)" in code  # personal mailboxes never leave n8n
    assert "from_domain: domain" in code and "headers.from," not in code
    assert "company_hint: hint" in code and "senderName," not in code  # name never sent


def test_form_workflows_build_pages_from_api_and_show_errors():
    """Forms 05/06: page 2 is generated from live data, and API rejections
    (e.g. the state machine's 409) are shown to the user instead of failing silently."""
    for name, labels in (
        ("05_update_skills.json", ["勾選要刪除的技能", "要新增的技能", "年資"]),
        ("06_update_status.json", ["職缺", "新狀態", "備註"]),
    ):
        workflow = json.loads((ROOT / "n8n" / "workflows" / name).read_text())
        nodes = workflow["nodes"]
        types = [n["type"] for n in nodes]
        assert types.count("n8n-nodes-base.formTrigger") == 1, name

        pages = [n for n in nodes if n["type"] == "n8n-nodes-base.form"]
        assert [p["parameters"]["operation"] for p in pages] == ["page", "completion"], name
        assert pages[0]["parameters"]["defineForm"] == "json"

        code = "\n".join(n["parameters"]["jsCode"] for n in nodes if n["type"].endswith(".code"))
        for label in labels:  # the page builder and the parser agree on field names
            assert code.count(f"'{label}'") >= 2, f"{name}: {label}"

        writes = [
            n
            for n in nodes
            if n["type"].endswith("httpRequest") and n["parameters"]["method"] != "GET"
        ]
        assert len(writes) == 1, name
        response = writes[0]["parameters"]["options"]["response"]["response"]
        assert response == {"fullResponse": True, "neverError": True}, name
