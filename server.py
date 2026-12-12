import base64
import json
import mimetypes
import os
import urllib.parse
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from html import escape as html_escape
from xml.sax.saxutils import escape as xml_escape

from db import (
    BASE_DIR,
    UPLOADS_DIR,
    clear_demo_products,
    delete_product,
    get_product,
    get_settings,
    increment_click,
    init_db,
    list_products,
    list_related_products,
    set_setting,
    upsert_product,
)
from telegram_parser import parse_telegram_post
from telegram_sync import (
    TelegramBotPoller,
    fetch_telegram_photo_bytes,
    get_webhook_secret,
    import_telegram_json_data,
    import_telegram_json_file,
    import_telegram_zip_bytes,
    process_bot_update,
    setup_telegram_webhook,
    sync_bot_once,
    test_bot_token,
)

STATIC_DIR = BASE_DIR / "static"
ALLOWED_ROOT_ASSETS = {"index.html", "admin.html", "styles.css", "app.js", "admin.js"}


def _resolve_static(filename: str) -> Path:
    in_static = STATIC_DIR / filename
    if in_static.is_file():
        return in_static
    return BASE_DIR / filename


def _get_base_url(handler: BaseHTTPRequestHandler) -> str:
    env_url = (os.environ.get("SITE_URL") or "").strip().rstrip("/")
    if env_url:
        return env_url
    proto = handler.headers.get("X-Forwarded-Proto", "http")
    host = handler.headers.get("Host", "127.0.0.1:8080")
    return f"{proto}://{host}"


class CholloRadarHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, format: str, *args) -> None:
        pass

    def _require_admin_auth(self) -> bool:
        """Protect /admin and write APIs when ADMIN_PASSWORD is set (production)."""
        admin_pass = (os.environ.get("ADMIN_PASSWORD") or "").strip()
        if not admin_pass:
            return True

        auth_header = self.headers.get("Authorization", "")
        if auth_header.startswith("Basic "):
            try:
                decoded = base64.b64decode(auth_header[6:]).decode("utf-8")
                _, password = decoded.split(":", 1)
                if password == admin_pass:
                    return True
            except Exception:
                pass

        body = b"Acceso restringido al panel de Chollo Radar."
        self.send_response(HTTPStatus.UNAUTHORIZED)
        self.send_header("WWW-Authenticate", 'Basic realm="Chollo Radar Admin"')
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        return False

    def _send_bytes(self, body: bytes, content_type: str, status: int = 200, cache: str = "no-cache") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(body, "application/json; charset=utf-8", status=status, cache="no-store")

    def _read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        if length > 50 * 1024 * 1024:
            raise ValueError("El archivo supera el límite de 50 MB.")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _serve_file(self, path: Path) -> None:
        if not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Not found")
            return
        mime, _ = mimetypes.guess_type(str(path))
        if not mime:
            mime = "application/octet-stream"
        if mime.startswith("text/") or mime in ("application/javascript", "application/json"):
            mime = f"{mime}; charset=utf-8"
        data = path.read_bytes()
        cache = "public, max-age=86400" if str(path).startswith(str(UPLOADS_DIR)) else "no-cache"
        self._send_bytes(data, mime, HTTPStatus.OK, cache=cache)

    def _serve_index_with_seo(self) -> None:
        html = _resolve_static("index.html").read_text(encoding="utf-8")
        base_url = _get_base_url(self)
        gsc_code = (os.environ.get("GOOGLE_SITE_VERIFICATION") or "").strip()
        verif_tag = (
            f'<meta name="google-site-verification" content="{xml_escape(gsc_code)}">'
            if gsc_code
            else ""
        )
        html = html.replace("<!-- GOOGLE_VERIFICATION -->", verif_tag)
        html = html.replace("__SITE_URL__", base_url)
        self._send_bytes(html.encode("utf-8"), "text/html; charset=utf-8", HTTPStatus.OK)

    def _serve_product_page(self, product_id: int) -> None:
        item = get_product(product_id)
        if not item:
            self.send_error(HTTPStatus.NOT_FOUND, "Chollo no encontrado")
            return

        base_url = _get_base_url(self)
        s = get_settings()
        channel = s.get("channel_username", "CholloRadaar")
        disclaimer = s.get(
            "affiliate_disclaimer",
            "En calidad de Afiliado de Amazon, obtengo ingresos por las compras adscritas que cumplen los requisitos aplicables.",
        )

        title = item["title"]
        desc = item.get("description") or f"Oferta verificada en {item.get('store') or 'Amazon'} a través de @CholloRadaar."
        price = item.get("price")
        old_price = item.get("old_price")
        disc = item.get("discount_percent")
        currency = item.get("currency") or "€"
        store = item.get("store") or "Amazon"
        category = item.get("category") or "Otros"
        coupon = item.get("coupon") or ""
        img = item.get("image_url") or ""
        abs_img = f"{base_url}{img}" if img.startswith("/") else img
        page_url = f"{base_url}/chollo/{item['id']}"

        deal_url = item.get("url") or ""
        if not deal_url.startswith("http"):
            deal_url = f"https://t.me/{channel}/{item['telegram_message_id']}" if item.get("telegram_message_id") else f"https://t.me/{channel}"
        tg_url = f"https://t.me/{channel}/{item['telegram_message_id']}" if item.get("telegram_message_id") else f"https://t.me/{channel}"

        def fmt_p(v):
            return f"{float(v):.2f}".replace(".", ",") + f" {currency}"

        savings = round(old_price - price) if (price and old_price and old_price > price) else 0
        seo_title = f"{title} ({fmt_p(price)}) — Chollo Radar" if price else f"{title} — Chollo Radar"
        if disc and disc >= 5:
            seo_title = f"-{disc}% {seo_title}"

        media_html = (
            f'<img src="{html_escape(img)}" alt="{html_escape(title)}">'
            if img
            else f'<div class="card-placeholder"><svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" style="opacity:0.4"><rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m21 15-5-5L5 21"/></svg><span class="ph-cat">{html_escape(category)}</span></div>'
        )

        price_html = ""
        if price is not None:
            old_part = f'<span class="price-old">{fmt_p(old_price)}</span>' if old_price else ""
            disc_part = f'<span class="badge-discount-inline">-{disc}%</span>' if (disc and disc >= 5) else ""
            save_part = f'<span class="save-tag">Ahorras {savings} {html_escape(currency)}</span>' if savings >= 2 else ""
            price_html = f'<div class="pdp-price-row"><span class="price-now">{fmt_p(price)}</span>{old_part}{disc_part}{save_part}</div>'
        elif disc and disc >= 5:
            price_html = f'<div class="pdp-price-row"><span class="badge-discount-inline">-{disc}%</span><span class="save-tag">Precio rebajado en tienda</span></div>'

        coupon_html = (
            f'<button class="coupon-btn" type="button" onclick="copyText(\'{html_escape(coupon)}\', \'Cupón copiado\')"><span>Cupón: <strong>{html_escape(coupon)}</strong></span><span>Copiar</span></button>'
            if coupon
            else ""
        )

        related = list_related_products(category, item["id"], limit=4)
        rel_cards = []
        for r in related:
            r_img = r.get("image_url") or ""
            r_media = (
                f'<img src="{html_escape(r_img)}" alt="{html_escape(r["title"])}" loading="lazy">'
                if r_img
                else f'<div class="card-placeholder"><span class="ph-cat">{html_escape(r.get("category") or "Oferta")}</span></div>'
            )
            r_disc = f'<span class="badge-discount-inline">-{r["discount_percent"]}%</span>' if (r.get("discount_percent") and r["discount_percent"] >= 5) else ""
            r_price = f'<span class="price-now">{fmt_p(r["price"])}</span>' if r.get("price") is not None else ""
            rel_cards.append(
                f'''<article class="card">
                  <a class="card-media" href="/chollo/{r['id']}" target="_blank" rel="noopener">{r_media}</a>
                  <div class="card-body">
                    <div class="card-meta"><span class="store-tag">{html_escape(r.get("store") or "Amazon")}</span><span>{html_escape(r.get("category") or "Otros")}</span></div>
                    <h3 class="card-title"><a href="/chollo/{r['id']}" target="_blank" rel="noopener">{html_escape(r["title"])}</a></h3>
                    <div class="price-block">{r_price}{r_disc}</div>
                    <a class="btn-buy" href="/chollo/{r['id']}" target="_blank" rel="noopener">Ver oferta →</a>
                  </div>
                </article>'''
            )

        ld_json = {
            "@context": "https://schema.org",
            "@type": "Product",
            "name": title,
            "description": desc[:300],
            "url": page_url,
            "offers": {
                "@type": "Offer",
                "url": deal_url,
                "priceCurrency": "EUR",
                "availability": "https://schema.org/InStock",
            },
        }
        if abs_img:
            ld_json["image"] = abs_img
        if price is not None:
            ld_json["offers"]["price"] = f"{float(price):.2f}"

        og_img_tag = f'<meta property="og:image" content="{html_escape(abs_img)}">' if abs_img else ""

        html = f'''<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{html_escape(seo_title)}</title>
  <meta name="description" content="{html_escape(desc[:160])}">
  <meta name="robots" content="index, follow">
  <link rel="canonical" href="{html_escape(page_url)}">
  <meta property="og:title" content="{html_escape(seo_title)}">
  <meta property="og:description" content="{html_escape(desc[:200])}">
  <meta property="og:type" content="product">
  <meta property="og:url" content="{html_escape(page_url)}">
  <meta property="og:locale" content="es_ES">
  {og_img_tag}
  <meta name="twitter:card" content="summary_large_image">
  <link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 36 36'%3E%3Crect width='36' height='36' rx='10' fill='%23FF4D00'/%3E%3Cpath d='M20 7L10 20h7l-1 9 10-13h-7l1-9z' fill='none' stroke='white' stroke-width='2.5' stroke-linejoin='round'/%3E%3C/svg%3E">
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Plus+Jakarta+Sans:wght@700;800&display=swap" rel="stylesheet">
  <link rel="stylesheet" href="/styles.css">
  <script type="application/ld+json">{json.dumps(ld_json, ensure_ascii=False)}</script>
</head>
<body>
  <header class="header">
    <div class="container header-inner">
      <a href="/" class="brand">
        <div class="brand-mark" aria-hidden="true">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z"/></svg>
        </div>
        <div class="brand-name">Chollo<span>Radar</span></div>
      </a>
      <div class="header-actions">
        <a class="btn-telegram" href="https://t.me/{html_escape(channel)}" target="_blank" rel="noopener">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><path d="M9.78 18.65l.28-4.23 7.68-6.92c.34-.31-.07-.46-.52-.19L7.74 13.3 3.64 12c-.88-.25-.89-.86.2-1.3l15.97-6.16c.73-.33 1.43.18 1.15 1.3l-2.72 12.81c-.19.91-.74 1.13-1.5.71L12.6 16.3l-1.99 1.93c-.23.23-.42.42-.83.42z"/></svg>
          <span>Unirme a Telegram</span>
        </a>
      </div>
    </div>
  </header>

  <main class="container pdp-wrap">
    <a href="/" class="pdp-crumb">← Ver todos los chollos</a>

    <section class="pdp-card">
      <div class="pdp-media">{media_html}</div>
      <div class="pdp-info">
        <div class="live-pill" style="margin-bottom:8px;">
          <span class="live-dot"></span>
          <span>Oferta verificada · {html_escape(store)} · {html_escape(category)}</span>
        </div>
        <h1>{html_escape(title)}</h1>
        {price_html}
        {coupon_html}
        <p class="pdp-desc">{html_escape(desc)}</p>
        <div class="pdp-cta-group">
          <a class="btn-buy" href="{html_escape(deal_url)}" target="_blank" rel="noopener sponsored" onclick="fetch('/api/products/{item['id']}/click', {{method:'POST'}}).catch(()=>{{}})">
            <span>Comprar oferta en {html_escape(store)}</span>
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M5 12h14"/><path d="m12 5 7 7-7 7"/></svg>
          </a>
          <div class="pdp-secondary-row">
            <button class="btn-ghost" type="button" onclick="copyText('{html_escape(page_url)}', 'Enlace de la oferta copiado')">Copiar enlace de oferta</button>
            <a class="btn-telegram" href="{html_escape(tg_url)}" target="_blank" rel="noopener">Ver en Telegram</a>
          </div>
        </div>
      </div>
    </section>

    <section class="pdp-related">
      <h2>Más chollos que te pueden interesar</h2>
      <div class="grid">{"".join(rel_cards)}</div>
    </section>
  </main>

  <footer class="footer">
    <div class="container footer-inner">
      <div>{html_escape(disclaimer)}</div>
      <div><a href="https://t.me/{html_escape(channel)}" target="_blank" rel="noopener" style="color: var(--telegram); font-weight: 600;">@{html_escape(channel)}</a></div>
    </div>
  </footer>

  <div id="toast" class="toast"></div>
  <script>
    function copyText(txt, msg) {{
      navigator.clipboard && navigator.clipboard.writeText(txt);
      var el = document.getElementById('toast');
      el.textContent = msg;
      el.classList.add('show');
      setTimeout(function() {{ el.classList.remove('show'); }}, 2400);
    }}
  </script>
</body>
</html>'''
        self._send_bytes(html.encode("utf-8"), "text/html; charset=utf-8", HTTPStatus.OK)

    def _serve_robots(self) -> None:
        base_url = _get_base_url(self)
        txt = (
            "User-agent: *\n"
            "Allow: /\n"
            "Disallow: /admin\n"
            "Disallow: /api/\n\n"
            f"Sitemap: {base_url}/sitemap.xml\n"
        )
        self._send_bytes(txt.encode("utf-8"), "text/plain; charset=utf-8", HTTPStatus.OK, cache="public, max-age=3600")

    def _serve_sitemap(self) -> None:
        base_url = _get_base_url(self)
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        data = list_products(limit=200)
        urls = [
            f"  <url><loc>{xml_escape(base_url)}/</loc><lastmod>{today}</lastmod><changefreq>hourly</changefreq><priority>1.0</priority></url>"
        ]
        for cat in data.get("categories", []):
            cat_q = urllib.parse.quote(cat["name"])
            urls.append(
                f"  <url><loc>{xml_escape(base_url)}/?category={cat_q}</loc><lastmod>{today}</lastmod><changefreq>daily</changefreq><priority>0.8</priority></url>"
            )
        for item in data.get("items", [])[:100]:
            urls.append(
                f"  <url><loc>{xml_escape(base_url)}/chollo/{item['id']}</loc><lastmod>{today}</lastmod><changefreq>weekly</changefreq><priority>0.7</priority></url>"
            )
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "\n".join(urls)
            + "\n</urlset>\n"
        )
        self._send_bytes(xml.encode("utf-8"), "application/xml; charset=utf-8", HTTPStatus.OK, cache="public, max-age=1800")

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        if path == "/robots.txt":
            self._serve_robots()
            return

        if path == "/sitemap.xml":
            self._serve_sitemap()
            return

        if path == "/health":
            self._send_json({"ok": True})
            return

        if path.startswith("/api/tg-photo/"):
            file_id = urllib.parse.unquote(path[len("/api/tg-photo/"):]).strip()
            try:
                img_bytes, ctype = fetch_telegram_photo_bytes(file_id)
                self._send_bytes(img_bytes, ctype, HTTPStatus.OK, cache="public, max-age=604800")
            except Exception:
                self.send_error(HTTPStatus.NOT_FOUND, "Photo not found")
            return

        if path == "/api/products":
            search = query.get("q", [""])[0]
            category = query.get("category", [""])[0]
            sort = query.get("sort", ["recent"])[0]
            limit = min(int(query.get("limit", ["120"])[0]), 500)
            offset = max(int(query.get("offset", ["0"])[0]), 0)
            data = list_products(search=search, category=category, sort=sort, limit=limit, offset=offset)
            self._send_json(data)
            return

        if path == "/api/settings":
            s = get_settings()
            token = s.get("bot_token", "")
            safe = {
                "channel_username": s.get("channel_username", "CholloRadaar"),
                "channel_title": s.get("channel_title", "Chollo Radar"),
                "bot_configured": bool(token.strip()),
                "last_sync_status": s.get("last_sync_status", ""),
                "affiliate_disclaimer": s.get("affiliate_disclaimer", ""),
            }
            self._send_json(safe)
            return

        if path.startswith("/chollo/"):
            pid_str = path[len("/chollo/"):].strip("/")
            if pid_str.isdigit():
                self._serve_product_page(int(pid_str))
                return
            self.send_error(HTTPStatus.NOT_FOUND, "Chollo no encontrado")
            return

        if path == "/" or path == "/index.html":
            self._serve_index_with_seo()
            return

        if path == "/admin" or path == "/admin.html" or path == "/admin.js":
            if not self._require_admin_auth():
                return
            target = "admin.js" if path == "/admin.js" else "admin.html"
            self._serve_file(_resolve_static(target))
            return

        if path.startswith("/uploads/"):
            fname = Path(path[len("/uploads/"):]).name
            self._serve_file(UPLOADS_DIR / fname)
            return

        rel = path.lstrip("/")
        if rel in ALLOWED_ROOT_ASSETS:
            self._serve_file(_resolve_static(rel))
            return

        candidate = (STATIC_DIR / rel).resolve()
        if str(candidate).startswith(str(STATIC_DIR.resolve())) and candidate.is_file():
            self._serve_file(candidate)
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            # Telegram instant Webhook (authenticated via X-Telegram-Bot-Api-Secret-Token)
            if path == "/api/telegram/webhook":
                s = get_settings()
                token = (s.get("bot_token") or "").strip()
                expected_secret = get_webhook_secret(token) if token else ""
                received_secret = (self.headers.get("X-Telegram-Bot-Api-Secret-Token") or "").strip()
                if not token or not expected_secret or received_secret != expected_secret:
                    self._send_json({"ok": False, "error": "Unauthorized webhook"}, 403)
                    return
                update = self._read_json_body()
                channel = (s.get("channel_username") or "CholloRadaar").strip()
                processed = process_bot_update(token, update, channel)
                self._send_json({"ok": True, "processed": processed})
                return

            # Public click tracking: /api/products/<id>/click
            if path.startswith("/api/products/") and path.endswith("/click"):
                parts = path.strip("/").split("/")
                if len(parts) == 4 and parts[2].isdigit():
                    increment_click(int(parts[2]))
                    self._send_json({"ok": True})
                    return

            # All other POST endpoints are admin actions
            if not self._require_admin_auth():
                return

            if path == "/api/products":
                body = self._read_json_body()
                raw_text = (body.get("raw_text") or "").strip()
                if raw_text:
                    product = parse_telegram_post(
                        text=raw_text,
                        extra_urls=[body["url"]] if body.get("url") else None,
                        image_url=body.get("image_url", ""),
                    )
                    if not product:
                        self._send_json({"ok": False, "error": "No se pudo interpretar el texto del chollo."}, 400)
                        return
                else:
                    title = (body.get("title") or "").strip()
                    if not title:
                        self._send_json({"ok": False, "error": "El título es obligatorio."}, 400)
                        return
                    price = float(body["price"]) if body.get("price") not in (None, "") else None
                    old_price = float(body["old_price"]) if body.get("old_price") not in (None, "") else None
                    discount = body.get("discount_percent")
                    if discount in (None, "") and price and old_price and old_price > price:
                        discount = round(((old_price - price) / old_price) * 100)
                    else:
                        discount = int(discount) if discount not in (None, "") else None
                    product = {
                        "title": title,
                        "description": (body.get("description") or "").strip(),
                        "price": price,
                        "old_price": old_price,
                        "discount_percent": discount,
                        "url": (body.get("url") or "").strip(),
                        "image_url": (body.get("image_url") or "").strip(),
                        "category": (body.get("category") or "Otros").strip(),
                        "store": (body.get("store") or "Amazon").strip(),
                        "coupon": (body.get("coupon") or "").strip().upper(),
                        "is_demo": 0,
                        "is_featured": 1 if (discount or 0) >= 40 else 0,
                    }

                pid, created = upsert_product(product)
                self._send_json({"ok": True, "id": pid, "created": created})
                return

            if path == "/api/import/zip":
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > 120 * 1024 * 1024:
                    self._send_json({"ok": False, "error": "El ZIP debe pesar entre 1 byte y 120 MB."}, 400)
                    return
                raw_zip = self.rfile.read(length)
                res = import_telegram_zip_bytes(raw_zip, clear_demos=True)
                self._send_json({"ok": True, **res})
                return

            if path == "/api/import/json":
                body = self._read_json_body()
                clear_demos = bool(body.get("clear_demos", True))
                payload = body.get("data")
                if not isinstance(payload, dict):
                    self._send_json({"ok": False, "error": "Falta el contenido JSON de Telegram."}, 400)
                    return
                res = import_telegram_json_data(payload, source_dir=None, clear_demos=clear_demos)
                self._send_json({"ok": True, **res})
                return

            if path == "/api/import/folder":
                body = self._read_json_body()
                folder_path = (body.get("path") or "").strip().strip('"')
                clear_demos = bool(body.get("clear_demos", True))
                if not folder_path:
                    self._send_json({"ok": False, "error": "Indica la ruta a la carpeta exportada o al archivo result.json."}, 400)
                    return
                res = import_telegram_json_file(folder_path, clear_demos=clear_demos)
                self._send_json({"ok": True, **res})
                return

            if path == "/api/settings":
                body = self._read_json_body()
                if "channel_username" in body:
                    set_setting("channel_username", body["channel_username"].lstrip("@").strip() or "CholloRadaar")
                if "channel_title" in body:
                    set_setting("channel_title", body["channel_title"].strip() or "Chollo Radar")
                if "bot_token" in body and body["bot_token"].strip():
                    token = body["bot_token"].strip()
                    check = test_bot_token(token)
                    if not check.get("ok"):
                        self._send_json({"ok": False, "error": f"Token inválido: {check.get('error')}"}, 400)
                        return
                    set_setting("bot_token", token)
                    set_setting("last_sync_status", f"Bot @{check.get('bot_username')} conectado")
                self._send_json({"ok": True})
                return

            if path == "/api/bot/sync":
                res = sync_bot_once()
                status = 200 if res.get("ok") else 400
                self._send_json(res, status)
                return

            if path == "/api/products/clear-demo":
                removed = clear_demo_products()
                self._send_json({"ok": True, "removed": removed})
                return

            self.send_error(HTTPStatus.NOT_FOUND, "Endpoint not found")
        except Exception as exc:
            self._send_json({"ok": False, "error": str(exc)}, 400)

    def do_DELETE(self) -> None:
        if not self._require_admin_auth():
            return
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/products/"):
            parts = path.strip("/").split("/")
            if len(parts) == 3 and parts[2].isdigit():
                ok = delete_product(int(parts[2]))
                self._send_json({"ok": ok}, 200 if ok else 404)
                return
        self.send_error(HTTPStatus.NOT_FOUND, "Not found")


def main() -> None:
    init_db()
    seed_file = BASE_DIR / "seed_products.json"
    if seed_file.is_file():
        cur = list_products(limit=1)
        if cur["total"] == 0 or cur["demo_count"] == cur["total"]:
            try:
                import_telegram_json_file(str(seed_file), clear_demos=True)
            except Exception:
                pass

    # Use instant Telegram Webhook in HTTPS cloud production; fall back to local polling otherwise
    site_url = (os.environ.get("SITE_URL") or "").strip()
    token = (get_settings().get("bot_token") or "").strip()
    poller = None
    if site_url.startswith("https://") and token:
        try:
            wh_res = setup_telegram_webhook(site_url)
            print("Telegram Webhook:", wh_res)
        except Exception as exc:
            print("Telegram Webhook setup warning:", exc)
    else:
        poller = TelegramBotPoller(interval_seconds=12)
        poller.start()

    # Cloud hosts (Render, Railway, Fly) set PORT and require binding 0.0.0.0
    default_host = "0.0.0.0" if os.environ.get("PORT") else "127.0.0.1"
    host = os.environ.get("HOST", default_host)
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer((host, port), CholloRadarHandler)
    print(f"Chollo Radar activo en http://{host}:{port}")
    print(f"Panel de Telegram e importación en http://{host}:{port}/admin")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if poller:
            poller.stop_event.set()
        server.server_close()


if __name__ == "__main__":
    main()
