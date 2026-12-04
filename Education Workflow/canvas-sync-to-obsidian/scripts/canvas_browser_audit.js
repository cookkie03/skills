/**
 * Deterministic Canvas recursive crawler for Aside Browser REPL.
 *
 * Usage inside Aside Browser REPL:
 *   const src = await fs.readFile('/Users/luca/.aside/u/0/skills/user/canvas-sync-to-obsidian/scripts/canvas_browser_audit.js', 'utf8');
 *   const fn = new Function('fetch', 'fs', 'path', src + '\nreturn runCanvasAudit;');
 *   const runCanvasAudit = fn(fetch, fs, path);
 *   await runCanvasAudit({
 *     outPath: '/Users/luca/.aside/u/0/sessions/.../tmp/canvas-remote-snapshot.json',
 *     courseIds: [21834, 22132, 22169, 23416, 22720, 23020], // optional: auto-discovers favorites if omitted
 *     // maxDepth is optional; omitted means no depth limit.
 *   });
 */

const CANVAS_BASE = 'https://tilburguniversity.instructure.com';

function parseNextLink(linkHeader) {
  if (!linkHeader) return null;
  for (const part of linkHeader.split(',')) {
    const m = part.match(/<([^>]+)>;\s*rel="next"/);
    if (m) return m[1];
  }
  return null;
}

async function fetchPaginated(url) {
  const results = [];
  let next = url;
  while (next) {
    const res = await fetch(next);
    if (!res.ok) return { ok: false, status: res.status, items: results };
    const data = await res.json();
    if (Array.isArray(data)) results.push(...data);
    next = parseNextLink(res.headers.get('link'));
  }
  return { ok: true, status: 200, items: results };
}

function extractLinksFromHtml(html, courseId) {
  const pages = new Set();
  const fileIds = new Set();
  const quizzes = [];
  const external = [];
  if (!html) return { pages: [], fileIds: [], quizzes, external };

  const hrefRe = /href\s*=\s*["']([^"']+)["']/gi;
  let m;
  while ((m = hrefRe.exec(html)) !== null) {
    const raw = m[1].replace(/&amp;/g, '&').trim();
    if (!raw || raw.startsWith('#') || raw.startsWith('mailto:')) continue;
    const abs = raw.startsWith('/') ? CANVAS_BASE + raw : raw;
    if (!abs.startsWith('http')) continue;

    if (abs.includes('instructure.com')) {
      const pMatch = abs.match(/\/courses\/(\d+)\/pages\/([^/?#]+)/);
      if (pMatch && Number(pMatch[1]) === Number(courseId)) {
        pages.add(decodeURIComponent(pMatch[2]));
        continue;
      }
      const fMatch = abs.match(/\/courses\/(\d+)\/files\/(\d+)/);
      if (fMatch) {
        fileIds.add(Number(fMatch[2]));
        continue;
      }
      const qMatch = abs.match(/\/courses\/(\d+)\/quizzes\/(\d+)/);
      if (qMatch) {
        quizzes.push({ url: abs, id: Number(qMatch[2]) });
        continue;
      }
    } else {
      external.push(abs);
    }
  }
  return {
    pages: [...pages],
    fileIds: [...fileIds],
    quizzes,
    external: [...new Set(external)],
  };
}

async function runCanvasAudit(opts = {}) {
  const maxDepth = opts.maxDepth ?? Infinity;
  const maxPages = opts.maxPages ?? 10000;
  const outPath = opts.outPath;

  let courses = [];
  if (Array.isArray(opts.courseIds) && opts.courseIds.length > 0) {
    for (const cid of opts.courseIds) {
      const r = await fetch(`${CANVAS_BASE}/api/v1/courses/${cid}`);
      if (r.ok) {
        courses.push(await r.json());
      } else {
        courses.push({ id: cid, name: `Course ${cid}`, error_status: r.status });
      }
    }
  } else {
    const fav = await fetchPaginated(`${CANVAS_BASE}/api/v1/users/self/favorites/courses?per_page=100`);
    courses = fav.items;
  }

  const report = {
    generated_at: new Date().toISOString(),
    canvas_base: CANVAS_BASE,
    max_depth: Number.isFinite(maxDepth) ? maxDepth : null,
    max_pages_per_course: maxPages,
    courses: [],
  };

  for (const c of courses) {
    const cid = c.id;
    if (c.error_status) {
      report.courses.push({ id: cid, name: c.name, error: `HTTP ${c.error_status}`, files: [], pages: [], announcements: [], quizzes: [], external_links: [], errors: [] });
      continue;
    }

    const modRes = await fetchPaginated(`${CANVAS_BASE}/api/v1/courses/${cid}/modules?include[]=items&per_page=100`);
    const annRes = await fetchPaginated(`${CANVAS_BASE}/api/v1/courses/${cid}/discussion_topics?only_announcements=true&per_page=100`);

    const fileMap = new Map();
    const pageQueue = [];
    const visitedPages = new Set();
    const pagesOut = [];
    const quizzesOut = [];
    const externalOut = [];
    const errors = [];

    if (!modRes.ok) errors.push({ scope: 'modules', status: modRes.status });
    if (!annRes.ok) errors.push({ scope: 'announcements', status: annRes.status });

    for (const m of modRes.items) {
      for (const it of m.items || []) {
        if (it.type === 'File' && it.content_id) {
          fileMap.set(Number(it.content_id), { id: Number(it.content_id), module: m.name, title: it.title });
        } else if (it.type === 'Page' && it.page_url) {
          pageQueue.push({ slug: it.page_url, depth: 0, module: m.name });
        } else if (it.type === 'Quiz') {
          quizzesOut.push({ title: it.title, url: it.html_url, module: m.name, reason: 'interactive_quiz_skipped' });
        } else if (it.type === 'ExternalUrl' && it.external_url) {
          externalOut.push({ url: it.external_url, title: it.title, from_page: m.name });
        }
      }
    }

    // BFS until exhaustion; visited pages prevent cycles. Report any explicit limit.
    while (pageQueue.length > 0) {
      const { slug, depth, module } = pageQueue.shift();
      if (visitedPages.has(slug)) continue;
      if (depth > maxDepth) { errors.push({scope: "depth_limit", slug, depth}); continue; }
      if (visitedPages.size >= maxPages) { errors.push({scope: "page_limit", remaining: pageQueue.length + 1, limit: maxPages}); break; }
      visitedPages.add(slug);

      const pRes = await fetch(`${CANVAS_BASE}/api/v1/courses/${cid}/pages/${encodeURIComponent(slug)}`);
      if (!pRes.ok) {
        errors.push({ scope: 'page', slug, status: pRes.status });
        continue;
      }
      const pData = await pRes.json();
      pagesOut.push({
        page_id: pData.page_id,
        url: slug,
        html_url: pData.html_url || `${CANVAS_BASE}/courses/${cid}/pages/${slug}`,
        title: pData.title,
        updated_at: pData.updated_at,
        depth,
        module,
      });

      const links = extractLinksFromHtml(pData.body || '', cid);
      for (const fid of links.fileIds) {
        if (!fileMap.has(fid)) fileMap.set(fid, { id: fid, module: module || pData.title, title: null });
      }
      for (const q of links.quizzes) {
        quizzesOut.push({ title: `Quiz ${q.id}`, url: q.url, module: pData.title, reason: 'interactive_quiz_skipped' });
      }
      for (const extUrl of links.external) {
        externalOut.push({ url: extUrl, title: null, from_page: pData.title });
      }
      for (const subSlug of links.pages) {
        if (!visitedPages.has(subSlug)) {
          pageQueue.push({ slug: subSlug, depth: depth + 1, module: pData.title });
        }
      }
    }

    // Resolve file metadata
    const filesOut = [];
    for (const [fid, stub] of fileMap.entries()) {
      const fRes = await fetch(`${CANVAS_BASE}/api/v1/files/${fid}`);
      if (!fRes.ok) {
        errors.push({ scope: 'file', id: fid, status: fRes.status });
        continue;
      }
      const fMeta = await fRes.json();
      filesOut.push({
        id: fid,
        display_name: fMeta.display_name,
        title: stub.title || fMeta.display_name,
        size: fMeta.size,
        updated_at: fMeta.updated_at,
        content_type: fMeta['content-type'],
        module: stub.module,
      });
    }

    const announcementsOut = annRes.items.map((a) => ({
      id: a.id,
      title: a.title,
      posted_at: a.posted_at,
      html_url: a.html_url,
    }));

    report.courses.push({
      id: cid,
      name: c.name,
      modules_count: modRes.items.length,
      files: filesOut,
      pages: pagesOut,
      announcements: announcementsOut,
      quizzes: quizzesOut,
      external_links: externalOut,
      errors,
    });
  }

  if (outPath) {
    await fs.mkdir(path.dirname(outPath), { recursive: true });
    await fs.writeFile(outPath, JSON.stringify(report, null, 2), 'utf8');
  }
  return report;
}
