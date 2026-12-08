/** Read-only Notion page discovery. Run in Aside Browser REPL with openTab, snapshot and closeTab. */
async function runNotionAudit({canvasSnapshot, outPath, maxPages = 500, timeoutMs = 20000}) {
  const seeds = [];
  for (const course of canvasSnapshot.courses || []) {
    for (const item of course.external_links || []) {
      try {
        const u = new URL(item.url);
        if (u.hostname === 'notion.so' || u.hostname.endsWith('.notion.so') || u.hostname === 'notion.site' || u.hostname.endsWith('.notion.site'))
          seeds.push({url: u.href, course_id: course.id, parent: null});
      } catch (_) {}
    }
  }
  const idOf = url => { const m = new URL(url).pathname.match(/([a-f0-9]{32}|[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12})(?:\/|$)/i); return m ? m[1].replace(/-/g, '').toLowerCase() : null; };
  const queue = [...seeds], seen = new Set(), pages = [], errors = [];
  const deadline = (p, ms) => Promise.race([p, new Promise((_, reject) => setTimeout(() => reject(new Error('timeout')), ms))]);
  while (queue.length && seen.size < maxPages) {
    const item = queue.shift();
    const id = idOf(item.url);
    if (!id) { errors.push({...item, reason:'unrecognized_page_id'}); continue; }
    const key = `${item.course_id}:${id}`;
    if (seen.has(key)) continue;
    seen.add(key);
    let tab;
    try {
      tab = await deadline(openTab(item.url), timeoutMs);
      let snap = await deadline(snapshot(tab), timeoutMs);
      const loaded = x => x.includes('main:') && /heading|generic \"/.test(x);
      for (let attempt = 0; attempt < 4 && !loaded(snap.tree); attempt++) {
        await sleep(1500); snap = await deadline(snapshot(tab), timeoutMs);
      }
      if (!loaded(snap.tree)) throw new Error('page not loaded or access denied');
      const details = await tab.locator('main a').evaluateAll(as => as.map(a => ({url:a.href, title:a.innerText.trim()})));
      const current = new URL(tab.url());
      if (!(current.hostname === 'notion.so' || current.hostname.endsWith('.notion.so') || current.hostname === 'notion.site' || current.hostname.endsWith('.notion.site'))) throw new Error('redirected outside Notion');
      pages.push({id, url: item.url, resolved_url: tab.url(), course_id:item.course_id, parent:item.parent, title:await tab.title(), content_verified:false});
      for (const link of details) {
        let u; try { u = new URL(link.url); } catch (_) { continue; }
        // Follow same-workspace pages only; other domains are recorded as out of scope.
        if (u.hostname === current.hostname && idOf(u.href)) queue.push({url:u.href,course_id:item.course_id,parent:id});
      }
    } catch (e) { errors.push({...item, id, reason:String(e)}); }
    finally { if (tab) await closeTab(tab); }
  }
  if (queue.length) errors.push({reason:'page_limit', limit:maxPages, remaining:queue.length});
  const report = {generated_at:new Date().toISOString(), seeds:seeds.length, pages, errors, complete:false, visible_queue_exhausted:errors.length===0, coverage:'Visible same-host links only; collapsed or virtualized blocks and undiscovered entry points are not guaranteed.'};
  if (outPath) await fs.writeFile(outPath, JSON.stringify(report,null,2));
  return report;
}
