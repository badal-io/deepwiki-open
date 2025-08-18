"""
Tests for multi-repository ingestion functionality.
"""

import os
import json
import shutil
import tempfile
import asyncio
from pathlib import Path
from unittest.mock import Mock, patch, MagicMock
import pytest
from datetime import datetime, timedelta

# Import the module to test
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api.multi_repo import (
    WorkspaceBuilder,
    RepoInput,
    MultiRepoRequest,
    WorkspaceResponse,
    MAX_REPOS_PER_REQUEST,
    FORBIDDEN_URL_PATTERNS
)


class TestRepoInput:
    """Test RepoInput validation"""
    
    def test_valid_github_url(self):
        """Test valid GitHub URL"""
        repo = RepoInput(url="https://github.com/owner/repo")
        assert repo.url == "https://github.com/owner/repo"
        assert repo.type == "github"
    
    def test_valid_local_path(self):
        """Test valid local path"""
        with tempfile.TemporaryDirectory() as tmpdir:
            repo = RepoInput(url=tmpdir, type="local")
            assert repo.url == tmpdir
            assert repo.type == "local"
    
    def test_forbidden_url_patterns(self):
        """Test that forbidden URL patterns are rejected"""
        forbidden_urls = [
            "file:///etc/passwd",
            "ftp://example.com/file",
            "http://localhost/repo",
            "https://127.0.0.1/repo",
            "http://192.168.1.1/repo",
            "https://10.0.0.1/repo"
        ]
        
        for url in forbidden_urls:
            with pytest.raises(ValueError, match="Forbidden URL pattern"):
                RepoInput(url=url)
    
    def test_url_too_long(self):
        """Test that URLs longer than 2048 chars are rejected"""
        long_url = "https://github.com/" + "a" * 2030
        with pytest.raises(ValueError, match="URL too long"):
            RepoInput(url=long_url)
    
    def test_invalid_local_path(self):
        """Test that non-existent local paths are rejected"""
        with pytest.raises(ValueError, match="Local path does not exist"):
            RepoInput(url="/nonexistent/path/to/repo")


class TestMultiRepoRequest:
    """Test MultiRepoRequest validation"""
    
    def test_valid_request(self):
        """Test valid multi-repo request"""
        repos = [
            RepoInput(url="https://github.com/owner1/repo1"),
            RepoInput(url="https://github.com/owner2/repo2")
        ]
        request = MultiRepoRequest(repos=repos)
        assert len(request.repos) == 2
    
    def test_empty_repos_list(self):
        """Test that empty repos list is rejected"""
        with pytest.raises(ValueError, match="At least one repository is required"):
            MultiRepoRequest(repos=[])
    
    def test_too_many_repos(self):
        """Test that exceeding max repos is rejected"""
        repos = [
            RepoInput(url=f"https://github.com/owner/repo{i}")
            for i in range(MAX_REPOS_PER_REQUEST + 1)
        ]
        with pytest.raises(ValueError, match=f"Too many repositories"):
            MultiRepoRequest(repos=repos)
    
    def test_duplicate_repos(self):
        """Test that duplicate repos are rejected"""
        repos = [
            RepoInput(url="https://github.com/owner/repo"),
            RepoInput(url="https://github.com/owner/repo")
        ]
        with pytest.raises(ValueError, match="Duplicate repository URLs"):
            MultiRepoRequest(repos=repos)


class TestWorkspaceBuilder:
    """Test WorkspaceBuilder functionality"""
    
    @pytest.fixture
    def builder(self):
        """Create a WorkspaceBuilder instance with temp directory"""
        with tempfile.TemporaryDirectory() as tmpdir:
            builder = WorkspaceBuilder()
            builder.workspace_root = Path(tmpdir)
            yield builder
    
    def test_slugify_github_url(self, builder):
        """Test slug generation from GitHub URL"""
        slug = builder._slugify("https://github.com/owner/repo", 0)
        assert slug == "owner_repo"
        
        slug = builder._slugify("https://github.com/owner/repo.git", 0)
        assert slug == "owner_repo"
    
    def test_slugify_gitlab_url(self, builder):
        """Test slug generation from GitLab URL"""
        slug = builder._slugify("https://gitlab.com/owner/repo", 0)
        assert slug == "owner_repo"
    
    def test_slugify_local_path(self, builder):
        """Test slug generation from local path"""
        slug = builder._slugify("/path/to/my-repo", 0)
        assert slug == "my-repo"
    
    def test_slugify_fallback(self, builder):
        """Test slug generation fallback"""
        slug = builder._slugify("unknown-format", 5)
        assert slug == "repo_5"
    
    def test_sanitize_slug(self, builder):
        """Test slug sanitization"""
        slug = builder._sanitize_slug("my@repo#name$")
        assert slug == "my_repo_name_"
        
        slug = builder._sanitize_slug("a" * 100)
        assert len(slug) == 50
    
    def test_redact_secrets(self, builder):
        """Test secret redaction in log messages"""
        message = "Cloning with token ghp_1234567890abcdef1234567890abcdef1234"
        redacted = builder._redact_secrets(message)
        assert "ghp_***" in redacted
        assert "ghp_1234567890" not in redacted
        
        message = "Using token glpat-12345678901234567890"
        redacted = builder._redact_secrets(message)
        assert "glpat-***" in redacted
        
        message = "Bearer abc123def456"
        redacted = builder._redact_secrets(message)
        assert "Bearer ***" in redacted
    
    @pytest.mark.asyncio
    async def test_clone_local_repo(self, builder):
        """Test cloning a local repository"""
        with tempfile.TemporaryDirectory() as source_dir:
            # Create a test file in source
            test_file = Path(source_dir) / "test.txt"
            test_file.write_text("test content")
            
            repo = RepoInput(url=source_dir, type="local")
            target_dir = builder.workspace_root / "test_workspace"
            target_dir.mkdir()
            
            result = await builder._clone_repo(repo, target_dir, 0)
            
            assert result["status"] == "success"
            assert result["slug"]
            assert (target_dir / result["slug"] / "test.txt").exists()
    
    @pytest.mark.asyncio
    async def test_create_fusion_workspace(self, builder):
        """Test creating a fusion workspace with local repos"""
        with tempfile.TemporaryDirectory() as tmpdir:
            # Create test repos
            repo1 = Path(tmpdir) / "repo1"
            repo2 = Path(tmpdir) / "repo2"
            repo1.mkdir()
            repo2.mkdir()
            
            (repo1 / "file1.txt").write_text("content1")
            (repo2 / "file2.txt").write_text("content2")
            
            request = MultiRepoRequest(
                repos=[
                    RepoInput(url=str(repo1), type="local"),
                    RepoInput(url=str(repo2), type="local")
                ]
            )
            
            response = await builder.create_fusion_workspace(request)
            
            assert response.status == "ready"
            assert response.repos_processed == 2
            assert Path(response.workspace_path).exists()
            
            # Check that git repo was initialized
            git_dir = Path(response.workspace_path) / ".git"
            assert git_dir.exists()
            
            # Check metadata file
            metadata_file = Path(response.workspace_path) / ".deepwiki_metadata.json"
            assert metadata_file.exists()
    
    @pytest.mark.asyncio
    async def test_workspace_idempotency(self, builder):
        """Test that workspace creation is idempotent"""
        with tempfile.TemporaryDirectory() as tmpdir:
            repo = Path(tmpdir) / "repo"
            repo.mkdir()
            (repo / "file.txt").write_text("content")
            
            request = MultiRepoRequest(
                repos=[RepoInput(url=str(repo), type="local")],
                workspace_id="test_workspace_123"
            )
            
            # Create workspace first time
            response1 = await builder.create_fusion_workspace(request)
            
            # Try to create again with same ID
            response2 = await builder.create_fusion_workspace(request)
            
            assert response1.workspace_id == response2.workspace_id
            assert response1.workspace_path == response2.workspace_path
    
    @pytest.mark.asyncio
    async def test_cleanup_expired_workspaces(self, builder):
        """Test cleanup of expired workspaces"""
        # Create an expired workspace
        expired_ws = builder.workspace_root / "expired_ws"
        expired_ws.mkdir()
        
        metadata = {
            "workspace_id": "expired_ws",
            "created_at": (datetime.now() - timedelta(hours=48)).isoformat(),
            "expires_at": (datetime.now() - timedelta(hours=24)).isoformat(),
            "repos": []
        }
        
        metadata_file = expired_ws / ".deepwiki_metadata.json"
        with open(metadata_file, 'w') as f:
            json.dump(metadata, f)
        
        # Create a valid workspace
        valid_ws = builder.workspace_root / "valid_ws"
        valid_ws.mkdir()
        
        metadata = {
            "workspace_id": "valid_ws",
            "created_at": datetime.now().isoformat(),
            "expires_at": (datetime.now() + timedelta(hours=24)).isoformat(),
            "repos": []
        }
        
        metadata_file = valid_ws / ".deepwiki_metadata.json"
        with open(metadata_file, 'w') as f:
            json.dump(metadata, f)
        
        # Run cleanup
        cleaned = await builder.cleanup_expired_workspaces()
        
        assert "expired_ws" in cleaned
        assert "valid_ws" not in cleaned
        assert not expired_ws.exists()
        assert valid_ws.exists()


class TestIntegration:
    """Integration tests for the complete flow"""
    
    @pytest.mark.asyncio
    async def test_multi_repo_workflow(self):
        """Test complete multi-repo ingestion workflow"""
        with tempfile.TemporaryDirectory() as tmpdir:
            # Setup
            builder = WorkspaceBuilder()
            builder.workspace_root = Path(tmpdir) / "workspaces"
            builder.workspace_root.mkdir()
            
            # Create test repositories
            repos_dir = Path(tmpdir) / "repos"
            repos_dir.mkdir()
            
            for i in range(3):
                repo_dir = repos_dir / f"repo{i}"
                repo_dir.mkdir()
                (repo_dir / f"file{i}.py").write_text(f"# Content for repo {i}")
                (repo_dir / "README.md").write_text(f"# Repo {i}")
            
            # Create request
            request = MultiRepoRequest(
                repos=[
                    RepoInput(url=str(repos_dir / f"repo{i}"), type="local")
                    for i in range(3)
                ]
            )
            
            # Execute workflow
            response = await builder.create_fusion_workspace(request)
            
            # Verify results
            assert response.status == "ready"
            assert response.repos_processed == 3
            
            workspace_path = Path(response.workspace_path)
            assert workspace_path.exists()
            
            # Check that all repos are present
            subdirs = [d for d in workspace_path.iterdir() if d.is_dir() and not d.name.startswith('.')]
            assert len(subdirs) == 3
            
            # Check git initialization
            assert (workspace_path / ".git").exists()
            
            # Verify files from each repo
            for i in range(3):
                found = False
                for subdir in subdirs:
                    if (subdir / f"file{i}.py").exists():
                        found = True
                        break
                assert found, f"file{i}.py not found in any subdirectory"


class TestErrorHandling:
    """Test error handling scenarios"""
    
    @pytest.mark.asyncio
    async def test_clone_failure_handling(self):
        """Test handling of clone failures"""
        builder = WorkspaceBuilder()
        
        with tempfile.TemporaryDirectory() as tmpdir:
            builder.workspace_root = Path(tmpdir)
            
            # Request with invalid remote URL (will fail to clone)
            request = MultiRepoRequest(
                repos=[
                    RepoInput(url="https://github.com/nonexistent/repo", type="github"),
                ]
            )
            
            with patch('api.multi_repo.download_repo', side_effect=Exception("Clone failed")):
                response = await builder.create_fusion_workspace(request)
                
                assert response.status == "failed"
                assert response.repos_processed == 0
                assert response.details["repos"][0]["status"] == "failed"
                assert "Clone failed" in response.details["repos"][0]["error"]
    
    @pytest.mark.asyncio
    async def test_size_limit_enforcement(self):
        """Test that workspace size limits are enforced"""
        builder = WorkspaceBuilder()
        
        with tempfile.TemporaryDirectory() as tmpdir:
            builder.workspace_root = Path(tmpdir)
            
            # Mock the size calculation to exceed limit
            with patch.object(builder, '_clone_repo') as mock_clone:
                mock_clone.return_value = {
                    "url": "test",
                    "slug": "test",
                    "status": "success",
                    "size_mb": 2000,  # Exceeds default 1000 MB limit
                    "error": None
                }
                
                request = MultiRepoRequest(
                    repos=[RepoInput(url="https://github.com/test/repo")]
                )
                
                with pytest.raises(ValueError, match="exceeds limit"):
                    await builder.create_fusion_workspace(request)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])