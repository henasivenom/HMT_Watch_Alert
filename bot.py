"""HMT stock alert. One check per run (GitHub Actions does the scheduling).
Run with DRY_RUN=1 to print results without Telegram."""
import json, os, re, subprocess, sys, time
from urllib.parse import urljoin, urlparse
import requests
from bs4 import BeautifulSoup

BASE = "https://www.hmtwatches.in"
CATALOG = os.getenv("HMT_CATALOG_URL") or BASE + "/watches"
DRY_RUN = os.getenv("DRY_RUN") == "1"
STATE_FILE = "stock_state.json"
session = requests.Session()
session.headers["User-Agent"] = "Mozilla/5.0 (compatible; HMTStockWatcher/1.0)"

def telegram(message):
    if DRY_RUN:
        print("ALERT:", message)
        return
    r = requests.post(
        f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage",
        data={"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": message}, timeout=20)
    if not r.ok:
        raise RuntimeError(f"Telegram error {r.status_code}")  # never print the token
    time.sleep(1)

def soup_of(url):
    r = session.get(url, timeout=30)
    r.raise_for_status()
    return BeautifulSoup(r.text, "html.parser")

def product_links():
    """HMT fills its product list with JavaScript, so open it in a headless browser."""
    from playwright.sync_api import sync_playwright
    if os.getenv("GITHUB_ACTIONS"):
        subprocess.run([sys.executable, "-m", "playwright", "install", "--with-deps", "chromium"], check=True)
    links, calls = {}, []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.on("request", lambda r: calls.append(f"{r.method} {r.url[:150]} {(r.post_data_buffer or b'')[:200].decode('utf-8', 'replace')}")
                if r.resource_type in ("xhr", "fetch") else None)
        page.goto(CATALOG, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(8000)
        quiet = 0
        for _ in range(60):  # scroll until no new products appear
            before = len(links)
            for url in page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)"):
                if re.match(r"/product[-_]", urlparse(url).path):
                    links[url.split("#")[0]] = True
            quiet = quiet + 1 if len(links) == before else 0
            if quiet >= 3:
                break
            page.mouse.wheel(0, 20000)
            page.wait_for_timeout(2000)
        if True:  # temporary: print clues about how the list loads
            print("DEBUG product links:", len(links))
            print("DEBUG requests:", *list(dict.fromkeys(calls))[:25], sep="\n  ")
            print("DEBUG pagination:", page.eval_on_selector_all(
                '[class*="paginat" i], [id*="paginat" i], [class*="load" i][class*="more" i], [onclick*="page" i]',
                "els => els.slice(0, 6).map(e => e.outerHTML.slice(0, 300))"))
            print("Background requests:", sorted(set(calls))[:20])
            hrefs = page.eval_on_selector_all("a", "els => els.map(e => e.getAttribute('href') || e.getAttribute('onclick'))")
            print("Sample links:", [h[:90] for h in hrefs if h][-40:])
            print("Page text:", " ".join(page.inner_text("body").split())[:600])
        browser.close()
    return list(links)

def check_product(url):
    soup = soup_of(url)
    # The page <title> is the same for every watch, so use the product heading.
    name = next((h.get_text(" ", strip=True) for h in soup.find_all(["h1", "h2", "h3", "h4"])
                 if h.get_text(strip=True).upper().startswith("HMT ")), None)
    if not name:
        return None
    text = " ".join(soup.get_text(" ").split()).lower()
    if "out of stock" in text or "sold out" in text:
        status = "OUT"
    elif "add to cart" in text or "buy now" in text:
        status = "IN"
    else:
        status = "UNKNOWN"
    price = re.search(r"mrp\D{0,5}([\d,]+)", text)
    return name, status, f"₹{price.group(1)}" if price else "see website", url

def main():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            state = json.load(f)
        first = False
    except (FileNotFoundError, json.JSONDecodeError):
        state, first = {}, True

    # Optional: watch.txt with one word per line (e.g. janata) limits alerts to those names.
    wanted = []
    if os.path.exists("watch.txt"):
        with open("watch.txt", encoding="utf-8") as f:
            wanted = [w.strip().lower() for w in f if w.strip()]

    links = product_links()
    if not links:
        sys.exit("No product links found. The catalogue page may have changed or needs JavaScript.")

    # Keyed by name: HMT's product_overview links can change between visits.
    found = {}
    for url in links:
        try:
            result = check_product(url)
        except Exception as e:
            print("Could not check a product:", type(e).__name__)
            continue
        time.sleep(1)
        if not result:
            continue
        name = result[0]
        if wanted and not any(w in name.lower() for w in wanted):
            continue
        if name not in found or result[1] == "IN":
            found[name] = result
        # Alert immediately, without waiting for the rest of the scan.
        _, status, price, link = result
        if status == "IN" and state.get(name) != "IN" and not first:
            telegram(f"⌚ IN STOCK: {name}\nPrice: {price}\n{link}")
            state[name] = "IN"
            if not DRY_RUN:
                save(state)
    counts = {s: sum(r[1] == s for r in found.values()) for s in ("IN", "OUT", "UNKNOWN")}
    print(f"{len(links)} links, {len(found)} watches: {counts}")
    if DRY_RUN:
        for name, status, price, _ in found.values():
            print(status, price, name)
    if not found or counts["UNKNOWN"] == len(found):
        if not wanted:
            sys.exit("Could not read any stock status. The parser needs updating.")

    if first:
        names = [n for n, r in found.items() if r[1] == "IN"]
        telegram(f"✅ HMT watcher started. {len(found)} watches, {len(names)} in stock now.")
        for i in range(0, len(names), 30):  # Telegram limits message length
            telegram("\n".join(names[i:i + 30]))
    for name, status, _, _ in found.values():
        if status != "UNKNOWN":  # keep the last known status
            state[name] = status
    if not DRY_RUN:
        save(state)

def save(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1, ensure_ascii=False, sort_keys=True)

if __name__ == "__main__":
    wait = int(os.getenv("LOOP_SECONDS", "0"))
    if not wait:
        main()
    while wait:  # PC mode: keep checking until you press Ctrl+C
        try:
            main()
        except (Exception, SystemExit) as e:
            print("Check failed:", type(e).__name__, e if isinstance(e, SystemExit) else "")
        time.sleep(max(wait, 60))
