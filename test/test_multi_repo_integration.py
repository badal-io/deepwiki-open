"""
Integration tests for multi-repository functionality.
"""

import pytest
import asyncio
import tempfile
import shutil
import json
from pathlib import Path
from unittest.mock import Mock, patch, AsyncMock
from datetime import datetime, timedelta

# Test imports
from api.multi_repo import (
    WorkspaceBuilder, 
    MultiRepoRequest, 
    RepoInput,
    get_session_id,
    is_workspace_owner
)
from api.feature_flags import FeatureFlagManager
from api.rate_limiter import RateLimiter
from api.workspace_validator import WorkspaceValidator
from api.env_validator import EnvironmentValidator

class TestMultiRepoIntegration:
    """Integration tests for multi-repository workspace functionality"""
    
    @pytest.fixture
    def temp_workspace_root(self):
        """Create a temporary workspace root directory"""
        temp_dir = tempfile.mkdtemp()
        yield temp_dir
        shutil.rmtree(temp_dir, ignore_errors=True)
    
    @pytest.fixture
    def workspace_builder(self, temp_workspace_root):
        """Create a WorkspaceBuilder instance with temp directory"""
        builder = WorkspaceBuilder()
        builder.workspace_root = Path(temp_workspace_root)
        builder.workspace_root.mkdir(exist_ok=True)
        return builder
    
    @pytest.fixture
    def sample_repos(self):
        """Sample repository inputs for testing"""
        return [
            RepoInput(
                url="https://github.com/test/repo1.git",
                type="github"
            ),
            RepoInput(
                url="https://github.com/test/repo2.git", 
                type="github"
            )
        ]
    
    @pytest.fixture
    def mock_download_repo(self):
        """Mock the download_repo function"""
        with patch('api.multi_repo.download_repo') as mock:
            mock.return_value = None  # Simulate successful clone
            yield mock
    
    @pytest.mark.asyncio
    async def test_workspace_creation_success(self, workspace_builder, sample_repos, mock_download_repo):
        """Test successful multi-repo workspace creation"""
        # Create request
        request = MultiRepoRequest(repos=sample_repos)
        session_id = "test_session_123"
        
        # Mock successful repository cloning
        def mock_clone_side_effect(url, target_path, repo_type, token):
            # Create some dummy files in the target directory
            target = Path(target_path)
            target.mkdir(parents=True, exist_ok=True)
            (target / "README.md").write_text("# Test Repository")
            (target / "src" / "main.py").touch()
            (target / "src").mkdir(exist_ok=True)
        
        mock_download_repo.side_effect = mock_clone_side_effect
        
        # Create workspace
        response = await workspace_builder.create_fusion_workspace(request, session_id)
        
        # Assertions
        assert response.workspace_id.startswith("ws_")
        assert response.repos_processed == 2
        assert response.repos_failed == 0
        assert response.total_repos == 2
        assert response.status == "ready"
        assert response.total_size_mb > 0
        
        # Check workspace directory exists
        workspace_path = workspace_builder.workspace_root / response.workspace_id
        assert workspace_path.exists()
        
        # Check metadata file
        metadata_file = workspace_path / ".deepwiki_metadata.json"
        assert metadata_file.exists()
        
        with open(metadata_file) as f:
            metadata = json.load(f)
        assert metadata["workspace_id"] == response.workspace_id
        assert metadata["session_id"] == session_id
        assert len(metadata["repos"]) == 2
    
    @pytest.mark.asyncio
    async def test_workspace_creation_partial_failure(self, workspace_builder, mock_download_repo):
        """Test workspace creation with some failed repositories"""
        repos = [
            RepoInput(url="https://github.com/test/good-repo.git", type="github"),
            RepoInput(url="https://github.com/test/bad-repo.git", type="github"),
            RepoInput(url="https://github.com/test/another-good-repo.git", type="github")
        ]
        
        request = MultiRepoRequest(repos=repos)
        session_id = "test_session_456"
        
        # Mock cloning with one failure
        def mock_clone_side_effect(url, target_path, repo_type, token):
            if "bad-repo" in url:
                raise Exception("Repository not found")
            
            target = Path(target_path)
            target.mkdir(parents=True, exist_ok=True)
            (target / "README.md").write_text("# Test Repository")
        
        mock_download_repo.side_effect = mock_clone_side_effect
        
        # Create workspace
        response = await workspace_builder.create_fusion_workspace(request, session_id)
        
        # Assertions
        assert response.repos_processed == 2
        assert response.repos_failed == 1
        assert response.total_repos == 3
        assert response.status == "partial"
        assert response.warnings is not None
        assert len(response.warnings) > 0
        
        # Check workspace still exists
        workspace_path = workspace_builder.workspace_root / response.workspace_id
        assert workspace_path.exists()
    
    @pytest.mark.asyncio
    async def test_workspace_cleanup(self, workspace_builder):
        """Test automatic workspace cleanup of expired workspaces"""
        # Create a workspace with expired TTL
        workspace_id = "ws_expired_test"
        workspace_path = workspace_builder.workspace_root / workspace_id
        workspace_path.mkdir()
        
        # Create metadata with expired timestamp
        expired_time = datetime.now() - timedelta(hours=2)
        metadata = {
            "workspace_id": workspace_id,
            "created_at": expired_time.isoformat(),
            "expires_at": expired_time.isoformat(),
            "session_id": "test_session",
            "repos": []
        }
        
        metadata_file = workspace_path / ".deepwiki_metadata.json"
        with open(metadata_file, 'w') as f:
            json.dump(metadata, f)
        
        # Run cleanup
        cleaned = await workspace_builder.cleanup_expired_workspaces()
        
        # Assertions
        assert workspace_id in cleaned
        assert not workspace_path.exists()
    
    def test_session_id_generation(self):
        """Test session ID generation from request"""
        # Mock request object
        mock_request = Mock()
        mock_request.headers = {"user-agent": "test-browser"}
        mock_request.client.host = "192.168.1.1"
        
        # Generate session ID
        session_id = get_session_id(mock_request)
        
        # Assertions
        assert session_id is not None
        assert len(session_id) == 16
        assert isinstance(session_id, str)
    
    def test_workspace_ownership(self, temp_workspace_root):
        """Test workspace ownership checking"""
        workspace_root = Path(temp_workspace_root)
        workspace_id = "ws_test_ownership"
        session_id = "test_session_789"
        
        # Create workspace directory
        workspace_path = workspace_root / workspace_id
        workspace_path.mkdir()
        
        # Create metadata file
        metadata = {
            "workspace_id": workspace_id,
            "session_id": session_id,
            "created_at": datetime.now().isoformat(),
            "repos": []
        }
        
        metadata_file = workspace_path / ".deepwiki_metadata.json"
        with open(metadata_file, 'w') as f:
            json.dump(metadata, f)
        
        # Test ownership
        assert is_workspace_owner(workspace_id, session_id, workspace_root)
        assert not is_workspace_owner(workspace_id, "different_session", workspace_root)

class TestFeatureFlags:
    """Test feature flag functionality"""
    
    @pytest.fixture
    def temp_config_file(self):
        """Create temporary feature flags config file"""
        temp_file = tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False)
        config = {
            "multi_repo_ingestion": {
                "enabled": True,
                "max_repos": 5,
                "rate_limit_enabled": True
            },
            "workspace_management": {
                "enabled": True,
                "max_workspaces_per_user": 3
            }
        }
        json.dump(config, temp_file)
        temp_file.close()
        yield temp_file.name
        Path(temp_file.name).unlink(missing_ok=True)
    
    def test_feature_flag_loading(self, temp_config_file):
        """Test feature flag loading from config file"""
        manager = FeatureFlagManager(config_file=temp_config_file)
        
        # Test flag checking
        from api.feature_flags import FeatureFlag
        assert manager.is_enabled(FeatureFlag.MULTI_REPO_INGESTION)
        assert manager.is_enabled(FeatureFlag.WORKSPACE_MANAGEMENT)
        assert not manager.is_enabled(FeatureFlag.ADVANCED_RAG)  # Default is False
        
        # Test configuration values
        assert manager.get_flag_value(FeatureFlag.MULTI_REPO_INGESTION, "max_repos") == 5
        assert manager.get_flag_value(FeatureFlag.WORKSPACE_MANAGEMENT, "max_workspaces_per_user") == 3

class TestRateLimiter:
    """Test rate limiting functionality"""
    
    def test_rate_limiting_basic(self):
        """Test basic rate limiting functionality"""
        limiter = RateLimiter()
        client_id = "test_client_123"
        
        # Test initial requests are allowed
        assert limiter.is_allowed(client_id, max_requests=3, window_seconds=60)
        assert limiter.is_allowed(client_id, max_requests=3, window_seconds=60)
        assert limiter.is_allowed(client_id, max_requests=3, window_seconds=60)
        
        # Fourth request should be denied
        assert not limiter.is_allowed(client_id, max_requests=3, window_seconds=60)
        
        # Check remaining count
        remaining = limiter.get_remaining(client_id, max_requests=3, window_seconds=60)
        assert remaining == 0

class TestWorkspaceValidator:
    """Test workspace validation functionality"""
    
    @pytest.fixture
    def temp_workspace(self, temp_workspace_root):
        """Create a temporary workspace for validation testing"""
        workspace_root = Path(temp_workspace_root)
        workspace_id = "ws_validation_test"
        workspace_path = workspace_root / workspace_id
        workspace_path.mkdir()
        
        # Create metadata
        metadata = {
            "workspace_id": workspace_id,
            "created_at": datetime.now().isoformat(),
            "expires_at": (datetime.now() + timedelta(hours=1)).isoformat(),
            "repos": [
                {"url": "https://github.com/test/repo1", "slug": "test_repo1", "status": "success"}
            ]
        }
        
        metadata_file = workspace_path / ".deepwiki_metadata.json"
        with open(metadata_file, 'w') as f:
            json.dump(metadata, f)
        
        # Create some repository content
        repo_dir = workspace_path / "test_repo1"
        repo_dir.mkdir()
        (repo_dir / "README.md").write_text("# Test")
        (repo_dir / "src" / "main.py").touch()
        (repo_dir / "src").mkdir(exist_ok=True)
        
        return workspace_root, workspace_id
    
    def test_workspace_validation_healthy(self, temp_workspace):
        """Test validation of a healthy workspace"""
        workspace_root, workspace_id = temp_workspace
        validator = WorkspaceValidator(str(workspace_root))
        
        report = validator.validate_workspace(workspace_id)
        
        # Assertions
        assert report["status"] == "healthy"
        assert len(report["errors"]) == 0
        assert "metadata_file" in report["checks"]
        assert report["checks"]["metadata_file"]["passed"]
        assert report["metrics"]["total_files"] > 0

class TestEnvironmentValidator:
    """Test environment validation functionality"""
    
    def test_environment_validation_basic(self):
        """Test basic environment validation"""
        validator = EnvironmentValidator()
        results = validator.validate_all()
        
        # Should not have critical errors in test environment
        assert isinstance(results["valid"], bool)
        assert isinstance(results["errors"], list)
        assert isinstance(results["warnings"], list)
        assert isinstance(results["config"], dict)

# Pytest configuration
@pytest.fixture(scope="session")
def event_loop():
    """Create an instance of the default event loop for the test session."""
    loop = asyncio.get_event_loop_policy().new_event_loop()
    yield loop
    loop.close()

if __name__ == "__main__":
    pytest.main([__file__, "-v"])