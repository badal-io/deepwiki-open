import os
import logging
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from typing import List, Optional, Dict, Any, Literal
import hashlib
import unicodedata
import time
import json
from datetime import datetime
from pydantic import BaseModel, Field
import google.generativeai as genai
import asyncio
from pathlib import Path
from fastapi.responses import FileResponse

# Configure logging
from api.logging_config import setup_logging

setup_logging()
logger = logging.getLogger(__name__)


# Initialize FastAPI app
app = FastAPI(
    title="Streaming API",
    description="API for streaming chat completions"
)

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Allows all origins
    allow_credentials=True,
    allow_methods=["*"],  # Allows all methods
    allow_headers=["*"],  # Allows all headers
)

# Helper function to get adalflow root path
def get_adalflow_default_root_path():
    return os.path.expanduser(os.path.join("~", ".adalflow"))

# --- Pydantic Models ---
class WikiPage(BaseModel):
    """
    Model for a wiki page.
    """
    id: str
    title: str
    content: str
    filePaths: List[str]
    importance: str # Should ideally be Literal['high', 'medium', 'low']
    relatedPages: List[str]

class ProcessedProjectEntry(BaseModel):
    id: str  # Filename
    owner: str
    repo: str
    name: str  # owner/repo
    repo_type: str # Renamed from type to repo_type for clarity with existing models
    submittedAt: int # Timestamp
    language: str # Extracted from filename

class RepoInfo(BaseModel):
    owner: str
    repo: str
    type: str
    token: Optional[str] = None
    localPath: Optional[str] = None
    repoUrl: Optional[str] = None


class WikiSection(BaseModel):
    """
    Model for the wiki sections.
    """
    id: str
    title: str
    pages: List[str]
    subsections: Optional[List[str]] = None


class WikiStructureModel(BaseModel):
    """
    Model for the overall wiki structure.
    """
    id: str
    title: str
    description: str
    pages: List[WikiPage]
    sections: Optional[List[WikiSection]] = None
    rootSections: Optional[List[str]] = None

class WikiCacheData(BaseModel):
    """
    Model for the data to be stored in the wiki cache.
    """
    wiki_structure: WikiStructureModel
    generated_pages: Dict[str, WikiPage]
    repo_url: Optional[str] = None  #compatible for old cache
    repo: Optional[RepoInfo] = None
    provider: Optional[str] = None
    model: Optional[str] = None

class WikiCacheRequest(BaseModel):
    """
    Model for the request body when saving wiki cache.
    """
    repo: RepoInfo
    language: str
    wiki_structure: WikiStructureModel
    generated_pages: Dict[str, WikiPage]
    provider: str
    model: str

class WikiExportRequest(BaseModel):
    """
    Model for requesting a wiki export.
    """
    repo_url: str = Field(..., description="URL of the repository")
    pages: List[WikiPage] = Field(..., description="List of wiki pages to export")
    format: Literal["markdown", "json"] = Field(..., description="Export format (markdown or json)")

# --- Model Configuration Models ---
class Model(BaseModel):
    """
    Model for LLM model configuration
    """
    id: str = Field(..., description="Model identifier")
    name: str = Field(..., description="Display name for the model")

class Provider(BaseModel):
    """
    Model for LLM provider configuration
    """
    id: str = Field(..., description="Provider identifier")
    name: str = Field(..., description="Display name for the provider")
    models: List[Model] = Field(..., description="List of available models for this provider")
    supportsCustomModel: Optional[bool] = Field(False, description="Whether this provider supports custom models")

class ModelConfig(BaseModel):
    """
    Model for the entire model configuration
    """
    providers: List[Provider] = Field(..., description="List of available model providers")
    defaultProvider: str = Field(..., description="ID of the default provider")

class AuthorizationConfig(BaseModel):
    code: str = Field(..., description="Authorization code")

from api.config import configs, WIKI_AUTH_MODE, WIKI_AUTH_CODE

@app.get("/lang/config")
async def get_lang_config():
    return configs["lang_config"]

@app.get("/auth/status")
async def get_auth_status():
    """
    Check if authentication is required for the wiki.
    """
    return {"auth_required": WIKI_AUTH_MODE}

@app.post("/auth/validate")
async def validate_auth_code(request: AuthorizationConfig):
    """
    Check authorization code.
    """
    return {"success": WIKI_AUTH_CODE == request.code}

@app.get("/models/config", response_model=ModelConfig)
async def get_model_config():
    """
    Get available model providers and their models.

    This endpoint returns the configuration of available model providers and their
    respective models that can be used throughout the application.

    Returns:
        ModelConfig: A configuration object containing providers and their models
    """
    try:
        logger.info("Fetching model configurations")

        # Create providers from the config file
        providers = []
        default_provider = configs.get("default_provider", "google")

        # Add provider configuration based on config.py
        for provider_id, provider_config in configs["providers"].items():
            models = []
            # Add models from config
            for model_id in provider_config["models"].keys():
                # Get a more user-friendly display name if possible
                models.append(Model(id=model_id, name=model_id))

            # Add provider with its models
            providers.append(
                Provider(
                    id=provider_id,
                    name=f"{provider_id.capitalize()}",
                    supportsCustomModel=provider_config.get("supportsCustomModel", False),
                    models=models
                )
            )

        # Create and return the full configuration
        config = ModelConfig(
            providers=providers,
            defaultProvider=default_provider
        )
        return config

    except Exception as e:
        logger.error(f"Error creating model configuration: {str(e)}")
        # Return some default configuration in case of error
        return ModelConfig(
            providers=[
                Provider(
                    id="google",
                    name="Google",
                    supportsCustomModel=True,
                    models=[
                        Model(id="gemini-2.0-flash", name="Gemini 2.0 Flash")
                    ]
                )
            ],
            defaultProvider="google"
        )

@app.post("/export/wiki")
async def export_wiki(request: WikiExportRequest):
    """
    Export wiki content as Markdown or JSON.

    Args:
        request: The export request containing wiki pages and format

    Returns:
        A downloadable file in the requested format
    """
    try:
        logger.info(f"Exporting wiki for {request.repo_url} in {request.format} format")

        # Extract repository name from URL for the filename
        repo_parts = request.repo_url.rstrip('/').split('/')
        repo_name = repo_parts[-1] if len(repo_parts) > 0 else "wiki"

        # Get current timestamp for the filename
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

        if request.format == "markdown":
            # Generate Markdown content
            content = generate_markdown_export(request.repo_url, request.pages)
            filename = f"{repo_name}_wiki_{timestamp}.md"
            media_type = "text/markdown"
        else:  # JSON format
            # Generate JSON content
            content = generate_json_export(request.repo_url, request.pages)
            filename = f"{repo_name}_wiki_{timestamp}.json"
            media_type = "application/json"

        # Create response with appropriate headers for file download
        response = Response(
            content=content,
            media_type=media_type,
            headers={
                "Content-Disposition": f"attachment; filename={filename}"
            }
        )

        return response

    except Exception as e:
        error_msg = f"Error exporting wiki: {str(e)}"
        logger.error(error_msg)
        raise HTTPException(status_code=500, detail=error_msg)

@app.get("/local_repo/structure")
async def get_local_repo_structure(path: str = Query(None, description="Path to local repository")):
    """Return the file tree and README content for a local repository."""
    if not path:
        return JSONResponse(
            status_code=400,
            content={"error": "No path provided. Please provide a 'path' query parameter."}
        )

    if not os.path.isdir(path):
        return JSONResponse(
            status_code=404,
            content={"error": f"Directory not found: {path}"}
        )

    try:
        logger.info(f"Processing local repository at: {path}")
        file_tree_lines = []
        readme_content = ""

        for root, dirs, files in os.walk(path):
            # Exclude hidden dirs/files and virtual envs
            dirs[:] = [d for d in dirs if not d.startswith('.') and d != '__pycache__' and d != 'node_modules' and d != '.venv']
            for file in files:
                if file.startswith('.') or file == '__init__.py' or file == '.DS_Store':
                    continue
                rel_dir = os.path.relpath(root, path)
                rel_file = os.path.join(rel_dir, file) if rel_dir != '.' else file
                file_tree_lines.append(rel_file)
                # Find README.md (case-insensitive)
                if file.lower() == 'readme.md' and not readme_content:
                    try:
                        with open(os.path.join(root, file), 'r', encoding='utf-8') as f:
                            readme_content = f.read()
                    except Exception as e:
                        logger.warning(f"Could not read README.md: {str(e)}")
                        readme_content = ""

        file_tree_str = '\n'.join(sorted(file_tree_lines))
        return {"file_tree": file_tree_str, "readme": readme_content}
    except Exception as e:
        logger.error(f"Error processing local repository: {str(e)}")
        return JSONResponse(
            status_code=500,
            content={"error": f"Error processing local repository: {str(e)}"}
        )

# --- Multi-Repo Models ---
class MultiRepoAnalyzeRequest(BaseModel):
    repos: List[RepoInfo]
    language: Optional[str] = Field('en')
    provider: Optional[str] = Field('google')
    model: Optional[str] = None
    excluded_dirs: Optional[str] = None
    excluded_files: Optional[str] = None
    included_dirs: Optional[str] = None
    included_files: Optional[str] = None
    force: Optional[bool] = False

class PerRepoArtifacts(BaseModel):
    owner: str
    repo: str
    repo_type: str
    architecture_md_path: str
    architecture_mmd_path: str
    function_hierarchy_json_path: str
    function_summaries_json_path: str
    stakeholders_json_path: str
    business_logic_json_path: str

class SystemArtifacts(BaseModel):
    integration_map_path: str
    interactions_mmd_path: str
    architecture_system_md_path: str

class AnalysisError(BaseModel):
    owner: str
    repo: str
    repo_type: str
    message: str

class MultiRepoAnalyzeResponse(BaseModel):
    systemId: str
    per_repo: List[PerRepoArtifacts]
    system: SystemArtifacts
    partial: Optional[bool] = False
    errors: Optional[List[AnalysisError]] = []

# --- System docs helpers ---
SYSTEM_DOCS_DIR = os.path.join(get_adalflow_default_root_path(), "systemdocs")
os.makedirs(SYSTEM_DOCS_DIR, exist_ok=True)

def _norm(s: Optional[str]) -> str:
    s = (s or '').strip()
    return unicodedata.normalize('NFKC', s)

def compute_system_id(repos: List[RepoInfo], language: str) -> str:
    rows = []
    for r in repos:
        r_type = _norm((r.type or '').lower())
        owner = _norm(r.owner)
        repo = _norm(r.repo)
        if r_type == 'local' and r.localPath:
            owner = 'local'
            repo = os.path.basename(_norm(r.localPath).rstrip(os.sep))
        rows.append((r_type, owner, repo))
    rows.sort(key=lambda x: (x[0], x[1], x[2]))
    normalized = '\n'.join(f"{t}|{o}|{p}" for (t, o, p) in rows) + f"\nlang={_norm(language)}"
    return hashlib.sha256(normalized.encode('utf-8')).hexdigest()[:16]

def get_system_dir(system_id: str) -> str:
    path = os.path.join(SYSTEM_DOCS_DIR, f"system_{system_id}")
    os.makedirs(path, exist_ok=True)
    return path

def write_text(path: str, content: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(content)

def _validate_repo_input(r: RepoInfo) -> None:
    # Allow only known types
    from api.generated.repo_types import REPO_TYPES
    if (r.type or '').lower() not in REPO_TYPES:
        raise HTTPException(status_code=400, detail=f"Unsupported repo type: {r.type}")
    # Owner/repo pattern for non-local
    if (r.type or '').lower() != 'local':
        import re
        owner_ok = re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", (r.owner or '')) is not None
        repo_ok = re.fullmatch(r"[A-Za-z0-9_.-]{1,200}", (r.repo or '')) is not None
        if not (owner_ok and repo_ok):
            raise HTTPException(status_code=400, detail="Invalid owner or repo name pattern")
    else:
        # Local path safe check
        lp = (r.localPath or '').strip()
        if not lp:
            raise HTTPException(status_code=400, detail="local type requires localPath")
        # Disallow parent refs
        if ".." in lp:
            raise HTTPException(status_code=400, detail="localPath contains invalid traversal")


@app.post("/api/analyze/multi", response_model=MultiRepoAnalyzeResponse)
async def analyze_multiple_repos(req: MultiRepoAnalyzeRequest):
    # Validate
    if not req.repos or len(req.repos) == 0:
        raise HTTPException(status_code=400, detail="No repositories provided")

    # Basic validation per repo
    for r in req.repos:
        _validate_repo_input(r)

    system_id = compute_system_id(req.repos, req.language or 'en')
    sys_dir = get_system_dir(system_id)
    per_repo: List[PerRepoArtifacts] = []
    errors: List[AnalysisError] = []
    system_start = time.monotonic()

    # Fast-path reuse when artifacts already exist and no force requested
    try:
        manifest_path = os.path.join(sys_dir, "per_repo.json")
        integration_map_path = os.path.join(sys_dir, "integration_map.json")
        interactions_mmd_path = os.path.join(sys_dir, "interactions.mmd")
        architecture_system_md_path = os.path.join(sys_dir, "architecture_system.md")
        if not (req.force is True):
            if all(os.path.exists(p) for p in [manifest_path, integration_map_path, interactions_mmd_path, architecture_system_md_path]):
                try:
                    with open(manifest_path, 'r', encoding='utf-8') as f:
                        items = json.load(f)
                        # Validate and coerce to models
                        per_repo = [PerRepoArtifacts(**item) for item in items]
                    resp = MultiRepoAnalyzeResponse(
                        systemId=system_id,
                        per_repo=per_repo,
                        system=SystemArtifacts(
                            integration_map_path=integration_map_path,
                            interactions_mmd_path=interactions_mmd_path,
                            architecture_system_md_path=architecture_system_md_path,
                        ),
                        partial=False,
                        errors=[]
                    )
                    return resp
                except Exception:
                    # Fall through to regenerate
                    pass
    except Exception:
        pass

    # Sequential per-repo analysis using artifact pipeline
    for r in req.repos:
        try:
            repo_start = time.monotonic()
            artifacts = generate_per_repo_artifacts(r, req)
            per_repo.append(artifacts)
            repo_duration = time.monotonic() - repo_start
            logger.info(f"Analyzed {artifacts.repo_type}:{artifacts.owner}/{artifacts.repo} in {repo_duration:.2f}s")
        except Exception as e:
            logger.error(f"Per-repo analysis failed for {r.type}:{r.owner}/{r.repo}: {e}")
            errors.append(AnalysisError(owner=r.owner, repo=r.repo, repo_type=r.type, message=str(e)))

    # Handle all-fail
    if len(per_repo) == 0:
        # write minimal errors file
        write_text(os.path.join(sys_dir, "errors.json"), json.dumps([e.model_dump() for e in errors], indent=2))
        resp = MultiRepoAnalyzeResponse(
            systemId=system_id,
            per_repo=[],
            system=SystemArtifacts(
                integration_map_path=os.path.join(sys_dir, "integration_map.json"),
                interactions_mmd_path=os.path.join(sys_dir, "interactions.mmd"),
                architecture_system_md_path=os.path.join(sys_dir, "architecture_system.md"),
            ),
            partial=False,
            errors=errors
        )
        return JSONResponse(status_code=400, content=resp.model_dump())

    # Build minimal integration map and system docs from generated per_repo entries
    # Convert PerRepoArtifacts to dicts for the helper
    per_repo_dicts = [p.model_dump() for p in per_repo]
    integration = detect_cross_repo_interactions(per_repo_dicts)
    interactions_mmd_str = generate_interactions_mermaid(integration)
    architecture_md_str = generate_architecture_system_md(system_id, per_repo_dicts, integration)

    integration_map = os.path.join(sys_dir, "integration_map.json")
    interactions_mmd = os.path.join(sys_dir, "interactions.mmd")
    architecture_system_md = os.path.join(sys_dir, "architecture_system.md")

    write_text(integration_map, json.dumps(integration, indent=2))
    write_text(interactions_mmd, interactions_mmd_str)
    write_text(architecture_system_md, architecture_md_str)

    # Persist per-repo manifest for reuse
    try:
        write_text(os.path.join(sys_dir, "per_repo.json"), json.dumps([p.model_dump() for p in per_repo], indent=2))
    except Exception:
        pass

    # Post-process: enrich per-repo architecture MD with detected cross-repo relationships
    try:
        edges = integration.get("edges", []) if isinstance(integration, dict) else []
        for p in per_repo:
            try:
                repo_nid = f"{p.repo_type}:{p.owner}/{p.repo}".strip(':')
                related = [e for e in edges if e.get('from') == repo_nid or e.get('to') == repo_nid]
                if not related:
                    continue
                md_path = p.architecture_md_path
                content = ""
                try:
                    with open(md_path, 'r', encoding='utf-8') as f:
                        content = f.read()
                except Exception:
                    content = ""
                # Build relationships block
                rel_lines = ["\n## Cross-Repo Relationships", ""]
                for e in related:
                    etype = e.get('type', 'link')
                    frm = e.get('from', '')
                    to = e.get('to', '')
                    endpoint = e.get('endpoint') or e.get('event') or ''
                    if endpoint:
                        rel_lines.append(f"- {frm} → {to}: {etype} {endpoint}")
                    else:
                        rel_lines.append(f"- {frm} → {to}: {etype}")
                rel_lines.append("")
                rel_block = "\n".join(rel_lines)
                # Replace existing section header if present, otherwise append
                if "## Cross-Repo Relationships" in content:
                    # Keep content before the header, then inject new block at the end
                    # Simple approach: drop old section tail and append new block
                    head = content.split("## Cross-Repo Relationships", 1)[0].rstrip()
                    content = head + rel_block
                else:
                    content = (content.rstrip() + rel_block) if content else rel_block
                write_text(md_path, content)
            except Exception:
                continue
    except Exception:
        pass

    resp = MultiRepoAnalyzeResponse(
        systemId=system_id,
        per_repo=per_repo,
        system=SystemArtifacts(
            integration_map_path=integration_map,
            interactions_mmd_path=interactions_mmd,
            architecture_system_md_path=architecture_system_md,
        ),
        partial=(len(errors) > 0),
        errors=errors
    )
    total_duration = time.monotonic() - system_start
    logger.info(f"System analysis {system_id} completed in {total_duration:.2f}s ({len(per_repo)}/{len(req.repos)} repos succeeded)")
    return resp

@app.get("/api/system/artifacts")
async def get_system_artifacts(systemId: str = Query(..., alias="systemId")):
    sys_dir = get_system_dir(systemId)
    integration_map = os.path.join(sys_dir, "integration_map.json")
    interactions_mmd = os.path.join(sys_dir, "interactions.mmd")
    architecture_system_md = os.path.join(sys_dir, "architecture_system.md")

    def _read(path: str, default: str = ""):
        try:
            if os.path.exists(path):
                with open(path, 'r', encoding='utf-8') as f:
                    # Cap previews to 64KB
                    return f.read(64 * 1024)
        except Exception:
            return default
        return default

    previews = {
        "architecture_system_md": _read(architecture_system_md),
        "interactions_mmd": _read(interactions_mmd)
    }

    # Add timestamps and sizes for basic preview hints
    def _stat_info(path: str):
        try:
            if os.path.exists(path):
                st = os.stat(path)
                return {
                    "exists": True,
                    "last_modified": int(st.st_mtime),
                    "size": int(st.st_size),
                }
        except Exception:
            pass
        return {"exists": False}

    # Gather per-repo artifacts (prefer manifest if present)
    per_repo: List[Dict[str, Any]] = []
    manifest_path = os.path.join(sys_dir, "per_repo.json")
    used_manifest = False
    if os.path.exists(manifest_path):
        try:
            with open(manifest_path, 'r', encoding='utf-8') as f:
                items = json.load(f)
                if isinstance(items, list):
                    per_repo = items
                    used_manifest = True
        except Exception:
            per_repo = []
    if not per_repo:
        try:
            for fname in os.listdir(sys_dir):
                if not isinstance(fname, str):
                    continue
                if fname.startswith("architecture_") and fname.endswith(".md") and not fname.startswith("architecture_system"):
                    base = fname[len("architecture_"):-3]
                    owner_repo = base
                    parts = owner_repo.split('_', 1)
                    owner = parts[0] if len(parts) > 0 else ""
                    repo = parts[1] if len(parts) > 1 else ""
                    per_repo.append({
                        "owner": owner,
                        "repo": repo,
                        "repo_type": "",
                        "architecture_md_path": os.path.join(sys_dir, fname),
                        "architecture_mmd_path": os.path.join(sys_dir, f"architecture_{owner_repo}.mmd"),
                        "function_hierarchy_json_path": os.path.join(sys_dir, f"function_hierarchy_{owner_repo}.json"),
                        "function_summaries_json_path": os.path.join(sys_dir, f"function_summaries_{owner_repo}.json"),
                        "stakeholders_json_path": os.path.join(sys_dir, f"stakeholders_{owner_repo}.json"),
                        "business_logic_json_path": os.path.join(sys_dir, f"business-logic_{owner_repo}.json"),
                    })
        except Exception:
            pass

    # For UI download links, add proxy URLs for each artifact
    def _to_url(filename: str) -> str:
        return f"/api/system/artifacts/file?systemId={systemId}&file={filename}"

    def _add_urls(entry: Dict[str, Any]) -> Dict[str, Any]:
        out = dict(entry)
        try:
            if entry.get("architecture_md_path"):
                out["architecture_md_url"] = _to_url(os.path.basename(entry["architecture_md_path"]))
                # Add a small preview for UI (up to 32KB)
                try:
                    with open(entry["architecture_md_path"], 'r', encoding='utf-8') as f:
                        out["architecture_md_preview"] = f.read(32 * 1024)
                except Exception:
                    pass
            if entry.get("architecture_mmd_path"):
                out["architecture_mmd_url"] = _to_url(os.path.basename(entry["architecture_mmd_path"]))
            if entry.get("function_hierarchy_json_path"):
                out["function_hierarchy_json_url"] = _to_url(os.path.basename(entry["function_hierarchy_json_path"]))
            if entry.get("function_summaries_json_path"):
                out["function_summaries_json_url"] = _to_url(os.path.basename(entry["function_summaries_json_path"]))
            if entry.get("stakeholders_json_path"):
                out["stakeholders_json_url"] = _to_url(os.path.basename(entry["stakeholders_json_path"]))
            if entry.get("business_logic_json_path"):
                out["business_logic_json_url"] = _to_url(os.path.basename(entry["business_logic_json_path"]))
        except Exception:
            pass
        return out

    per_repo_with_urls = [_add_urls(p) for p in per_repo]

    return {
        "systemId": systemId,
        "per_repo": per_repo_with_urls,
        "system": {
            "integration_map_path": integration_map,
            "interactions_mmd_path": interactions_mmd,
            "architecture_system_md_path": architecture_system_md,
            "integration_map_url": _to_url("integration_map.json"),
            "interactions_mmd_url": _to_url("interactions.mmd"),
            "architecture_system_md_url": _to_url("architecture_system.md"),
        },
        "previews": previews,
        "meta": {
            "integration_map": _stat_info(integration_map),
            "interactions_mmd": _stat_info(interactions_mmd),
            "architecture_system_md": _stat_info(architecture_system_md),
        }
    }


@app.get("/api/system/artifacts/file")
async def get_system_artifact_file(systemId: str = Query(...), file: str = Query(...)):
    """Serve an artifact file for a system id in a safe manner."""
    base = Path(get_system_dir(systemId)).resolve()
    target = (base / file).resolve()
    # Prevent traversal
    if not str(target).startswith(str(base)) or not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")

    # Guess media type
    media = "application/octet-stream"
    if file.endswith(".md"):
        media = "text/markdown"
    elif file.endswith(".mmd") or file.endswith(".mermaid"):
        media = "text/plain"
    elif file.endswith(".json"):
        media = "application/json"
    return FileResponse(str(target), media_type=media, filename=file)

def generate_markdown_export(repo_url: str, pages: List[WikiPage]) -> str:
    """
    Generate Markdown export of wiki pages.

    Args:
        repo_url: The repository URL
        pages: List of wiki pages

    Returns:
        Markdown content as string
    """
    # Start with metadata
    markdown = f"# Wiki Documentation for {repo_url}\n\n"
    markdown += f"Generated on: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n"

    # Add table of contents
    markdown += "## Table of Contents\n\n"
    for page in pages:
        markdown += f"- [{page.title}](#{page.id})\n"
    markdown += "\n"

    # Add each page
    for page in pages:
        markdown += f"<a id='{page.id}'></a>\n\n"
        markdown += f"## {page.title}\n\n"



        # Add related pages
        if page.relatedPages and len(page.relatedPages) > 0:
            markdown += "### Related Pages\n\n"
            related_titles = []
            for related_id in page.relatedPages:
                # Find the title of the related page
                related_page = next((p for p in pages if p.id == related_id), None)
                if related_page:
                    related_titles.append(f"[{related_page.title}](#{related_id})")

            if related_titles:
                markdown += "Related topics: " + ", ".join(related_titles) + "\n\n"

        # Add page content
        markdown += f"{page.content}\n\n"
        markdown += "---\n\n"

    return markdown

def generate_json_export(repo_url: str, pages: List[WikiPage]) -> str:
    """
    Generate JSON export of wiki pages.

    Args:
        repo_url: The repository URL
        pages: List of wiki pages

    Returns:
        JSON content as string
    """
    # Create a dictionary with metadata and pages
    export_data = {
        "metadata": {
            "repository": repo_url,
            "generated_at": datetime.now().isoformat(),
            "page_count": len(pages)
        },
        "pages": [page.model_dump() for page in pages]
    }

    # Convert to JSON string with pretty formatting
    return json.dumps(export_data, indent=2)

# Import the simplified chat implementation
from api.simple_chat import chat_completions_stream
from api.websocket_wiki import handle_websocket_chat
from api.data_pipeline import (
    detect_cross_repo_interactions,
    generate_interactions_mermaid,
    generate_architecture_system_md,
    generate_per_repo_artifacts,
)

# Add the chat_completions_stream endpoint to the main app
app.add_api_route("/chat/completions/stream", chat_completions_stream, methods=["POST"])

# Add the WebSocket endpoint
app.add_websocket_route("/ws/chat", handle_websocket_chat)

# --- Wiki Cache Helper Functions ---

WIKI_CACHE_DIR = os.path.join(get_adalflow_default_root_path(), "wikicache")
os.makedirs(WIKI_CACHE_DIR, exist_ok=True)

def get_wiki_cache_path(owner: str, repo: str, repo_type: str, language: str) -> str:
    """Generates the file path for a given wiki cache."""
    filename = f"deepwiki_cache_{repo_type}_{owner}_{repo}_{language}.json"
    return os.path.join(WIKI_CACHE_DIR, filename)

async def read_wiki_cache(owner: str, repo: str, repo_type: str, language: str) -> Optional[WikiCacheData]:
    """Reads wiki cache data from the file system."""
    cache_path = get_wiki_cache_path(owner, repo, repo_type, language)
    if os.path.exists(cache_path):
        try:
            with open(cache_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
                return WikiCacheData(**data)
        except Exception as e:
            logger.error(f"Error reading wiki cache from {cache_path}: {e}")
            return None
    return None

async def save_wiki_cache(data: WikiCacheRequest) -> bool:
    """Saves wiki cache data to the file system."""
    cache_path = get_wiki_cache_path(data.repo.owner, data.repo.repo, data.repo.type, data.language)
    logger.info(f"Attempting to save wiki cache. Path: {cache_path}")
    try:
        payload = WikiCacheData(
            wiki_structure=data.wiki_structure,
            generated_pages=data.generated_pages,
            repo=data.repo,
            provider=data.provider,
            model=data.model
        )
        # Log size of data to be cached for debugging (avoid logging full content if large)
        try:
            payload_json = payload.model_dump_json()
            payload_size = len(payload_json.encode('utf-8'))
            logger.info(f"Payload prepared for caching. Size: {payload_size} bytes.")
        except Exception as ser_e:
            logger.warning(f"Could not serialize payload for size logging: {ser_e}")


        logger.info(f"Writing cache file to: {cache_path}")
        with open(cache_path, 'w', encoding='utf-8') as f:
            json.dump(payload.model_dump(), f, indent=2)
        logger.info(f"Wiki cache successfully saved to {cache_path}")
        return True
    except IOError as e:
        logger.error(f"IOError saving wiki cache to {cache_path}: {e.strerror} (errno: {e.errno})", exc_info=True)
        return False
    except Exception as e:
        logger.error(f"Unexpected error saving wiki cache to {cache_path}: {e}", exc_info=True)
        return False

# --- Wiki Cache API Endpoints ---

@app.get("/api/wiki_cache", response_model=Optional[WikiCacheData])
async def get_cached_wiki(
    owner: str = Query(..., description="Repository owner"),
    repo: str = Query(..., description="Repository name"),
    repo_type: str = Query(..., description="Repository type (e.g., github, gitlab)"),
    language: str = Query(..., description="Language of the wiki content")
):
    """
    Retrieves cached wiki data (structure and generated pages) for a repository.
    """
    # Language validation
    supported_langs = configs["lang_config"]["supported_languages"]
    if not supported_langs.__contains__(language):
        language = configs["lang_config"]["default"]

    logger.info(f"Attempting to retrieve wiki cache for {owner}/{repo} ({repo_type}), lang: {language}")
    cached_data = await read_wiki_cache(owner, repo, repo_type, language)
    if cached_data:
        return cached_data
    else:
        # Return 200 with null body if not found, as frontend expects this behavior
        # Or, raise HTTPException(status_code=404, detail="Wiki cache not found") if preferred
        logger.info(f"Wiki cache not found for {owner}/{repo} ({repo_type}), lang: {language}")
        return None

@app.post("/api/wiki_cache")
async def store_wiki_cache(request_data: WikiCacheRequest):
    """
    Stores generated wiki data (structure and pages) to the server-side cache.
    """
    # Language validation
    supported_langs = configs["lang_config"]["supported_languages"]

    if not supported_langs.__contains__(request_data.language):
        request_data.language = configs["lang_config"]["default"]

    logger.info(f"Attempting to save wiki cache for {request_data.repo.owner}/{request_data.repo.repo} ({request_data.repo.type}), lang: {request_data.language}")
    success = await save_wiki_cache(request_data)
    if success:
        return {"message": "Wiki cache saved successfully"}
    else:
        raise HTTPException(status_code=500, detail="Failed to save wiki cache")

@app.delete("/api/wiki_cache")
async def delete_wiki_cache(
    owner: str = Query(..., description="Repository owner"),
    repo: str = Query(..., description="Repository name"),
    repo_type: str = Query(..., description="Repository type (e.g., github, gitlab)"),
    language: str = Query(..., description="Language of the wiki content"),
    authorization_code: Optional[str] = Query(None, description="Authorization code")
):
    """
    Deletes a specific wiki cache from the file system.
    """
    # Language validation
    supported_langs = configs["lang_config"]["supported_languages"]
    if not supported_langs.__contains__(language):
        raise HTTPException(status_code=400, detail="Language is not supported")

    if WIKI_AUTH_MODE:
        logger.info("check the authorization code")
        if WIKI_AUTH_CODE != authorization_code:
            raise HTTPException(status_code=401, detail="Authorization code is invalid")

    logger.info(f"Attempting to delete wiki cache for {owner}/{repo} ({repo_type}), lang: {language}")
    cache_path = get_wiki_cache_path(owner, repo, repo_type, language)

    if os.path.exists(cache_path):
        try:
            os.remove(cache_path)
            logger.info(f"Successfully deleted wiki cache: {cache_path}")
            return {"message": f"Wiki cache for {owner}/{repo} ({language}) deleted successfully"}
        except Exception as e:
            logger.error(f"Error deleting wiki cache {cache_path}: {e}")
            raise HTTPException(status_code=500, detail=f"Failed to delete wiki cache: {str(e)}")
    else:
        logger.warning(f"Wiki cache not found, cannot delete: {cache_path}")
        raise HTTPException(status_code=404, detail="Wiki cache not found")

@app.get("/health")
async def health_check():
    """Health check endpoint for Docker and monitoring"""
    return {
        "status": "healthy",
        "timestamp": datetime.now().isoformat(),
        "service": "deepwiki-api"
    }

@app.get("/")
async def root():
    """Root endpoint to check if the API is running and list available endpoints dynamically."""
    # Collect routes dynamically from the FastAPI app
    endpoints = {}
    for route in app.routes:
        if hasattr(route, "methods") and hasattr(route, "path"):
            # Skip docs and static routes
            if route.path in ["/openapi.json", "/docs", "/redoc", "/favicon.ico"]:
                continue
            # Group endpoints by first path segment
            path_parts = route.path.strip("/").split("/")
            group = path_parts[0].capitalize() if path_parts[0] else "Root"
            method_list = list(route.methods - {"HEAD", "OPTIONS"})
            for method in method_list:
                endpoints.setdefault(group, []).append(f"{method} {route.path}")

    # Optionally, sort endpoints for readability
    for group in endpoints:
        endpoints[group].sort()

    return {
        "message": "Welcome to Streaming API",
        "version": "1.0.0",
        "endpoints": endpoints
    }

# --- Processed Projects Endpoint --- (New Endpoint)
@app.get("/api/processed_projects", response_model=List[ProcessedProjectEntry])
async def get_processed_projects():
    """
    Lists all processed projects found in the wiki cache directory.
    Projects are identified by files named like: deepwiki_cache_{repo_type}_{owner}_{repo}_{language}.json
    """
    project_entries: List[ProcessedProjectEntry] = []
    # WIKI_CACHE_DIR is already defined globally in the file

    try:
        if not os.path.exists(WIKI_CACHE_DIR):
            logger.info(f"Cache directory {WIKI_CACHE_DIR} not found. Returning empty list.")
            return []

        logger.info(f"Scanning for project cache files in: {WIKI_CACHE_DIR}")
        filenames = await asyncio.to_thread(os.listdir, WIKI_CACHE_DIR) # Use asyncio.to_thread for os.listdir

        for filename in filenames:
            if filename.startswith("deepwiki_cache_") and filename.endswith(".json"):
                file_path = os.path.join(WIKI_CACHE_DIR, filename)
                try:
                    stats = await asyncio.to_thread(os.stat, file_path) # Use asyncio.to_thread for os.stat
                    parts = filename.replace("deepwiki_cache_", "").replace(".json", "").split('_')

                    # Expecting repo_type_owner_repo_language
                    # Example: deepwiki_cache_github_AsyncFuncAI_deepwiki-open_en.json
                    # parts = [github, AsyncFuncAI, deepwiki-open, en]
                    if len(parts) >= 4:
                        repo_type = parts[0]
                        owner = parts[1]
                        language = parts[-1] # language is the last part
                        repo = "_".join(parts[2:-1]) # repo can contain underscores

                        project_entries.append(
                            ProcessedProjectEntry(
                                id=filename,
                                owner=owner,
                                repo=repo,
                                name=f"{owner}/{repo}",
                                repo_type=repo_type,
                                submittedAt=int(stats.st_mtime * 1000), # Convert to milliseconds
                                language=language
                            )
                        )
                    else:
                        logger.warning(f"Could not parse project details from filename: {filename}")
                except Exception as e:
                    logger.error(f"Error processing file {file_path}: {e}")
                    continue # Skip this file on error

        # Sort by most recent first
        project_entries.sort(key=lambda p: p.submittedAt, reverse=True)
        logger.info(f"Found {len(project_entries)} processed project entries.")
        return project_entries

    except Exception as e:
        logger.error(f"Error listing processed projects from {WIKI_CACHE_DIR}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to list processed projects from server cache.")
