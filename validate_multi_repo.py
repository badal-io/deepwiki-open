#!/usr/bin/env python3
"""
Simple validation script for multi-repo functionality.
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from api.multi_repo import (
    WorkspaceBuilder,
    RepoInput,
    MultiRepoRequest,
    FORBIDDEN_URL_PATTERNS,
    MAX_REPOS_PER_REQUEST
)

def test_repo_input_validation():
    """Test RepoInput validation"""
    print("Testing RepoInput validation...")
    
    # Test valid GitHub URL
    try:
        repo = RepoInput(url="https://github.com/owner/repo")
        print("✓ Valid GitHub URL accepted")
    except Exception as e:
        print(f"✗ Valid GitHub URL rejected: {e}")
        return False
    
    # Test forbidden URL
    try:
        repo = RepoInput(url="http://localhost/repo")
        print("✗ Localhost URL should be rejected")
        return False
    except ValueError:
        print("✓ Localhost URL correctly rejected")
    
    # Test file:// URL
    try:
        repo = RepoInput(url="file:///etc/passwd")
        print("✗ file:// URL should be rejected")
        return False
    except ValueError:
        print("✓ file:// URL correctly rejected")
    
    return True

def test_multi_repo_request():
    """Test MultiRepoRequest validation"""
    print("\nTesting MultiRepoRequest validation...")
    
    # Test valid request
    try:
        repos = [
            RepoInput(url="https://github.com/owner1/repo1"),
            RepoInput(url="https://github.com/owner2/repo2")
        ]
        request = MultiRepoRequest(repos=repos)
        print(f"✓ Valid request with {len(request.repos)} repos accepted")
    except Exception as e:
        print(f"✗ Valid request rejected: {e}")
        return False
    
    # Test empty repos
    try:
        request = MultiRepoRequest(repos=[])
        print("✗ Empty repos list should be rejected")
        return False
    except ValueError:
        print("✓ Empty repos list correctly rejected")
    
    # Test duplicate repos
    try:
        repos = [
            RepoInput(url="https://github.com/owner/repo"),
            RepoInput(url="https://github.com/owner/repo")
        ]
        request = MultiRepoRequest(repos=repos)
        print("✗ Duplicate repos should be rejected")
        return False
    except ValueError:
        print("✓ Duplicate repos correctly rejected")
    
    return True

def test_workspace_builder():
    """Test WorkspaceBuilder functionality"""
    print("\nTesting WorkspaceBuilder...")
    
    builder = WorkspaceBuilder()
    
    # Test slugify
    slug = builder._slugify("https://github.com/owner/repo", 0)
    if slug == "owner_repo":
        print("✓ GitHub URL slugified correctly")
    else:
        print(f"✗ Slugify failed: expected 'owner_repo', got '{slug}'")
        return False
    
    # Test secret redaction
    message = "Token: ghp_1234567890abcdef1234567890abcdef1234"
    redacted = builder._redact_secrets(message)
    if "ghp_***" in redacted and "ghp_1234" not in redacted:
        print("✓ GitHub token redacted correctly")
    else:
        print(f"✗ Token redaction failed: {redacted}")
        return False
    
    # Test sanitize slug
    sanitized = builder._sanitize_slug("my@repo#name$")
    if sanitized == "my_repo_name_":
        print("✓ Slug sanitization works correctly")
    else:
        print(f"✗ Slug sanitization failed: expected 'my_repo_name_', got '{sanitized}'")
        return False
    
    return True

def main():
    """Run all validation tests"""
    print("=" * 60)
    print("Multi-Repository Ingestion Validation")
    print("=" * 60)
    
    results = []
    
    # Run tests
    results.append(("RepoInput Validation", test_repo_input_validation()))
    results.append(("MultiRepoRequest Validation", test_multi_repo_request()))
    results.append(("WorkspaceBuilder", test_workspace_builder()))
    
    # Print summary
    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    
    passed = sum(1 for _, result in results if result)
    total = len(results)
    
    for name, result in results:
        status = "PASS" if result else "FAIL"
        symbol = "✓" if result else "✗"
        print(f"{symbol} {name}: {status}")
    
    print(f"\nTotal: {passed}/{total} tests passed")
    
    if passed == total:
        print("\n🎉 All validation tests passed!")
        return 0
    else:
        print(f"\n⚠️  {total - passed} test(s) failed")
        return 1

if __name__ == "__main__":
    sys.exit(main())