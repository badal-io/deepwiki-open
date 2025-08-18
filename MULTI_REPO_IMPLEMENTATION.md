# Multi-Repository Ingestion Implementation

## Overview

This implementation adds multi-repository ingestion capability to DeepWiki-Open without modifying the core logic. It creates a temporary "fusion workspace" that combines multiple repositories under subdirectories, then passes this single workspace to the existing pipeline.

## Architecture

```
User Input (N repos) → Multi-Repo API → Workspace Builder → Fusion Workspace → Existing Pipeline
```

## Components Implemented

### 1. Backend Module (`api/multi_repo.py`)

- **WorkspaceBuilder class**: Manages fusion workspace creation
- **RepoInput model**: Validates individual repository inputs
- **MultiRepoRequest model**: Validates multi-repo requests
- **Security features**:
  - URL validation (blocks file://, localhost, private IPs)
  - Token redaction in logs
  - Path traversal protection
  - Size and count limits

### 2. API Endpoints (`api/api.py`)

- `POST /api/multi-repo/ingest`: Create fusion workspace from multiple repos
- `DELETE /api/multi-repo/workspace/{id}`: Delete specific workspace
- `POST /api/multi-repo/cleanup`: Manually trigger cleanup

### 3. Frontend Components

- **MultiRepoInput component** (`src/components/MultiRepoInput.tsx`):
  - Toggle between single/multi mode
  - Textarea for multiple URLs
  - Real-time validation
  - Repository count indicator

- **Updated main page** (`src/app/page.tsx`):
  - Integrated multi-repo input
  - `handleGenerateMultiRepoWiki` function
  - Validation for up to 10 repos

### 4. Tests (`test/test_multi_repo.py`)

Comprehensive test suite covering:
- Input validation
- Workspace creation
- Security features
- Error handling
- Integration workflows

## Configuration

Environment variables for customization:

```bash
DEEPWIKI_MAX_REPOS_PER_REQUEST=10       # Max repos per request
DEEPWIKI_WORKSPACE_MAX_SIZE_MB=1000     # Max workspace size
DEEPWIKI_WORKSPACE_TTL_HOURS=24         # Workspace lifetime
DEEPWIKI_WORKSPACE_ROOT=~/.adalflow/workspaces  # Storage location
DEEPWIKI_CONCURRENT_CLONES=3            # Parallel clone limit
DEEPWIKI_CLONE_TIMEOUT_SECONDS=300      # Clone timeout
```

## How It Works

1. **User submits multiple repository URLs** via the frontend textarea
2. **Frontend validates** URLs and sends to `/api/multi-repo/ingest`
3. **Backend creates fusion workspace**:
   - Generates unique workspace ID
   - Clones/copies each repo to subdirectories
   - Creates git repo with single commit
   - Returns workspace path
4. **Frontend redirects** to wiki generation with workspace as local path
5. **Existing pipeline processes** workspace as single repository
6. **Cleanup job removes** expired workspaces after TTL

## Security Features

- **Input validation**: Blocks forbidden URL patterns
- **Secret redaction**: Tokens never logged
- **Path safety**: All paths validated and sandboxed
- **Size limits**: Prevents resource exhaustion
- **TTL cleanup**: Automatic workspace removal

## Usage Example

### Single Repository (existing flow)
```
https://github.com/owner/repo
```

### Multiple Repositories (new feature)
```
https://github.com/owner1/repo1
https://github.com/owner2/repo2
/local/path/to/repo3
```

## Benefits

1. **No core changes**: DeepWiki logic untouched
2. **Backward compatible**: Single-repo flow unchanged
3. **Modular design**: Easy to remove if native support added
4. **Production ready**: Security, limits, and cleanup included
5. **User friendly**: Simple UI toggle, clear validation

## Limitations

- Maximum 10 repositories per request
- No cross-repo deduplication
- No semantic merging of shared code
- Workspaces expire after 24 hours (configurable)
- All repos processed with same settings

## Future Enhancements

- Per-repo authentication tokens
- Custom branch selection per repo
- Cross-repository dependency resolution
- Persistent workspace option
- Real-time progress updates
- Incremental workspace updates