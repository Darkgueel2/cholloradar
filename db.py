import os
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", str(BASE_DIR / "data")))
UPLOADS_DIR = BASE_DIR / "static" / "uploads"
DB_PATH = DATA_DIR / "cholloradar.db"

DATA_DIR.mkdir(parents=True, exist_ok=True)
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_message_id INTEGER UNIQUE,
                title TEXT NOT NULL,
                description TEXT DEFAULT '',
                price REAL,
                old_price REAL,
                discount_percent INTEGER,
                currency TEXT DEFAULT '€',
                url TEXT DEFAULT '',
                image_url TEXT DEFAULT '',
                category TEXT DEFAULT 'Otros',
                store TEXT DEFAULT 'Amazon',
                coupon TEXT DEFAULT '',
                is_demo INTEGER DEFAULT 0,
                is_featured INTEGER DEFAULT 0,
                clicks INTEGER DEFAULT 0,
                posted_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT DEFAULT ''
            )
            """
        )
        defaults = {
            "channel_username": "CholloRadaar",
            "channel_title": "Chollo Radar",
            "bot_token": os.environ.get("TELEGRAM_BOT_TOKEN", ""),
            "last_update_id": "0",
            "last_sync_at": "",
            "last_sync_status": "Sin configurar",
            "affiliate_disclaimer": (
                "En calidad de Afiliado de Amazon, obtengo ingresos por las "
                "compras adscritas que cumplen los requisitos aplicables."
            ),
        }
        for k, v in defaults.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (k, v),
            )
        conn.commit()

    seed_demo_if_empty()


def get_settings() -> dict:
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    return {r["key"]: r["value"] for r in rows}


def set_setting(key: str, value: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )
        conn.commit()


def upsert_product(product: dict) -> tuple[int, bool]:
    """Insert or update a product. Returns (product_id, created_bool)."""
    now = datetime.utcnow().isoformat()
    posted_at = product.get("posted_at") or now
    tg_id = product.get("telegram_message_id")

    with get_conn() as conn:
        if tg_id is not None:
            existing = conn.execute(
                "SELECT id FROM products WHERE telegram_message_id = ?",
                (tg_id,),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE products
                    SET title = ?, description = ?, price = ?, old_price = ?,
                        discount_percent = ?, currency = ?, url = ?,
                        image_url = CASE WHEN ? != '' THEN ? ELSE image_url END,
                        category = ?, store = ?, coupon = ?, posted_at = ?
                    WHERE id = ?
                    """,
                    (
                        product["title"],
                        product.get("description", ""),
                        product.get("price"),
                        product.get("old_price"),
                        product.get("discount_percent"),
                        product.get("currency", "€"),
                        product.get("url", ""),
                        product.get("image_url", ""),
                        product.get("image_url", ""),
                        product.get("category", "Otros"),
                        product.get("store", "Amazon"),
                        product.get("coupon", ""),
                        posted_at,
                        existing["id"],
                    ),
                )
                conn.commit()
                return existing["id"], False

        cur = conn.execute(
            """
            INSERT INTO products (
                telegram_message_id, title, description, price, old_price,
                discount_percent, currency, url, image_url, category,
                store, coupon, is_demo, is_featured, clicks, posted_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                tg_id,
                product["title"],
                product.get("description", ""),
                product.get("price"),
                product.get("old_price"),
                product.get("discount_percent"),
                product.get("currency", "€"),
                product.get("url", ""),
                product.get("image_url", ""),
                product.get("category", "Otros"),
                product.get("store", "Amazon"),
                product.get("coupon", ""),
                int(product.get("is_demo", 0)),
                int(product.get("is_featured", 0)),
                int(product.get("clicks", 0)),
                posted_at,
                now,
            ),
        )
        conn.commit()
        return cur.lastrowid, True


def list_products(
    search: str = "",
    category: str = "",
    sort: str = "recent",
    limit: int = 120,
    offset: int = 0,
) -> dict:
    clauses = []
    params = []

    if search:
        like = f"%{search.strip()}%"
        clauses.append("(title LIKE ? OR description LIKE ? OR store LIKE ? OR category LIKE ?)")
        params.extend([like, like, like, like])

    if category and category != "Todos":
        clauses.append("category = ?")
        params.append(category)

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    order_map = {
        "recent": "posted_at DESC, id DESC",
        "discount": "COALESCE(discount_percent, 0) DESC, posted_at DESC",
        "price_asc": "CASE WHEN price IS NULL THEN 1 ELSE 0 END, price ASC",
        "popular": "clicks DESC, posted_at DESC",
    }
    order_by = order_map.get(sort, order_map["recent"])

    with get_conn() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM products {where}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM products {where} ORDER BY {order_by} LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
        cat_rows = conn.execute(
            "SELECT category, COUNT(*) as cnt FROM products GROUP BY category ORDER BY cnt DESC"
        ).fetchall()
        demo_count = conn.execute("SELECT COUNT(*) FROM products WHERE is_demo = 1").fetchone()[0]

    return {
        "total": total,
        "demo_count": demo_count,
        "categories": [{"name": r["category"], "count": r["cnt"]} for r in cat_rows],
        "items": [dict(r) for r in rows],
    }


def get_product(product_id: int) -> dict | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
    return dict(row) if row else None


def list_related_products(category: str, exclude_id: int, limit: int = 4) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM products
            WHERE id != ?
            ORDER BY
                CASE WHEN category = ? THEN 0 ELSE 1 END,
                CASE WHEN image_url != '' THEN 0 ELSE 1 END,
                posted_at DESC
            LIMIT ?
            """,
            (exclude_id, category or "", limit),
        ).fetchall()
    return [dict(r) for r in rows]


def increment_click(product_id: int) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE products SET clicks = clicks + 1 WHERE id = ?", (product_id,))
        conn.commit()


def delete_product(product_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM products WHERE id = ?", (product_id,))
        conn.commit()
        return cur.rowcount > 0


def clear_demo_products() -> int:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM products WHERE is_demo = 1")
        conn.commit()
        return cur.rowcount


def seed_demo_if_empty() -> None:
    with get_conn() as conn:
        count = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
    if count > 0:
        return

    now = datetime.utcnow()
    demos = [
        {
            "title": "Auriculares Inalámbricos Cancelación de Ruido ANC + 40h Batería",
            "description": "Chollo en mínimo histórico en Amazon. Cancelación activa de ruido híbrida, Bluetooth 5.3 y carga rápida USB-C.",
            "price": 29.99,
            "old_price": 69.99,
            "discount_percent": 57,
            "url": "https://t.me/CholloRadaar",
            "image_url": "",
            "category": "Tecnología",
            "store": "Amazon",
            "coupon": "RADAR10",
            "is_demo": 1,
            "is_featured": 1,
            "posted_at": (now - timedelta(minutes=25)).isoformat(),
        },
        {
            "title": "Freidora de Aire Sin Aceite 5.5L Digital 1700W — Acero Inoxidable",
            "description": "8 programas preestablecidos, cesta antiadherente apta para lavavajillas y envío rápido Prime.",
            "price": 49.90,
            "old_price": 99.99,
            "discount_percent": 50,
            "url": "https://t.me/CholloRadaar",
            "image_url": "",
            "category": "Hogar",
            "store": "Amazon",
            "coupon": "",
            "is_demo": 1,
            "is_featured": 1,
            "posted_at": (now - timedelta(hours=2)).isoformat(),
        },
        {
            "title": "Batería Externa Power Bank 20.000mAh Carga Rápida PD 65W",
            "description": "Ideal para portátil, móvil y Nintendo Switch. Pantalla LED de porcentaje real y 3 puertos simultáneos.",
            "price": 24.99,
            "old_price": 45.99,
            "discount_percent": 46,
            "url": "https://t.me/CholloRadaar",
            "image_url": "",
            "category": "Tecnología",
            "store": "Amazon",
            "coupon": "",
            "is_demo": 1,
            "is_featured": 0,
            "posted_at": (now - timedelta(hours=5)).isoformat(),
        },
        {
            "title": "Ratón Gaming Ultraligero 26.000 DPI Inalámbrico Sensor Óptico",
            "description": "Solo 58 gramos, switches ópticos de baja latencia y hasta 70 horas de autonomía.",
            "price": 34.99,
            "old_price": 64.99,
            "discount_percent": 46,
            "url": "https://t.me/CholloRadaar",
            "image_url": "",
            "category": "Gaming",
            "store": "Amazon",
            "coupon": "",
            "is_demo": 1,
            "is_featured": 0,
            "posted_at": (now - timedelta(hours=9)).isoformat(),
        },
        {
            "title": "Zapatillas Running Transpirables Amortiguación Reactiva",
            "description": "Varias tallas disponibles con bajada brusca de precio. Suela de alto agarre y tejido ligero.",
            "price": 39.95,
            "old_price": 79.95,
            "discount_percent": 50,
            "url": "https://t.me/CholloRadaar",
            "image_url": "",
            "category": "Deporte",
            "store": "Amazon",
            "coupon": "",
            "is_demo": 1,
            "is_featured": 0,
            "posted_at": (now - timedelta(hours=14)).isoformat(),
        },
        {
            "title": "Lámpara de Escritorio LED Minimalista con Carga Inalámbrica",
            "description": "Control táctil con 5 temperaturas de color, brazo plegable de aluminio y modo lectura sin parpadeos.",
            "price": 18.99,
            "old_price": 34.99,
            "discount_percent": 46,
            "url": "https://t.me/CholloRadaar",
            "image_url": "",
            "category": "Hogar",
            "store": "Amazon",
            "coupon": "LUZ15",
            "is_demo": 1,
            "is_featured": 0,
            "posted_at": (now - timedelta(days=1)).isoformat(),
        },
    ]
    for item in demos:
        upsert_product(item)
