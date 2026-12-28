import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import hybrid
import scraper
from metadata import decorate


class HybridTests(unittest.TestCase):
    def config(self, **kwargs):
        return {**hybrid.DEFAULTS, **kwargs}

    def test_direct_entries_and_restricted_inputs(self):
        rows = [
            {'name':'Example Match', 'group':'NBA', 'url':'https://example.org/game.m3u8?test=1'},
            {'name':'Wrong', 'url':'https://example.org/player'},
            {'name':'VIP', 'url':'https://example.org/vip.m3u8', 'vip_stream':True},
            {'name':'Credential', 'url':'https://user:pass@example.org/x.m3u8'},
        ]
        with patch('hybrid.read_source') as fetch:
            entries, _, counts, errors = hybrid.collect_imports(self.config(direct_hls=rows), None)
        self.assertEqual(counts['direct_entries'], 1)
        self.assertEqual(len(errors), 3)
        self.assertEqual(entries[0]['group'], 'NBA')
        fetch.assert_not_called()

    def test_m3u_attributes_and_relative_hls(self):
        source = """#EXTM3U
#EXTINF:-1 group-title="NBA, Live" tvg-logo="https://example.org/logo.png",Example Match
#EXTVLCOPT:http-referrer=https://example.org/page
live.m3u8
#EXTINF:-1,Not HLS
https://example.org/player
"""
        rows, skipped = hybrid.parse_m3u(source, 'https://example.org/list.m3u')
        self.assertEqual(skipped, 1)
        self.assertEqual(rows[0]['url'], 'https://example.org/live.m3u8')
        self.assertEqual(rows[0]['group'], 'NBA, Live')
        self.assertEqual(rows[0]['page'], 'https://example.org/page')
        self.assertEqual(rows[0]['poster'], 'https://example.org/logo.png')

    def test_manifest_not_imported_as_channel_list(self):
        with self.assertRaises(ValueError):
            hybrid.parse_m3u('#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=123\nchild.m3u8', 'https://example.org/master.m3u8')

    def test_imports_are_independent_and_duplicate_urls_consolidate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'channels.m3u').write_text('#EXTM3U\n#EXTINF:-1 group-title="NBA",Example Match\nhttps://example.org/game.m3u8\n')
            (root/'events.json').write_text(json.dumps([{'name':'Example Match','poster':'https://example.org/poster.png','starts_at':100}]))
            config = self.config(direct_hls=[{'name':'Example Match','group':'NBA','url':'https://example.org/game.m3u8'}],
                                 m3u_playlists=['missing.m3u','channels.m3u'], event_catalogues=['events.json'])
            entries, catalog, counts, errors = hybrid.collect_imports(config, None, root)
            self.assertEqual((len(entries), len(catalog), len(errors)), (2,1,1))
            self.assertEqual(counts['m3u_entries'], 1)
            output = decorate(entries, catalog)
            self.assertEqual(len(output), 1)
            self.assertEqual(output[0]['poster'], 'https://example.org/poster.png')

    def test_output_cannot_be_reimported_as_fresh_and_path_escape_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                hybrid.read_source('playlist.m3u', None, directory)
            with self.assertRaises(ValueError):
                hybrid.read_source('../private.m3u', None, directory)

    def test_remote_playlist_import_and_self_import_guard(self):
        url = 'https://example.org/channels.m3u'
        with patch('hybrid.os.getenv', return_value='Zer0Spce/ZeroStreams'):
            with self.assertRaises(ValueError):
                hybrid.read_source('https://raw.githubusercontent.com/Zer0Spce/ZeroStreams/main/playlist.m3u', None, '.')
        with patch('hybrid.read_source', wraps=hybrid.read_source):
            entries, _, _, errors = hybrid.collect_imports(self.config(m3u_playlists=[url]), lambda *a: '#EXTM3U\n#EXTINF:-1,Example Match\nhttps://example.org/game.m3u8')
        self.assertEqual(len(entries), 1)
        self.assertEqual(errors, [])

    def test_hybrid_imports_without_site_discovery(self):
        config = self.config(site_discovery=False, ppv_catalogue=False,
                             direct_hls=[{'name':'Example Match','url':'https://example.org/game.m3u8','group':'NBA'}])
        with patch('scraper.load_config', return_value=config), patch('scraper.select_roxie') as site, patch('scraper.ppv_catalog') as ppv, patch('scraper.verify_candidates', return_value={}), patch('scraper.Path.write_text') as writes, patch('scraper.Path.replace') as replace:
            scraper.main()
        site.assert_not_called()
        ppv.assert_not_called()
        replace.assert_called_once()
        report = next(json.loads(c.args[0]) for c in writes.call_args_list if '"refresh_outcome"' in c.args[0])
        self.assertEqual(report['refresh_outcome'], 'fresh')
        self.assertEqual(report['imports']['direct_entries'], 1)

    def test_real_cache_files_survive_repeated_empty_runs(self):
        previous_cwd = Path.cwd()
        old_playlist = b'#EXTM3U\n#EXTINF:-1,Example Match\nhttps://example.org/game.m3u8\n'
        with tempfile.TemporaryDirectory() as directory:
            try:
                os.chdir(directory)
                Path('source_config.json').write_text(json.dumps(self.config(site_discovery=False, ppv_catalogue=False)))
                Path('playlist.m3u').write_bytes(old_playlist)
                Path('status.json').write_text(json.dumps({'published_urls':1,'updated_utc':'2026-12-20T00:00:00Z'}))
                with patch('scraper.verify_candidates', return_value={}) as verify, patch('scraper.fetch') as fetch:
                    scraper.main()
                    scraper.main()
                fetch.assert_not_called()
                verify.assert_called_with([])
                self.assertEqual(Path('playlist.m3u').read_bytes(), old_playlist)
                status = json.loads(Path('status.json').read_text())
                self.assertEqual(status['last_fresh_utc'], '2026-12-20T00:00:00Z')
                self.assertEqual(status['cached_playlist_entries'], 1)
                self.assertEqual(status['refresh_outcome'], 'cached')
            finally:
                os.chdir(previous_cwd)

    def test_cache_preserves_playlist_and_reports_stale(self):
        config = self.config(site_discovery=False, ppv_catalogue=False)
        with patch('scraper.load_config', return_value=config), patch('scraper.verify_candidates', return_value={}), patch('scraper.cached_playlist_info', return_value=(3,'2026-12-20T00:00:00Z')), patch('scraper.Path.write_text') as writes, patch('scraper.Path.replace') as replace:
            scraper.main()
        replace.assert_not_called()
        report = next(json.loads(c.args[0]) for c in writes.call_args_list if '"refresh_outcome"' in c.args[0])
        self.assertEqual(report['refresh_outcome'], 'cached')
        self.assertEqual(report['last_fresh_utc'], '2026-12-20T00:00:00Z')
        self.assertEqual(report['cached_playlist_entries'], 3)
        self.assertEqual(report['published_urls'], 0)
        self.assertEqual(report['live_urls'], 0)
        self.assertTrue(report['previous_playlist_retained'])


if __name__ == '__main__':
    unittest.main()
