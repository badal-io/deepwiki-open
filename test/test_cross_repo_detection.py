import os
from pathlib import Path

def _w(p: Path, content: str):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


def test_http_edge_and_shared_models_detection(tmp_path, monkeypatch):
    # Point adalflow default root to temp
    from api import data_pipeline as dp
    monkeypatch.setattr(dp, "get_adalflow_default_root_path", lambda: str(tmp_path))

    # Build fake repos under <root>/repos/<owner>_<repo>
    root = tmp_path / "repos"
    fe = root / "org_frontend"
    be = root / "org_backend"

    # Frontend code: fetch call
    _w(fe / "src/app/page.tsx", """
    export async function getData() {
      const res = await fetch('/api/hello');
      return res.json();
    }
    class UserModel { constructor() {} }
    """)

    # Backend code: FastAPI route
    _w(be / "app/main.py", """
    from fastapi import FastAPI
    app = FastAPI()
    @app.get('/api/hello')
    def hello():
        return {"ok": True}
    class UserModel:
        pass
    """)

    # Build per_repo dicts similar to endpoint output
    per_repo = [
        {"owner": "org", "repo": "frontend", "repo_type": "github"},
        {"owner": "org", "repo": "backend", "repo_type": "github"},
    ]

    integration = dp.detect_cross_repo_interactions(per_repo)

    # Should produce nodes for both repos
    ids = {n["id"] for n in integration.get("nodes", [])}
    assert "github:org/frontend" in ids
    assert "github:org/backend" in ids

    # Should detect at least one HTTP edge from FE->BE on /api/hello
    http_edges = [e for e in integration.get("edges", []) if e.get("type") == "http"]
    assert any(e.get("from") == "github:org/frontend" and e.get("to") == "github:org/backend" and e.get("endpoint") == "/api/hello" for e in http_edges)

    # Should detect shared model name 'UserModel'
    sms = integration.get("shared_models", [])
    assert any("UserModel" in (m.get("models") or []) for m in sms)

    # Mermaid should contain nodes and a sequence diagram line
    mmd = dp.generate_interactions_mermaid(integration)
    assert "graph TD" in mmd
    assert "sequenceDiagram" in mmd
    assert "github:org/frontend" in mmd
    assert "github:org/backend" in mmd


