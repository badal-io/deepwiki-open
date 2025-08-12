import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.api import app


@pytest.fixture()
def client(tmp_path, monkeypatch):
    # Redirect system docs dir to a temp folder for safe writes
    from api import api as api_module
    monkeypatch.setattr(api_module, "SYSTEM_DOCS_DIR", str(tmp_path / "systemdocs"), raising=False)
    os.makedirs(api_module.SYSTEM_DOCS_DIR, exist_ok=True)
    return TestClient(app)


def test_multi_analyze_requires_repos(client):
    resp = client.post("/api/analyze/multi", json={"repos": []})
    assert resp.status_code == 400
    assert "No repositories provided" in resp.text


def test_multi_analyze_success_and_artifacts(client, tmp_path):
    payload = {
        "repos": [
            {"owner": "org", "repo": "frontend", "type": "github"},
            {"owner": "org", "repo": "backend", "type": "github"},
        ],
        "language": "en",
    }

    resp = client.post("/api/analyze/multi", json=payload)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "systemId" in data
    assert len(data.get("per_repo", [])) == 2
    system_id = data["systemId"]

    # Assert files exist
    for p in data["per_repo"]:
        # Architecture markdown must include Cross-Repo Relationships section
        with open(p["architecture_md_path"], "r", encoding="utf-8") as f:
            md = f.read()
            assert "Cross-Repo Relationships" in md
        for k in [
            "architecture_md_path",
            "architecture_mmd_path",
            "function_hierarchy_json_path",
            "function_summaries_json_path",
            "stakeholders_json_path",
            "business_logic_json_path",
        ]:
            assert Path(p[k]).exists(), f"Missing artifact: {p[k]}"

    assert Path(data["system"]["integration_map_path"]).exists()
    assert Path(data["system"]["interactions_mmd_path"]).exists()
    assert Path(data["system"]["architecture_system_md_path"]).exists()

    # GET artifacts
    resp2 = client.get(f"/api/system/artifacts?systemId={system_id}")
    assert resp2.status_code == 200, resp2.text
    d2 = resp2.json()
    assert d2.get("systemId") == system_id
    previews = d2.get("previews", {})
    # Previews may be minimal placeholders but should be strings
    assert isinstance(previews.get("architecture_system_md", ""), str)
    assert isinstance(previews.get("interactions_mmd", ""), str)


