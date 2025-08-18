"""
Workspace validation and health checks for multi-repository workspaces.
"""

import os
import json
import logging
from pathlib import Path
from typing import Dict, List, Optional, Any, Tuple
from datetime import datetime, timedelta
import subprocess

logger = logging.getLogger(__name__)

class WorkspaceValidationError(Exception):
    """Custom exception for workspace validation errors"""
    pass

class WorkspaceValidator:
    """Validates workspace integrity and health"""
    
    def __init__(self, workspace_root: str):
        self.workspace_root = Path(workspace_root)
    
    def validate_workspace(self, workspace_id: str) -> Dict[str, Any]:
        """
        Comprehensive validation of a workspace.
        
        Returns a validation report with status, errors, and warnings.
        """
        workspace_path = self.workspace_root / workspace_id
        
        validation_report = {
            "workspace_id": workspace_id,
            "status": "unknown",
            "timestamp": datetime.now().isoformat(),
            "checks": {},
            "errors": [],
            "warnings": [],
            "metrics": {}
        }
        
        try:
            # Check if workspace exists
            if not workspace_path.exists():
                validation_report["status"] = "missing"
                validation_report["errors"].append(f"Workspace directory {workspace_path} does not exist")
                return validation_report
            
            # Run all validation checks
            checks = [
                self._check_metadata_file,
                self._check_directory_structure,
                self._check_git_repository,
                self._check_repository_contents,
                self._check_file_permissions,
                self._check_size_limits,
                self._check_expiration,
                self._check_repo_integrity
            ]
            
            for check in checks:
                try:
                    check_result = check(workspace_path)
                    check_name = check.__name__.replace("_check_", "")
                    validation_report["checks"][check_name] = check_result
                    
                    if not check_result.get("passed", False):
                        if check_result.get("severity") == "error":
                            validation_report["errors"].extend(check_result.get("messages", []))
                        else:
                            validation_report["warnings"].extend(check_result.get("messages", []))
                            
                except Exception as e:
                    logger.error(f"Validation check {check.__name__} failed: {e}")
                    validation_report["errors"].append(f"Check {check.__name__} failed: {str(e)}")
            
            # Calculate metrics
            validation_report["metrics"] = self._calculate_metrics(workspace_path)
            
            # Determine overall status
            if validation_report["errors"]:
                validation_report["status"] = "failed"
            elif validation_report["warnings"]:
                validation_report["status"] = "warning"
            else:
                validation_report["status"] = "healthy"
                
        except Exception as e:
            logger.error(f"Workspace validation failed for {workspace_id}: {e}")
            validation_report["status"] = "error"
            validation_report["errors"].append(f"Validation process failed: {str(e)}")
        
        return validation_report
    
    def _check_metadata_file(self, workspace_path: Path) -> Dict[str, Any]:
        """Check if metadata file exists and is valid"""
        metadata_file = workspace_path / ".deepwiki_metadata.json"
        
        if not metadata_file.exists():
            return {
                "passed": False,
                "severity": "error",
                "messages": ["Metadata file .deepwiki_metadata.json is missing"]
            }
        
        try:
            with open(metadata_file, 'r') as f:
                metadata = json.load(f)
            
            required_fields = ["workspace_id", "created_at", "expires_at", "repos"]
            missing_fields = [field for field in required_fields if field not in metadata]
            
            if missing_fields:
                return {
                    "passed": False,
                    "severity": "error",
                    "messages": [f"Missing required metadata fields: {', '.join(missing_fields)}"]
                }
            
            # Validate date formats
            try:
                datetime.fromisoformat(metadata["created_at"])
                datetime.fromisoformat(metadata["expires_at"])
            except ValueError as e:
                return {
                    "passed": False,
                    "severity": "error",
                    "messages": [f"Invalid date format in metadata: {str(e)}"]
                }
            
            return {
                "passed": True,
                "metadata": metadata
            }
            
        except json.JSONDecodeError as e:
            return {
                "passed": False,
                "severity": "error",
                "messages": [f"Metadata file is not valid JSON: {str(e)}"]
            }
        except Exception as e:
            return {
                "passed": False,
                "severity": "error",
                "messages": [f"Error reading metadata file: {str(e)}"]
            }
    
    def _check_directory_structure(self, workspace_path: Path) -> Dict[str, Any]:
        """Check workspace directory structure"""
        if not workspace_path.is_dir():
            return {
                "passed": False,
                "severity": "error",
                "messages": ["Workspace path is not a directory"]
            }
        
        # Check for basic read permissions
        if not os.access(workspace_path, os.R_OK):
            return {
                "passed": False,
                "severity": "error",
                "messages": ["Workspace directory is not readable"]
            }
        
        # Count subdirectories (should be repository directories)
        subdirs = [d for d in workspace_path.iterdir() if d.is_dir() and not d.name.startswith('.')]
        
        if len(subdirs) == 0:
            return {
                "passed": False,
                "severity": "warning",
                "messages": ["No repository subdirectories found"],
                "subdir_count": 0
            }
        
        return {
            "passed": True,
            "subdir_count": len(subdirs),
            "subdirs": [d.name for d in subdirs]
        }
    
    def _check_git_repository(self, workspace_path: Path) -> Dict[str, Any]:
        """Check if workspace is a valid git repository"""
        git_dir = workspace_path / ".git"
        
        if not git_dir.exists():
            return {
                "passed": False,
                "severity": "warning",
                "messages": ["Workspace is not a git repository (.git directory missing)"]
            }
        
        try:
            # Check git status
            result = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=workspace_path,
                capture_output=True,
                text=True,
                timeout=10
            )
            
            if result.returncode != 0:
                return {
                    "passed": False,
                    "severity": "warning",
                    "messages": [f"Git repository is corrupted: {result.stderr}"]
                }
            
            # Check for uncommitted changes
            uncommitted_files = result.stdout.strip().split('\n') if result.stdout.strip() else []
            uncommitted_count = len([f for f in uncommitted_files if f])
            
            return {
                "passed": True,
                "uncommitted_changes": uncommitted_count > 0,
                "uncommitted_count": uncommitted_count
            }
            
        except subprocess.TimeoutExpired:
            return {
                "passed": False,
                "severity": "warning",
                "messages": ["Git status check timed out"]
            }
        except Exception as e:
            return {
                "passed": False,
                "severity": "warning",
                "messages": [f"Git repository check failed: {str(e)}"]
            }
    
    def _check_repository_contents(self, workspace_path: Path) -> Dict[str, Any]:
        """Check that repository subdirectories contain files"""
        subdirs = [d for d in workspace_path.iterdir() if d.is_dir() and not d.name.startswith('.')]
        empty_repos = []
        total_files = 0
        
        for subdir in subdirs:
            file_count = sum(1 for f in subdir.rglob('*') if f.is_file())
            total_files += file_count
            
            if file_count == 0:
                empty_repos.append(subdir.name)
        
        if empty_repos:
            return {
                "passed": False,
                "severity": "warning",
                "messages": [f"Empty repository directories found: {', '.join(empty_repos)}"],
                "empty_repos": empty_repos,
                "total_files": total_files
            }
        
        return {
            "passed": True,
            "total_files": total_files,
            "repo_count": len(subdirs)
        }
    
    def _check_file_permissions(self, workspace_path: Path) -> Dict[str, Any]:
        """Check file permissions in workspace"""
        permission_issues = []
        
        try:
            # Check workspace directory permissions
            if not os.access(workspace_path, os.R_OK | os.W_OK):
                permission_issues.append("Workspace directory lacks read/write permissions")
            
            # Sample check of subdirectories
            subdirs = [d for d in workspace_path.iterdir() if d.is_dir() and not d.name.startswith('.')]
            for subdir in subdirs[:3]:  # Check first 3 to avoid performance issues
                if not os.access(subdir, os.R_OK):
                    permission_issues.append(f"Repository directory {subdir.name} lacks read permissions")
            
            if permission_issues:
                return {
                    "passed": False,
                    "severity": "error",
                    "messages": permission_issues
                }
            
            return {"passed": True}
            
        except Exception as e:
            return {
                "passed": False,
                "severity": "warning",
                "messages": [f"Permission check failed: {str(e)}"]
            }
    
    def _check_size_limits(self, workspace_path: Path) -> Dict[str, Any]:
        """Check workspace size against limits"""
        try:
            # Calculate total size
            total_size_bytes = sum(
                f.stat().st_size 
                for f in workspace_path.rglob('*') 
                if f.is_file()
            )
            
            size_mb = total_size_bytes / (1024 * 1024)
            
            # Import size limit from config
            from api.multi_repo import MAX_WORKSPACE_SIZE_MB
            
            if size_mb > MAX_WORKSPACE_SIZE_MB:
                return {
                    "passed": False,
                    "severity": "error",
                    "messages": [f"Workspace size ({size_mb:.2f} MB) exceeds limit ({MAX_WORKSPACE_SIZE_MB} MB)"],
                    "size_mb": size_mb,
                    "limit_mb": MAX_WORKSPACE_SIZE_MB
                }
            
            # Warning at 80% of limit
            warning_threshold = MAX_WORKSPACE_SIZE_MB * 0.8
            if size_mb > warning_threshold:
                return {
                    "passed": True,
                    "severity": "warning",
                    "messages": [f"Workspace size ({size_mb:.2f} MB) is approaching limit ({MAX_WORKSPACE_SIZE_MB} MB)"],
                    "size_mb": size_mb,
                    "limit_mb": MAX_WORKSPACE_SIZE_MB
                }
            
            return {
                "passed": True,
                "size_mb": size_mb,
                "limit_mb": MAX_WORKSPACE_SIZE_MB
            }
            
        except Exception as e:
            return {
                "passed": False,
                "severity": "warning",
                "messages": [f"Size check failed: {str(e)}"]
            }
    
    def _check_expiration(self, workspace_path: Path) -> Dict[str, Any]:
        """Check workspace expiration status"""
        metadata_file = workspace_path / ".deepwiki_metadata.json"
        
        if not metadata_file.exists():
            return {
                "passed": False,
                "severity": "warning",
                "messages": ["Cannot check expiration: metadata file missing"]
            }
        
        try:
            with open(metadata_file, 'r') as f:
                metadata = json.load(f)
            
            expires_at = datetime.fromisoformat(metadata.get("expires_at", ""))
            now = datetime.now()
            
            if now > expires_at:
                time_expired = now - expires_at
                return {
                    "passed": False,
                    "severity": "warning",
                    "messages": [f"Workspace expired {time_expired} ago"],
                    "expired": True,
                    "expires_at": expires_at.isoformat()
                }
            
            # Warning if expiring within 1 hour
            time_until_expiry = expires_at - now
            if time_until_expiry < timedelta(hours=1):
                return {
                    "passed": True,
                    "severity": "warning",
                    "messages": [f"Workspace expires in {time_until_expiry}"],
                    "expires_soon": True,
                    "expires_at": expires_at.isoformat()
                }
            
            return {
                "passed": True,
                "expires_at": expires_at.isoformat(),
                "time_until_expiry": str(time_until_expiry)
            }
            
        except Exception as e:
            return {
                "passed": False,
                "severity": "warning",
                "messages": [f"Expiration check failed: {str(e)}"]
            }
    
    def _check_repo_integrity(self, workspace_path: Path) -> Dict[str, Any]:
        """Check integrity of individual repositories"""
        metadata_file = workspace_path / ".deepwiki_metadata.json"
        
        if not metadata_file.exists():
            return {
                "passed": False,
                "severity": "warning",
                "messages": ["Cannot check repo integrity: metadata file missing"]
            }
        
        try:
            with open(metadata_file, 'r') as f:
                metadata = json.load(f)
            
            expected_repos = metadata.get("repos", [])
            actual_subdirs = {d.name for d in workspace_path.iterdir() if d.is_dir() and not d.name.startswith('.')}
            
            missing_repos = []
            for repo in expected_repos:
                repo_slug = repo.get("slug", "")
                if repo_slug and repo_slug not in actual_subdirs:
                    missing_repos.append(f"{repo.get('url', 'unknown')} (slug: {repo_slug})")
            
            unexpected_dirs = actual_subdirs - {repo.get("slug", "") for repo in expected_repos}
            
            issues = []
            if missing_repos:
                issues.append(f"Missing expected repositories: {', '.join(missing_repos)}")
            
            if unexpected_dirs:
                issues.append(f"Unexpected directories: {', '.join(unexpected_dirs)}")
            
            if issues:
                return {
                    "passed": False,
                    "severity": "warning",
                    "messages": issues,
                    "missing_repos": missing_repos,
                    "unexpected_dirs": list(unexpected_dirs)
                }
            
            return {
                "passed": True,
                "expected_repo_count": len(expected_repos),
                "actual_repo_count": len(actual_subdirs)
            }
            
        except Exception as e:
            return {
                "passed": False,
                "severity": "warning",
                "messages": [f"Repository integrity check failed: {str(e)}"]
            }
    
    def _calculate_metrics(self, workspace_path: Path) -> Dict[str, Any]:
        """Calculate workspace metrics"""
        try:
            # File counts and sizes
            total_files = 0
            total_size_bytes = 0
            file_types = {}
            
            for file_path in workspace_path.rglob('*'):
                if file_path.is_file():
                    total_files += 1
                    size = file_path.stat().st_size
                    total_size_bytes += size
                    
                    # Count by extension
                    ext = file_path.suffix.lower()
                    file_types[ext] = file_types.get(ext, 0) + 1
            
            # Directory count
            total_dirs = sum(1 for d in workspace_path.rglob('*') if d.is_dir())
            
            # Repository count
            repo_count = len([d for d in workspace_path.iterdir() if d.is_dir() and not d.name.startswith('.')])
            
            return {
                "total_files": total_files,
                "total_directories": total_dirs,
                "total_size_bytes": total_size_bytes,
                "total_size_mb": round(total_size_bytes / (1024 * 1024), 2),
                "repository_count": repo_count,
                "file_types": dict(sorted(file_types.items(), key=lambda x: x[1], reverse=True)[:10])  # Top 10
            }
            
        except Exception as e:
            logger.error(f"Error calculating metrics: {e}")
            return {"error": str(e)}
    
    def validate_all_workspaces(self) -> Dict[str, Any]:
        """Validate all workspaces in the workspace root"""
        if not self.workspace_root.exists():
            return {
                "status": "error",
                "message": f"Workspace root {self.workspace_root} does not exist",
                "workspaces": {}
            }
        
        workspace_reports = {}
        healthy_count = 0
        warning_count = 0
        failed_count = 0
        
        for workspace_dir in self.workspace_root.iterdir():
            if workspace_dir.is_dir():
                report = self.validate_workspace(workspace_dir.name)
                workspace_reports[workspace_dir.name] = report
                
                if report["status"] == "healthy":
                    healthy_count += 1
                elif report["status"] == "warning":
                    warning_count += 1
                else:
                    failed_count += 1
        
        return {
            "status": "completed",
            "timestamp": datetime.now().isoformat(),
            "summary": {
                "total_workspaces": len(workspace_reports),
                "healthy": healthy_count,
                "warnings": warning_count,
                "failed": failed_count
            },
            "workspaces": workspace_reports
        }

# Global validator instance
def get_workspace_validator() -> WorkspaceValidator:
    """Get a workspace validator instance"""
    from api.multi_repo import WORKSPACE_ROOT
    return WorkspaceValidator(WORKSPACE_ROOT)