"""Collect visible LIVE NOW homepage event-page links, not media URLs."""
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright

HOME = "https://livsport.pages.dev/"
OUTPUT = Path(__file__).resolve().parent / "PPV.m3u"

def collect():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(HOME, wait_until="domcontentloaded", timeout=60000)
        try:
            page.get_by_text("LIVE NOW", exact=True).first.wait_for(timeout=30000)
        except Exception as exc:
            raise RuntimeError("No visible LIVE NOW labels; retaining previous playlist") from exc
        rows = page.evaluate("""() => {
          const visible = e => e.getClientRects().length > 0 &&
              getComputedStyle(e).visibility !== 'hidden';
          const norm = s => s.trim().replace(/\\s+/g, ' ');
          const labels = [...document.querySelectorAll('body *')].filter(e =>
              e.children.length === 0 && visible(e) &&
              norm(e.textContent).toUpperCase() === 'LIVE NOW');
          const out = [];
          for (const label of labels) {
            for (let node = label; node && node !== document.body; node = node.parentElement) {
              const links = node.matches('a[href]') ? [node] :
                [...node.querySelectorAll('a[href]')].filter(visible);
              const unique = [...new Set(links.map(a => a.href))];
              if (unique.length > 1) break;
              if (unique.length === 1) {
                const a = links[0];
                const title = norm(a.innerText || node.innerText || a.getAttribute('aria-label') || '')
                    .replace(/LIVE NOW/gi, '').trim();
                if (title) out.push({title, url: a.href});
                break;
              }
            }
          }
          return out;
        }""")
        browser.close()
    entries = {}
    for row in rows:
        u = urlsplit(row["url"])
        if u.scheme == "https" and u.netloc == urlsplit(HOME).netloc and u.path != "/":
            entries.setdefault(row["url"], row["title"])
    if not entries:
        raise RuntimeError("No matching event anchors; retaining previous playlist")
    return entries

def main():
    entries = collect()
    lines = ["#EXTM3U", "# Public event-page links only; not direct media streams."]
    for url, title in entries.items():
        title = " ".join(title.split())
        lines.extend([f'#EXTINF:-1 group-title="LIVE NOW",{title}', url])
    temp = OUTPUT.with_suffix(".tmp")
    temp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    temp.replace(OUTPUT)
    print(f"Collected {len(entries)} event-page links")

if __name__ == "__main__":
    main()
