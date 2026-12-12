import re
from typing import Optional

URL_RE = re.compile(r"https?://[^\s<>\"'\)\]]+", re.IGNORECASE)
PRICE_RE = re.compile(
    r"(?<!\w)(?:(\d{1,4}(?:[.,]\d{1,2})?)\s*(?:€|eur\b|euros?\b)|€\s*(\d{1,4}(?:[.,]\d{1,2})?))",
    re.IGNORECASE,
)
DISCOUNT_RE = re.compile(r"(?:-|dto\.?\s*|descuento\s*)?(\d{1,2})\s*%", re.IGNORECASE)
COUPON_RE = re.compile(
    r"(?:cup[oó]n|c[oó]digo|code|promo)\s*[:\-]?\s*([A-Z0-9]{4,20})",
    re.IGNORECASE,
)

CATEGORY_KEYWORDS = {
    "Tecnología": [
        "auricular", "airpods", "móvil", "movil", "iphone", "samsung", "xiaomi",
        "tablet", "ipad", "portátil", "portatil", "laptop", "ssd", "disco duro",
        "power bank", "batería", "bateria", "cargador", "usb", "smartwatch",
        "reloj inteligente", "altavoz", "bluetooth", "monitor", "televisor",
        "tv ", "cámara", "camara", "router", "wifi", "kindle", "alexa", "echo",
    ],
    "Gaming": [
        "gaming", "ps5", "playstation", "xbox", "nintendo", "switch", "ratón",
        "raton", "teclado mecánico", "teclado mecanico", "mando", "gpu",
        "gráfica", "grafica", "headset", "silla gaming", "videojuego",
    ],
    "Hogar": [
        "freidora", "airfryer", "cafetera", "aspirador", "robot aspirador",
        "roomba", "lámpara", "lampara", "sartén", "sarten", "batidora",
        "colchón", "colchon", "almohada", "tostadora", "microondas", "cocina",
        "hogar", "bombilla", "ventilador", "calefactor", "plancha", "termo",
    ],
    "Moda": [
        "zapatilla", "camiseta", "sudadera", "chaqueta", "pantalón", "pantalon",
        "vaquero", "nike", "adidas", "puma", "levis", "levi's", "calvin klein",
        "tommy", "bolso", "mochila", "gafas de sol", "reloj", "botas", "moda",
    ],
    "Deporte": [
        "running", "bicicleta", "gimnasio", "mancuerna", "proteína", "proteina",
        "creatina", "esterilla", "fitness", "camping", "senderismo", "pádel",
        "padel", "fútbol", "futbol", "deporte", "entrenamiento",
    ],
    "Belleza": [
        "perfume", "colonia", "crema", "sérum", "serum", "maquillaje",
        "afeitadora", "recortadora", "depiladora", "secador", "cepillo",
        "champú", "champu", "belleza", "oral-b", "philips oneblade",
    ],
}

STORE_PATTERNS = [
    ("Amazon", ("amazon.", "amzn.to", "amzn.eu")),
    ("AliExpress", ("aliexpress.", "s.click.aliexpress")),
    ("PcComponentes", ("pccomponentes.",)),
    ("Miravia", ("miravia.",)),
    ("MediaMarkt", ("mediamarkt.",)),
    ("El Corte Inglés", ("elcorteingles.",)),
    ("Decathlon", ("decathlon.",)),
    ("Zalando", ("zalando.",)),
    ("eBay", ("ebay.",)),
]


def _parse_float(raw: str) -> Optional[float]:
    try:
        cleaned = raw.replace(",", ".")
        val = float(cleaned)
        return round(val, 2) if 0.1 <= val <= 50000 else None
    except ValueError:
        return None


def detect_store(urls: list[str], text: str) -> str:
    joined = " ".join(urls).lower()
    for name, domains in STORE_PATTERNS:
        if any(d in joined for d in domains):
            return name
    lower = text.lower()
    for name, _ in STORE_PATTERNS:
        if name.lower() in lower:
            return name
    return "Amazon"


def detect_category(text: str) -> str:
    lower = f" {text.lower()} "
    best_cat = "Otros"
    best_hits = 0
    for cat, words in CATEGORY_KEYWORDS.items():
        hits = sum(1 for w in words if w in lower)
        if hits > best_hits:
            best_hits = hits
            best_cat = cat
    return best_cat


def extract_urls(text: str, extra_urls: Optional[list[str]] = None) -> list[str]:
    found = URL_RE.findall(text or "")
    all_urls = list(dict.fromkeys([*(extra_urls or []), *found]))
    non_tg = [u for u in all_urls if "t.me/" not in u.lower()]
    pool = non_tg if non_tg else all_urls

    def _priority(u: str) -> int:
        low = u.lower()
        if any(k in low for k in ("tag=", "/dp/", "amzn.to", "amzn.eu", "link.amazon")):
            return 0
        if low.rstrip("/") in ("https://amazon.es", "http://amazon.es", "https://www.amazon.es"):
            return 2
        return 1

    pool.sort(key=_priority)
    real = [u for u in pool if _priority(u) < 2]
    return real if real else pool


def clean_line(line: str) -> str:
    line = URL_RE.sub("", line).strip()
    line = re.sub(r"^[\s🔥🚨⚡💥👇👉✅❌🏷️💰🛒📌✨⭐️\-•|]+", "", line).strip()
    return line


def parse_telegram_post(
    text: str,
    extra_urls: Optional[list[str]] = None,
    message_id: Optional[int] = None,
    posted_at: Optional[str] = None,
    image_url: str = "",
) -> Optional[dict]:
    """Parse a Telegram deal message into a structured product dict.

    Returns None if the message doesn't look like a product/deal (e.g., short chatter).
    """
    raw_text = (text or "").strip()
    if not raw_text and not extra_urls:
        return None

    urls = extract_urls(raw_text, extra_urls)
    # Extract prices
    raw_prices = [_parse_float(m.group(1) or m.group(2)) for m in PRICE_RE.finditer(raw_text)]
    prices = [p for p in raw_prices if p is not None]

    price = None
    old_price = None
    if len(prices) == 1:
        price = prices[0]
    elif len(prices) >= 2:
        # Usually the lowest is the deal price and the highest is the PVP/old price
        price = min(prices[:3])
        max_p = max(prices[:3])
        if max_p > price:
            old_price = max_p

    # Extract explicit discount or calculate it
    discount_percent = None
    disc_match = DISCOUNT_RE.search(raw_text)
    if disc_match:
        d = int(disc_match.group(1))
        if 5 <= d <= 95:
            discount_percent = d
    if discount_percent is None and price and old_price and old_price > price:
        discount_percent = round(((old_price - price) / old_price) * 100)

    # Extract coupon
    coupon = ""
    c_match = COUPON_RE.search(raw_text)
    if c_match:
        candidate = c_match.group(1).upper()
        if candidate not in {"HTTP", "HTTPS", "AMAZON", "PRIME", "CHOLLO", "OFERTA"}:
            coupon = candidate

    # Skip messages that have neither a link nor a price and are very short
    if not urls and price is None and len(raw_text) < 25:
        return None

    # Normalize "TITLE, -43 % rest..." so the title is clean and discount stays below
    raw_text = re.sub(r"^([^,\n]{3,90}?),\s*(-\s*\d{1,2}\s*%)\s*", r"\1\n\2 ", raw_text)

    # Determine title from first meaningful line
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    title = ""
    desc_lines = []
    for ln in lines:
        cleaned = clean_line(ln)
        if not title and len(cleaned) >= 6:
            # Avoid picking a pure price line as the title if another line exists
            if re.fullmatch(r"[\d.,\s€$%\-–—a-zA-Z]{0,18}", cleaned) and PRICE_RE.search(cleaned) and len(lines) > 1:
                desc_lines.append(ln)
                continue
            title = cleaned[:160]
        else:
            desc_lines.append(ln)

    if not title:
        title = clean_line(raw_text)[:120] or "Chollo destacado"

    # Remove raw URLs from displayed description to keep UI minimalist
    clean_desc = "\n".join(
        URL_RE.sub("", ln).strip() for ln in desc_lines if URL_RE.sub("", ln).strip()
    )[:600]

    primary_url = urls[0] if urls else ""
    store = detect_store(urls, raw_text)
    category = detect_category(f"{title} {clean_desc}")

    return {
        "telegram_message_id": message_id,
        "title": title,
        "description": clean_desc,
        "price": price,
        "old_price": old_price,
        "discount_percent": discount_percent,
        "currency": "€",
        "url": primary_url,
        "image_url": image_url,
        "category": category,
        "store": store,
        "coupon": coupon,
        "is_demo": 0,
        "is_featured": 1 if (discount_percent or 0) >= 40 else 0,
        "posted_at": posted_at,
    }
