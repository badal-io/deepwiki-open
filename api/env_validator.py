"""
Environment variable validation for DeepWiki-Open.
Validates required environment variables and configuration on startup.
"""

import os
import logging
from pathlib import Path
from typing import Dict, List, Optional, Any

logger = logging.getLogger(__name__)

class EnvironmentValidator:
    """Validates environment configuration and dependencies"""
    
    def __init__(self):
        self.errors: List[str] = []
        self.warnings: List[str] = []
        self.validated_config: Dict[str, Any] = {}
    
    def validate_all(self) -> Dict[str, Any]:
        """
        Validate all environment configuration.
        
        Returns:
            Dict containing validation results and configuration
        """
        self.errors.clear()
        self.warnings.clear()
        self.validated_config.clear()
        
        # Validate core configuration
        self._validate_api_keys()
        self._validate_storage_paths()
        self._validate_multi_repo_config()
        self._validate_feature_flags()
        self._validate_external_dependencies()
        
        return {
            "valid": len(self.errors) == 0,
            "errors": self.errors,
            "warnings": self.warnings,
            "config": self.validated_config
        }
    
    def _validate_api_keys(self):
        """Validate API keys for LLM providers"""
        api_keys = {
            "GOOGLE_API_KEY": "Google Gemini",
            "OPENAI_API_KEY": "OpenAI",
            "OPENROUTER_API_KEY": "OpenRouter",
            "AZURE_OPENAI_API_KEY": "Azure OpenAI"
        }
        
        has_any_key = False
        for env_var, provider in api_keys.items():
            value = os.getenv(env_var)
            if value:
                has_any_key = True
                self.validated_config[env_var] = f"[REDACTED - {len(value)} chars]"
                logger.debug(f"{provider} API key found")
            else:
                logger.debug(f"{provider} API key not found")
        
        if not has_any_key:
            self.warnings.append("No API keys found for LLM providers. At least one is recommended.")
    
    def _validate_storage_paths(self):
        """Validate storage directory configuration"""
        # AdalFlow root directory
        adalflow_root = os.getenv("DEEPWIKI_CONFIG_DIR", os.path.expanduser("~/.adalflow"))
        adalflow_path = Path(adalflow_root)
        
        try:
            adalflow_path.mkdir(parents=True, exist_ok=True)
            if not os.access(adalflow_path, os.R_OK | os.W_OK):
                self.errors.append(f"AdalFlow directory {adalflow_path} is not readable/writable")
            else:
                self.validated_config["adalflow_root"] = str(adalflow_path)
        except Exception as e:
            self.errors.append(f"Cannot create AdalFlow directory {adalflow_path}: {str(e)}")
        
        # Workspace root directory
        workspace_root = os.getenv("DEEPWIKI_WORKSPACE_ROOT", os.path.expanduser("~/.adalflow/workspaces"))
        workspace_path = Path(workspace_root)
        
        try:
            workspace_path.mkdir(parents=True, exist_ok=True)
            if not os.access(workspace_path, os.R_OK | os.W_OK):
                self.errors.append(f"Workspace directory {workspace_path} is not readable/writable")
            else:
                self.validated_config["workspace_root"] = str(workspace_path)
        except Exception as e:
            self.errors.append(f"Cannot create workspace directory {workspace_path}: {str(e)}")
    
    def _validate_multi_repo_config(self):
        """Validate multi-repository configuration"""
        config = {}
        
        # Validate numeric configurations
        numeric_configs = {
            "DEEPWIKI_MAX_REPOS_PER_REQUEST": (1, 50, 10),
            "DEEPWIKI_WORKSPACE_MAX_SIZE_MB": (10, 10000, 1000),
            "DEEPWIKI_WORKSPACE_TTL_HOURS": (1, 168, 24),  # 1 hour to 1 week
            "DEEPWIKI_CONCURRENT_CLONES": (1, 10, 3),
            "DEEPWIKI_CLONE_TIMEOUT_SECONDS": (30, 1800, 300),  # 30 seconds to 30 minutes
            "DEEPWIKI_CLONE_DEPTH": (1, 100, 1)
        }
        
        for env_var, (min_val, max_val, default) in numeric_configs.items():
            try:
                value = int(os.getenv(env_var, str(default)))
                if value < min_val or value > max_val:
                    self.warnings.append(f"{env_var}={value} is outside recommended range [{min_val}-{max_val}]")
                config[env_var.lower()] = value
            except ValueError:
                self.errors.append(f"{env_var} must be a valid integer")
                config[env_var.lower()] = default
        
        self.validated_config["multi_repo"] = config
    
    def _validate_feature_flags(self):
        """Validate feature flag configuration"""
        feature_flags = {}
        
        # Check for feature flag environment variables
        flag_patterns = [
            "DEEPWIKI_FEATURE_MULTI_REPO_INGESTION",
            "DEEPWIKI_FEATURE_WORKSPACE_MANAGEMENT", 
            "DEEPWIKI_FEATURE_ADVANCED_RAG",
            "DEEPWIKI_FEATURE_CUSTOM_MODELS",
            "DEEPWIKI_FEATURE_ANALYTICS"
        ]
        
        for flag in flag_patterns:
            value = os.getenv(flag)
            if value:
                try:
                    # Try to parse as JSON first
                    import json
                    parsed = json.loads(value)
                    feature_flags[flag] = parsed
                except json.JSONDecodeError:
                    # Parse as boolean
                    feature_flags[flag] = value.lower() in ('true', '1', 'yes', 'on')
        
        # Check feature flag config file
        config_file = os.getenv("DEEPWIKI_FEATURE_FLAGS_CONFIG", 
                               os.path.expanduser("~/.adalflow/feature_flags.json"))
        if os.path.exists(config_file):
            try:
                with open(config_file, 'r') as f:
                    import json
                    file_config = json.load(f)
                feature_flags["config_file"] = config_file
                feature_flags["file_config"] = file_config
            except Exception as e:
                self.warnings.append(f"Cannot read feature flags config file {config_file}: {str(e)}")
        
        self.validated_config["feature_flags"] = feature_flags
    
    def _validate_external_dependencies(self):
        """Validate external dependencies"""
        dependencies = {}
        
        # Check for git
        try:
            import subprocess
            result = subprocess.run(['git', '--version'], capture_output=True, text=True, timeout=5)
            if result.returncode == 0:
                dependencies["git"] = result.stdout.strip()
            else:
                self.warnings.append("Git not found - required for repository cloning")
        except (FileNotFoundError, subprocess.TimeoutExpired):
            self.warnings.append("Git not found or not accessible - required for repository cloning")
        
        # Check disk space in workspace directory
        workspace_root = self.validated_config.get("workspace_root")
        if workspace_root:
            try:
                import shutil
                total, used, free = shutil.disk_usage(workspace_root)
                free_gb = free / (1024**3)
                dependencies["disk_space_gb"] = round(free_gb, 2)
                
                if free_gb < 1.0:
                    self.warnings.append(f"Low disk space: {free_gb:.2f} GB free in workspace directory")
                elif free_gb < 0.1:
                    self.errors.append(f"Critical disk space: {free_gb:.2f} GB free in workspace directory")
            except Exception as e:
                self.warnings.append(f"Cannot check disk space: {str(e)}")
        
        self.validated_config["dependencies"] = dependencies
    
    def log_validation_results(self):
        """Log validation results"""
        if self.errors:
            logger.error("Environment validation failed:")
            for error in self.errors:
                logger.error(f"  ERROR: {error}")
        
        if self.warnings:
            logger.warning("Environment validation warnings:")
            for warning in self.warnings:
                logger.warning(f"  WARNING: {warning}")
        
        if not self.errors and not self.warnings:
            logger.info("Environment validation passed")
        elif not self.errors:
            logger.info("Environment validation passed with warnings")

# Global validator instance
env_validator = EnvironmentValidator()

def validate_environment() -> Dict[str, Any]:
    """
    Validate environment configuration.
    
    Returns:
        Dictionary with validation results
    """
    results = env_validator.validate_all()
    env_validator.log_validation_results()
    return results

def get_validated_config() -> Dict[str, Any]:
    """Get the validated configuration"""
    return env_validator.validated_config