# ZeroStreams

Live-event M3U playlist restored from the **October 5, 2026 absolute backup**.
The protected [ZeroStreamsBAK](https://github.com/Zer0Spce/ZeroStreamsBAK) repository remains unchanged.
The live playlist refresh schedule remains unchanged.

**[M3U playlist](https://raw.githubusercontent.com/Zer0Spce/ZeroStreams/main/playlist.m3u)** ·
**[Manual refresh / Actions](https://github.com/Zer0Spce/ZeroStreams/actions/workflows/refresh.yml)** ·
**[Scan report](status.json)**

## Schedule — Philippine Time (UTC+8)

Refresh the playlist **10 times daily** at:

`00:00`, `04:00`, `06:00`, `07:00`, `08:00`, `10:00`, `12:00`, `15:00`, `18:00`, `21:00`.

GitHub Actions UTC cron: `0 0,2,4,7,10,13,16,20,22,23 * * *`.
GitHub's scheduled actions may start later than the specified minute.
The **Run workflow** manual refresh remains available.

## Stream discovery and unverified HLS

- Discover publicly exposed direct `.m3u8` sources from
  the public event pages of `roxiestreams.info`, with `.biz` and `.su` fallbacks, and directly
  published public HLS sources from the PPV event catalogue.
- Publish discovered HLS candidates with status attributes from the existing
  lightweight HLS checks. Failed checks never remove candidates; the
  unverified status does not imply playback. A listed stream may be offline,
  expired, ended, or unavailable in your player.
- Keep the absolute build's event title normalization, duplicate-URL
  consolidation, individually numbered distinct feeds, PPV event posters,
  category-logo fallbacks, and IPTV player referrer/User-Agent hints.
- Do not extract iframe-only sources or bypass authentication, VIP,
  DRM, or access restrictions.
- When no sources produce fresh entries, retain the last successful playlist
  rather than replacing it with an empty result.

`status.json` includes `validation_mode: lightweight_hls`,
`unverified_urls`, `published_urls`, and the refresh outcome.

## Source availability and Livsport

The separate Livsport PPV scraper and its scheduled and manual workflow have
been removed. The existing `PPV.m3u` file is retained as-is and is no longer
automatically refreshed. The separate PPV public event catalogue used by the
main Python scraper is unchanged.

RoxieStreams is the default website discovery provider again; CrackStreams is
not queried by default. Event listings can be reachable even when no direct manifest is
published, and the scraper does not resolve hidden player URLs. Sources
returning HTTP 401/403 are not retried. A refresh with no fresh entries retains
a valid previous playlist, records `refresh_outcome: cached` and emits a warning.
If no cached playlist exists, the run fails without writing an empty playlist.
The `playlist-diagnostics` artifact contains the current report.

## Hybrid source configuration

Edit [source_config.json](source_config.json) to add sources you have
permission to use. Empty arrays are intentional: no new stream or catalogue
provider is configured until you supply one. All configured inputs are combined
and deduplicated with existing site discovery and the optional PPV catalogue.

Example configuration (placeholder URLs; replace with your own authorized feeds):

```json
{
  "site_discovery": false,
  "ppv_catalogue": false,
  "direct_hls": [
    {"name": "Example Match", "group": "NBA", "url": "https://example.org/game.m3u8"}
  ],
  "m3u_playlists": ["sources/channels.m3u", "https://example.org/authorized-channels.m3u"],
  "event_catalogues": ["sources/events.json"]
}
```

- Direct entries can optionally specify `page` (referrer) and `poster` (image URL).
- Playlist imports accept named channel M3U files containing direct HTTP(S)
  HLS URLs. HLS master/media manifests are not imported as channel lists.
- Event catalogues are JSON arrays of objects with `name`, optional `poster`,
  and optional `starts_at` (Unix time in seconds). These enrich matching event
  names; metadata never generates a stream URL.
- Repository-relative paths and public HTTP(S) catalogue URLs are supported.
  Do not commit credentials, private/signed URLs or access tokens to this public repo.
- Turn `site_discovery` and `ppv_catalogue` off to run solely from configured
  sources. Livsport remains removed.
- If everything fails, `status.json` reports `refresh_outcome: cached`,
  `cached_playlist_entries`, and `last_fresh_utc`. Cached URLs are not checked
  or advertised as fresh. The previous M3U bytes remain unchanged; its old
  per-stream statuses reflect its last generation, not the current run.
  A cached run can complete successfully with a warning even though it found
  no new streams. Look at `refresh_outcome` to distinguish fresh vs. cached.


For an updated source you have permission to access, configure repository
Actions variables `ROXIE_SOURCE_URL` and `SOURCE_BACKUP_URLS` (comma-separated) in
Settings → Secrets and variables → Actions. The default source is RoxieStreams with the original .biz and .su fallback mirrors.

## Local tests

Python 3.12; no third-party runtime dependencies.

```sh
python -m unittest discover -s tests -v
python scraper.py
```

Use only streams you have permission to access.
