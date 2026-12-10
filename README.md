# Chollo Radar — Web conectada a `@CholloRadaar`

Web minimalista de ofertas y chollos diseñada con colores de alta conversión (naranja coral en botones de compra, rojo carmesí en descuentos y verde esmeralda en ahorro), conectada a tu canal de Telegram **@CholloRadaar**.

## Arranque rápido (Windows)

Haz doble clic en `start.bat` o ejecuta en PowerShell:

```powershell
cd C:\Users\migue\.gemini\antigravity\scratch\cholloradar
python server.py
```

- **Tienda web:** `http://127.0.0.1:8080`
- **Panel de Telegram e importación:** `http://127.0.0.1:8080/admin`

*(No necesita instalar librerías externas: funciona 100% con Python 3 estándar y SQLite.)*

---

## 1. Subir todos los productos que ya tienes en `@CholloRadaar`

1. Abre **Telegram Desktop** en tu PC y entra en tu canal **Chollo Radar (`@CholloRadaar`)**.
2. Pulsa el menú **⋮** (arriba a la derecha) → **Exportar historial del chat**.
3. Marca **Fotos** (si quieres importar las imágenes de cada producto) y en **Formato** elige **JSON legible por máquina**.
4. Abre `http://127.0.0.1:8080/admin` y:
   - Pega la **ruta de la carpeta exportada** en *"Importar desde carpeta local"* (recomendado: copia también las fotos automáticamente), **o**
   - Arrastra el archivo `result.json` directamente al recuadro.
   - También puedes importarlo desde terminal:
     ```powershell
     python telegram_sync.py "C:\ruta\a\ChatExport_2026"
     ```

Al importar tus productos reales, los chollos de demostración se eliminan automáticamente.

---

## 2. Sincronización automática con Bot de Telegram

1. Abre `@BotFather` en Telegram y envía `/newbot`.
2. Ponle un nombre (ej. `CholloRadar Web Bot`) y copia el **Bot Token**.
3. Entra en los ajustes de `@CholloRadaar` → **Administradores** → **Añadir administrador** y añade tu bot.
4. En `http://127.0.0.1:8080/admin`, pega el token en **Bot de Telegram** y pulsa **Guardar y conectar Bot**.

Desde ese momento, cada oferta nueva que publiques en `@CholloRadaar` se analizará automáticamente (título, precio actual, precio anterior, % de descuento, cupón, tienda, categoría y foto) y aparecerá en la web en segundos.
