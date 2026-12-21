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
  name: 'forum',
  description: 'Read HLTV forum thread list (/forums) or thread posts/replies (/forums/threads/...)',
  access: 'read',
  example: 'opencli hltv forum https://www.hltv.org/forums --limit 20 -f json',
  domain: 'www.hltv.org',
  strategy: Strategy.UI,
  browser: true,
  navigateBefore: false,
  args: [
    { name: 'url', type: 'string', positional: true, default: `${BASE}/forums`, help: 'HLTV forum URL or thread URL' },
    { name: 'limit', type: 'int', default: 25, help: 'Max threads or posts to return (1-100)' },
  ],
  func: async (page, args) => {
    const rawUrl = String(args.url ?? `${BASE}/forums`).trim() || `${BASE}/forums`;
    let parsed;
    try {
      parsed = new URL(rawUrl);
    } catch {
      throw new ArgumentError('url must be a valid hltv.org forum URL');
    }
    if (parsed.hostname !== 'hltv.org' && parsed.hostname !== 'www.hltv.org') {
      throw new ArgumentError('url must be an hltv.org URL');
    }
    const limit = Math.max(1, Math.min(100, Number(args.limit ?? 25) || 25));
    const isThread = /\/forums\/threads\/\d+/.test(parsed.pathname);

    await page.goto(parsed.toString());
    await waitForPageReady(page, isThread ? '.forum-middle, .forumthread, h1' : 'a[href^="/forums/threads/"]');

    if (isThread) {
      return await page.evaluate((payload) => {
        const clean = (v) => String(v ?? '').replace(/\s+/g, ' ').trim();
        const title = clean(document.querySelector('h1, .forum-topbar-title')?.textContent);
        const posts = [];
        for (const el of document.querySelectorAll('.forumthread, .post, .forum-post')) {
          const author = clean(el.querySelector('.authorAnchor, a[href^="/profile/"]')?.textContent) || null;
          const time = clean(el.querySelector('.post-time, [data-unix]')?.textContent) || null;
          const text = clean(el.querySelector('.forum-middle, .post-text')?.textContent) || '';
          const id = el.getAttribute('id') || null;
          if (!text) continue;
          posts.push({
            index: posts.length + 1,
            id,
            author,
            time,
            text: text.slice(0, 1000),
          });
          if (posts.length >= payload.limit) break;
        }
        return {
          mode: 'thread',
          url: window.location.href,
          title,
          post_count: posts.length,
          posts,
        };
      }, { limit });
    }

    return await page.evaluate((payload) => {
      const clean = (v) => String(v ?? '').replace(/\s+/g, ' ').trim();
      const seen = new Set();
      const threads = [];
      for (const a of document.querySelectorAll('a[href^="/forums/threads/"]')) {
        const href = a.getAttribute('href');
        if (!href) continue;
        const absUrl = new URL(href.split('#')[0], payload.base).toString();
        if (seen.has(absUrl)) continue;
        let title = clean(a.textContent);
        if (!title || title.length < 3) continue;
        seen.add(absUrl);
        const row = a.closest('tr, .tablerow, .forum-thread-row, li');
        const repliesText = row ? clean(row.querySelector('.replies, td:nth-child(2), .activity')?.textContent) : '';
        let repliesMatch = repliesText.match(/\d+/);
        const trailingNum = a.querySelector('span, div.num, .topic-replies');
        if (trailingNum && /^\d+$/.test(clean(trailingNum.textContent))) {
          repliesMatch = [clean(trailingNum.textContent)];
          title = clean(title.replace(new RegExp(`${clean(trailingNum.textContent)}$`), ''));
        }
        threads.push({
          rank: threads.length + 1,
          title,
          replies: repliesMatch ? Number(repliesMatch[0]) : null,
          url: absUrl,
        });
        if (threads.length >= payload.limit) break;
      }
      return {
        mode: 'list',
        url: window.location.href,
        thread_count: threads.length,
        threads,
      };
    }, { base: BASE, limit });
  },
});
