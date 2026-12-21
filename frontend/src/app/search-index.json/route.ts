import { buildSearchIndex, getCatalog } from '@/lib/server-api';

// The list behind the search field in the site header, loaded when the field is first opened.
// Not under /api/: nginx sends that prefix to Django.
export const dynamic = 'force-dynamic';

export async function GET() {
  const index = buildSearchIndex(await getCatalog());
  return Response.json(index, { headers: { 'Cache-Control': 'public, max-age=300' } });
}
