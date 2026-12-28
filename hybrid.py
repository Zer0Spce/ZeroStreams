"""Import user-configured, authorized HLS sources and event metadata."""
import json
import os
import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit

DEFAULTS = {
    'site_discovery': True, 'ppv_catalogue': True,
    'direct_hls': [], 'm3u_playlists': [], 'event_catalogues': [],
}
MAX_TEXT = 2_000_000


def web_url(value):
    if not isinstance(value, str) or not value or re.search(r'\s', value):
        return False
    try:
        parsed = urlsplit(value)
        return parsed.scheme in ('https', 'http') and bool(parsed.hostname) and not (parsed.username or parsed.password)
    except ValueError:
        return False


def hls_url(value):
    return web_url(value) and urlsplit(value).path.lower().endswith('.m3u8')


def load_config(path=Path('source_config.json')):
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return dict(DEFAULTS)
    if not isinstance(raw, dict):
        raise ValueError('source_config.json must be a JSON object')
    unknown = set(raw) - set(DEFAULTS)
    if unknown:
        raise ValueError('Unknown source configuration keys: ' + ', '.join(sorted(unknown)))
    config = {**DEFAULTS, **raw}
    for key in ('site_discovery', 'ppv_catalogue'):
        if not isinstance(config[key], bool):
            raise ValueError(key + ' must be true or false')
    for key in ('direct_hls', 'm3u_playlists', 'event_catalogues'):
        if not isinstance(config[key], list):
            raise ValueError(key + ' must be a JSON array')
    return config


def read_source(location, fetcher, root):
    """Read a configured text file or public URL, never a media segment."""
    if not isinstance(location, str) or not location.strip():
        raise ValueError('Expected a local path or HTTP(S) URL')
    if web_url(location):
        url = urlsplit(location)
        repo = os.getenv('GITHUB_REPOSITORY', 'Zer0Spce/ZeroStreams').lower()
        path = url.path.lower().rstrip('/')
        if (url.hostname in ('raw.githubusercontent.com', 'github.com') and
                path.startswith('/' + repo + '/') and path.endswith('/playlist.m3u')):
            raise ValueError('Generated playlist must not be re-imported as fresh data')
        data = fetcher(location, location)
    else:
        root = Path(root).resolve()
        path = (root / location).resolve()
        if not path.is_relative_to(root) or path == root:
            raise ValueError('Local import must be inside the repository')
        if path.name in ('playlist.m3u', 'playlist.m3u.tmp', 'status.json'):
            raise ValueError('Generated playlist and status must not be re-imported as fresh data')
        if path.stat().st_size > MAX_TEXT:
            raise ValueError('Import larger than 2 MB')
        data = path.read_text(encoding='utf-8-sig')
    if not isinstance(data, str) or len(data.encode('utf-8')) > MAX_TEXT:
        raise ValueError('Import must be text and no larger than 2 MB')
    return data


def direct_entry(row, provider='Direct HLS'):
    if not isinstance(row, dict):
        raise ValueError('Direct entry must be a JSON object')
    if row.get('auth') or row.get('vip_stream'):
        raise ValueError('Restricted entries are not supported')
    url = row.get('url')
    if not hls_url(url):
        raise ValueError('Expected a direct HTTP(S) .m3u8 URL')
    name = row.get('name')
    group = row.get('group', 'Live')
    if not isinstance(name, str) or not name.strip() or not isinstance(group, str) or not group.strip():
        raise ValueError('Entry requires a name and a group')
    page = row.get('page') or url
    if not web_url(page):
        raise ValueError('Invalid entry page URL')
    poster = row.get('poster', '')
    if poster and not web_url(poster):
        raise ValueError('Invalid poster URL')
    return {'name': name.strip(), 'group': group.strip(), 'page': page,
            'url': url, 'provider': provider, 'poster': poster or ''}


def split_extinf(line):
    # Attribute values may themselves contain commas.
    quoted = False
    for i, ch in enumerate(line):
        if ch == '"':
            quoted = not quoted
        elif ch == ',' and not quoted:
            return line[:i], line[i+1:].strip()
    return line, ''


def parse_m3u(text, location):
    """Parse named HLS channel entries; reject HLS media/master manifests."""
    lines = [line.strip() for line in text.lstrip('\ufeff').splitlines() if line.strip()]
    if not lines or not lines[0].startswith('#EXTM3U'):
        raise ValueError('Not an extended M3U playlist')
    if any(line.startswith('#EXT-X-') for line in lines):
        raise ValueError('Expected a channel playlist, not a media/master manifest')
    entries, skipped, pending = [], 0, None
    for line in lines[1:]:
        if line.startswith('#EXTINF:'):
            header, title = split_extinf(line)
            attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', header))
            pending = {'name': title or attrs.get('tvg-name', ''), 'group': attrs.get('group-title') or 'Live',
                       'poster': attrs.get('tvg-logo', '')}
            continue
        if pending is None:
            continue
        if line.startswith('#EXTVLCOPT:http-referrer='):
            ref = line.split('=', 1)[1]
            if web_url(ref):
                pending['page'] = ref
        elif line.startswith(('#KODIPROP:inputstream.adaptive.license', '#EXT-X-KEY')):
            pending['auth'] = True
        elif not line.startswith('#'):
            pending['url'] = urljoin(location, line) if web_url(location) else line
            if not pending.get('page') and web_url(location):
                pending['page'] = location
            try:
                entries.append(direct_entry(pending, 'M3U Import'))
            except ValueError:
                skipped += 1
            pending = None
    return entries, skipped


def event_rows(text):
    data = json.loads(text)
    if not isinstance(data, list):
        raise ValueError('Event catalogue must be an array of metadata objects')
    result = []
    for item in data:
        if not isinstance(item, dict) or not isinstance(item.get('name'), str) or not item['name'].strip():
            raise ValueError('Each event requires a name')
        poster = item.get('poster') or ''
        if poster and not web_url(poster):
            raise ValueError('Invalid event poster')
        starts = item.get('starts_at') or 0
        if not isinstance(starts, int) or isinstance(starts, bool) or not 0 <= starts <= 4102444800:
            raise ValueError('starts_at must be a Unix timestamp in seconds')
        result.append({'name': item['name'], 'poster': poster, 'starts_at': starts})
    return result


def collect_imports(config, fetcher, root=Path('.')):
    entries, catalog, errors = [], [], []
    counts = {'direct_entries': 0, 'm3u_entries': 0, 'm3u_skipped': 0, 'event_metadata': 0}
    for i, row in enumerate(config['direct_hls'], 1):
        try:
            entries.append(direct_entry(row))
            counts['direct_entries'] += 1
        except ValueError as exc:
            errors.append({'source': f'direct_hls[{i}]', 'error': str(exc)})
    for i, location in enumerate(config['m3u_playlists'], 1):
        try:
            found, skipped = parse_m3u(read_source(location, fetcher, root), location)
            entries.extend(found)
            counts['m3u_entries'] += len(found)
            counts['m3u_skipped'] += skipped
        except (ValueError, OSError) as exc:
            errors.append({'source': f'm3u_playlists[{i}]', 'error': str(exc)})
    for i, location in enumerate(config['event_catalogues'], 1):
        try:
            found = event_rows(read_source(location, fetcher, root))
            catalog.extend(found)
            counts['event_metadata'] += len(found)
        except (ValueError, OSError) as exc:
            errors.append({'source': f'event_catalogues[{i}]', 'error': str(exc)})
    return entries, catalog, counts, errors
