import { NextResponse, type NextRequest } from 'next/server';
import { apiUrl } from '@/lib/api';
import { SITE_URL } from '@/lib/site';

// Redirects from the admin panel's «Редиректы (301)» list. A changed category address adds one there by
// itself. The list is small and is kept in memory, so a page costs no request to the API.
const TTL = 60_000;
const TIMEOUT = 3_000;

let cache: { expires: number; map: Map<string, string> } = { expires: 0, map: new Map() };
let loading: Promise<void> | null = null;

async function refresh() {
  try {
    const response = await fetch(apiUrl('redirects/'), { cache: 'no-store', signal: AbortSignal.timeout(TIMEOUT) });
    if (!response.ok) throw new Error(`API ${response.status}`);
    const list = (await response.json()) as { old_path: string; new_path: string }[];
    cache = { expires: Date.now() + TTL, map: new Map(list.map(item => [item.old_path, item.new_path])) };
  } catch (error) {
    // The previous list keeps working; the next attempt is made in a minute.
    console.error('Redirects are unavailable', error);
    cache = { ...cache, expires: Date.now() + TTL };
  }
}

async function redirects(): Promise<Map<string, string>> {
  if (cache.expires <= Date.now()) {
    loading ??= refresh().finally(() => {
      loading = null;
    });
    await loading;
  }
  return cache.map;
}

function decode(path: string): string {
  try {
    return decodeURIComponent(path);
  } catch {
    return path;
  }
}

export async function proxy(request: NextRequest) {
  const path = decode(request.nextUrl.pathname).replace(/\/+$/, '') || '/';
  const target = (await redirects()).get(path);
  if (!target) return;
  // The app knows neither the public host nor the scheme: nginx passes the host in the Host header and
  // talks to the app over plain http. The site's own address gives both; a local run keeps its own host.
  const host = request.headers.get('host');
  const base = host === new URL(SITE_URL).host ? SITE_URL : host ? `${request.nextUrl.protocol}//${host}` : request.url;
  const url = new URL(encodeURI(target), base);
  url.search = request.nextUrl.search;
  return NextResponse.redirect(url, 301);
}

export const config = {
  // Pages only: no Next.js assets, no files with an extension, nothing nginx sends to Django.
  matcher: ['/((?!_next/|api/|admin/|media/|static/|.*\\.[a-zA-Z0-9]+$).*)'],
};
