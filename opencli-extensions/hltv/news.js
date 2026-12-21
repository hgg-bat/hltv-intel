import { cli, Strategy } from '@jackwener/opencli/registry';
import { ArgumentError } from '@jackwener/opencli/errors';

const BASE = 'https://www.hltv.org';

async function waitForPageReady(page, selector, timeoutMs = 15000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const ok = await page.evaluate((sel) => Boolean(document.querySelector(sel)), selector);
    if (ok) return true;
    await new Promise((r) => setTimeout(r, 500));
  }
  return false;
}

cli({
  site: 'hltv',
  name: 'news',
  description: 'List latest HLTV news articles (title, date, comments count, URL)',
  access: 'read',
  example: 'opencli hltv news --limit 15 -f json',
  domain: 'www.hltv.org',
  strategy: Strategy.UI,
  browser: true,
  navigateBefore: false,
  args: [
    { name: 'limit', type: 'int', default: 15, help: 'Max news items to return (1-50)' },
    { name: 'url', type: 'string', default: BASE, help: 'HLTV listing URL (default homepage)' },
  ],
  columns: ['rank', 'title', 'date', 'comments', 'url'],
  func: async (page, args) => {
    const limit = Number(args.limit ?? 15);
    if (!Number.isInteger(limit) || limit <= 0 || limit > 50) {
      throw new ArgumentError('limit must be an integer between 1 and 50');
    }
    const targetUrl = String(args.url ?? BASE).trim() || BASE;
    let parsed;
    try {
      parsed = new URL(targetUrl);
    } catch {
      throw new ArgumentError('url must be a valid hltv.org URL');
    }
    if (parsed.hostname !== 'hltv.org' && parsed.hostname !== 'www.hltv.org') {
      throw new ArgumentError('url must be an hltv.org URL');
    }

    await page.goto(parsed.toString());
    await waitForPageReady(page, 'a.newsline, a[href^="/news/"]');

    return await page.evaluate((payload) => {
      const clean = (v) => String(v ?? '').replace(/\s+/g, ' ').trim();
      const seen = new Set();
      const rows = [];
      const links = document.querySelectorAll('a.newsline, a.article[href^="/news/"], a[href^="/news/"]');

      for (const a of links) {
        const href = a.getAttribute('href');
        if (!href || !/^\/news\/\d+\//.test(href)) continue;
        const absUrl = new URL(href, payload.base).toString();
        if (seen.has(absUrl)) continue;

        const titleEl = a.querySelector('.newstext, .news-item-headline, h2, h3') || a;
        let title = clean(titleEl.textContent);
        const dateEl = a.querySelector('.newsrecent, .news-item-date, time');
        const date = dateEl ? clean(dateEl.textContent) : null;
        const commentEl = a.querySelector('.newstc div:last-child, .news-item-comments');
        let comments = null;
        if (commentEl) {
          const m = clean(commentEl.textContent).match(/\d+/);
          if (m) comments = Number(m[0]);
        }

        if (!title || title.length < 6) continue;
        seen.add(absUrl);
        rows.push({
          rank: rows.length + 1,
          title,
          date,
          comments,
          url: absUrl,
        });
        if (rows.length >= payload.limit) break;
      }
      return rows;
    }, { base: BASE, limit });
  },
});
