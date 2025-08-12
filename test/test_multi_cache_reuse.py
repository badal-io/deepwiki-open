from fastapi.testclient import TestClient
from pathlib import Path
import time

from api.api import app


def test_multi_cache_reuse_and_force(tmp_path, monkeypatch):
    # Redirect system docs path
    from api import api as api_module
    monkeypatch.setattr(api_module, "SYSTEM_DOCS_DIR", str(tmp_path / "systemdocs"), raising=False)

    c = TestClient(app)

    payload = {
        "repos": [
            {"owner": "org", "repo": "frontend", "type": "github"},
            {"owner": "org", "repo": "backend", "type": "github"},
        ],
        "language": "en",
    }
    # First run generates
    r1 = c.post("/api/analyze/multi", json=payload)
    assert r1.status_code == 200
    d1 = r1.json()
    sysdir = Path(tmp_path / "systemdocs" / f"system_{d1['systemId']}")
    manifest = sysdir / "per_repo.json"
    assert manifest.exists()
    t1 = manifest.stat().st_mtime
    time.sleep(0.5)

    # Second run reuses (no force) -> same manifest mtime
    r2 = c.post("/api/analyze/multi", json=payload)
    assert r2.status_code == 200
    t2 = manifest.stat().st_mtime
    assert t2 == t1

    # Force run should update manifest mtime
    payload_force = dict(payload)
    payload_force["force"] = True
    r3 = c.post("/api/analyze/multi", json=payload_force)
    assert r3.status_code == 200
    t3 = manifest.stat().st_mtime
    assert t3 > t2


