import os
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.api import app


def _write(p: Path, content: str):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    # Redirect system docs dir
    from api import api as api_module
    monkeypatch.setattr(api_module, "SYSTEM_DOCS_DIR", str(tmp_path / "systemdocs"), raising=False)
    os.makedirs(api_module.SYSTEM_DOCS_DIR, exist_ok=True)
    return TestClient(app)


def test_endpoint_detects_edges_and_writes_map(client, tmp_path, monkeypatch):
    # Point adalflow root to tmp
    from api import data_pipeline as dp
    monkeypatch.setattr(dp, "get_adalflow_default_root_path", lambda: str(tmp_path))

    # Create synthetic repos under ~/.adalflow/repos/{owner}_{repo}
    root = Path(tmp_path) / "repos"
    fe = root / "org_frontend"
    be = root / "org_backend"

    # Frontend: axios call
    _write(fe / "src/app/home.tsx", """
      import axios from 'axios';
      export async function load() {
        const res = await axios.get('/api/ping');
        return res.data;
      }
    """)

    # Backend: Express route
    _write(be / "server/index.js", """
      const express = require('express');
      const app = express();
      app.get('/api/ping', (req, res) => res.json({ ok: true }));
      module.exports = app;
    """)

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
    sysdir = Path(tmp_path) / "systemdocs" / f"system_{data['systemId']}"

    # Verify integration map JSON
    map_path = Path(data["system"]["integration_map_path"])
    assert map_path.exists()
    m = json.loads(map_path.read_text(encoding="utf-8"))
    assert "nodes" in m and "edges" in m and "shared_models" in m and "events" in m
    edges = m.get("edges", [])
    # Edge from frontend to backend on /api/ping
    assert any(e.get("from") == "github:org/frontend" and e.get("to") == "github:org/backend" and e.get("endpoint") == "/api/ping" for e in edges)

    # Verify interactions.mmd contains sequenceDiagram and repo ids
    mmd_path = Path(data["system"]["interactions_mmd_path"])
    assert mmd_path.exists()
    mmd = mmd_path.read_text(encoding="utf-8")
    assert "sequenceDiagram" in mmd
    assert "github:org/frontend" in mmd and "github:org/backend" in mmd


