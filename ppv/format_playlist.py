"""Format Livsport rows with the main playlist's metadata and VLC options."""
import json
import sys

from metadata import decorate
from scraper import render


def playlist(rows):
    # Preserve Livsport order even though decorate sorts by group and feed.
    order = {row['url']: i for i, row in enumerate(rows)}
    entries = decorate(rows, [])
    entries.sort(key=lambda entry: order[entry['url']])
    return render(entries)


if __name__ == '__main__':
    sys.stdout.write(playlist(json.load(sys.stdin)))
