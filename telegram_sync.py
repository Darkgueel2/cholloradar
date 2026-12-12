import io
import json
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from db import (
    UPLOADS_DIR,
    clear_demo_products,
    get_settings,
    set_setting,
    upsert_product,
)
from telegram_parser import parse_telegram_post


def _extract_desktop_text_and_urls(msg: dict) -> tuple[str, list[str]]:
    """Extract plain text and any hidden text_link hrefs from Telegram Desktop JSON."""
    text_field = msg.get("text", "")
    parts: list[str] = []
    urls: list[str] = []

    if isinstance(text_field, str):
        parts.append(text_field)
    elif isinstance(text_field, list):
        for item in text_field:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                t = item.get("text", "")
                if t:
                    parts.append(t)
                href = item.get("href")
                if href:
                    urls.append(href)
                elif item.get("type") == "link" and t.startswith("http"):
                    urls.append(t)

    for ent in msg.get("text_entities") or []:
        if isinstance(ent, dict):
            href = ent.get("href")
            if href:
                urls.append(href)
            elif ent.get("type") == "link" and str(ent.get("text", "")).startswith("http"):
                urls.append(ent["text"])

    return "".join(parts), list(dict.fromkeys(urls))


def import_telegram_json_data(
    data: dict,
    source_dir: Optional[Path] = None,
    clear_demos: bool = True,
) -> dict:
    """Import messages from a parsed Telegram Desktop result.json object."""
    messages = data.get("messages")
    if not isinstance(messages, list):
        raise ValueError("El archivo JSON no tiene el formato de exportación de Telegram Desktop (falta 'messages').")

    imported = 0
    updated = 0
    skipped = 0

    for msg in messages:
        if not isinstance(msg, dict) or msg.get("type") != "message":
            skipped += 1
            continue

        text, extra_urls = _extract_desktop_text_and_urls(msg)
        msg_id = msg.get("id")
        posted_at = msg.get("date") or datetime.now(timezone.utc).isoformat()

        image_url = (msg.get("image_url") or "").strip()
        photo_rel = msg.get("photo")
        if not image_url and isinstance(photo_rel, str) and photo_rel and source_dir:
            src_photo = (source_dir / photo_rel).resolve()
            if src_photo.is_file():
                ext = src_photo.suffix.lower() or ".jpg"
                dest_name = f"tg_export_{msg_id}_{src_photo.stem[:24]}{ext}"
                dest_path = UPLOADS_DIR / dest_name
                if not dest_path.exists():
                    shutil.copy2(src_photo, dest_path)
                image_url = f"/uploads/{dest_name}"

        parsed = parse_telegram_post(
            text=text,
            extra_urls=extra_urls,
            message_id=msg_id,
            posted_at=posted_at,
            image_url=image_url,
        )
        if not parsed:
            skipped += 1
            continue

        _, created = upsert_product(parsed)
        if created:
            imported += 1
        else:
            updated += 1

    removed_demos = 0
    if clear_demos and (imported > 0 or updated > 0):
        removed_demos = clear_demo_products()

    set_setting("last_sync_at", datetime.now(timezone.utc).isoformat())
    set_setting(
        "last_sync_status",
        f"Importación JSON: {imported} nuevos, {updated} actualizados",
    )

    return {
        "imported": imported,
        "updated": updated,
        "skipped": skipped,
        "removed_demos": removed_demos,
        "total_messages": len(messages),
    }


def import_telegram_json_file(file_path: str, clear_demos: bool = True) -> dict:
    p = Path(file_path).expanduser().resolve()
    if p.is_dir():
        p = p / "result.json"
    if not p.is_file():
        raise FileNotFoundError(f"No se encontró el archivo: {p}")
    with p.open("r", encoding="utf-8") as f:
        data = json.load(f)
    return import_telegram_json_data(data, source_dir=p.parent, clear_demos=clear_demos)


def import_telegram_zip_bytes(zip_bytes: bytes, clear_demos: bool = True) -> dict:
    """Extract a Telegram Desktop export ZIP (result.json + photos/) and import everything."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            zf.extractall(tmp_path)
        candidates = list(tmp_path.rglob("result.json"))
        if not candidates:
            raise ValueError("El archivo ZIP no contiene result.json.")
        return import_telegram_json_file(str(candidates[0]), clear_demos=clear_demos)


def _tg_api_call(token: str, method: str, params: Optional[dict] = None, timeout: int = 20) -> dict:
    url = f"https://api.telegram.org/bot{token}/{method}"
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "CholloRadarBotSync/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def test_bot_token(token: str) -> dict:
    token = token.strip()
    if not token:
        return {"ok": False, "error": "Token vacío"}
    try:
        res = _tg_api_call(token, "getMe", timeout=10)
        if res.get("ok"):
            bot = res["result"]
            return {
                "ok": True,
                "bot_name": bot.get("first_name", ""),
                "bot_username": bot.get("username", ""),
            }
        return {"ok": False, "error": res.get("description", "Token inválido")}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _download_bot_photo(token: str, file_id: str, msg_id: int) -> str:
    try:
        info = _tg_api_call(token, "getFile", {"file_id": file_id}, timeout=15)
        if not info.get("ok"):
            return ""
        file_path = info["result"].get("file_path", "")
        if not file_path:
            return ""
        ext = Path(file_path).suffix.lower() or ".jpg"
        dest_name = f"tg_bot_{msg_id}{ext}"
        dest_path = UPLOADS_DIR / dest_name
        file_url = f"https://api.telegram.org/file/bot{token}/{file_path}"
        req = urllib.request.Request(file_url, headers={"User-Agent": "CholloRadarBotSync/1.0"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            dest_path.write_bytes(resp.read())
        return f"/uploads/{dest_name}"
    except Exception:
        return ""


def _extract_bot_post_urls(post: dict) -> list[str]:
    urls: list[str] = []
    for key in ("entities", "caption_entities"):
        for ent in post.get(key) or []:
            if ent.get("type") == "text_link" and ent.get("url"):
                urls.append(ent["url"])
    markup = post.get("reply_markup") or {}
    for row in markup.get("inline_keyboard") or []:
        for btn in row:
            if isinstance(btn, dict) and btn.get("url"):
                urls.append(btn["url"])
    return list(dict.fromkeys(urls))


def get_webhook_secret(token: str) -> str:
    import hashlib
    return hashlib.sha256(f"cholloradar-wh:{token}".encode("utf-8")).hexdigest()[:32]


def setup_telegram_webhook(site_url: str) -> dict:
    """Register Telegram Webhook so every new post in @CholloRadaar wakes Render and syncs instantly."""
    settings = get_settings()
    token = (settings.get("bot_token") or "").strip()
    if not token or not site_url.startswith("https://"):
        return {"ok": False, "error": "Requires HTTPS SITE_URL and TELEGRAM_BOT_TOKEN"}
    webhook_url = f"{site_url.rstrip('/')}/api/telegram/webhook"
    secret = get_webhook_secret(token)
    params = {
        "url": webhook_url,
        "secret_token": secret,
        "allowed_updates": json.dumps(["channel_post", "edited_channel_post"]),
    }
    res = _tg_api_call(token, "setWebhook", params, timeout=15)
    if res.get("ok"):
        set_setting("last_sync_status", "Webhook en vivo activo · Sincronización instantánea con @CholloRadaar")
    return res


def fetch_telegram_photo_bytes(file_id: str) -> tuple[bytes, str]:
    """Fetch a Telegram photo by file_id (with local disk cache) so photos survive restarts."""
    safe_key = "".join(c for c in file_id if c.isalnum() or c in "-_")[:80]
    cache_path = UPLOADS_DIR / f"tgcache_{safe_key}.jpg"
    if cache_path.is_file():
        return cache_path.read_bytes(), "image/jpeg"

    settings = get_settings()
    token = (settings.get("bot_token") or "").strip()
    if not token:
        raise FileNotFoundError("Bot token not configured")
    info = _tg_api_call(token, "getFile", {"file_id": file_id}, timeout=15)
    if not info.get("ok"):
        raise FileNotFoundError("Telegram getFile failed")
    file_path = info["result"].get("file_path", "")
    if not file_path:
        raise FileNotFoundError("Empty Telegram file_path")
    file_url = f"https://api.telegram.org/file/bot{token}/{file_path}"
    req = urllib.request.Request(file_url, headers={"User-Agent": "CholloRadarBotSync/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = resp.read()
        ctype = resp.headers.get("Content-Type", "image/jpeg")
    try:
        cache_path.write_bytes(data)
    except Exception:
        pass
    return data, ctype


def process_bot_update(token: str, update: dict, target_channel: str) -> bool:
    post = update.get("channel_post") or update.get("edited_channel_post")
    if not post:
        return False

    chat = post.get("chat") or {}
    chat_username = (chat.get("username") or "").lower()
    expected = target_channel.lstrip("@").strip().lower()
    if expected and chat_username and chat_username != expected:
        return False

    msg_id = post.get("message_id")
    text = post.get("text") or post.get("caption") or ""
    extra_urls = _extract_bot_post_urls(post)

    ts = post.get("date")
    posted_at = (
        datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
        if isinstance(ts, (int, float))
        else datetime.now(timezone.utc).isoformat()
    )

    image_url = ""
    photos = post.get("photo")
    if isinstance(photos, list) and photos:
        best_photo = photos[-1]
        if best_photo.get("file_id"):
            image_url = f"/api/tg-photo/{urllib.parse.quote(best_photo['file_id'], safe='')}"
    elif isinstance(post.get("document"), dict) and str(post["document"].get("mime_type", "")).startswith("image/"):
        fid = post["document"].get("file_id")
        if fid:
            image_url = f"/api/tg-photo/{urllib.parse.quote(fid, safe='')}"
    elif isinstance(post.get("video"), dict) and isinstance(post["video"].get("thumbnail"), dict):
        fid = post["video"]["thumbnail"].get("file_id")
        if fid:
            image_url = f"/api/tg-photo/{urllib.parse.quote(fid, safe='')}"

    parsed = parse_telegram_post(
        text=text,
        extra_urls=extra_urls,
        message_id=msg_id,
        posted_at=posted_at,
        image_url=image_url,
    )
    if not parsed:
        return False

    # Fallback: if no Telegram photo was attached, try Amazon's public ASIN image CDN
    if not parsed.get("image_url") and parsed.get("url"):
        import re as _re
        m_asin = _re.search(r"/dp/([A-Z0-9]{10})", parsed["url"], _re.I)
        if m_asin:
            cdn_url = f"https://images-na.ssl-images-amazon.com/images/P/{m_asin.group(1).upper()}.01.LZZZZZZZ.jpg"
            try:
                hreq = urllib.request.Request(cdn_url, method="HEAD", headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(hreq, timeout=5) as hr:
                    if int(hr.headers.get("Content-Length", "0")) > 1000 and "jpeg" in hr.headers.get("Content-Type", "").lower():
                        parsed["image_url"] = cdn_url
            except Exception:
                pass

    upsert_product(parsed)
    clear_demo_products()
    set_setting("last_sync_at", datetime.now(timezone.utc).isoformat())
    set_setting("last_sync_status", f"Último chollo recibido en vivo (#{msg_id})")
    return True


def sync_bot_once() -> dict:
    """Poll Telegram Bot API once for any pending channel_post updates."""
    settings = get_settings()
    token = (settings.get("bot_token") or "").strip()
    channel = (settings.get("channel_username") or "CholloRadaar").strip()
    if not token:
        return {"ok": False, "error": "No hay Bot Token configurado."}

    last_id = int(settings.get("last_update_id") or 0)
    params = {
        "offset": last_id + 1,
        "limit": 100,
        "timeout": 0,
        "allowed_updates": json.dumps(["channel_post", "edited_channel_post"]),
    }
    res = _tg_api_call(token, "getUpdates", params, timeout=15)
    if not res.get("ok"):
        err = res.get("description", "Error consultando Telegram Bot API")
        set_setting("last_sync_status", f"Error: {err}")
        return {"ok": False, "error": err}

    updates = res.get("result") or []
    processed = 0
    max_id = last_id
    for upd in updates:
        uid = upd.get("update_id", 0)
        if uid > max_id:
            max_id = uid
        if process_bot_update(token, upd, channel):
            processed += 1

    if max_id > last_id:
        set_setting("last_update_id", str(max_id))

    now = datetime.now(timezone.utc).isoformat()
    set_setting("last_sync_at", now)
    set_setting("last_sync_status", f"Bot activo · {processed} chollos nuevos en última comprobación")
    return {"ok": True, "processed": processed, "updates_seen": len(updates)}


class TelegramBotPoller(threading.Thread):
    def __init__(self, interval_seconds: int = 12):
        super().__init__(daemon=True)
        self.interval = interval_seconds
        self.stop_event = threading.Event()

    def run(self) -> None:
        while not self.stop_event.is_set():
            try:
                settings = get_settings()
                token = (settings.get("bot_token") or "").strip()
                if token:
                    sync_bot_once()
            except Exception as exc:
                set_setting("last_sync_status", f"Esperando conexión con Telegram: {exc}")
            self.stop_event.wait(self.interval)


if __name__ == "__main__":
    import sys
    from db import init_db

    init_db()
    if len(sys.argv) < 2:
        print("Uso: python telegram_sync.py <ruta_a_result.json_o_carpeta_exportada>")
        sys.exit(1)
    result = import_telegram_json_file(sys.argv[1], clear_demos=True)
    print(json.dumps(result, ensure_ascii=False, indent=2))
