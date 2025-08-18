import os
import logging
from pathlib import Path
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from typing import List, Optional, Dict, Any, Literal
import json
from datetime import datetime
from pydantic import BaseModel, Field
import google.generativeai as genai
import asyncio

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

# Startup and shutdown event handlers
@app.on_event("startup")
async def startup_event():
    """Initialize background services on startup"""
    # Validate environment configuration
    validation_results = validate_environment()
    
    if not validation_results["valid"]:
        logger.error("Environment validation failed. Some features may not work correctly.")
        for error in validation_results["errors"]:
            logger.error(f"Environment error: {error}")
    else:
        logger.info("Environment validation passed")
    
    # Start background scheduler
    await start_scheduler()

@app.on_event("shutdown")
async def shutdown_event():
    """Clean up background services on shutdown"""
    await stop_scheduler()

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
from api.multi_repo import (
    MultiRepoRequest, 
    WorkspaceResponse, 
    workspace_builder,
    get_session_id,
    is_workspace_owner
)
from api.scheduler import start_scheduler, stop_scheduler
from api.rate_limiter import check_multi_repo_rate_limit, get_multi_repo_rate_limit_info
from api.feature_flags import (
    is_multi_repo_enabled,
    is_workspace_management_enabled,
    get_multi_repo_max_repos,
    is_multi_repo_rate_limiting_enabled,
    get_max_workspaces_per_user,
    feature_flags
)
from api.workspace_validator import get_workspace_validator
from api.env_validator import validate_environment

@app.get("/lang/config")
async def get_lang_config():
    return configs["lang_config"]

@app.get("/auth/status")
async def get_auth_status():
    """
    Check if authentication is required for the wiki.
    """
    return {"auth_required": WIKI_AUTH_MODE}

@app.get("/features/status")
async def get_feature_status(http_request: Request):
    """
    Get the status of available features for the current user.
    """
    session_id = get_session_id(http_request)
    
    return {
        "multi_repo_ingestion": {
            "enabled": is_multi_repo_enabled(session_id),
            "max_repos": get_multi_repo_max_repos(),
            "rate_limiting": is_multi_repo_rate_limiting_enabled()
        },
        "workspace_management": {
            "enabled": is_workspace_management_enabled(session_id),
            "max_workspaces": get_max_workspaces_per_user()
        }
    }

@app.get("/admin/features")
async def get_all_feature_flags(authorization_code: Optional[str] = Query(None, description="Admin authorization code")):
    """
    Get all feature flags and their configurations (admin only).
    """
    # Check admin authorization
    if WIKI_AUTH_MODE and WIKI_AUTH_CODE != authorization_code:
        raise HTTPException(status_code=401, detail="Admin authorization required")
    
    return feature_flags.list_flags()

@app.post("/admin/features/{flag_name}")
async def update_feature_flag(
    flag_name: str,
    updates: Dict[str, Any],
    authorization_code: Optional[str] = Query(None, description="Admin authorization code")
):
    """
    Update a feature flag configuration (admin only).
    """
    # Check admin authorization
    if WIKI_AUTH_MODE and WIKI_AUTH_CODE != authorization_code:
        raise HTTPException(status_code=401, detail="Admin authorization required")
    
    try:
        # Validate flag name
        from api.feature_flags import FeatureFlag
        flag = next((f for f in FeatureFlag if f.value == flag_name), None)
        if not flag:
            raise HTTPException(status_code=404, detail=f"Feature flag '{flag_name}' not found")
        
        # Update the flag
        feature_flags.update_flag(flag, **updates)
        feature_flags.save_flags_to_file()
        
        return {"message": f"Feature flag '{flag_name}' updated successfully", "updates": updates}
        
    except Exception as e:
        logger.error(f"Error updating feature flag {flag_name}: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to update feature flag: {str(e)}")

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
                        Model(id="gemini-2.5-flash", name="Gemini 2.5 Flash")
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
# --- Multi-Repository Ingestion Endpoints ---
@app.post("/api/multi-repo/ingest", response_model=WorkspaceResponse)
async def ingest_multi_repo(request: MultiRepoRequest, http_request: Request):
    """
    Ingest multiple repositories by creating a fusion workspace.
    
    This endpoint creates a temporary workspace that combines multiple repositories
    under subdirectories, then returns the workspace path for processing through
    the existing single-repo pipeline.
    
    Args:
        request: MultiRepoRequest containing list of repos and options
    
    Returns:
        WorkspaceResponse with workspace details and path
    """
    try:
        # Get session ID for ownership tracking and rate limiting
        session_id = get_session_id(http_request)
        
        # Check if multi-repo feature is enabled
        if not is_multi_repo_enabled(session_id):
            raise HTTPException(
                status_code=403,
                detail="Multi-repository ingestion is currently disabled. Please try again later or contact support."
            )
        
        # Validate repository count against feature flag limits
        max_repos = get_multi_repo_max_repos()
        if len(request.repos) > max_repos:
            raise HTTPException(
                status_code=400,
                detail=f"Too many repositories. Maximum allowed: {max_repos}, requested: {len(request.repos)}"
            )
        
        logger.info(f"Starting multi-repo ingestion for {len(request.repos)} repositories")
        
        # Check rate limit (if enabled by feature flag)
        if is_multi_repo_rate_limiting_enabled() and not check_multi_repo_rate_limit(session_id):
            rate_info = get_multi_repo_rate_limit_info(session_id)
            reset_time = datetime.fromtimestamp(rate_info["reset"]).strftime("%H:%M:%S")
            raise HTTPException(
                status_code=429,
                detail=f"Rate limit exceeded. You can create {rate_info['remaining']} more workspaces. Limit resets at {reset_time}.",
                headers={
                    "X-RateLimit-Limit": str(rate_info["limit"]),
                    "X-RateLimit-Remaining": str(rate_info["remaining"]),
                    "X-RateLimit-Reset": str(rate_info["reset"])
                }
            )
        
        # Create fusion workspace with timeout
        try:
            response = await asyncio.wait_for(
                workspace_builder.create_fusion_workspace(request, session_id),
                timeout=1800  # 30 minutes timeout for workspace creation
            )
        except asyncio.TimeoutError:
            logger.error(f"Workspace creation timed out after 30 minutes for session {session_id[:8]}...")
            raise HTTPException(
                status_code=408,
                detail="Workspace creation timed out. Please try with fewer repositories or smaller repositories."
            )
        
        # Add rate limit headers to successful response
        rate_info = get_multi_repo_rate_limit_info(session_id)
        logger.info(f"Multi-repo workspace created: {response.workspace_id} (processed: {response.repos_processed}/{response.total_repos})")
        return response
        
    except ValueError as e:
        logger.error(f"Validation error in multi-repo ingestion: {str(e)}")
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        # Re-raise HTTP exceptions (like rate limiting) as-is
        raise
    except Exception as e:
        logger.error(f"Unexpected error in multi-repo ingestion: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to create fusion workspace: {str(e)}")

@app.delete("/api/multi-repo/workspace/{workspace_id}")
async def delete_workspace(workspace_id: str, http_request: Request):
    """
    Delete a specific multi-repo workspace.
    
    Args:
        workspace_id: The workspace ID to delete
    
    Returns:
        Success message
    """
    try:
        # Get session ID for access control
        session_id = get_session_id(http_request)
        
        # Check if workspace management is enabled
        if not is_workspace_management_enabled(session_id):
            raise HTTPException(
                status_code=403,
                detail="Workspace management is currently disabled."
            )
        
        workspace_path = Path(workspace_builder.workspace_root) / workspace_id
        
        if not workspace_path.exists():
            raise HTTPException(status_code=404, detail=f"Workspace {workspace_id} not found")
        
        # Check ownership
        if not is_workspace_owner(workspace_id, session_id, workspace_builder.workspace_root):
            raise HTTPException(status_code=403, detail="Access denied: You don't own this workspace")
        
        # Remove the workspace
        import shutil
        shutil.rmtree(workspace_path)
        
        logger.info(f"Deleted workspace: {workspace_id} by session: {session_id[:8]}...")
        return {"message": f"Workspace {workspace_id} deleted successfully"}
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting workspace {workspace_id}: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to delete workspace: {str(e)}")

@app.get("/api/multi-repo/workspaces")
async def list_user_workspaces(http_request: Request):
    """
    List workspaces owned by the current session.
    
    Returns:
        List of workspace metadata for user's workspaces
    """
    try:
        session_id = get_session_id(http_request)
        
        # Check if workspace management is enabled
        if not is_workspace_management_enabled(session_id):
            raise HTTPException(
                status_code=403,
                detail="Workspace management is currently disabled."
            )
        user_workspaces = []
        
        workspace_root = Path(workspace_builder.workspace_root)
        if not workspace_root.exists():
            return {"workspaces": []}
        
        for workspace_dir in workspace_root.iterdir():
            if not workspace_dir.is_dir():
                continue
            
            if is_workspace_owner(workspace_dir.name, session_id, workspace_root):
                metadata_file = workspace_dir / ".deepwiki_metadata.json"
                if metadata_file.exists():
                    try:
                        with open(metadata_file, 'r') as f:
                            metadata = json.load(f)
                        
                        # Calculate current size
                        size_bytes = sum(
                            f.stat().st_size 
                            for f in workspace_dir.rglob('*') 
                            if f.is_file()
                        )
                        size_mb = round(size_bytes / (1024 * 1024), 2)
                        
                        user_workspaces.append({
                            "workspace_id": workspace_dir.name,
                            "created_at": metadata.get("created_at"),
                            "expires_at": metadata.get("expires_at"),
                            "size_mb": size_mb,
                            "repo_count": len(metadata.get("repos", [])),
                            "repos": [repo.get("url", "unknown") for repo in metadata.get("repos", [])]
                        })
                    except Exception as e:
                        logger.warning(f"Error reading workspace metadata for {workspace_dir.name}: {e}")
        
        # Sort by creation time (newest first)
        user_workspaces.sort(key=lambda w: w.get("created_at", ""), reverse=True)
        
        return {"workspaces": user_workspaces}
        
    except Exception as e:
        logger.error(f"Error listing user workspaces: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to list workspaces: {str(e)}")

@app.post("/api/multi-repo/cleanup")
async def cleanup_workspaces():
    """
    Manually trigger cleanup of expired workspaces.
    
    Returns:
        List of cleaned workspace IDs
    """
    try:
        cleaned = await workspace_builder.cleanup_expired_workspaces()
        logger.info(f"Cleaned up {len(cleaned)} expired workspaces")
        return {"cleaned": cleaned, "count": len(cleaned)}
        
    except Exception as e:
        logger.error(f"Error during workspace cleanup: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Cleanup failed: {str(e)}")

@app.get("/api/multi-repo/workspace/{workspace_id}/health")
async def check_workspace_health(workspace_id: str, http_request: Request):
    """
    Check the health and validation status of a specific workspace.
    
    Args:
        workspace_id: The workspace ID to validate
    
    Returns:
        Detailed validation report
    """
    try:
        session_id = get_session_id(http_request)
        
        # Check if workspace management is enabled
        if not is_workspace_management_enabled(session_id):
            raise HTTPException(
                status_code=403,
                detail="Workspace health checks are currently disabled."
            )
        
        # Check ownership (optional - can be made more permissive for health checks)
        if not is_workspace_owner(workspace_id, session_id, workspace_builder.workspace_root):
            # For health checks, we might want to be more permissive
            # or provide limited information for non-owners
            logger.warning(f"Health check requested for workspace {workspace_id} by non-owner {session_id[:8]}...")
        
        validator = get_workspace_validator()
        validation_report = validator.validate_workspace(workspace_id)
        
        logger.info(f"Health check completed for workspace {workspace_id}: {validation_report['status']}")
        return validation_report
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error checking workspace health for {workspace_id}: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Health check failed: {str(e)}")

@app.get("/api/multi-repo/health/all")
async def check_all_workspaces_health(authorization_code: Optional[str] = Query(None, description="Admin authorization code")):
    """
    Check health of all workspaces (admin only).
    
    Returns:
        Summary report of all workspace health statuses
    """
    try:
        # Check admin authorization
        if WIKI_AUTH_MODE and WIKI_AUTH_CODE != authorization_code:
            raise HTTPException(status_code=401, detail="Admin authorization required")
        
        validator = get_workspace_validator()
        health_report = validator.validate_all_workspaces()
        
        logger.info(f"Global health check completed: {health_report['summary']}")
        return health_report
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error during global health check: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Global health check failed: {str(e)}")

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
