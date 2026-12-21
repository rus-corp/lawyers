import { getCatalog, getNews, getPaymentsEnabled } from '@/lib/server-api';
import { SITE_NAME, SITE_URL } from '@/lib/site';
import { truncate } from '@/lib/text';

// Built on every request from the same data as sitemap.xml, so a new document shows up at once.
export const dynamic = 'force-dynamic';

const PAGES: [string, string][] = [
  ['Каталог документов', '/categories'],
  ['О сервисе', '/about'],
  ['Контакты', '/contacts'],
  ['Публичная оферта', '/offer'],
];

// Square brackets in a title would end the link text early.
const linkText = (text: string) => text.replace(/[[\]]/g, '').replace(/\s+/g, ' ').trim();
const link = (title: string, path: string) => `[${linkText(title)}](${SITE_URL}${path})`;

export async function GET() {
  const [catalog, news, paymentsEnabled] = await Promise.all([
    getCatalog(),
    getNews().catch(() => []),
    getPaymentsEnabled(),
  ]);

  const lines = [
    `# ${SITE_NAME}`,
    '',
    `> ${SITE_NAME} — каталог шаблонов юридических документов: исковые заявления, претензии, ходатайства и договоры ` +
      'в формате Word (.docx) с инструкцией по заполнению. ' +
      (paymentsEnabled
        ? 'Документ отправляется на электронную почту после оплаты.'
        : 'Документ бесплатно отправляется на электронную почту.'),
    '',
    '## Основные страницы',
    '',
    ...PAGES.map(([title, path]) => `- ${link(title, path)}`),
  ];

  for (const category of catalog) {
    lines.push('', `## ${link(category.title, category.url)}`);
    // Groups without documents have nothing to point to yet.
    for (const section of category.sections.filter(item => item.documents.length > 0)) {
      lines.push('', `### ${link(section.title, section.url)}`, '');
      for (const document of section.documents) {
        const description = document.description.replace(/\s+/g, ' ').trim();
        lines.push(`- ${link(document.title, document.url)}${description ? `: ${truncate(description, 200)}` : ''}`);
      }
    }
  }

  if (news.length > 0) {
    lines.push('', `## ${link('Статьи', '/news')}`, '');
    lines.push(...news.map(item => `- ${link(item.title, `/news/${item.slug}`)}`));
  }

  return new Response(lines.join('\n') + '\n', {
    headers: { 'Content-Type': 'text/markdown; charset=utf-8' },
  });
}
