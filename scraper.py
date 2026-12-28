"""Discover public stream sources and export reachable live feeds."""
import concurrent.futures
import datetime as dt
import html
from functools import lru_cache
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from metadata import clean_title, decorate, ppv_catalog, roxie_group
from hybrid import collect_imports, load_config

BASE = os.getenv('SOURCE_URL', 'https://roxiestreams.info/').rstrip('/') + '/'
BACKUPS = tuple(x.strip().rstrip('/')+'/' for x in os.getenv('SOURCE_BACKUP_URLS','https://roxiestreams.biz/,https://roxiestreams.su/').split(',') if x.strip())
ROXIE_HOSTS = {'roxiestreams.info','roxiestreams.biz','roxiestreams.su'}
CRACK_HOSTS = {'crackstreams.fi', 'www.crackstreams.fi'}
CRACK_LEAGUES = {
    'nflstreams': 'NFL', 'nbastreams': 'NBA', 'nbaregular66': 'NBA',
    'mlbwildcard': 'MLB', 'nhlstreams': 'NHL', 'mmastreams': 'Combat Sports',
    'boxingcasino': 'Boxing', 'ncaa': 'NCAA', 'ncaab': 'NCAAB',
    'wwestreams': 'WWE', 'wnbastreamss': 'WNBA', 'cfl': 'CFL',
}

UA = 'Mozilla/5.0 (compatible; LivePlaylist/1.0)'
TIMEOUT = 12


def fetch(url, referer=BASE):
    for attempt in range(2):
        try:
            with urlopen(Request(url, headers={'User-Agent': UA, 'Referer': referer}), timeout=TIMEOUT) as response:
                return response.read(2_000_000).decode('utf-8', errors='replace')
        except HTTPError as exc:
            # Do not retry authorization or access-denied responses.
            if exc.code in (401, 403) or attempt:
                raise
            time.sleep(0.5)
        except Exception:
            if attempt:
                raise
            time.sleep(0.5)


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.current = None
        self.heading = False
        self.title = ''

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'a' and attrs.get('href'):
            self.current = [attrs['href'], '']
        if tag in ('h1', 'h2') and not self.title:
            self.heading = True

    def handle_data(self, data):
        if self.current is not None:
            self.current[1] += data
        if self.heading:
            self.title += data

    def handle_endtag(self, tag):
        if tag == 'a' and self.current is not None:
            self.links.append(tuple(self.current))
            self.current = None
        if tag in ('h1', 'h2'):
            self.heading = False


def internal_links(text, page, base=None):
    base = base or BASE
    parser = Links()
    parser.feed(text)
    for href, label in parser.links:
        url = urljoin(page, href).split('#')[0]
        parts = urlsplit(url)
        if parts.scheme not in ('http', 'https'):
            continue
        # Mirrors sometimes retain absolute links to the original domain.
        if parts.hostname in ROXIE_HOSTS and urlsplit(base).hostname in ROXIE_HOSTS:
            target = urlsplit(base)
            url = urlunsplit((target.scheme,target.netloc,parts.path,parts.query,''))
            parts = urlsplit(url)
        if parts.netloc != urlsplit(base).netloc:
            continue
        if parts.query or re.search(r'\.[a-zA-Z0-9]{2,5}$', parts.path) or parts.path == '/multiview':
            continue
        if urlsplit(base).hostname in CRACK_HOSTS:
            # Only public league and event pages; never follow player/redirect paths.
            if not re.fullmatch(r'/(?:league|stream)/[a-zA-Z0-9_-]+/?', parts.path):
                continue
            if urlsplit(page).path.startswith('/stream/') and parts.path.startswith('/stream/'):
                continue
        yield url, ' '.join(label.split())


@lru_cache(maxsize=64)
def load_domains(url, referer):
    return fetch(url, BASE)


def extract_sources(text, page, domain_loader=load_domains):
    text = html.unescape(text).replace(r'\/', '/')
    sources = set(re.findall(r'https?://[^\s\'"<>`]+\.m3u8(?:\?[^\s\'"<>`]*)?', text))
    if urlsplit(page).hostname in CRACK_HOSTS:
        # Direct URLs only; do not evaluate JavaScript or reconstruct hidden sources.
        return sorted(sources)
    calls = re.findall(r"getRandomStream\(\s*['\"]([^'\"]+\.m3u8[^'\"]*)['\"]\s*(?:,\s*['\"]([^'\"]+)['\"])?\s*\)", text)
    if not calls:
        return sorted(sources)
    default = re.search(r"function\s+getRandomStream\([^)]*subdomain\s*=\s*['\"]([^'\"]+)", text)
    domains = []
    for name in set(re.findall(r"fetch\(\s*['\"]([^'\"]+\.txt)['\"]", text)):
        domains += [d.strip() for d in domain_loader(urljoin(page, name), BASE).splitlines() if re.fullmatch(r'[A-Za-z0-9.-]+', d.strip())]
    if not domains:
        raise ValueError('No current stream domains could be loaded')
    for path, subdomain in calls:
        for domain in sorted(set(domains)):
            sources.add(f'https://{subdomain or (default.group(1) if default else "admin2")}.{domain}/{path.lstrip("/")}')
    return sorted(sources)


def live_media(url, referer, depth=0):
    """Require a live media manifest and a reachable segment, not just HTTP 200."""
    if depth > 3:
        return False
    text = fetch(url, referer)
    if not text.lstrip('\ufeff').startswith('#EXTM3U') or '#EXT-X-ENDLIST' in text:
        return False
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if any(line.startswith('#EXT-X-STREAM-INF:') for line in lines):
        variants = [line for line in lines if not line.startswith('#')]
        return any(live_media(urljoin(url, variant), referer, depth + 1) for variant in variants[:3])
    segments = [line for line in lines if not line.startswith('#')]
    if not segments or '#EXTINF:' not in text:
        return False
    segment = urljoin(url, segments[-1])
    with urlopen(Request(segment, headers={'User-Agent': UA, 'Referer': referer, 'Range': 'bytes=0-1023'}), timeout=TIMEOUT) as response:
        return bool(response.read(1024))


def inspect_hls(url, referer, timeout=6, depth=0):
    """Bounded unauthenticated HLS probe. Never equate HTTP 200 with playback."""
    if depth > 2:
        return 'unverified'
    parsed = urlsplit(url)
    if parsed.scheme not in ('https', 'http') or not parsed.hostname or parsed.username:
        return 'unverified'
    headers = {'User-Agent': UA, 'Referer': referer,
               'Accept': 'application/vnd.apple.mpegurl, application/x-mpegURL, */*'}
    with urlopen(Request(url, headers=headers), timeout=timeout) as response:
        manifest = response.read(200_000).decode('utf-8', errors='replace').lstrip('\ufeff').strip()
    if not manifest.startswith('#EXTM3U'):
        return 'unverified'
    lines = [line.strip() for line in manifest.splitlines() if line.strip()]
    if not any(line.startswith('#EXT-X-') for line in lines):
        return 'unverified'
    if any(line.startswith('#EXT-X-STREAM-INF:') for line in lines):
        variants = [line for line in lines if not line.startswith('#')]
        result = 'reachable'
        for variant in variants[:2]:
            try:
                status = inspect_hls(urljoin(url, variant), referer, timeout, depth+1)
                if status == 'verified':
                    return status
                if status == 'reachable':
                    result = status
            except Exception:
                pass
        return result
    if '#EXT-X-TARGETDURATION:' not in manifest or '#EXTINF:' not in manifest:
        return 'unverified'
    # Recorded/finished HLS should not be marked Live.
    if '#EXT-X-ENDLIST' in manifest:
        return 'reachable'
    segments = [line for line in lines if not line.startswith('#')]
    if not segments:
        return 'reachable'
    segment_url = urljoin(url, segments[-1])
    segment = urlsplit(segment_url)
    if segment.scheme not in ('https', 'http') or not segment.hostname or segment.username:
        return 'reachable'
    try:
        with urlopen(Request(segment_url, headers={**headers, 'Range': 'bytes=0-2047'}), timeout=timeout) as response:
            chunk = response.read(2048)
        # HLS media segments commonly use MPEG-TS sync byte or fragmented MP4 boxes.
        ts = len(chunk) >= 376 and chunk[0] == 0x47 and chunk[188] == 0x47
        mp4 = len(chunk) >= 8 and chunk[4:8] in (b'ftyp', b'styp', b'moof')
        if ts or mp4:
            return 'verified'
    except Exception:
        pass
    return 'reachable'


def verify_candidates(entries):
    """Keep candidates even when the server changes or a probe temporarily fails."""
    references = {}
    for entry in entries:
        references.setdefault(entry['url'], entry['page'])
    checked_at = dt.datetime.now(dt.timezone.utc).isoformat()
    def probe(item):
        url, referer = item
        try:
            state = inspect_hls(url, referer)
        except Exception:
            state = 'unverified'
        return url, {'status': state, 'checked_at': checked_at}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        return dict(pool.map(probe, references.items()))


def safe(value):
    return ' '.join(value.replace('"', "'").split())


def render(entries):
    lines = ['#EXTM3U']
    for entry in entries:
        label = safe(entry.get("display_name", entry["name"]))
        stream_status = entry.get("stream_status", "unverified")
        if stream_status not in ("verified", "reachable", "unverified"): stream_status = "unverified"
        lines += [f'#EXTINF:-1 tvg-id="{safe(entry.get("tvg_id", ""))}" tvg-name="{label}" tvg-logo="{safe(entry.get("poster", ""))}" group-title="{safe(entry["group"])}" x-stream-status="{stream_status}",{label}',
                  f'#EXTVLCOPT:http-referrer={entry["page"]}',
                  f'#EXTVLCOPT:http-user-agent={UA}', entry['url']]
    return '\n'.join(lines) + '\n'


def discover_roxie(base, pool):
    pages, errors, labels = {}, [], {base:'CrackStreams' if urlsplit(base).hostname in CRACK_HOSTS else 'RoxieStreams'}
    pending = {base}
    for _ in range(5):
        batch = sorted(pending - pages.keys())
        print(f'Crawl batch: {len(batch)} pages on {base}', flush=True)
        if not batch:
            break
        if len(pages) + len(batch) > 200:
            raise RuntimeError('Crawl exceeded 200 pages; review website structure')
        pending = set()
        futures = {pool.submit(fetch, url, base):url for url in batch}
        for future in concurrent.futures.as_completed(futures):
            page = futures[future]
            try:
                text = future.result()
                pages[page] = text
                for url, label in internal_links(text,page,base):
                    if label:
                        if (urlsplit(base).hostname in CRACK_HOSTS and
                                urlsplit(url).path.startswith('/stream/') and
                                'start time:' in label.lower() and
                                'start time:' not in labels.get(url, '').lower()):
                            labels[url] = label
                        else:
                            labels.setdefault(url,label)
                    if url not in pages:
                        pending.add(url)
            except Exception as exc:
                pages[page] = ''
                errors.append({'page':page,'error':str(exc)})
    if pending - pages.keys():
        errors.append({'error':'Crawl depth limit reached'})
    return pages, labels, errors


def collect_roxie(pages, labels):
    errors = []
    candidates = {}
    unsupported = []
    league_groups = {}
    for page, text in sorted(pages.items()):
        parts = urlsplit(page)
        if parts.hostname in CRACK_HOSTS and parts.path.startswith('/league/'):
            slug = parts.path.rstrip('/').split('/')[-1]
            group = CRACK_LEAGUES.get(slug, 'Live')
            for event, label in internal_links(text, page, BASE):
                if urlsplit(event).path.startswith('/stream/') and group != 'Live' and 'start time:' in label.lower():
                    league_groups.setdefault(event, group)
    for page, text in sorted(pages.items()):
        try:
            is_crack = urlsplit(page).hostname in CRACK_HOSTS
            if is_crack and not urlsplit(page).path.startswith('/stream/'):
                continue
            sources = extract_sources(text, page)
            name = labels.get(page) or urlsplit(page).path.strip('/')
            if is_crack:
                name = re.split(r'\s+Start time:', name, maxsplit=1, flags=re.I)[0]
                if not labels.get(page):
                    name = urlsplit(page).path.rstrip('/').split('/')[-1].replace('-', ' ').title()
            for url in sources:
                candidates.setdefault(url, []).append({'name': clean_title(name),
                                            'group': league_groups.get(page, 'Live') if is_crack else roxie_group(page),
                                            'provider':'CrackStreams' if is_crack else 'RoxieStreams',
                                            'page': page, 'url': url})
            if not sources and (is_crack or re.search(r'<(?:iframe|video)\b', text)):
                unsupported.append(page)
        except Exception as exc:
            errors.append({'page': page, 'error': str(exc)})
    return candidates, unsupported, errors


def select_roxie(pool):
    global BASE
    attempts = []
    best = None
    for base in dict.fromkeys((BASE, *BACKUPS)):
        BASE = base
        try:
            pages, labels, errors = discover_roxie(base,pool)
            candidates, unsupported, source_errors = collect_roxie(pages,labels)
            errors.extend(source_errors)
            if not candidates:
                errors.append({'error':'No directly published HLS sources discovered; event pages alone are not playable URLs'})
        except Exception as exc:
            pages, candidates, unsupported, errors = {}, {}, [], [{'error':str(exc)}]
        attempts.append({'base':base,'pages':len(pages),'errors':errors.copy()})
        if not errors:
            return pages, candidates, unsupported, errors, attempts
        # Page-level errors must not discard usable results from this mirror.
        if candidates:
            if best is None or len(candidates) > len(best[2]):
                best = (base, pages, candidates, unsupported, errors)
            if all(error.get('page') for error in errors):
                print(f'Skipping {len(errors)} failed pages on {base}; continuing', flush=True)
                return pages, candidates, unsupported, errors, attempts
        print(f'Incomplete discovery on {base}; trying backup',flush=True)
    if best is not None:
        BASE, pages, candidates, unsupported, errors = best
    return pages, candidates, unsupported, errors, attempts


def cached_playlist_info():
    """Identify retained entries without rediscovering or probing their URLs."""
    try:
        text = Path('playlist.m3u').read_text(encoding='utf-8-sig')
    except (OSError, UnicodeError):
        return 0, None
    count = sum(line.startswith('#EXTINF:') for line in text.splitlines())
    if not text.lstrip().startswith('#EXTM3U') or not count:
        return 0, None
    try:
        previous = json.loads(Path('status.json').read_text(encoding='utf-8'))
        last_fresh = previous.get('last_fresh_utc')
        if not last_fresh and previous.get('refresh_outcome') not in ('cached', 'empty') and previous.get('published_urls'):
            last_fresh = previous.get('updated_utc')
    except (OSError, ValueError, AttributeError):
        last_fresh = None
    return count, last_fresh


def main():
    config = load_config()
    print('Discovering configured sources...', flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        if config['site_discovery']:
            pages, candidates, unsupported, errors, attempts = select_roxie(pool)
        else:
            pages, candidates, unsupported, errors, attempts = {}, {}, [], [], []
        if config['ppv_catalogue']:
            print('Loading PPV public catalogue and direct HLS sources...', flush=True)
            try:
                catalog, ppv_entries, ppv_status = ppv_catalog(fetch)
            except Exception as exc:
                catalog, ppv_entries, ppv_status = [], [], {'status': 'unavailable', 'error': str(exc)}
                errors.append({'source': 'ppv_catalogue', 'error': str(exc)})
        else:
            catalog, ppv_entries, ppv_status = [], [], {'status': 'disabled'}
        imported, event_metadata, import_counts, import_errors = collect_imports(config, fetch)
        errors.extend(import_errors)
        ppv_snapshot = catalog.copy()
        catalog = catalog + event_metadata
        for entry in ppv_entries + imported:
            candidates.setdefault(entry['url'], []).append(entry)
        entries = [dict(alias) for aliases in candidates.values() for alias in aliases]
        print(f'Checking {len(candidates)} HLS candidates from {len(pages)} pages and configured sources...', flush=True)
    entries = decorate(entries, catalog)
    probes = verify_candidates(entries)
    for entry in entries:
        entry['stream_status'] = probes.get(entry['url'], {}).get('status', 'unverified')
    counts = {state: sum(e['stream_status'] == state for e in entries)
              for state in ('verified', 'reachable', 'unverified')}
    report = {'updated_utc': dt.datetime.now(dt.timezone.utc).isoformat(), 'pages': len(pages),
              'candidate_urls': len(candidates), 'live_urls': counts['verified'],
              'published_urls': len(entries), 'unverified_urls': counts['unverified'],
              'verified_urls': counts['verified'], 'reachable_urls': counts['reachable'],
              'not_checked_urls': 0, 'validation_mode': 'lightweight_hls',
              'unavailable_urls': 0, 'unsupported_pages': unsupported, 'errors': errors, 'ppv': ppv_status,
              'event_groups': len({e['event_id'] for e in entries}),
              'event_posters': sum('assets/logos/' not in e['poster'] for e in entries),
              'source': BASE, 'source_attempts': attempts,
              # Legacy report keys retained for clients consuming status.json.
              'roxie_source': BASE, 'roxie_attempts': attempts,
              'streams': [{'url': e['url'], 'name': e['display_name'],
                           'status': e['stream_status'],
                           'checked_at': probes.get(e['url'], {}).get('checked_at')}
                          for e in entries]}
    cached_count, last_fresh = cached_playlist_info() if not entries else (0, report['updated_utc'])
    report.update({
        'refresh_outcome': 'fresh' if entries else ('cached' if cached_count else 'empty'),
        'last_fresh_utc': last_fresh,
        'cached_playlist_entries': cached_count,
        'previous_playlist_retained': bool(cached_count),
        'imports': import_counts,
        'site_discovery_enabled': config['site_discovery'],
        'ppv_catalogue_enabled': config['ppv_catalogue'],
    })
    if entries:
        temporary = Path('playlist.m3u.tmp')
        temporary.write_text(render(entries), encoding='utf-8')
        temporary.replace('playlist.m3u')
    Path('ppv-catalog.json').write_text(json.dumps(ppv_snapshot, indent=2) + '\n')
    Path('status.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))
    # Retain the last successful playlist only when no entries were discovered.
    if not entries:
        if cached_count:
            print(f'::warning::No fresh HLS entries. Retaining {cached_count} cached entries; playback may be stale. See status.json.', flush=True)
            return
        raise RuntimeError('No public HLS entries discovered and no usable cached playlist. See status.json.')
    if errors:
        print(f'Publishing partial discovery; {len(errors)} errors recorded in status.json.', flush=True)


if __name__ == '__main__':
    main()
