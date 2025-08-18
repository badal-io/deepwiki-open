# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Development Commands

### Frontend (Next.js)
```bash
npm run dev          # Start development server on port 3000 with Turbopack
npm run build        # Build for production
npm run start        # Start production server
npm run lint         # Run ESLint
```

### Backend (FastAPI)
```bash
# Using pip
pip install -r api/requirements.txt
python -m api.main   # Starts server on port 8001

# Using uv (recommended - see run.sh)
uv run -m api.main
```

### Testing
```bash
pytest                    # Run all tests
pytest test/             # Run specific test directory
pytest -m unit          # Run unit tests only
pytest -m integration   # Run integration tests only
pytest -k "test_name"    # Run specific test by name

# Multi-repository specific tests
pytest test/test_multi_repo_integration.py    # Run multi-repo integration tests
pytest -m "not slow"     # Skip slow tests
pytest --tb=short        # Short traceback format
```

### Docker
```bash
docker-compose up        # Recommended: Start both frontend and backend
docker build -t deepwiki-open .
docker run -p 8001:8001 -p 3000:3000 deepwiki-open
```

## Architecture Overview

DeepWiki-Open is an AI-powered documentation generation platform with a multi-stack architecture:

### Stack Structure
- **Frontend**: Next.js 15 app with TypeScript, React 19, TailwindCSS v4
- **Backend**: FastAPI with Python 3.12+, AdalFlow AI workflow, multiple LLM providers
- **Storage**: Local file system at `~/.adalflow/` for repos, FAISS databases, and wiki cache

### Request Flow
```
Next.js (:3000) → API Rewrites → FastAPI (:8001) → Local Storage
                                      ↓
                              LLM Providers (configurable)
```

### Key Architectural Patterns

1. **Configuration System**: JSON-based configs in `/api/config/`
   - `generator.json`: LLM settings (provider, model, temperature)
   - `embedder.json`: RAG and embedding configuration
   - `repo.json`: Repository processing rules

2. **Multi-Provider LLM Support**: Supports OpenAI, Google Gemini, OpenRouter, Azure, AWS Bedrock, Ollama
   - Provider switching via JSON configuration
   - Streaming responses with WebSocket support

3. **RAG Implementation**: 
   - FAISS vector database for embeddings
   - Chunk-based retrieval with configurable sizes
   - Memory-efficient processing with weakref cleanup

4. **Repository Processing**:
   - Clones with `--depth=1 --single-branch` for speed
   - Automatic file filtering based on patterns
   - Incremental processing for large codebases

5. **Multi-Repository Support** (New):
   - **Fusion Workspaces**: Combines multiple repos under single directory structure
   - **Session-based Ownership**: Uses IP+UserAgent hash for workspace access control
   - **Concurrent Processing**: Parallel repository cloning with semaphore limits
   - **Automatic Cleanup**: TTL-based workspace expiration (default 24 hours)
   - **Rate Limiting**: Configurable limits to prevent resource abuse
   - **Partial Failure Recovery**: Allows workspace creation with some failed repos
   - **Security Validation**: URL pattern filtering and token redaction

### Code Organization

#### Frontend (`/src`)
- `app/`: Next.js App Router pages with i18n support
- `components/`: Reusable React components with theming
- `contexts/`: Language and other React contexts
- `messages/`: Translation files for 10 languages
- `types/`: TypeScript type definitions

#### Backend (`/api`)
- Core modules: `main.py`, `embedder.py`, `generator.py`, `rag.py`
- `tools/`: Utility modules for repo management, caching, chunking
- `config/`: JSON configuration files
- `multi_repo.py`: Multi-repository workspace management
- `feature_flags.py`: Feature flag system for controlled rollouts
- `rate_limiter.py`: Rate limiting for resource protection
- `scheduler.py`: Background task scheduling for cleanup

### Environment Configuration

Create `.env` file with:
```
# Required API keys
GOOGLE_API_KEY=         # For Gemini models
OPENAI_API_KEY=         # For OpenAI models
OPENROUTER_API_KEY=     # Optional: For OpenRouter
AZURE_OPENAI_API_KEY=   # Optional: For Azure OpenAI

# Multi-Repository Configuration
DEEPWIKI_MAX_REPOS_PER_REQUEST=10          # Max repos per multi-repo request
DEEPWIKI_WORKSPACE_MAX_SIZE_MB=1000        # Max workspace size in MB
DEEPWIKI_WORKSPACE_TTL_HOURS=24            # Workspace auto-cleanup time
DEEPWIKI_WORKSPACE_ROOT=~/.adalflow/workspaces  # Workspace storage location
DEEPWIKI_CONCURRENT_CLONES=3               # Concurrent repo cloning limit
DEEPWIKI_CLONE_TIMEOUT_SECONDS=300         # Clone timeout in seconds
DEEPWIKI_CLONE_DEPTH=1                     # Git clone depth

# Feature Flags (JSON format or simple boolean)
DEEPWIKI_FEATURE_MULTI_REPO_INGESTION=true           # Enable multi-repo feature
DEEPWIKI_FEATURE_WORKSPACE_MANAGEMENT=true          # Enable workspace management
DEEPWIKI_FEATURE_ADVANCED_RAG=false                 # Enable advanced RAG features
DEEPWIKI_FEATURE_CUSTOM_MODELS=true                 # Enable custom model support
DEEPWIKI_FEATURE_ANALYTICS=false                    # Enable analytics collection

# Advanced Feature Flag Configuration (JSON)
# DEEPWIKI_FEATURE_MULTI_REPO_INGESTION='{"enabled": true, "rollout_percentage": 50, "max_repos": 5}'
# DEEPWIKI_FEATURE_WORKSPACE_MANAGEMENT='{"enabled": true, "max_workspaces_per_user": 10}'

# Custom Paths
DEEPWIKI_CONFIG_DIR=                       # Custom config directory
DEEPWIKI_FEATURE_FLAGS_CONFIG=             # Custom feature flags config file
```

### Feature Flags Configuration

Feature flags can be configured via:
1. **Environment variables** (see above)
2. **Configuration file** at `~/.adalflow/feature_flags.json`:
```json
{
  "multi_repo_ingestion": {
    "enabled": true,
    "rollout_percentage": 100,
    "max_repos": 10,
    "rate_limit_enabled": true
  },
  "workspace_management": {
    "enabled": true,
    "auto_cleanup": true,
    "max_workspaces_per_user": 5
  },
  "advanced_rag": {
    "enabled": false,
    "experimental": true
  }
}
```
3. **Admin API endpoints**:
   - `GET /admin/features?authorization_code=<code>` - List all flags
   - `POST /admin/features/{flag_name}?authorization_code=<code>` - Update flag

### Development Workflow

1. **TypeScript**: Strict mode enabled with path aliases (`@/*`)
2. **React**: Functional components with hooks, no class components
3. **FastAPI**: Use Pydantic models for all request/response types
4. **Streaming**: Implement SSE/WebSocket for real-time AI responses
5. **Testing**: Write tests in `/test` directory with appropriate markers

### API Endpoints

#### Multi-Repository APIs
- `POST /api/multi-repo/ingest` - Create fusion workspace from multiple repositories
- `GET /api/multi-repo/workspaces` - List user's workspaces
- `DELETE /api/multi-repo/workspace/{id}` - Delete specific workspace
- `POST /api/multi-repo/cleanup` - Manual cleanup of expired workspaces
- `GET /api/multi-repo/workspace/{id}/health` - Check health of specific workspace
- `GET /api/multi-repo/health/all?authorization_code=<code>` - Check health of all workspaces (admin)

#### Feature Flag APIs
- `GET /features/status` - Get feature status for current user
- `GET /admin/features?authorization_code=<code>` - List all feature flags (admin)
- `POST /admin/features/{flag_name}?authorization_code=<code>` - Update feature flag (admin)

#### Core APIs
- `GET /api/wiki_cache` - Retrieve cached wiki data
- `POST /api/wiki_cache` - Store wiki cache
- `DELETE /api/wiki_cache` - Delete wiki cache
- `GET /api/processed_projects` - List all processed projects
- `POST /export/wiki` - Export wiki in Markdown/JSON format

### Important Conventions

- **API Routes**: All backend calls go through Next.js rewrites configured in `next.config.mjs`
- **Localization**: Use `next-intl` for all user-facing strings
- **Error Handling**: Implement proper error boundaries in React, HTTPException in FastAPI
- **Memory Management**: Use weakref for large objects in RAG system to prevent memory leaks
- **Repository Cloning**: Always use shallow clones for performance
- **Multi-Repository**: Use fusion workspaces for processing multiple repositories as single units
- **Security**: Always validate and sanitize repository URLs, redact tokens from logs

### Production Deployment Considerations

#### Multi-Repository System
- **Resource Monitoring**: Monitor CPU, memory, and disk usage during workspace creation
- **Cleanup Scheduling**: Ensure background cleanup runs regularly (default: every hour)
- **Rate Limiting**: Configure appropriate rate limits based on server capacity
- **Health Checks**: Implement regular workspace health validation
- **Error Recovery**: Set up alerting for workspace creation failures

#### Performance Optimization
- **Concurrent Limits**: Adjust `DEEPWIKI_CONCURRENT_CLONES` based on server capacity
- **Timeout Settings**: Configure `DEEPWIKI_CLONE_TIMEOUT_SECONDS` based on network conditions
- **Workspace Size**: Monitor and enforce `DEEPWIKI_WORKSPACE_MAX_SIZE_MB` limits
- **TTL Configuration**: Balance `DEEPWIKI_WORKSPACE_TTL_HOURS` with storage capacity

#### Security Considerations
- **URL Validation**: Forbidden patterns prevent access to internal networks
- **Token Redaction**: Sensitive information is automatically redacted from logs
- **Session Management**: Session-based workspace ownership without persistent storage
- **Access Control**: Feature flags control access to multi-repo functionality

#### Monitoring & Alerting
- **Workspace Creation Metrics**: Track success/failure rates and processing times
- **Storage Usage**: Monitor workspace directory size and cleanup effectiveness
- **Feature Flag Status**: Track feature flag usage and rollout effectiveness
- **Error Patterns**: Monitor for common error patterns and adjust limits accordingly