const state = {
  search: "",
  category: "Todos",
  sort: "recent",
  items: [],
  channelUsername: "CholloRadaar",
};

const gridEl = document.getElementById("productGrid");
const categoryBarEl = document.getElementById("categoryBar");
const searchInputEl = document.getElementById("searchInput");
const sortSelectEl = document.getElementById("sortSelect");
const statTotalEl = document.getElementById("statTotal");
const statMaxDiscountEl = document.getElementById("statMaxDiscount");
const demoNoticeEl = document.getElementById("demoNotice");
const syncBadgeTextEl = document.getElementById("syncBadgeText");
const modalBackdropEl = document.getElementById("detailModal");
const modalContentEl = document.getElementById("modalContent");
const toastEl = document.getElementById("toast");

function showToast(msg) {
  toastEl.textContent = msg;
  toastEl.classList.add("show");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => toastEl.classList.remove("show"), 2400);
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatPrice(val, currency = "€") {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "";
  return `${Number(val).toFixed(2).replace(".", ",")} ${currency}`;
}

function timeAgo(iso) {
  if (!iso) return "";
  const diffSec = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
  if (diffSec < 60) return "Ahora mismo";
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `Hace ${mins} min`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `Hace ${hrs} h`;
  const days = Math.floor(hrs / 24);
  return days === 1 ? "Hace 1 día" : `Hace ${days} días`;
}

async function loadSettings() {
  try {
    const res = await fetch("/api/settings");
    const s = await res.json();
    state.channelUsername = s.channel_username || "CholloRadaar";
    const tgUrl = `https://t.me/${state.channelUsername}`;
    document.getElementById("tgJoinBtn").href = tgUrl;
    const footerLink = document.getElementById("footerTgLink");
    footerLink.href = tgUrl;
    footerLink.textContent = `@${state.channelUsername}`;
    if (s.affiliate_disclaimer) {
      document.getElementById("affiliateDisclaimer").textContent = s.affiliate_disclaimer;
    }
    syncBadgeTextEl.textContent = s.bot_configured
      ? `Sincronizado en vivo con @${state.channelUsername}`
      : `Conectado a @${state.channelUsername}`;
  } catch (_) {}
}

async function loadProducts() {
  const params = new URLSearchParams();
  if (state.search) params.set("q", state.search);
  if (state.category && state.category !== "Todos") params.set("category", state.category);
  params.set("sort", state.sort);

  const res = await fetch(`/api/products?${params.toString()}`);
  const data = await res.json();
  state.items = data.items || [];

  demoNoticeEl.style.display = data.demo_count > 0 ? "flex" : "none";
  statTotalEl.textContent = data.total ?? state.items.length;

  const maxDisc = state.items.reduce((acc, it) => Math.max(acc, Number(it.discount_percent || 0)), 0);
  statMaxDiscountEl.textContent = maxDisc > 0 ? `-${maxDisc}%` : "Top";

  renderCategories(data.categories || []);
  renderGrid();
}

function renderCategories(categories) {
  const names = ["Todos", ...categories.map((c) => c.name)];
  categoryBarEl.innerHTML = names
    .map(
      (cat) => `
      <button class="cat-pill ${cat === state.category ? "active" : ""}" data-cat="${escapeHtml(cat)}">
        ${escapeHtml(cat)}
      </button>
    `
    )
    .join("");

  categoryBarEl.querySelectorAll(".cat-pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.category = btn.dataset.cat;
      loadProducts();
    });
  });
}

function getDealUrl(item) {
  if (item.url && item.url.startsWith("http")) return item.url;
  if (item.telegram_message_id) {
    return `https://t.me/${state.channelUsername}/${item.telegram_message_id}`;
  }
  return `https://t.me/${state.channelUsername}`;
}

function renderGrid() {
  if (!state.items.length) {
    gridEl.innerHTML = `
      <div class="empty-state">
        <h3>No encontramos chollos con ese filtro</h3>
        <p>Prueba otra búsqueda o importa tus ofertas desde el panel de Telegram.</p>
      </div>
    `;
    return;
  }

  gridEl.innerHTML = state.items
    .map((item) => {
      const hasDiscount = item.discount_percent && item.discount_percent >= 5;
      const savings =
        item.price && item.old_price && item.old_price > item.price
          ? Math.round(item.old_price - item.price)
          : 0;
      const dealUrl = getDealUrl(item);

      const mediaHtml = item.image_url
        ? `<img src="${escapeHtml(item.image_url)}" alt="${escapeHtml(item.title)}" loading="lazy">`
        : `<div class="card-placeholder">
             <svg width="36" height="36" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" style="opacity:0.45"><rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m21 15-5-5L5 21"/></svg>
             <span class="ph-cat">${escapeHtml(item.category || "Oferta")}</span>
           </div>`;

      const discountPillHtml = hasDiscount
        ? `<span class="badge-discount-inline">-${item.discount_percent}%</span>`
        : "";

      const priceHtml = item.price
        ? `<div class="price-block">
             <span class="price-now">${formatPrice(item.price, item.currency)}</span>
             ${item.old_price ? `<span class="price-old">${formatPrice(item.old_price, item.currency)}</span>` : ""}
             ${discountPillHtml}
             ${savings >= 2 ? `<span class="save-tag">Ahorras ${savings} ${escapeHtml(item.currency || "€")}</span>` : ""}
           </div>`
        : `<div class="price-block">${discountPillHtml}<span class="save-tag">Precio rebajado en tienda</span></div>`;

      const couponHtml = item.coupon
        ? `<button class="coupon-btn" data-coupon="${escapeHtml(item.coupon)}" type="button">
             <span>Cupón: <strong>${escapeHtml(item.coupon)}</strong></span>
             <span>Copiar</span>
           </button>`
        : "";

      return `
        <article class="card" data-id="${item.id}">
          <div class="card-media" data-open="${item.id}">
            ${mediaHtml}
            ${item.is_featured ? `<div class="badge-row"><span></span><span class="badge-hot">🔥 TOP</span></div>` : ""}
          </div>
          <div class="card-body">
            <div class="card-meta">
              <span class="store-tag">${escapeHtml(item.store || "Amazon")}</span>
              <span>${timeAgo(item.posted_at)}</span>
            </div>
            <h2 class="card-title" data-open="${item.id}">${escapeHtml(item.title)}</h2>
            ${priceHtml}
            ${couponHtml}
            <a class="btn-buy" href="${escapeHtml(dealUrl)}" target="_blank" rel="noopener sponsored" data-buy="${item.id}">
              <span>Ir al chollo</span>
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M5 12h14"/><path d="m12 5 7 7-7 7"/></svg>
            </a>
          </div>
        </article>
      `;
    })
    .join("");

  gridEl.querySelectorAll("[data-open]").forEach((el) => {
    el.addEventListener("click", () => openModal(Number(el.dataset.open)));
  });

  gridEl.querySelectorAll("[data-buy]").forEach((el) => {
    el.addEventListener("click", () => {
      fetch(`/api/products/${el.dataset.buy}/click`, { method: "POST" }).catch(() => {});
    });
  });

  gridEl.querySelectorAll(".coupon-btn").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const code = btn.dataset.coupon;
      navigator.clipboard?.writeText(code);
      showToast(`Cupón ${code} copiado al portapapeles`);
    });
  });
}

function openModal(id) {
  const item = state.items.find((x) => x.id === id);
  if (!item) return;

  const dealUrl = getDealUrl(item);
  const tgPostUrl = item.telegram_message_id
    ? `https://t.me/${state.channelUsername}/${item.telegram_message_id}`
    : `https://t.me/${state.channelUsername}`;

  modalContentEl.innerHTML = `
    ${item.image_url ? `<img class="modal-img" src="${escapeHtml(item.image_url)}" alt="${escapeHtml(item.title)}">` : ""}
    <div class="card-meta" style="margin-bottom:8px;">
      <span class="store-tag">${escapeHtml(item.store || "Amazon")} · ${escapeHtml(item.category || "Otros")}</span>
      <span>${timeAgo(item.posted_at)}</span>
    </div>
    <h2 style="font-size:21px;line-height:1.25;margin-bottom:12px;">${escapeHtml(item.title)}</h2>
    ${
      item.price
        ? `<div class="price-block">
             <span class="price-now">${formatPrice(item.price, item.currency)}</span>
             ${item.old_price ? `<span class="price-old">${formatPrice(item.old_price, item.currency)}</span>` : ""}
             ${item.discount_percent ? `<span class="badge-discount">-${item.discount_percent}%</span>` : ""}
           </div>`
        : ""
    }
    ${item.description ? `<p class="modal-desc">${escapeHtml(item.description)}</p>` : ""}
    <div class="modal-actions">
      <a class="btn-buy" style="flex:1;min-width:190px;" href="${escapeHtml(dealUrl)}" target="_blank" rel="noopener sponsored">
        Comprar oferta ahora →
      </a>
      <a class="btn-telegram" style="height:44px;border-radius:12px;" href="${escapeHtml(tgPostUrl)}" target="_blank" rel="noopener">
        Ver en Telegram
      </a>
    </div>
  `;
  modalBackdropEl.classList.add("open");
}

document.getElementById("closeModal").addEventListener("click", () => {
  modalBackdropEl.classList.remove("open");
});
modalBackdropEl.addEventListener("click", (e) => {
  if (e.target === modalBackdropEl) modalBackdropEl.classList.remove("open");
});

let searchTimer;
searchInputEl.addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    state.search = searchInputEl.value;
    loadProducts();
  }, 220);
});

sortSelectEl.addEventListener("change", () => {
  state.sort = sortSelectEl.value;
  loadProducts();
});

loadSettings();
loadProducts();
