const {chromium} = require('playwright');
const fs = require('node:fs');
const api = 'https://api.ppv.st/api/streams';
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
async function read(path) {
  const response = await fetch(api + path, {signal: AbortSignal.timeout(15000)});
  const body = await response.json();
  if (!response.ok || !body.success) throw Error('Catalogue request failed');
  return body;
}
async function main() {
  const index = await read('');
  const events = index.streams.flatMap(c => c.streams);
  const options = await pool(events, async (event) => {
    const {data} = await read('/'+event.uri_name);
    if (data.auth || data.vip_stream) return [];
    return [data,...(data.substreams || [])].filter(v=>!v.auth && !v.vip_stream)
      .map(v=>({title:[event.name,v.source_tag].filter(Boolean).join(' - '),
        sources:[v.m3u8,...(v.sources || []).map(s=>s.data),v.iframe].filter(Boolean)}));
  });
  console.log(events.length,'events',options.length,'options');
  const browser = await chromium.launch();
  let failures = 0, completed = 0;
  const rows = await pool(options, async ({title,sources}) => {
    const links = new Set();
    for (const src of new Set(sources)) {
      if (/^https?:\/\/[^\s]+\.m3u8(?:[?#]|$)/i.test(src)) {
        links.add(src);
        continue;
      }
      if (!/^https:\/\/taifood-blog\.asia\/embed\//.test(src)) continue;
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
        const response = await page.goto(src,{waitUntil:'domcontentloaded',timeout:15000});
        if (!response.ok()) throw Error('Player unavailable');
        await page.waitForTimeout(6500);
      } catch { failures++; }
      finally { await page.context().close(); }
    }
    if (++completed%25===0) console.log(completed,'checked',failures,'errors');
    return [...links].map(url=>({title,url}));
  });
  await browser.close();
  const seen = new Set(), lines=['#EXTM3U'];
  for (const {title,url} of rows) {
    if (seen.has(url) || !/^https?:\/\/[^\s]+$/i.test(url)) continue;
    seen.add(url);
    lines.push('#EXTINF:-1 group-title="PPV",'+title.replace(/[\r\n]/g,' '),url);
  }
  console.log(seen.size,'unique links',failures,'player errors');
  if (!seen.size || failures) throw Error('Incomplete refresh, keeping previous playlist');
  fs.writeFileSync('PPV.m3u',lines.join('\n')+'\n');
}
main().catch(error=>{console.error(error.message);process.exit(1)});
