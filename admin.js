const importStatus = document.getElementById("importStatus");
const botStatus = document.getElementById("botStatus");
const addRawStatus = document.getElementById("addRawStatus");
const dropzone = document.getElementById("dropzone");
const jsonFileInput = document.getElementById("jsonFileInput");

function setBox(el, msg, isOk) {
  el.textContent = msg;
  el.className = `status-box ${isOk ? "ok" : "err"}`;
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

async function loadAdminSettings() {
  const res = await fetch("/api/settings");
  const s = await res.json();
  document.getElementById("channelUsername").value = s.channel_username || "CholloRadaar";
  const hint = document.getElementById("botCurrentHint");
  if (s.bot_configured) {
    hint.textContent = `Token activo: ${s.bot_token_masked} · Estado: ${s.last_sync_status || "Conectado"}`;
    hint.style.color = "var(--save-green)";
  } else {
    hint.textContent = "Aún no hay ningún Bot Token configurado.";
  }
}

async function loadAdminProducts() {
  const res = await fetch("/api/products?limit=250");
  const data = await res.json();
  document.getElementById("adminTotal").textContent = data.total ?? 0;

  const tbody = document.getElementById("adminProductsBody");
  if (!data.items || !data.items.length) {
    tbody.innerHTML = `<tr><td colspan="6" style="color:var(--ink-muted);text-align:center;padding:24px;">No hay productos todavía.</td></tr>`;
    return;
  }

  tbody.innerHTML = data.items
    .map(
      (p) => `
      <tr>
        <td>
          <strong>${escapeHtml(p.title)}</strong>
          ${p.is_demo ? `<span style="font-size:11px;background:#F3F4F6;padding:2px 6px;border-radius:5px;margin-left:6px;">DEMO</span>` : ""}
        </td>
        <td>${p.price != null ? `${Number(p.price).toFixed(2).replace(".", ",")} €` : "—"}</td>
        <td>${p.discount_percent ? `-${p.discount_percent}%` : "—"}</td>
        <td>${escapeHtml(p.category)}</td>
        <td>${p.clicks || 0}</td>
        <td style="text-align:right;">
          <button class="btn-danger" data-del="${p.id}">Eliminar</button>
        </td>
      </tr>
    `
    )
    .join("");

  tbody.querySelectorAll("[data-del]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await fetch(`/api/products/${btn.dataset.del}`, { method: "DELETE" });
      loadAdminProducts();
    });
  });
}

async function uploadJsonFile(file) {
  setBox(importStatus, "Subiendo e importando chollos (y fotos si es ZIP)...", true);
  try {
    let res;
    if (file.name.toLowerCase().endsWith(".zip")) {
      res = await fetch("/api/import/zip", {
        method: "POST",
        headers: { "Content-Type": "application/zip" },
        body: file,
      });
    } else {
      const text = await file.text();
      const parsed = JSON.parse(text);
      const clearDemos = document.getElementById("clearDemosCheck").checked;
      res = await fetch("/api/import/json", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ data: parsed, clear_demos: clearDemos }),
      });
    }
    const out = await res.json();
    if (!res.ok || !out.ok) throw new Error(out.error || "Error importando el archivo");
    setBox(
      importStatus,
      `¡Listo! Importados ${out.imported} productos nuevos (${out.updated} actualizados, ${out.skipped} mensajes omitidos).`,
      true
    );
    loadAdminProducts();
  } catch (err) {
    setBox(importStatus, `Error: ${err.message}`, false);
  }
}

dropzone.addEventListener("click", () => jsonFileInput.click());
dropzone.addEventListener("dragover", (e) => {
  e.preventDefault();
  dropzone.classList.add("dragover");
});
dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
dropzone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropzone.classList.remove("dragover");
  if (e.dataTransfer.files[0]) uploadJsonFile(e.dataTransfer.files[0]);
});
jsonFileInput.addEventListener("change", () => {
  if (jsonFileInput.files[0]) uploadJsonFile(jsonFileInput.files[0]);
});

document.getElementById("importFolderBtn").addEventListener("click", async () => {
  const path = document.getElementById("folderPath").value.trim();
  if (!path) {
    setBox(importStatus, "Pega primero la ruta de la carpeta exportada de Telegram.", false);
    return;
  }
  setBox(importStatus, "Importando JSON y copiando fotos locales...", true);
  try {
    const clearDemos = document.getElementById("clearDemosCheck").checked;
    const res = await fetch("/api/import/folder", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path, clear_demos: clearDemos }),
    });
    const out = await res.json();
    if (!res.ok || !out.ok) throw new Error(out.error || "Error importando carpeta");
    setBox(
      importStatus,
      `¡Importación completa! ${out.imported} productos nuevos, ${out.updated} actualizados (fotos copiadas automáticamente).`,
      true
    );
    loadAdminProducts();
  } catch (err) {
    setBox(importStatus, `Error: ${err.message}`, false);
  }
});

document.getElementById("saveBotBtn").addEventListener("click", async () => {
  const channel_username = document.getElementById("channelUsername").value.trim();
  const bot_token = document.getElementById("botToken").value.trim();
  setBox(botStatus, "Verificando conexión con Telegram...", true);
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ channel_username, bot_token }),
    });
    const out = await res.json();
    if (!res.ok || !out.ok) throw new Error(out.error || "No se pudo guardar");
    document.getElementById("botToken").value = "";
    setBox(botStatus, "Bot conectado correctamente. Ya está escuchando nuevos chollos en segundo plano.", true);
    loadAdminSettings();
  } catch (err) {
    setBox(botStatus, err.message, false);
  }
});

document.getElementById("syncNowBtn").addEventListener("click", async () => {
  setBox(botStatus, "Buscando mensajes nuevos en el canal...", true);
  try {
    const res = await fetch("/api/bot/sync", { method: "POST" });
    const out = await res.json();
    if (!res.ok || !out.ok) throw new Error(out.error || "Error al sincronizar");
    setBox(botStatus, `Sincronización completada: ${out.processed} chollos nuevos procesados.`, true);
    loadAdminSettings();
    loadAdminProducts();
  } catch (err) {
    setBox(botStatus, err.message, false);
  }
});

document.getElementById("addRawBtn").addEventListener("click", async () => {
  const raw_text = document.getElementById("rawDealText").value.trim();
  const image_url = document.getElementById("rawDealImg").value.trim();
  if (!raw_text) {
    setBox(addRawStatus, "Pega el texto del chollo primero.", false);
    return;
  }
  try {
    const res = await fetch("/api/products", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ raw_text, image_url }),
    });
    const out = await res.json();
    if (!res.ok || !out.ok) throw new Error(out.error || "Error publicando");
    document.getElementById("rawDealText").value = "";
    document.getElementById("rawDealImg").value = "";
    setBox(addRawStatus, "Chollo publicado en la web.", true);
    loadAdminProducts();
  } catch (err) {
    setBox(addRawStatus, err.message, false);
  }
});

document.getElementById("clearDemoBtn").addEventListener("click", async () => {
  await fetch("/api/products/clear-demo", { method: "POST" });
  loadAdminProducts();
});

loadAdminSettings();
loadAdminProducts();
