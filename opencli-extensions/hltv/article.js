import { cli, Strategy } from '@jackwener/opencli/registry';
import { ArgumentError } from '@jackwener/opencli/errors';

const BASE = 'https://www.hltv.org';

async function waitForPageReady(page, selector, timeoutMs = 25000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const ok = await page.evaluate((sel) => {
      const t = document.title || '';
      if (t.includes('Just a moment') || t.includes('Attention Required')) return false;
      const el = document.querySelector(sel);
      if (!el) return false;
      return (document.body?.innerText?.length || 0) > 500;
    }, selector);
    if (ok) return true;
    await new Promise((r) => setTimeout(r, 800));
  }
  return false;
}

cli({
  site: 'hltv',
  name: 'article',
  description: 'Read an HLTV news article body and top comments',
  access: 'read',
  example: 'opencli hltv article https://www.hltv.org/news/46290/bcgame-dominate-tyloo-to-win-zowie-extremesland-asia-open --comments 20 -f json',
  domain: 'www.hltv.org',
  strategy: Strategy.UI,
  browser: true,
  navigateBefore: false,
  args: [
    { name: 'url', type: 'string', positional: true, required: true, help: 'HLTV news article URL' },
    { name: 'comments', type: 'int', default: 20, help: 'Max comments to return (0-100)' },
    { name: 'maxChars', type: 'int', default: 8000, help: 'Max article body chars (default 8000)' },
  ],
  func: async (page, args) => {
    const rawUrl = String(args.url ?? '').trim();
    let parsed;
    try {
      parsed = new URL(rawUrl);
    } catch {
      throw new ArgumentError('url must be a valid hltv.org news URL');
    }
    if (parsed.hostname !== 'hltv.org' && parsed.hostname !== 'www.hltv.org') {
      throw new ArgumentError('url must be an hltv.org URL');
    }
    const maxComments = Math.max(0, Math.min(100, Number(args.comments ?? 20) || 20));
    const maxChars = Math.max(500, Math.min(40000, Number(args.maxChars ?? 8000) || 8000));

    await page.goto(parsed.toString());
    await waitForPageReady(page, 'h1.headline, .newsitem, .newstext-con');

    return await page.evaluate((payload) => {
      const clean = (v) => String(v ?? '').replace(/\s+/g, ' ').trim();
      const headline = clean(document.querySelector('h1.headline, h1')?.textContent);
      const author = clean(document.querySelector('.authorName, .news-author, a[href^="/profile/"]')?.textContent) || null;
      const date = clean(document.querySelector('.date, .news-date, .newsitem .date')?.textContent) || null;
      const headerText = clean(document.querySelector('.header-text')?.textContent) || null;

      const bodyParts = [];
      for (const el of document.querySelectorAll('.newstext-con, .news-block, .newsitem p')) {
        const txt = clean(el.textContent);
        if (txt && txt.length > 15 && !bodyParts.includes(txt)) {
          bodyParts.push(txt);
        }
      }
      const body = bodyParts.join('\n\n').slice(0, payload.maxChars);

      const comments = [];
      if (payload.maxComments > 0) {
        const threadEls = document.querySelectorAll('.forumthread, .post, .comment-container, .forum-post');
        for (const el of threadEls) {
          const user = clean(el.querySelector('.authorAnchor, .a-reset[href^="/profile/"], .user-name')?.textContent) || null;
          const time = clean(el.querySelector('.post-time, .comment-date, [data-unix]')?.textContent) || null;
          const text = clean(el.querySelector('.forum-middle, .post-text, .comment-text')?.textContent) || '';
          const linkEl = el.querySelector('a[href^="/forums/threads/"], a[href*="#r"]');
          const link = linkEl ? new URL(linkEl.getAttribute('href'), payload.base).toString() : null;
          if (!text || text.length < 3) continue;
          comments.push({
            index: comments.length + 1,
            author: user,
            time,
            text: text.slice(0, 800),
            url: link,
          });
          if (comments.length >= payload.maxComments) break;
        }
      }

      return {
        url: window.location.href,
        headline,
        author,
        date,
        summary: headerText,
        body_length: body.length,
        body,
        comments_count: comments.length,
        comments,
      };
    }, { base: BASE, maxComments, maxChars });
  },
});
