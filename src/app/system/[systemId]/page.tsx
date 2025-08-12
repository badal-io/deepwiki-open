'use client';

import React, { useEffect, useState } from 'react';
import { useParams } from 'next/navigation';
import Markdown from '@/components/Markdown';
import Mermaid from '@/components/Mermaid';
import { useRouter } from 'next/navigation';

type SystemArtifacts = {
  integration_map_path: string;
  interactions_mmd_path: string;
  architecture_system_md_path: string;
  interactions_mmd_url?: string;
  architecture_system_md_url?: string;
  integration_map_url?: string;
};

type PerRepoArtifacts = {
  owner: string;
  repo: string;
  repo_type: string;
  architecture_md_path: string;
  architecture_mmd_path: string;
  function_hierarchy_json_path: string;
  function_summaries_json_path: string;
  stakeholders_json_path: string;
  business_logic_json_path: string;
  architecture_md_url?: string;
  architecture_mmd_url?: string;
  function_hierarchy_json_url?: string;
  function_summaries_json_url?: string;
  stakeholders_json_url?: string;
  business_logic_json_url?: string;
  architecture_md_preview?: string;
};

type SystemResponse = {
  systemId: string;
  per_repo: PerRepoArtifacts[];
  system: SystemArtifacts;
  partial?: boolean;
  errors?: { owner: string; repo: string; repo_type: string; message: string }[];
  previews?: { architecture_system_md?: string; interactions_mmd?: string };
};

export default function SystemDocsPage() {
  const params = useParams();
  const systemId = params.systemId as string;
  const router = useRouter();

  const [data, setData] = useState<SystemResponse | null>(null);
  const [md, setMd] = useState<string>('');
  const [mmd, setMmd] = useState<string>('');
  const [error, setError] = useState<string | null>(null);
  // no-op state reserved for future UX polish (download progress)
  const [isRegenerating, setIsRegenerating] = useState(false);

  useEffect(() => {
    const run = async () => {
      try {
        const res = await fetch(`/api/system/artifacts?systemId=${encodeURIComponent(systemId)}`);
        const json = await res.json();
        if (!res.ok) {
          setError(json?.error || 'Failed to load system artifacts');
          return;
        }
        setData(json);
        if (json?.previews?.architecture_system_md) setMd(json.previews.architecture_system_md);
        if (json?.previews?.interactions_mmd) setMmd(json.previews.interactions_mmd);
      } catch (err) {
        console.error('Error fetching system artifacts', err);
        setError('Unexpected error while fetching system artifacts');
      }
    };
    if (systemId) run();
  }, [systemId]);

  const handleRegenerate = async () => {
    if (!data) return;
    try {
      setIsRegenerating(true);
      // Build a minimal payload from current per_repo entries
      const repos = (data.per_repo || []).map(p => ({
        owner: p.owner,
        repo: p.repo,
        type: (p.repo_type as unknown as string) || 'github'
      }));
      if (!repos.length) {
        setError('No repositories to regenerate');
        return;
      }
      const payload = { repos, language: 'en', force: true };
      const resp = await fetch('/api/analyze/multi', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const json = await resp.json();
      if (!resp.ok) {
        setError(json?.error || 'Failed to regenerate');
        return;
      }
      const nextId = json?.systemId || systemId;
      router.push(`/system/${nextId}`);
    } catch (e) {
      console.error('Regenerate failed', e);
      setError('Unexpected error while regenerating');
    } finally {
      setIsRegenerating(false);
    }
  };

  return (
    <div className="p-6 max-w-5xl mx-auto">
      <h1 className="text-2xl font-bold mb-2">System Documentation</h1>
      <div className="text-sm text-[var(--muted)] mb-4">systemId: {systemId}</div>
      {data?.partial && data.errors && (
        <div className="p-3 rounded border border-yellow-400 bg-yellow-50 text-yellow-800 mb-4">
          Some repositories failed during analysis:
          <ul className="list-disc ml-5 mt-1">
            {data.errors.map((e, i) => (
              <li key={i}>{`${e.repo_type}:${e.owner}/${e.repo} — ${e.message}`}</li>
            ))}
          </ul>
        </div>
      )}
      {error && (
        <div className="p-3 rounded border border-red-400 bg-red-50 text-red-800 mb-4">{error}</div>
      )}

      <div className="grid grid-cols-1 gap-6">
        <div className="flex items-center justify-between">
          <div />
          <div className="flex items-center gap-3">
            {data?.system?.integration_map_url && (
              <a className="text-sm text-[var(--accent-primary)] hover:underline" href={data.system.integration_map_url} download>
                Download integration_map.json
              </a>
            )}
            <button
              className="btn-japanese px-3 py-1.5 rounded disabled:opacity-50"
              onClick={handleRegenerate}
              disabled={isRegenerating}
            >
              {isRegenerating ? 'Regenerating…' : 'Regenerate'}
            </button>
          </div>
        </div>
        <div className="bg-[var(--card-bg)] p-4 rounded border border-[var(--border-color)]">
          <h2 className="text-lg font-semibold mb-3">Interactions</h2>
          {mmd ? <Mermaid chart={mmd} /> : <div className="text-sm text-[var(--muted)]">No diagram preview available.</div>}
          {(data?.system?.interactions_mmd_url || data?.system?.interactions_mmd_path) && (
            <div className="mt-2">
              <a className="text-sm text-[var(--accent-primary)] hover:underline" href={data.system.interactions_mmd_url || data.system.interactions_mmd_path} download>
                Download interactions.mmd
              </a>
            </div>
          )}
        </div>

        <div className="bg-[var(--card-bg)] p-4 rounded border border-[var(--border-color)]">
          <h2 className="text-lg font-semibold mb-3">System Architecture</h2>
          {md ? <Markdown content={md} /> : <div className="text-sm text-[var(--muted)]">No markdown preview available.</div>}
          {(data?.system?.architecture_system_md_url || data?.system?.architecture_system_md_path) && (
            <div className="mt-2">
              <a className="text-sm text-[var(--accent-primary)] hover:underline" href={data.system.architecture_system_md_url || data.system.architecture_system_md_path} download>
                Download architecture_system.md
              </a>
            </div>
          )}
        </div>

        <div className="bg-[var(--card-bg)] p-4 rounded border border-[var(--border-color)]">
          <h2 className="text-lg font-semibold mb-3">Per-Repo Artifacts</h2>
          {data?.per_repo?.length ? (
            <table className="w-full text-sm">
              <thead>
                <tr className="text-left">
                  <th className="py-2 pr-3">Repository</th>
                  <th className="py-2 pr-3">Architecture</th>
                  <th className="py-2 pr-3">Diagrams</th>
                  <th className="py-2 pr-3">Functions</th>
                  <th className="py-2 pr-3">Stakeholders</th>
                  <th className="py-2 pr-3">Business Logic</th>
                </tr>
              </thead>
              <tbody>
                {data.per_repo.map((p, idx) => (
                  <tr key={idx} className="border-t border-[var(--border-color)]">
                    <td className="py-2 pr-3">{`${p.repo_type}:${p.owner}/${p.repo}`}</td>
                    <td className="py-2 pr-3">
                      <div className="flex flex-col">
                        {(p.architecture_md_url || p.architecture_md_path) ? (
                          <a className="text-[var(--accent-primary)] hover:underline truncate" href={p.architecture_md_url || p.architecture_md_path} download title={p.architecture_md_url || p.architecture_md_path}>MD</a>
                        ) : (
                          <span className="text-[var(--muted)]">Missing</span>
                        )}
                      </div>
                    </td>
                    <td className="py-2 pr-3">
                      {(p.architecture_mmd_url || p.architecture_mmd_path) ? (
                        <a className="text-[var(--accent-primary)] hover:underline truncate" href={p.architecture_mmd_url || p.architecture_mmd_path} download title={p.architecture_mmd_url || p.architecture_mmd_path}>Mermaid</a>
                      ) : (
                        <span className="text-[var(--muted)]">Missing</span>
                      )}
                    </td>
                    <td className="py-2 pr-3">
                      <div className="flex flex-col">
                        {(p.function_hierarchy_json_url || p.function_hierarchy_json_path) ? (
                          <a className="text-[var(--accent-primary)] hover:underline truncate" href={p.function_hierarchy_json_url || p.function_hierarchy_json_path} download title={p.function_hierarchy_json_url || p.function_hierarchy_json_path}>Hierarchy</a>
                        ) : (
                          <span className="text-[var(--muted)]">Hierarchy missing</span>
                        )}
                        {(p.function_summaries_json_url || p.function_summaries_json_path) ? (
                          <a className="text-[var(--accent-primary)] hover:underline truncate" href={p.function_summaries_json_url || p.function_summaries_json_path} download title={p.function_summaries_json_url || p.function_summaries_json_path}>Summaries</a>
                        ) : (
                          <span className="text-[var(--muted)]">Summaries missing</span>
                        )}
                      </div>
                    </td>
                    <td className="py-2 pr-3">
                      {(p.stakeholders_json_url || p.stakeholders_json_path) ? (
                        <a className="text-[var(--accent-primary)] hover:underline truncate" href={p.stakeholders_json_url || p.stakeholders_json_path} download title={p.stakeholders_json_url || p.stakeholders_json_path}>Stakeholders</a>
                      ) : (
                        <span className="text-[var(--muted)]">Missing</span>
                      )}
                    </td>
                    <td className="py-2 pr-3">
                      {(p.business_logic_json_url || p.business_logic_json_path) ? (
                        <a className="text-[var(--accent-primary)] hover:underline truncate" href={p.business_logic_json_url || p.business_logic_json_path} download title={p.business_logic_json_url || p.business_logic_json_path}>Business</a>
                      ) : (
                        <span className="text-[var(--muted)]">Missing</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <div className="text-sm text-[var(--muted)]">No per-repo artifacts.</div>
          )}
        </div>

        {/* Optional per-repo previews */}
      {data?.per_repo?.length ? (
        <div className="bg-[var(--card-bg)] p-4 rounded border border-[var(--border-color)]">
          <h2 className="text-lg font-semibold mb-3">Per-Repo Architecture Previews</h2>
          <div className="space-y-6">
            {data.per_repo.map((p, idx) => (
              <div key={`prev-${idx}`} className="border-t first:border-t-0 border-[var(--border-color)] pt-4">
                <div className="text-sm font-medium mb-2">{`${p.repo_type || 'repo'}:${p.owner}/${p.repo}`}</div>
                {p.architecture_md_preview ? (
                  <div className="prose prose-invert max-w-none text-sm">
                    <Markdown content={p.architecture_md_preview} />
                  </div>
                ) : (
                  <div className="text-sm text-[var(--muted)]">No preview available.</div>
                )}
                <div className="mt-2">
                  {(p.architecture_md_url || p.architecture_md_path) && (
                    <a className="text-[var(--accent-primary)] hover:underline text-sm" href={p.architecture_md_url || p.architecture_md_path} download>
                      Download full architecture.md
                    </a>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : null}
      </div>
    </div>
  );
}


