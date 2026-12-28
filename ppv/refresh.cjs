const {chromium} = require('playwright');
const fs = require('node:fs');
const {directHls, catalogueOptions} = require('./catalog.cjs');
const home = 'https://livsport.pages.dev/';
async function pool(items, fn) {
  let next = 0;
  const results = [];
  await Promise.all(Array.from({length: 6}, async () => {
    while (next < items.length) {
      const i = next++;
      results[i] = await fn(items[i], i);
    }
  }));
  return results.flat();
}
async function collect(browser) {
  const page = await browser.newPage();
  const catalog = new Map();
  // Wait for the catalogue JSON itself; cards may render before the response
  // callback has finished parsing it.
  const [response] = await Promise.all([
    page.waitForResponse(r => new URL(r.url()).pathname === '/api/streams' && r.ok(), {timeout:30000}),
    page.goto(home,{waitUntil:'domcontentloaded'})
  ]);
  const index = await response.json();
  if (!Array.isArray(index?.streams)) throw Error('Unexpected Livsport catalogue schema');
  for (const category of index.streams)
    for (const event of category.streams || []) catalog.set(String(event.id), event);
  const live = page.locator('section#live a[id^="card-"]');
  await live.first().waitFor({timeout:20000});
  const ids = await live.evaluateAll(cards=>cards.map(card=>card.id.slice(5)));
  const {options, restricted, noDirect} = catalogueOptions(ids, catalog, home);
  console.log(ids.length,'Live now cards',options.length,'options',restricted,'restricted variants',noDirect,'without published direct HLS');
  await page.close();
  let failures = 0, completed = 0, unsupported = 0;
  const rows = await pool(options, async ({sources,...entry}) => {
    const links = new Set();
    for (const src of new Set(sources)) {
      if (directHls(src)) {
        links.add(src);
        continue;
      }
      if (!/^https:\/\/taifood-blog\.asia\/embed\//.test(src)) { unsupported++; continue; }
      const page = await browser.newPage();
      try {
        await page.context().route('**/*', route => {
          const req = route.request();
          if (/\.m3u8(?:[?#]|$)/i.test(req.url())) links.add(req.url());
          if (new URL(req.url()).origin !== new URL(src).origin || req.resourceType()==='media')
            return route.abort();
          return route.continue();
        });
        page.context().on('request',req=>{
          if (/\.m3u8(?:[?#]|$)/i.test(req.url())) links.add(req.url());
        });
        const loaded = page.waitForResponse(r=>r.url()===src,{timeout:12000});
        await page.route(home, route=>route.fulfill({contentType:'text/html',body:'<iframe allow="autoplay"></iframe>'}));
        await page.goto(home);
        await page.locator('iframe').evaluate((el,url)=>el.src=url,src);
        const response = await loaded;
        if (!response.ok()) throw Error('Player unavailable');
        await page.waitForTimeout(6500);
      } catch { failures++; }
      finally { await page.context().close(); }
    }
    if (++completed%25===0) console.log(completed,'checked',failures,'errors');
    return [...links].map(url=>({...entry,url}));
  });

  const seen = new Set(), entries=[];
  for (const row of rows) {
    const {url} = row;
    if (seen.has(url) || !/^https?:\/\/[^\s]+$/i.test(url)) continue;
    seen.add(url);
    if (!/^https:\/\/[^\s]+$/.test(row.page)) throw Error('Invalid player URL');
    entries.push(row);
  }
  console.log(seen.size,'unique links',failures,'player errors',unsupported,'unsupported source URLs');
  if (failures) console.warn("::warning::Some live players failed to load");
  if (!seen.size) throw Error('No supported HLS sources in current catalogue; keeping previous PPV.m3u. Check the published source format.');
  const playlist = require('node:child_process').execFileSync(
    'python3', ['-m','ppv.format_playlist'], {input:JSON.stringify(entries)});
  fs.writeFileSync('PPV.m3u', playlist);
}
async function main() {
  const browser = await chromium.launch({headless:false});
  try { await collect(browser); }
  finally { await browser.close(); }
}
main().catch(error=>{console.error(error.message);process.exit(1)});
