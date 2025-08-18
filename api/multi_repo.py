"""
Multi-repository ingestion module for DeepWiki-Open.
Creates fusion workspaces that combine multiple repositories for processing.
"""

import os
import re
import json
import asyncio
import shutil
import logging
import subprocess
from pathlib import Path
from typing import List, Dict, Optional, Tuple, Any
from datetime import datetime, timedelta
from uuid import uuid4
from urllib.parse import urlparse
from concurrent.futures import ThreadPoolExecutor
from fastapi import Request
import hashlib

from pydantic import BaseModel, Field, validator
from api.data_pipeline import download_repo

logger = logging.getLogger(__name__)

def get_session_id(request: Request) -> str:
    """Generate or retrieve a session ID for workspace ownership tracking"""
    # Try to get existing session from headers
    session_id = request.headers.get("x-session-id")
    if session_id:
        return session_id
    
    # Try to get from client IP + user agent as fallback
    client_ip = request.client.host if request.client else "unknown"
    user_agent = request.headers.get("user-agent", "unknown")
    
    # Create a simple session ID from client info
    session_data = f"{client_ip}:{user_agent}:{datetime.now().date()}"
    session_id = hashlib.md5(session_data.encode()).hexdigest()[:16]
    
    return session_id

def is_workspace_owner(workspace_id: str, session_id: str, workspace_root: Path) -> bool:
    """Check if the session owns the workspace"""
    metadata_file = workspace_root / workspace_id / ".deepwiki_metadata.json"
    
    if not metadata_file.exists():
        return False
    
    try:
        with open(metadata_file, 'r') as f:
            metadata = json.load(f)
        
        # Check if session matches
        return metadata.get("session_id") == session_id
    except Exception as e:
        logger.warning(f"Error checking workspace ownership: {e}")
        return False

# Configuration constants
MAX_REPOS_PER_REQUEST = int(os.getenv("DEEPWIKI_MAX_REPOS_PER_REQUEST", "10"))
MAX_WORKSPACE_SIZE_MB = int(os.getenv("DEEPWIKI_WORKSPACE_MAX_SIZE_MB", "1000"))
WORKSPACE_TTL_HOURS = int(os.getenv("DEEPWIKI_WORKSPACE_TTL_HOURS", "24"))
WORKSPACE_ROOT = os.getenv("DEEPWIKI_WORKSPACE_ROOT", 
                           os.path.expanduser("~/.adalflow/workspaces"))
CONCURRENT_CLONES = int(os.getenv("DEEPWIKI_CONCURRENT_CLONES", "3"))
CLONE_TIMEOUT_SECONDS = int(os.getenv("DEEPWIKI_CLONE_TIMEOUT_SECONDS", "300"))
CLONE_DEPTH = int(os.getenv("DEEPWIKI_CLONE_DEPTH", "1"))

# Security patterns
FORBIDDEN_URL_PATTERNS = [
    r'^file://',
    r'^ftp://',
    r'^sftp://',
    r'^ssh://',
    r'localhost',
    r'127\.0\.0\.1',
    r'0\.0\.0\.0',
    r'192\.168\.',
    r'10\.',
    r'172\.(1[6-9]|2[0-9]|3[01])\.'
]

class RepoInput(BaseModel):
    """Model for individual repository input"""
    url: str = Field(..., description="Repository URL or local path")
    type: str = Field("github", description="Repository type (github, gitlab, bitbucket, local)")
    token: Optional[str] = Field(None, description="Access token for private repositories")
    branch: Optional[str] = Field(None, description="Branch to clone (default: main/master)")
    
    @validator('url')
    def validate_url(cls, v):
        # Check for forbidden patterns
        for pattern in FORBIDDEN_URL_PATTERNS:
            if re.search(pattern, v, re.IGNORECASE):
                raise ValueError(f"Forbidden URL pattern: {v}")
        
        # Validate URL length
        if len(v) > 2048:
            raise ValueError("URL too long (max 2048 characters)")
        
        # Basic URL validation
        if v.startswith(("http://", "https://")):
            parsed = urlparse(v)
            if not parsed.netloc:
                raise ValueError(f"Invalid URL: {v}")
        elif not os.path.exists(v):
            # Local path validation
            raise ValueError(f"Local path does not exist: {v}")
        
        return v

class MultiRepoRequest(BaseModel):
    """Model for multi-repository ingestion request"""
    repos: List[RepoInput] = Field(..., description="List of repositories to process")
    workspace_id: Optional[str] = Field(None, description="Optional workspace ID for idempotency")
    options: Optional[Dict[str, Any]] = Field(default_factory=dict, description="Processing options")
    
    @validator('repos')
    def validate_repos(cls, v):
        if not v:
            raise ValueError("At least one repository is required")
        
        # Use feature flag limit instead of hardcoded constant
        try:
            from api.feature_flags import get_multi_repo_max_repos
            max_repos = get_multi_repo_max_repos()
        except ImportError:
            # Fallback to environment variable if feature flags not available
            max_repos = MAX_REPOS_PER_REQUEST
        
        if len(v) > max_repos:
            raise ValueError(f"Too many repositories (max {max_repos})")
        
        # Check for duplicates
        urls = [repo.url for repo in v]
        if len(urls) != len(set(urls)):
            raise ValueError("Duplicate repository URLs detected")
        
        return v

class WorkspaceResponse(BaseModel):
    """Model for workspace creation response"""
    workspace_id: str
    workspace_path: str
    repos_processed: int
    repos_failed: int
    total_repos: int
    total_size_mb: float
    expires_at: str
    status: str
    warnings: Optional[List[str]] = None
    details: Optional[Dict[str, Any]] = None

class WorkspaceBuilder:
    """Handles creation and management of fusion workspaces"""
    
    def __init__(self):
        self.workspace_root = Path(WORKSPACE_ROOT)
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        self.executor = ThreadPoolExecutor(max_workers=CONCURRENT_CLONES)
    
    def _slugify(self, url: str, index: int) -> str:
        """Generate a filesystem-safe slug from a repository URL"""
        if url.startswith(("http://", "https://")):
            parts = url.rstrip("/").split("/")
            
            # Extract meaningful name from URL
            if "github.com" in url or "gitlab.com" in url or "bitbucket.org" in url:
                # Format: owner_repo
                if len(parts) >= 2:
                    owner = parts[-2]
                    repo = parts[-1].replace(".git", "")
                    return f"{owner}_{repo}"
            
            # Fallback to last path component
            if parts:
                return parts[-1].replace(".git", "")
        else:
            # Local path
            path = Path(url)
            return path.name
        
        # Ultimate fallback
        return f"repo_{index}"
    
    def _sanitize_slug(self, slug: str) -> str:
        """Sanitize slug for filesystem safety"""
        # Replace problematic characters
        slug = re.sub(r'[^\w\-_]', '_', slug)
        # Remove leading/trailing underscores
        slug = slug.strip('_')
        # Limit length
        if len(slug) > 50:
            slug = slug[:50]
        return slug or "repo"
    
    def _redact_secrets(self, message: str) -> str:
        """Redact sensitive information from log messages"""
        patterns = [
            (r'ghp_[a-zA-Z0-9]{36}', 'ghp_***'),
            (r'glpat-[a-zA-Z0-9]{20}', 'glpat-***'),
            (r'ghs_[a-zA-Z0-9]{36}', 'ghs_***'),
            (r'gitlab\+deploy-token-\d+:[a-zA-Z0-9_\-]+', 'gitlab+deploy-token-***'),
            (r'Bearer [a-zA-Z0-9-._~+/]+=*', 'Bearer ***'),
            (r'token=[a-zA-Z0-9_\-]+', 'token=***'),
            (r'api_key=[a-zA-Z0-9_\-]+', 'api_key=***')
        ]
        
        for pattern, replacement in patterns:
            message = re.sub(pattern, replacement, message, flags=re.IGNORECASE)
        
        return message
    
    async def _clone_repo(self, repo: RepoInput, target_dir: Path, index: int, max_retries: int = 2) -> Dict[str, Any]:
        """Clone or copy a single repository"""
        result = {
            "url": repo.url,
            "slug": self._slugify(repo.url, index),
            "status": "pending",
            "size_mb": 0,
            "error": None,
            "attempts": 0,
            "duration_seconds": 0
        }
        
        start_time = datetime.now()
        
        # Retry loop with exponential backoff
        last_error = None
        
        for attempt in range(max_retries + 1):
            attempt_start = datetime.now()
            result["attempts"] = attempt + 1
            
            try:
                # Generate unique slug
                slug = self._sanitize_slug(result["slug"])
                final_target = target_dir / slug
                
                # Handle collisions
                counter = 0
                while final_target.exists():
                    counter += 1
                    final_target = target_dir / f"{slug}_{counter}"
                
                result["slug"] = final_target.name
                
                if repo.url.startswith(("http://", "https://")):
                    # Remote repository - clone it
                    logger.info(f"Cloning {self._redact_secrets(repo.url)} to {final_target} (attempt {attempt + 1})")
                    
                    # Use the existing download_repo function
                    await asyncio.get_event_loop().run_in_executor(
                        self.executor,
                        download_repo,
                        repo.url,
                        str(final_target),
                        repo.type,
                        repo.token
                    )
                else:
                    # Local repository - copy it
                    logger.info(f"Copying local repository {repo.url} to {final_target} (attempt {attempt + 1})")
                    
                    def copy_local():
                        shutil.copytree(
                            repo.url, 
                            final_target,
                            ignore=shutil.ignore_patterns('.git', '__pycache__', '*.pyc', '.DS_Store')
                        )
                    
                    await asyncio.get_event_loop().run_in_executor(
                        self.executor,
                        copy_local
                    )
                
                # Calculate size
                size_bytes = sum(
                    f.stat().st_size 
                    for f in final_target.rglob('*') 
                    if f.is_file()
                )
                result["size_mb"] = round(size_bytes / (1024 * 1024), 2)
                result["status"] = "success"
                result["duration_seconds"] = round((datetime.now() - start_time).total_seconds(), 2)
                
                logger.info(f"Successfully processed {result['slug']} ({result['size_mb']} MB) in {result['duration_seconds']}s")
                break
                
            except Exception as e:
                last_error = e
                error_msg = self._redact_secrets(str(e))
                
                if attempt < max_retries:
                    # Exponential backoff: wait 2^attempt seconds
                    wait_time = 2 ** attempt
                    logger.warning(f"Attempt {attempt + 1} failed for {result['slug']}: {error_msg}. Retrying in {wait_time}s...")
                    await asyncio.sleep(wait_time)
                    
                    # Clean up partial clone on retry
                    if final_target.exists():
                        try:
                            shutil.rmtree(final_target)
                        except Exception as cleanup_error:
                            logger.warning(f"Failed to clean up partial clone: {cleanup_error}")
                else:
                    # Final attempt failed
                    result["duration_seconds"] = round((datetime.now() - start_time).total_seconds(), 2)
                    logger.error(f"All {max_retries + 1} attempts failed for {result['slug']}: {error_msg} (total time: {result['duration_seconds']}s)")
                    result["status"] = "failed"
                    result["error"] = error_msg
        
        # Set final duration if not already set
        if result["duration_seconds"] == 0:
            result["duration_seconds"] = round((datetime.now() - start_time).total_seconds(), 2)
        
        return result
    
    async def create_fusion_workspace(self, request: MultiRepoRequest, session_id: str = None) -> WorkspaceResponse:
        """Create a fusion workspace combining multiple repositories"""
        
        # Generate workspace ID
        workspace_id = request.workspace_id or f"ws_{uuid4().hex[:12]}"
        workspace_path = self.workspace_root / workspace_id
        
        # Check if workspace already exists (idempotency)
        if workspace_path.exists() and request.workspace_id:
            logger.info(f"Workspace {workspace_id} already exists, returning existing")
            return self._get_workspace_info(workspace_id, workspace_path)
        
        # Create workspace directory
        workspace_path.mkdir(parents=True, exist_ok=True)
        
        # Store metadata
        metadata = {
            "workspace_id": workspace_id,
            "created_at": datetime.now().isoformat(),
            "expires_at": (datetime.now() + timedelta(hours=WORKSPACE_TTL_HOURS)).isoformat(),
            "session_id": session_id,
            "repos": []
        }
        
        try:
            # Process repositories concurrently
            semaphore = asyncio.Semaphore(CONCURRENT_CLONES)
            
            async def process_with_semaphore(repo: RepoInput, index: int):
                async with semaphore:
                    return await self._clone_repo(repo, workspace_path, index)
            
            # Clone all repositories
            tasks = [
                process_with_semaphore(repo, i) 
                for i, repo in enumerate(request.repos)
            ]
            
            results = await asyncio.gather(*tasks, return_exceptions=True)
            
            # Process results
            total_size_mb = 0
            successful_repos = 0
            failed_repos = 0
            warnings = []
            
            for result in results:
                if isinstance(result, Exception):
                    logger.error(f"Repository processing failed: {result}")
                    failed_repos += 1
                    metadata["repos"].append({
                        "url": "unknown",
                        "slug": "unknown",
                        "status": "failed",
                        "size_mb": 0,
                        "error": str(result)
                    })
                else:
                    metadata["repos"].append(result)
                    if result["status"] == "success":
                        successful_repos += 1
                        total_size_mb += result["size_mb"]
                    else:
                        failed_repos += 1
                        warnings.append(f"Repository {result['url']} failed: {result.get('error', 'Unknown error')}")
            
            # Check if we have at least one successful repository
            if successful_repos == 0:
                raise ValueError(f"All {len(request.repos)} repositories failed to process. Cannot create workspace.")
            
            # Add warning if some repos failed
            if failed_repos > 0:
                warnings.append(f"{failed_repos} out of {len(request.repos)} repositories failed to process.")
            
            # Check size limit
            if total_size_mb > MAX_WORKSPACE_SIZE_MB:
                raise ValueError(f"Workspace size ({total_size_mb} MB) exceeds limit ({MAX_WORKSPACE_SIZE_MB} MB)")
            
            # Initialize git repository in workspace (even with partial failures)
            logger.info(f"Initializing git repository in {workspace_path}")
            try:
                self._init_git_repo(workspace_path)
            except Exception as e:
                logger.warning(f"Git initialization failed: {e}")
                warnings.append("Git repository initialization failed - workspace may not work properly with some features")
            
            # Save metadata
            metadata_file = workspace_path / ".deepwiki_metadata.json"
            with open(metadata_file, 'w') as f:
                json.dump(metadata, f, indent=2)
            
            # Determine status
            if successful_repos == len(request.repos):
                status = "ready"
            elif successful_repos > 0:
                status = "partial"
            else:
                status = "failed"
            
            # Create response
            response = WorkspaceResponse(
                workspace_id=workspace_id,
                workspace_path=str(workspace_path),
                repos_processed=successful_repos,
                repos_failed=failed_repos,
                total_repos=len(request.repos),
                total_size_mb=round(total_size_mb, 2),
                expires_at=metadata["expires_at"],
                status=status,
                warnings=warnings if warnings else None,
                details={"repos": metadata["repos"]}
            )
            
            if warnings:
                logger.warning(f"Workspace {workspace_id} created with warnings: {'; '.join(warnings)}")
            else:
                logger.info(f"Workspace {workspace_id} created successfully with {successful_repos} repos")
            
            return response
            
        except Exception as e:
            # Clean up on failure
            if workspace_path.exists() and not request.workspace_id:
                shutil.rmtree(workspace_path)
            raise
    
    def _init_git_repo(self, workspace_path: Path):
        """Initialize a git repository in the workspace"""
        try:
            # Initialize git repo
            subprocess.run(
                ["git", "init"],
                cwd=workspace_path,
                check=True,
                capture_output=True,
                text=True
            )
            
            # Configure git user (required for commit)
            subprocess.run(
                ["git", "config", "user.name", "DeepWiki Multi-Repo"],
                cwd=workspace_path,
                check=True,
                capture_output=True
            )
            
            subprocess.run(
                ["git", "config", "user.email", "deepwiki@example.com"],
                cwd=workspace_path,
                check=True,
                capture_output=True
            )
            
            # Add all files
            subprocess.run(
                ["git", "add", "."],
                cwd=workspace_path,
                check=True,
                capture_output=True
            )
            
            # Create commit
            subprocess.run(
                ["git", "commit", "-m", "Multi-repository fusion workspace"],
                cwd=workspace_path,
                check=True,
                capture_output=True
            )
            
            logger.info(f"Git repository initialized in {workspace_path}")
            
        except subprocess.CalledProcessError as e:
            logger.error(f"Failed to initialize git repository: {e}")
            # Non-fatal error - workspace can still be used
    
    def _get_workspace_info(self, workspace_id: str, workspace_path: Path) -> WorkspaceResponse:
        """Get information about an existing workspace"""
        metadata_file = workspace_path / ".deepwiki_metadata.json"
        
        if metadata_file.exists():
            with open(metadata_file, 'r') as f:
                metadata = json.load(f)
        else:
            metadata = {
                "workspace_id": workspace_id,
                "expires_at": (datetime.now() + timedelta(hours=WORKSPACE_TTL_HOURS)).isoformat(),
                "repos": []
            }
        
        # Calculate size
        size_bytes = sum(
            f.stat().st_size 
            for f in workspace_path.rglob('*') 
            if f.is_file()
        )
        total_size_mb = round(size_bytes / (1024 * 1024), 2)
        
        return WorkspaceResponse(
            workspace_id=workspace_id,
            workspace_path=str(workspace_path),
            repos_processed=len(metadata.get("repos", [])),
            total_size_mb=total_size_mb,
            expires_at=metadata.get("expires_at", ""),
            status="ready",
            details={"repos": metadata.get("repos", [])}
        )
    
    async def cleanup_expired_workspaces(self) -> List[str]:
        """Clean up workspaces that have exceeded their TTL"""
        cleaned = []
        now = datetime.now()
        
        try:
            for workspace_dir in self.workspace_root.iterdir():
                if not workspace_dir.is_dir():
                    continue
                
                # Check metadata file
                metadata_file = workspace_dir / ".deepwiki_metadata.json"
                
                if metadata_file.exists():
                    with open(metadata_file, 'r') as f:
                        metadata = json.load(f)
                    
                    expires_at = datetime.fromisoformat(metadata.get("expires_at", ""))
                    
                    if now > expires_at:
                        logger.info(f"Cleaning up expired workspace: {workspace_dir.name}")
                        shutil.rmtree(workspace_dir)
                        cleaned.append(workspace_dir.name)
                else:
                    # No metadata - check directory age
                    age = now - datetime.fromtimestamp(workspace_dir.stat().st_mtime)
                    
                    if age.total_seconds() > (WORKSPACE_TTL_HOURS * 3600):
                        logger.info(f"Cleaning up old workspace without metadata: {workspace_dir.name}")
                        shutil.rmtree(workspace_dir)
                        cleaned.append(workspace_dir.name)
        
        except Exception as e:
            logger.error(f"Error during workspace cleanup: {e}")
        
        return cleaned

# Singleton instance
workspace_builder = WorkspaceBuilder()