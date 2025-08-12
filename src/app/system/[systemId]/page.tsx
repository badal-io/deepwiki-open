'use client';

import React, { useEffect, useState } from 'react';
import { useParams } from 'next/navigation';
import Markdown from '@/components/Markdown';
import Mermaid from '@/components/Mermaid';

type SystemArtifacts = {
  integration_map_path: string;
  interactions_mmd_path: string;
  architecture_system_md_path: string;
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

  const [data, setData] = useState<SystemResponse | null>(null);
  const [md, setMd] = useState<string>('');
  const [mmd, setMmd] = useState<string>('');
  const [error, setError] = useState<string | null>(null);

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
        <div className="bg-[var(--card-bg)] p-4 rounded border border-[var(--border-color)]">
          <h2 className="text-lg font-semibold mb-3">Interactions</h2>
          {mmd ? <Mermaid chart={mmd} /> : <div className="text-sm text-[var(--muted)]">No diagram preview available.</div>}
        </div>

        <div className="bg-[var(--card-bg)] p-4 rounded border border-[var(--border-color)]">
          <h2 className="text-lg font-semibold mb-3">System Architecture</h2>
          {md ? <Markdown content={md} /> : <div className="text-sm text-[var(--muted)]">No markdown preview available.</div>}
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
                        <span className="truncate" title={p.architecture_md_path}>MD</span>
                      </div>
                    </td>
                    <td className="py-2 pr-3">
                      <span className="truncate" title={p.architecture_mmd_path}>Mermaid</span>
                    </td>
                    <td className="py-2 pr-3">
                      <div className="flex flex-col">
                        <span className="truncate" title={p.function_hierarchy_json_path}>Hierarchy</span>
                        <span className="truncate" title={p.function_summaries_json_path}>Summaries</span>
                      </div>
                    </td>
                    <td className="py-2 pr-3">
                      <span className="truncate" title={p.stakeholders_json_path}>Stakeholders</span>
                    </td>
                    <td className="py-2 pr-3">
                      <span className="truncate" title={p.business_logic_json_path}>Business</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <div className="text-sm text-[var(--muted)]">No per-repo artifacts.</div>
          )}
        </div>
      </div>
    </div>
  );
}


