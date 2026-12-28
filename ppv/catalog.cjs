// Parse only explicitly published direct manifests from unrestricted catalogue entries.
function webUrl(value) {
  if (typeof value !== 'string' || /\s/.test(value)) return null;
  try {
    const url = new URL(value);
    return /^https?:$/.test(url.protocol) && !url.username && !url.password ? url : null;
  } catch { return null; }
}

function directHls(value) {
  const url = webUrl(value);
  return !!url && /\.m3u8$/i.test(url.pathname);
}

function publishedSources(variant) {
  const sources = [variant.m3u8, variant.playlist_full, variant.iframe];
  for (const source of Array.isArray(variant.sources) ? variant.sources : []) {
    if (source && ['hls', 'playlist', 'm3u8'].includes(source.type)) sources.push(source.data);
  }
  return [...new Set(sources.filter(directHls))];
}

function catalogueOptions(ids, catalog, home) {
  const options = [];
  let restricted = 0, noDirect = 0;
  for (const id of ids) {
    const event = catalog.get(id);
    if (!event) throw Error('Missing live card ' + id);
    if (event.auth || event.vip_stream) { restricted++; continue; }
    const variants = [event, ...(Array.isArray(event.substreams) ? event.substreams : [])];
    for (const v of variants) {
      if (!v || v.auth || v.vip_stream) { restricted++; continue; }
      const direct = publishedSources(v);
      if (!direct.length) noDirect++;
      const iframe = webUrl(v.iframe);
      if (!direct.length && !iframe) continue;
      options.push({name:event.name, source_tag:v.source_tag || '', locale:v.locale || event.locale || '',
        provider:'PPV', group:event.category_name || 'PPV', poster:event.poster || '',
        starts_at:event.starts_at || 0, identity:'livsport:'+id+':'+(v.id ?? event.id ?? id),
        page:iframe?.protocol === 'https:' ? v.iframe : home,
        sources:[...new Set([...direct, ...(iframe?.protocol === 'https:' ? [v.iframe] : [])])]});
    }
  }
  return {options, restricted, noDirect};
}
module.exports = {directHls, catalogueOptions};
