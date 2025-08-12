import { NextRequest, NextResponse } from 'next/server';

const TARGET_SERVER_BASE_URL = process.env.SERVER_BASE_URL || 'http://localhost:8001';

export async function GET(req: NextRequest) {
  const { searchParams } = new URL(req.url);
  const systemId = searchParams.get('systemId');
  if (!systemId) {
    return NextResponse.json({ error: 'systemId is required' }, { status: 400 });
  }
  try {
    const targetUrl = `${TARGET_SERVER_BASE_URL}/api/system/artifacts?systemId=${encodeURIComponent(systemId)}`;
    const backendResponse = await fetch(targetUrl, { method: 'GET' });
    const data = await backendResponse.json().catch(() => ({}));
    return NextResponse.json(data, { status: backendResponse.status });
  } catch (error) {
    console.error('Error fetching system artifacts:', error);
    return NextResponse.json({ error: 'Proxy error' }, { status: 500 });
  }
}

export function OPTIONS() {
  return new NextResponse(null, { status: 204 });
}


