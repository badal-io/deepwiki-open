"""
Feature flag system for controlling feature rollouts and A/B testing.
"""

import os
import json
import logging
from typing import Dict, Any, Optional
from enum import Enum
from pathlib import Path

logger = logging.getLogger(__name__)

class FeatureFlag(Enum):
    """Available feature flags"""
    MULTI_REPO_INGESTION = "multi_repo_ingestion"
    WORKSPACE_MANAGEMENT = "workspace_management"
    ADVANCED_RAG = "advanced_rag"
    CUSTOM_MODELS = "custom_models"
    ANALYTICS = "analytics"

class FeatureFlagManager:
    """Manages feature flags with environment and config file support"""
    
    def __init__(self, config_file: Optional[str] = None):
        self.config_file = config_file or os.getenv(
            "DEEPWIKI_FEATURE_FLAGS_CONFIG",
            os.path.expanduser("~/.adalflow/feature_flags.json")
        )
        self._flags: Dict[str, Any] = {}
        self._load_flags()
    
    def _load_flags(self):
        """Load feature flags from environment variables and config file"""
        # Default feature flags
        defaults = {
            FeatureFlag.MULTI_REPO_INGESTION.value: {
                "enabled": True,
                "rollout_percentage": 100,
                "max_repos": 10,
                "rate_limit_enabled": True
            },
            FeatureFlag.WORKSPACE_MANAGEMENT.value: {
                "enabled": True,
                "auto_cleanup": True,
                "max_workspaces_per_user": 5
            },
            FeatureFlag.ADVANCED_RAG.value: {
                "enabled": False,
                "experimental": True
            },
            FeatureFlag.CUSTOM_MODELS.value: {
                "enabled": True,
                "whitelist": ["openai", "google", "anthropic"]
            },
            FeatureFlag.ANALYTICS.value: {
                "enabled": False,
                "anonymize": True
            }
        }
        
        self._flags = defaults.copy()
        
        # Load from config file if it exists
        config_path = Path(self.config_file)
        if config_path.exists():
            try:
                with open(config_path, 'r') as f:
                    file_flags = json.load(f)
                    # Merge with defaults
                    for flag_name, config in file_flags.items():
                        if flag_name in self._flags:
                            if isinstance(config, dict):
                                self._flags[flag_name].update(config)
                            else:
                                self._flags[flag_name]["enabled"] = bool(config)
                logger.info(f"Loaded feature flags from {config_path}")
            except Exception as e:
                logger.warning(f"Failed to load feature flags from {config_path}: {e}")
        
        # Override with environment variables
        for flag in FeatureFlag:
            env_var = f"DEEPWIKI_FEATURE_{flag.value.upper()}"
            env_value = os.getenv(env_var)
            
            if env_value is not None:
                try:
                    # Try to parse as JSON first (for complex configs)
                    parsed_value = json.loads(env_value)
                    if isinstance(parsed_value, dict):
                        self._flags[flag.value].update(parsed_value)
                    else:
                        self._flags[flag.value]["enabled"] = bool(parsed_value)
                except json.JSONDecodeError:
                    # Fallback to boolean parsing
                    self._flags[flag.value]["enabled"] = env_value.lower() in ('true', '1', 'yes', 'on')
                
                logger.info(f"Feature flag {flag.value} overridden by environment variable")
    
    def is_enabled(self, flag: FeatureFlag, user_id: Optional[str] = None, **context) -> bool:
        """
        Check if a feature flag is enabled for a given user/context.
        
        Args:
            flag: The feature flag to check
            user_id: Optional user identifier for percentage rollouts
            **context: Additional context for flag evaluation
        
        Returns:
            True if the feature is enabled, False otherwise
        """
        flag_config = self._flags.get(flag.value, {})
        
        # Check basic enabled state
        if not flag_config.get("enabled", False):
            return False
        
        # Check rollout percentage if specified
        rollout_percentage = flag_config.get("rollout_percentage")
        if rollout_percentage is not None and rollout_percentage < 100:
            if user_id:
                # Use hash of user_id to determine if they're in the rollout
                import hashlib
                user_hash = int(hashlib.md5(user_id.encode()).hexdigest()[:8], 16)
                user_percentage = user_hash % 100
                if user_percentage >= rollout_percentage:
                    return False
            else:
                # No user_id, use random rollout (not recommended for consistency)
                import random
                if random.randint(0, 99) >= rollout_percentage:
                    return False
        
        # Additional context-based checks can be added here
        # For example, checking user groups, IP ranges, etc.
        
        return True
    
    def get_flag_config(self, flag: FeatureFlag) -> Dict[str, Any]:
        """Get the full configuration for a feature flag"""
        return self._flags.get(flag.value, {})
    
    def get_flag_value(self, flag: FeatureFlag, key: str, default: Any = None) -> Any:
        """Get a specific value from a feature flag configuration"""
        flag_config = self._flags.get(flag.value, {})
        return flag_config.get(key, default)
    
    def save_flags_to_file(self):
        """Save current flags to the config file"""
        try:
            config_path = Path(self.config_file)
            config_path.parent.mkdir(parents=True, exist_ok=True)
            
            with open(config_path, 'w') as f:
                json.dump(self._flags, f, indent=2)
            
            logger.info(f"Feature flags saved to {config_path}")
        except Exception as e:
            logger.error(f"Failed to save feature flags: {e}")
    
    def update_flag(self, flag: FeatureFlag, **updates):
        """Update a feature flag configuration"""
        if flag.value in self._flags:
            self._flags[flag.value].update(updates)
            logger.info(f"Updated feature flag {flag.value}: {updates}")
        else:
            logger.warning(f"Unknown feature flag: {flag.value}")
    
    def list_flags(self) -> Dict[str, Dict[str, Any]]:
        """List all feature flags and their configurations"""
        return self._flags.copy()

# Global feature flag manager instance
feature_flags = FeatureFlagManager()

# Convenience functions
def is_multi_repo_enabled(user_id: Optional[str] = None) -> bool:
    """Check if multi-repo ingestion is enabled"""
    return feature_flags.is_enabled(FeatureFlag.MULTI_REPO_INGESTION, user_id)

def is_workspace_management_enabled(user_id: Optional[str] = None) -> bool:
    """Check if workspace management is enabled"""
    return feature_flags.is_enabled(FeatureFlag.WORKSPACE_MANAGEMENT, user_id)

def get_multi_repo_max_repos() -> int:
    """Get the maximum number of repositories allowed per request"""
    return feature_flags.get_flag_value(FeatureFlag.MULTI_REPO_INGESTION, "max_repos", 10)

def is_multi_repo_rate_limiting_enabled() -> bool:
    """Check if rate limiting is enabled for multi-repo operations"""
    return feature_flags.get_flag_value(FeatureFlag.MULTI_REPO_INGESTION, "rate_limit_enabled", True)

def get_max_workspaces_per_user() -> int:
    """Get the maximum number of workspaces per user"""
    return feature_flags.get_flag_value(FeatureFlag.WORKSPACE_MANAGEMENT, "max_workspaces_per_user", 5)