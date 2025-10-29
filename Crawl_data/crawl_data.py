"""
Lazada listItems → CSV + PostgreSQL
- Đọc response.json (định dạng như Lazada SRP API/HTML embedded JSON)
- Chuẩn hóa listItems
- Xuất CSV
- (tuỳ chọn) Nạp vào PostgreSQL (SQLAlchemy)
"""
import re, json, argparse
from datetime import datetime, timezone
from pathlib import Path
import pandas as pd
import requests

# ---------- Helpers ----------
def parse_int(s):
    try: return int(s)
    except: return None

def parse_float(s):
    try: return float(s)
    except: return None

def parse_price(p):
    if p is None or p == "": return None
    p = str(p).replace(",", "").replace("₫","").strip()
    p = re.sub(r"\s+E\s+", "E", p)  # "1.7721E 5" -> "1.7721E5"
    try:
        return float(p)
    except:
        p2 = re.sub(r"[^0-9Ee.\-+]", "", p)
        try: return float(p2)
        except: return None

def parse_sold(s):
    # "5 sold" | "10.9K sold" | None
    if not s: return None
    m = re.match(r"([\d.,]+)\s*([KkMm])?\s*sold", s)
    if not m: return None
    num = float(m.group(1).replace(",", ""))
    suf = (m.group(2) or "").upper()
    if suf == "K": num *= 1_000
    elif suf == "M": num *= 1_000_000
    return int(num)

def normalize_url(u):
    if not u: return None
    if u.startswith("//"): return "https:" + u
    if u.startswith("/"): return "https://www.lazada.vn" + u
    return u

def flatten_listitems(items):
    now = datetime.now(timezone.utc).isoformat()
    rows = []
    for it in items:
        rows.append({
            "snapshot_time_utc": now,
            "item_id": it.get("itemId") or it.get("nid"),
            "nid": it.get("nid"),
            "name": it.get("name"),
            "price": parse_price(it.get("price")),
            "price_show": it.get("priceShow"),
            "original_price": parse_price(it.get("originalPrice")),
            "rating_score": parse_float(it.get("ratingScore")),
            "review_count": parse_int(it.get("review")),
            "item_sold": parse_sold(it.get("itemSoldCntShow")),
            "location": it.get("location"),
            "in_stock": bool(it.get("inStock")) if it.get("inStock") is not None else None,
            "seller_name": it.get("sellerName"),
            "seller_id": it.get("sellerId"),
            "brand_name": it.get("brandName"),
            "brand_id": it.get("brandId"),
            "image": it.get("image"),
            "product_url": normalize_url(it.get("itemUrl")),
            "sku": it.get("sku"),
            "sku_id": it.get("skuId"),
            "cheapest_sku": it.get("cheapest_sku"),
            "categories": ",".join(map(str, it.get("categories", []))) if isinstance(it.get("categories"), list) else it.get("categories"),
            "is_sponsored": bool(it.get("isSponsored")) if it.get("isSponsored") is not None else None,
            "ad_flag": it.get("adFlag"),
            "voucher_texts": "|".join([icon.get("text","") for icon in it.get("icons", []) if icon.get("type")=="text"]) if isinstance(it.get("icons"), list) else None,
            "thumb_count": len(it.get("thumbs", [])) if isinstance(it.get("thumbs"), list) else None,
        })
    df = pd.DataFrame(rows)
    # Nếu DataFrame rỗng hoặc thiếu cột thì trả về luôn
    if df.empty or not set(["item_sold","rating_score"]).issubset(df.columns):
        return df.reset_index(drop=True)
    return df.sort_values(by=["item_sold","rating_score"], ascending=[False, False], na_position="last").reset_index(drop=True)

# ---------- Main ----------

def main():
    # Khởi tạo session để giữ cookies
    session = requests.Session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/118.0.0.0 Safari/537.36",
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Accept-Language": "en-US,en;q=0.9,vi;q=0.8",
        "Referer": "https://www.lazada.vn/",
        "X-Requested-With": "XMLHttpRequest"
    })
    
    # Đọc và set cookies từ file db.json
    with open('db.json', 'r') as f:
        cookie_data = json.load(f)
    for cookie in cookie_data["cookies"]:
        if cookie.get("value"):  # Lấy tất cả cookies có giá trị
            session.cookies.set(
                cookie["name"], 
                cookie["value"], 
                domain=cookie.get("domain", "www.lazada.vn")
            )

    all_items = []
    seen_item_ids = set()  # Theo dõi items trùng lặp
    i = 1
    MAX_PAGES = 50  # Giới hạn số trang

    while i <= MAX_PAGES:
        # url = f'https://www.lazada.vn/catalog/?ajax=true&isFirstRequest=true&page={i}&q=man%27s%20fashion&service=hp_categories'
        url = f'https://www.lazada.vn/tag/phone/?ajax=true&catalog_redirect_tag=true&isFirstRequest=true&page={i}&q=phone&service=hp_categories'

        try:
            response = session.get(url, timeout=10)
            response.raise_for_status()
            try:
                data = response.json()
            except Exception as e:
                print(f"❌ Trang {i} không trả về JSON (có thể bị chặn hoặc lỗi mạng)")
                print(f"Response: {response.text[:200]}...")
                break

            items = data.get("mods", {}).get("listItems", [])
            if not items:
                print(f"Dừng ở trang {i} (không còn item mới)")
                break

            # Debug: In ra một vài tên sản phẩm để kiểm tra
            if i == 1:
                print(f"Sample items từ trang {i}:")
                for idx, item in enumerate(items[:3]):
                    print(f"  {idx+1}. {item.get('name', 'N/A')}")

            # Kiểm tra và thêm items không trùng lặp
            new_items = []
            for item in items:
                item_id = item.get("itemId") or item.get("nid")
                if item_id and item_id not in seen_item_ids:
                    new_items.append(item)
                    seen_item_ids.add(item_id)

            if not new_items:
                print(f"Dừng ở trang {i} (tất cả items đều trùng lặp)")
                break

            all_items.extend(new_items)
            print(f"✓ Trang {i}: {len(new_items)} items mới (Tổng: {len(all_items)})")
            i += 1
        except Exception as e:
            print(f" Error fetching page {i}: {e}")
            break
    df = flatten_listitems(all_items)
    
    # Encode tiếng Việt đúng cách với UTF-8-SIG (có BOM) để Excel hiển thị đúng
    df.to_csv('db.csv', encoding='utf-8-sig', index=False)
    print(f"✓ Đã lưu {len(df)} items vào db.csv")

if __name__ == "__main__":
    main()
