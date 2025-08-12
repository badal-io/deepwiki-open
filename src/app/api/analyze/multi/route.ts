import { NextRequest, NextResponse } from 'next/server';

const TARGET_SERVER_BASE_URL = process.env.SERVER_BASE_URL || 'http://localhost:8001';

export type RepoType = 'github' | 'gitlab' | 'bitbucket' | 'local' | 'web';
export type RepoInput = {
  owner: string;
  repo: string;
  type: RepoType;
  token?: string | null;
  localPath?: string | null;
  repoUrl?: string | null;
};

export type MultiRepoAnalyzeProxyRequest = {
  repos: RepoInput[];
  language?: string;
  provider?: string;
  model?: string | null;
  excluded_dirs?: string | null;
  excluded_files?: string | null;
  included_dirs?: string | null;
  included_files?: string | null;
};

export async function POST(req: NextRequest) {
  try {
    const payload = (await req.json()) as MultiRepoAnalyzeProxyRequest;
    if (!payload?.repos || !Array.isArray(payload.repos) || payload.repos.length === 0) {
      return NextResponse.json({ error: 'At least one repository is required' }, { status: 400 });
    }
    // Basic validation for each repo input
    for (const r of payload.repos) {
      if (!r.owner || !r.repo || !r.type) {
        return NextResponse.json({ error: 'Invalid repo input: owner, repo, and type are required' }, { status: 400 });
      }
    }

    const targetUrl = `${TARGET_SERVER_BASE_URL}/api/analyze/multi`;
    const backendResponse = await fetch(targetUrl, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    });

    const data = await backendResponse.json().catch(() => ({}));
    return NextResponse.json(data, { status: backendResponse.status });
  } catch (error) {
    console.error('Error proxying multi analyze:', error);
    return NextResponse.json({ error: 'Proxy error' }, { status: 500 });
  }
}

export function OPTIONS() {
  return new NextResponse(null, { status: 204 });
}


