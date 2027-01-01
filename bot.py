"""HMT stock alert. One check per run (GitHub Actions does the scheduling).
Run with DRY_RUN=1 to print results without Telegram."""
import json, os, re, subprocess, sys, time
from urllib.parse import urljoin, urlparse
from datetime import datetime, timedelta, timezone
import requests
from bs4 import BeautifulSoup

BASE = "https://www.hmtwatches.in"
CATALOG = os.getenv("HMT_CATALOG_URL") or BASE + "/watches"
DRY_RUN = os.getenv("DRY_RUN") == "1"
STATE_FILE = "stock_state.json"
IST = timezone(timedelta(hours=5, minutes=30))
SUMMARY_HOUR = 9  # daily list is sent on the first run after 9 AM India time
session = requests.Session()
session.headers["User-Agent"] = "Mozilla/5.0 (compatible; HMTStockWatcher/1.0)"

def telegram(message):
    if DRY_RUN:
        print("ALERT:", message)
        return
    r = requests.post(
        f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage",
        data={"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": message, "disable_web_page_preview": True}, timeout=20)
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
    links = {}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(CATALOG, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(8000)
        quiet = 0
        for _ in range(100):  # click "Load More" until nothing new appears
            before = len(links)
            for url in page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)"):
                if re.match(r"/product[-_]", urlparse(url).path):
                    links[url.split("#")[0]] = True
            quiet = quiet + 1 if len(links) == before else 0
            if quiet >= 3:
                break
            button = page.locator("#loadMoreBtnData")
            if button.is_visible():
                button.dispatch_event("click")
            page.wait_for_timeout(4000)
        browser.close()
    print(f"Loaded {len(links)} products from the list")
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
    found, failed = {}, 0
    for url in links:
        try:
            result = check_product(url)
        except Exception as e:
            failed += 1
            print("Could not check a product:", type(e).__name__)
            continue
        time.sleep(1)
        if not result:
            failed += 1
            continue
        name = result[0]
        if wanted and not any(w in name.lower() for w in wanted):
            continue
        if name not in found or result[1] == "IN":
            found[name] = result
    counts = {s: sum(r[1] == s for r in found.values()) for s in ("IN", "OUT", "UNKNOWN")}
    print(f"{len(links)} links, {len(found)} watches: {counts}")
    if DRY_RUN:
        for name, status, price, _ in found.values():
            print(status, price, name)
    if not found or counts["UNKNOWN"] == len(found):
        if not wanted:
            sys.exit("Could not read any stock status. The parser needs updating.")

    now = datetime.now(IST)
    today = now.strftime("%Y-%m-%d")
    in_stock = [r for r in found.values() if r[1] == "IN"]
    if first or (state.get("_summary_date") != today and now.hour >= SUMMARY_HOUR):
        lines = [f"• {n} - {p}" for n, _, p, _ in in_stock] or ["Nothing is in stock right now."]
        send_list(f"📋 HMT in stock today ({now:%d %b}): {len(in_stock)}", lines)
        state["_summary_date"] = today
    else:
        new = [r for r in in_stock if state.get(r[0]) != "IN"]
        if new:
            send_list(f"⌚ Newly in stock: {len(new)}", [f"• {n} - {p}\n{u}" for n, _, p, u in new])

    # A watch that vanished from the list counts as out, so its return is reported.
    if not failed and not wanted:
        for name in state:
            if not name.startswith("_") and name not in found:
                state[name] = "OUT"
    for name, status, _, _ in found.values():
        if status != "UNKNOWN":  # keep the last known status
            state[name] = status
    if not DRY_RUN:
        save(state)

def send_list(title, lines):
    """One message; splits only if it exceeds Telegram's length limit."""
    message = title
    for line in lines:
        if len(message) + len(line) > 3900:
            telegram(message)
            message = title + " (continued)"
        message += "\n" + line
    telegram(message)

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
