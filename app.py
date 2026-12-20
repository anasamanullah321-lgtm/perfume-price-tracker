import csv
import json
import os
import re
import time
from datetime import datetime
from urllib.parse import quote_plus, urlparse

import requests
import streamlit as st
from bs4 import BeautifulSoup
from PIL import Image
from google import genai


def identify_perfume_from_image(uploaded_file):
    api_key = st.secrets.get("GEMINI_API_KEY")
    if not api_key:
        return None
    client = genai.Client(api_key=api_key)
    img = Image.open(uploaded_file)
    prompt = (
        "Identify the exact perfume from this bottle or box photo. "
        "Return ONLY valid JSON with keys: brand, name, size, type. "
        "Example: {\"brand\": \"Jean Paul Gaultier\", \"name\": \"Scandal\", \"size\": \"100ml\", \"type\": \"EDP\"}. "
        "If size is not visible, default to \"100ml\"."
    )
    resp = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=[img, prompt],
    )
    text = resp.text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    return json.loads(text)


st.set_page_config(
    page_title="Impulse Aromas – Perfume Price Tracker",
    page_icon="🧴",
    layout="centered",
)


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CSV_FILE = os.path.join(BASE_DIR, "perfume_price_log.csv")
VAULT_DIR = os.path.join(BASE_DIR, "photo_vault")
VAULT_INDEX = os.path.join(VAULT_DIR, "vault_index.json")
os.makedirs(VAULT_DIR, exist_ok=True)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    )
}

SHOPIFY_STORES = [
    "https://alfatah.pk",
    "https://theskinfit.com",
    "https://www.boutiquederoyal.com",
    "https://theluvbox.pk",
    "https://theperfumeclub.pk",
    "https://scentsnstories.pk",
    "https://theperfumeshop.pk",
    "https://perfumedaddy.pk",
    "https://theperfumepalette.com",
    "https://perfumehut.com.pk",
]

WOO_STORES = [
    ("ShopForever", "https://shopforever.pk/?s={q}&post_type=product"),
]

FACEBOOK_GROUPS = [
    "https://www.facebook.com/groups/549282259213709",
]


def load_vault() -> list:
    if os.path.isfile(VAULT_INDEX):
        try:
            with open(VAULT_INDEX, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []
    return []


def save_to_vault(image_file, brand: str, name: str, size: str, notes: str):
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_name = re.sub(r"[^a-zA-Z0-9]+", "_", f"{brand}_{name}".strip()).strip("_").lower() or "perfume"
    filename = f"{timestamp}_{safe_name}.jpg"
    filepath = os.path.join(VAULT_DIR, filename)

    img = Image.open(image_file).convert("RGB")
    img.save(filepath, format="JPEG", quality=88)

    vault = load_vault()
    vault.insert(0, {
        "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "file": filename,
        "brand": brand.strip(),
        "name": name.strip(),
        "size": size.strip(),
        "notes": notes.strip(),
    })
    with open(VAULT_INDEX, "w", encoding="utf-8") as f:
        json.dump(vault, f, indent=2)


def format_size(size: str) -> str:
    s = size.strip()
    if s.isdigit():
        return f"{s}ml"
    return s


def matches_exact_name(title: str, name: str) -> bool:
    t = title.lower()
    words = [w for w in re.split(r"\s+", name.lower().strip()) if len(w) > 1]
    return all(w in t for w in words)


def matches_size(text: str, size: str) -> bool:
    clean = re.sub(r"\b(edp|edt|extrait|parfum)\b", "", size, flags=re.IGNORECASE).strip()
    num = re.search(r"\d+", clean)
    if not num:
        return True
    return bool(re.search(rf"\b{num.group(0)}\s*ml\b", text, flags=re.IGNORECASE))


def extract_numeric_price(price_text: str):
    if not price_text or "check link" in price_text.lower():
        return None
    m = re.search(r"[\d,]+(?:\.\d{1,2})?", price_text)
    if not m:
        return None
    try:
        val = float(m.group(0).replace(",", ""))
        return val if val >= 500 else None
    except ValueError:
        return None


def get_shopify_variant_price(base_url: str, product_url: str, size: str):
    try:
        clean_path = urlparse(product_url).path.rstrip("/")
        json_url = f"{base_url}{clean_path}.json"
        r = requests.get(json_url, headers=HEADERS, timeout=8)
        if r.status_code != 200:
            return None
        variants = r.json().get("product", {}).get("variants", [])
        if not variants:
            return None

        num_match = re.search(r"\d+", size)
        target_num = num_match.group(0) if num_match else None

        if target_num:
            for v in variants:
                v_title = (v.get("title") or "").lower()
                if re.search(rf"\b{target_num}\s*ml\b", v_title) or v_title.strip() == target_num:
                    return v.get("price")

        if target_num == "100" and len(variants) > 1:
            valid = [v for v in variants if v.get("price")]
            if valid:
                best = max(valid, key=lambda x: float(str(x["price"]).replace(",", "")))
                return best.get("price")
    except Exception:
        pass
    return None


def search_shopify(base_url: str, brand: str, name: str, size: str):
    results = []
    store_name = base_url.replace("https://", "").replace("www.", "")
    query = f"{brand} {name}".strip()
    url = f"{base_url}/search/suggest.json?q={quote_plus(query)}&resources[type]=product&resources[limit]=8"
    try:
        r = requests.get(url, headers=HEADERS, timeout=8)
        if r.status_code != 200:
            return results
        products = r.json().get("resources", {}).get("results", {}).get("products", [])
        for p in products:
            title = p.get("title", "")
            price_raw = p.get("price", "")
            link = base_url + p.get("url", "")

            if "decant" not in size.lower() and "decant" in title.lower():
                continue
            if not matches_exact_name(title, name):
                continue
            if not (matches_size(title, size) or not re.search(r"\d+ml", title, re.IGNORECASE)):
                continue

            try:
                if price_raw and float(str(price_raw).replace(",", "")) < 15000 and "100" in size:
                    exact_price = get_shopify_variant_price(base_url, p.get("url", ""), size)
                    if exact_price:
                        price_raw = exact_price
            except ValueError:
                pass

            price_display = f"Rs. {price_raw}" if price_raw else "Check link"
            results.append({
                "store": store_name,
                "title": title,
                "price": price_display,
                "numeric": extract_numeric_price(price_display),
                "url": link,
            })
    except Exception:
        pass
    return results


def search_woo(store_name: str, url_template: str, brand: str, name: str, size: str):
    results = []
    query = f"{brand} {name}".strip()
    url = url_template.format(q=quote_plus(query))
    try:
        r = requests.get(url, headers=HEADERS, timeout=10)
        if r.status_code != 200:
            return results
        soup = BeautifulSoup(r.text, "html.parser")
        cards = soup.select("li.product, div.product-item-info, div.product-small")
        for card in cards[:12]:
            title_el = card.select_one("h2, a.product-item-link, p.name a, a.woocommerce-LoopProduct-link")
            price_el = card.select_one("span.price, span.special-price span.price, ins .amount, .amount")
            link_el = card.select_one("a[href]")
            if not title_el or not link_el:
                continue

            title = title_el.get_text(" ", strip=True)
            price = price_el.get_text(" ", strip=True) if price_el else "Check link"
            link = link_el.get("href", "")

            if "decant" not in size.lower() and "decant" in title.lower():
                continue
            if not matches_exact_name(title, name):
                continue
            if not (matches_size(title, size) or not re.search(r"\d+ml", title, re.IGNORECASE)):
                continue

            results.append({
                "store": store_name,
                "title": title,
                "price": price,
                "numeric": extract_numeric_price(price),
                "url": link,
            })
    except Exception:
        pass
    return results


def export_to_csv(brand: str, name: str, size: str, results: list):
    file_exists = os.path.isfile(CSV_FILE)
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")

    with open(CSV_FILE, mode="a", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        if not file_exists:
            writer.writerow(["Date", "Brand", "Perfume", "Size", "Store", "Product Title", "Price", "Link"])
        for item in results:
            writer.writerow([
                timestamp,
                brand,
                name,
                size,
                item["store"],
                item["title"],
                item["price"],
                item["url"],
            ])


def run_store_search(brand: str, name: str, size: str):
    size_fmt = format_size(size) if size else ""
    all_results = []
    progress = st.progress(0, text="Searching Pakistani perfume stores...")
    total = len(SHOPIFY_STORES) + len(WOO_STORES)
    done = 0

    for base in SHOPIFY_STORES:
        all_results.extend(search_shopify(base, brand, name, size_fmt))
        done += 1
        progress.progress(done / total, text=f"Checked {base.replace('https://', '')}...")
        time.sleep(0.1)

    for store_name, template in WOO_STORES:
        all_results.extend(search_woo(store_name, template, brand, name, size_fmt))
        done += 1
        progress.progress(done / total, text=f"Checked {store_name}...")

    progress.empty()

    if all_results:
        export_to_csv(brand, name, size_fmt, all_results)

    return all_results, size_fmt


def render_results(brand: str, name: str, size_fmt: str, results: list):
    priced = [r for r in results if r["numeric"] is not None]
    if priced:
        low_item = min(priced, key=lambda x: x["numeric"])
        high_item = max(priced, key=lambda x: x["numeric"])
        avg_val = sum(x["numeric"] for x in priced) / len(priced)

        c1, c2, c3 = st.columns(3)
        c1.metric("Lowest", f"Rs. {low_item['numeric']:,.0f}", low_item["store"])
        c2.metric("Average", f"Rs. {avg_val:,.0f}", f"{len(priced)} listings")
        c3.metric("Highest", f"Rs. {high_item['numeric']:,.0f}", high_item["store"])
    else:
        st.warning("No exact live store prices found. Try shortening the perfume name or using the quick links below.")

    naheed_q = quote_plus(f"site:naheed.pk {brand} {name}".strip())
    naheed_url = f"https://www.google.com/search?q={naheed_q}"
    fb_url = f"{FACEBOOK_GROUPS[0].rstrip('/')}/search/?q={quote_plus(name.strip())}"

    b1, b2 = st.columns(2)
    b1.link_button("🔎 Check Naheed (Google)", naheed_url, use_container_width=True)
    b2.link_button("👥 Search Facebook Group", fb_url, use_container_width=True)

    st.divider()

    sorted_results = sorted(results, key=lambda x: x["numeric"] if x["numeric"] else float("inf"))
    for item in sorted_results:
        with st.container(border=True):
            col_info, col_btn = st.columns([3, 1])
            with col_info:
                st.markdown(f"**{item['store']}** — `{item['price']}`")
                st.caption(item["title"])
            with col_btn:
                st.link_button("Open", item["url"], use_container_width=True)

    if os.path.isfile(CSV_FILE):
        with open(CSV_FILE, "rb") as f:
            st.download_button(
                "⬇️ Download Price Log (CSV)",
                data=f.read(),
                file_name="perfume_price_log.csv",
                mime="text/csv",
                use_container_width=True,
            )


# ---- Main UI ----
st.title("🧴 Impulse Aromas")
st.caption("Pakistani Perfume Price Tracker — Live Stores, Photo Vault & Mobile Search")

tab_search, tab_photo, tab_vault = st.tabs(["🔎 Live Search", "📸 Upload / Save Photo", "🗂️ Saved Vault"])

with tab_search:
    m_brand = st.text_input("Brand", placeholder="e.g. Armani, IBRAQ, Dior", key="m_brand")
    m_name = st.text_input("Perfume Name", placeholder="e.g. Stronger With You Intensely", key="m_name")
    m_size = st.text_input("Size / Type", value="100ml", placeholder="e.g. 100ml EDP", key="m_size")

    if st.button("Search All Stores", type="primary", use_container_width=True):
        if not m_name.strip():
            st.warning("Enter at least a perfume name.")
        else:
            results, size_fmt = run_store_search(m_brand, m_name, m_size)
            st.session_state["last_results"] = (m_brand, m_name, size_fmt, results)

with tab_photo:
    source = st.radio("Image source:", ["Upload Photo", "Take Photo (Camera)"], horizontal=True)
    img_file = (
        st.file_uploader("Upload perfume bottle/box photo", type=["jpg", "jpeg", "png", "webp"])
        if source == "Upload Photo"
        else st.camera_input("Snap a photo of the bottle or box")
    )

    if img_file is not None:
        st.image(img_file, caption="Bottle/Box preview", use_container_width=True)

        file_id = f"{img_file.name}_{img_file.size}"
        if st.session_state.get("last_auto_file") != file_id:
            with st.spinner("Reading bottle/box & searching prices..."):
                try:
                    info = identify_perfume_from_image(img_file)
                    if info:
                        brand = info.get("brand", "").strip()
                        name = info.get("name", "").strip()
                        size = info.get("size", "100ml").strip()
                        ptype = info.get("type", "").strip()
                        size_full = f"{size} {ptype}".strip()

                        save_to_vault(img_file, brand, name, size_full, "Auto-detected")
                        results, size_fmt = run_store_search(brand, name, size_full)

                        st.session_state["last_auto_file"] = file_id
                        st.session_state["last_results"] = (brand, name, size_fmt, results)
                        st.success(f"Detected: **{brand} {name} {size_full}**")
                    else:
                        st.error("Missing GEMINI_API_KEY in Streamlit Secrets.")
                except Exception as e:
                    st.error(f"Could not auto-identify image: {e}")
with tab_vault:
    vault = load_vault()
    if not vault:
        st.info("No saved bottle/box photos yet. Upload one in the **Upload / Save Photo** tab.")
    else:
        for i, entry in enumerate(vault):
            with st.container(border=True):
                c_img, c_info = st.columns([1, 2.2])
                img_path = os.path.join(VAULT_DIR, entry["file"])
                with c_img:
                    if os.path.isfile(img_path):
                        st.image(img_path, use_container_width=True)
                with c_info:
                    st.markdown(f"**{entry['brand']} {entry['name']}** `{entry['size']}`")
                    st.caption(f"Saved: {entry['date']}")
                    if entry.get("notes"):
                        st.write(entry["notes"])
                    if st.button("🔎 Re-search prices", key=f"vault_search_{i}"):
                        results, size_fmt = run_store_search(entry["brand"], entry["name"], entry["size"])
                        st.session_state["last_results"] = (entry["brand"], entry["name"], size_fmt, results)

if "last_results" in st.session_state:
    st.divider()
    r_brand, r_name, r_size, r_list = st.session_state["last_results"]
    st.subheader(f"Results for {r_brand} {r_name} {r_size}".strip())
    render_results(r_brand, r_name, r_size, r_list)
