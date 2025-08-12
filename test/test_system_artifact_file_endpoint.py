from fastapi.testclient import TestClient
from pathlib import Path
import json

from api.api import app, get_system_dir, write_text


def test_system_artifact_file_download(tmp_path, monkeypatch):
    # Create a fake system dir with files
    system_id = "abc123"
    base = tmp_path / "systemdocs"
    (base).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("api.api.SYSTEM_DOCS_DIR", str(base), raising=False)

    sysdir = Path(get_system_dir(system_id))
    (sysdir).mkdir(parents=True, exist_ok=True)
    write_text(str(sysdir / "architecture_system.md"), "# System Doc")
    write_text(str(sysdir / "interactions.mmd"), "graph TD\nA-->B")
    write_text(str(sysdir / "integration_map.json"), json.dumps({"nodes": [], "edges": []}))

    c = TestClient(app)

    # Fetch metadata
    meta = c.get(f"/api/system/artifacts?systemId={system_id}")
    assert meta.status_code == 200
    data = meta.json()
    assert data["system"]["architecture_system_md_url"].endswith("architecture_system.md")

    # Download the file
    resp = c.get(data["system"]["architecture_system_md_url"])
    assert resp.status_code == 200
    assert resp.headers.get("Content-Type", "").startswith("text/markdown")
    assert resp.text.startswith("# System Doc")

    # Prevent traversal
    bad = c.get(f"/api/system/artifacts/file?systemId={system_id}&file=../../etc/passwd")
    assert bad.status_code == 404


