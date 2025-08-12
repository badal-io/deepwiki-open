import { NextRequest, NextResponse } from 'next/server';

const TARGET_SERVER_BASE_URL = process.env.SERVER_BASE_URL || 'http://localhost:8001';

export async function GET(req: NextRequest) {
  try {
    const search = req.nextUrl.search || '';
    const targetUrl = `${TARGET_SERVER_BASE_URL}/api/system/artifacts/file${search}`;
    const backendResponse = await fetch(targetUrl, { method: 'GET' });

    // Pass through status and headers important for download
    const headers = new Headers();
    const ct = backendResponse.headers.get('Content-Type') || 'application/octet-stream';
    const cd = backendResponse.headers.get('Content-Disposition');
    headers.set('Content-Type', ct);
    if (cd) headers.set('Content-Disposition', cd);

    const arrayBuffer = await backendResponse.arrayBuffer();
    return new NextResponse(arrayBuffer, { status: backendResponse.status, headers });
  } catch (error) {
    console.error('Error proxying artifact file:', error);
    return new NextResponse(JSON.stringify({ error: 'Proxy error' }), { status: 500 });
  }
}

export function OPTIONS() {
  return new NextResponse(null, { status: 204 });
}


