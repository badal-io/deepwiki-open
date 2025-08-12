import os
import json
from pathlib import Path

import pytest


@pytest.fixture()
def temp_system_dir(tmp_path, monkeypatch):
    # Redirect system docs dir to a temp folder
    from api import api as api_module
    monkeypatch.setattr(api_module, "SYSTEM_DOCS_DIR", str(tmp_path / "systemdocs"), raising=False)
    os.makedirs(api_module.SYSTEM_DOCS_DIR, exist_ok=True)
    return api_module.SYSTEM_DOCS_DIR


def test_generate_per_repo_artifacts_creates_all_files(temp_system_dir):
    from api.api import RepoInfo, MultiRepoAnalyzeRequest
    from api.data_pipeline import generate_per_repo_artifacts

    repo = RepoInfo(owner="acme", repo="service-a", type="github")
    req = MultiRepoAnalyzeRequest(repos=[repo], language="en")

    artifacts = generate_per_repo_artifacts(repo, req)

    # Assert paths are in temp system dir and files exist
    for p in [
        artifacts.architecture_md_path,
        artifacts.architecture_mmd_path,
        artifacts.function_hierarchy_json_path,
        artifacts.function_summaries_json_path,
        artifacts.stakeholders_json_path,
        artifacts.business_logic_json_path,
    ]:
        assert Path(p).exists(), f"Missing artifact: {p}"
        assert str(p).startswith(temp_system_dir)

    # Architecture md contains Cross-Repo Relationships section
    md = Path(artifacts.architecture_md_path).read_text(encoding="utf-8")
    assert "Cross-Repo Relationships" in md

    # JSON fields contain repo-prefixed identifiers where applicable
    repo_prefix = f"{artifacts.repo_type}:{artifacts.owner}/{artifacts.repo}"

    fh = json.loads(Path(artifacts.function_hierarchy_json_path).read_text(encoding="utf-8"))
    assert fh.get("repo") == repo_prefix
    nodes = fh.get("nodes", [])
    assert isinstance(nodes, list)
    assert len(nodes) > 0
    for n in nodes:
        nid = n.get("id", "")
        # Exact pattern: <repoType>:<owner>/<repo>::<filePath>#<symbol>
        assert nid.count("::") == 1
        prefix, anchor = nid.split("::", 1)
        assert prefix == repo_prefix
        assert "#" in anchor and not anchor.endswith("#")

    fs = json.loads(Path(artifacts.function_summaries_json_path).read_text(encoding="utf-8"))
    assert fs.get("repo") == repo_prefix
    funcs = fs.get("functions", {})
    assert isinstance(funcs, dict)
    for fid in funcs.keys():
        assert fid.count("::") == 1
        prefix, anchor = fid.split("::", 1)
        assert prefix == repo_prefix
        assert "#" in anchor and not anchor.endswith("#")

    st = json.loads(Path(artifacts.stakeholders_json_path).read_text(encoding="utf-8"))
    assert st.get("repo") == repo_prefix

    bl = json.loads(Path(artifacts.business_logic_json_path).read_text(encoding="utf-8"))
    assert bl.get("repo") == repo_prefix


