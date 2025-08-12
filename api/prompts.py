"""
Prompt builders for multi-repo analysis.

These functions construct LLM prompts with repo-prefixed identifiers to ensure
function/class/module IDs are unique across repositories and that generated
documentation headers include the repository context.
"""
from typing import Optional


def build_repo_prefix(repo_type: str, owner: str, repo: str) -> str:
    repo_type = (repo_type or "").strip().lower()
    owner = (owner or "").strip()
    repo = (repo or "").strip()
    return f"{repo_type}:{owner}/{repo}"


def _lang_header(language: Optional[str]) -> str:
    return f"IMPORTANT: Respond in {language}." if language else ""


def build_summarize_architecture_prompt(repo_prefix: str, files_excerpt: str, language: Optional[str] = None) -> str:
    return (
        f"""<role>
You are generating repository architecture documentation for {repo_prefix}.
{_lang_header(language)}
</role>

<requirements>
- Start the document with: "# Architecture — {repo_prefix}"
- Use clear sections: Overview, Key Modules, Data Flows, Infra/Config, Risks/Gaps
- Include a section "Cross-Repo Relationships" with outbound/inbound calls and shared models (if observable)
</requirements>

<context>
{files_excerpt}
</context>
"""
    )


def build_function_hierarchy_prompt(repo_prefix: str, files_excerpt: str, language: Optional[str] = None) -> str:
    return (
        f"""<role>
You extract function/class/module hierarchy for {repo_prefix} and emit a JSON tree.
{_lang_header(language)}
</role>

<format>
Return JSON with shape: {{ "repo": "{repo_prefix}", "nodes": [{{"id":"<repoPrefix>::<file>#<symbol>","type":"function|class|module","children":[]}}] }}
</format>

<rules>
- Prefix all IDs with "{repo_prefix}::"
- Include file path anchors in IDs as "<filePath>#<symbol>"
</rules>

<context>
{files_excerpt}
</context>
"""
    )


def build_function_summaries_prompt(repo_prefix: str, files_excerpt: str, language: Optional[str] = None) -> str:
    return (
        f"""<role>
You summarize functions for {repo_prefix} and output JSON keyed by repo-prefixed IDs.
{_lang_header(language)}
</role>

<format>
Return JSON: {{ "repo": "{repo_prefix}", "functions": {{ "{repo_prefix}::<file>#<symbol>": {{"summary":"...","params":[],"returns":"...","usages":[] }} }} }}
</format>

<rules>
- All function IDs MUST begin with "{repo_prefix}::" and include file path anchors
- Add a section "cross_repo_relations" per function if external calls are detected (optional)
</rules>

<context>
{files_excerpt}
</context>
"""
    )


def build_stakeholders_prompt(repo_prefix: str, files_excerpt: str, language: Optional[str] = None) -> str:
    return (
        f"""<role>
Identify stakeholders for {repo_prefix}: owners, teams, emails, services mentioned in CODEOWNERS, docs, configs.
{_lang_header(language)}
</role>

<format>
Return JSON: {{ "repo": "{repo_prefix}", "stakeholders": [{{"name":"...","role":"...","contact":"...","evidence":"file:line"}}] }}
</format>

<context>
{files_excerpt}
</context>
"""
    )


def build_business_logic_prompt(repo_prefix: str, files_excerpt: str, language: Optional[str] = None) -> str:
    return (
        f"""<role>
Extract business rules/invariants for {repo_prefix} with concise descriptions and file anchors.
{_lang_header(language)}
</role>

<format>
Return JSON: {{ "repo": "{repo_prefix}", "rules": [{{"id":"{repo_prefix}::<file>#<symbol>","description":"...","evidence":"file:line"}}] }}
</format>

<context>
{files_excerpt}
</context>
"""
    )



