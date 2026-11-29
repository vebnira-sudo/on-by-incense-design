import { api } from "./api.js";
import { activeSale, escapeHtml, isAvailableForSale, money, productVisual } from "./store.js";

const $ = (id) => document.getElementById(id);
let products = [];
let productPage = 1;
const productsPerPage = 20;
let productTotal = 0;
let productSearchTimer = 0;
let settings = {};
let discounts = {};
let quoteSettings = { currency: "INR", default_notes: "", footer: "" };
let activeImages = [];
let homepageImage = "";
let enquiryRows = [];
let enquiryPage = 1;
let enquiryTotal = 0;
let orderPage = 1;
const orderPageSize = 20;
let customerPage = 1;
let customerRequestVersion = 0;
let customerSearchTimer = 0;
let quotationPage = 1;
let quotationRequestVersion = 0;
let quotationSearchTimer = 0;
let leadPage = 1;
let followupPage = 1;
const businessPageSize = 50;
let recoveryFromDashboard = false;
let editingQuoteId = null;

function show(node, visible) { if (node) node.classList.toggle("hidden", !visible); }
function notify(text, error = false) {
  const toast = $("admin-toast");
  toast.textContent = text;
  toast.classList.toggle("error", error);
  clearTimeout(notify.timer);
  notify.timer = setTimeout(() => { toast.textContent = ""; toast.classList.remove("error"); }, 5000);
}
function fieldMessage(id, text = "", error = false) {
  const node = $(id);
  if (!node) return;
  node.textContent = text;
  node.classList.toggle("error", error);
}
function renderBusinessPagination(host, data, page, onPage) {
  const selector = `[data-page-controls="${CSS.escape(host.id)}"]`;
  let controls = host.parentElement.querySelector(selector);
  if (!controls) {
    controls = document.createElement("nav");
    controls.className = "admin-page-controls";
    controls.dataset.pageControls = host.id;
    controls.setAttribute("aria-label", "List pages");
    host.insertAdjacentElement("afterend", controls);
  }
  const total = Number(data.total) || 0;
  const pageSize = Number(data.per_page) || businessPageSize;
  const pageCount = Math.max(1, Math.ceil(total / pageSize));
  const currentPage = Math.min(Math.max(1, page), pageCount);
  controls.replaceChildren();
  if (!total) {
    controls.hidden = true;
    return currentPage;
  }
  controls.hidden = false;
  const first = (currentPage - 1) * pageSize + 1;
  const last = Math.min(currentPage * pageSize, total);
  const summary = document.createElement("span");
  summary.textContent = `Showing ${first}-${last} of ${total}`;
  const previous = document.createElement("button");
  previous.type = "button";
  previous.className = "button button-outline-dark";
  previous.textContent = "Previous";
  previous.disabled = currentPage <= 1;
  previous.addEventListener("click", () => Promise.resolve(onPage(currentPage - 1)).catch((error) => listError(host.id, error.message)));
  const next = document.createElement("button");
  next.type = "button";
  next.className = "button button-outline-dark";
  next.textContent = "Next";
  next.disabled = currentPage >= pageCount;
  next.addEventListener("click", () => Promise.resolve(onPage(currentPage + 1)).catch((error) => listError(host.id, error.message)));
  controls.append(summary, previous, next);
  return currentPage;
}
function setBusy(button, busy, label) {
  button.disabled = busy;
  if (busy) { button.dataset.oldText = button.textContent; button.textContent = label || "Saving…"; }
  else if (button.dataset.oldText) { button.textContent = button.dataset.oldText; delete button.dataset.oldText; }
}
function showLogin(message = "") {
  show($("admin-login-view"), true);
  show($("admin-app-view"), false);
  fieldMessage("login-error", message, Boolean(message));
}
function showDashboard() {
  show($("admin-login-view"), false);
  show($("admin-recovery-view"), false);
  show($("admin-first-setup-view"), false);
  show($("admin-app-view"), true);
  navigatePanel("overview", { load: false });
}

function showFirstAdminSetup() {
  show($("admin-login-view"), false);
  show($("admin-recovery-view"), false);
  show($("admin-first-setup-view"), true);
  show($("admin-app-view"), false);
}
function byProductId(id) { return products.find((item) => Number(item.id) === Number(id)); }

async function loadDashboard() {
  const [loadedSettings, loadedDiscounts] = await Promise.all([
    api("/api/admin/settings"), api("/api/admin/discounts"),
  ]);
  settings = loadedSettings;
  discounts = loadedDiscounts;
  loadSettings();
  loadDiscountSettings();
  productPage = 1;
  await Promise.all([
    loadCategories().catch(() => populateProductCategoryFilter([])),
    loadQuotationSettings().catch(() => {}),
  ]);
  await loadProductsPage();
  await loadBusinessSummary();
}

function populateProductCategoryFilter(rows = []) {
  const select = $("admin-product-category-filter");
  if (!select) return;
  const selected = select.value;
  const names = [...new Set([
    ...rows.filter((row) => row.active !== false).map((row) => row.name),
    ...products.map((item) => item.category),
  ].filter(Boolean))].sort((a, b) => a.localeCompare(b));
  select.innerHTML = '<option value="">All categories</option>' + names.map((name) => option(name, name)).join("");
  if (names.includes(selected)) select.value = selected;
}

async function loadProductsPage() {
  const query = new URLSearchParams({
    page: String(productPage), per_page: String(productsPerPage),
    q: $("admin-product-search").value.trim(),
    category: $("admin-product-category-filter").value,
    status: $("admin-product-filter").value,
  });
  const data = await api(`/api/admin/products/page?${query}`);
  const pageCount = Math.max(1, Math.ceil(data.total / productsPerPage));
  if (productPage > pageCount) { productPage = pageCount; return loadProductsPage(); }
  products = data.records;
  productTotal = data.total;
  renderProducts();
}

function renderProducts() {
  const host = $("admin-products-list");
  if (!host) return;
  const pageRows = products;
  const pageCount = Math.max(1, Math.ceil(productTotal / productsPerPage));
  productPage = Math.min(productPage, pageCount);
  $("product-count").textContent = `${productTotal} matching products`;
  $("products-page-label").textContent = `Page ${productPage} of ${pageCount}`;
  $("products-previous").disabled = productPage <= 1;
  $("products-next").disabled = productPage >= pageCount;
  show($("product-pagination"), productTotal > productsPerPage);
  if (!pageRows.length) { host.innerHTML = '<div class="empty-state"><h2>No matching products</h2><p>Try another search or add a product.</p></div>'; return; }
  host.innerHTML = '<div class="admin-products-grid">' + pageRows.map((item) => {
    const status = !item.active ? "Hidden from website" : isAvailableForSale(item) ? "Available for sale" : "Currently unavailable";
    const flags = [item.is_demo && "Needs review", item.featured && "Homepage", item.bestseller && "Best Seller", item.new_arrival && "New Arrival", activeSale(item) && "On Sale"].filter(Boolean).join(" | ");
    const extraDetails = [item.dimensions, item.materials].filter(Boolean).map(escapeHtml).join(" | ");
    return `<article class="admin-product-row">${productVisual(item)}<div class="admin-product-copy"><h3>${escapeHtml(item.name)}</h3><p>${escapeHtml(item.category)}${item.sku ? ` | SKU ${escapeHtml(item.sku)}` : ""} | ${money(item.price_paise)}${item.sale_price_paise ? ` | Sale ${money(item.sale_price_paise)}` : ""}<br>${escapeHtml(status)}<br>${extraDetails ? `<small>${extraDetails}</small><br>` : ""}<small>${escapeHtml(flags)}</small></p></div><div class="admin-product-actions"><button class="button button-outline-dark" type="button" data-available="${Number(item.id)}" ${item.is_demo ? "disabled title=\"Review this product before making it available.\"" : ""}>${item.is_demo ? "Needs review" : isAvailableForSale(item) ? "Mark unavailable" : "Mark available"}</button><button class="button button-outline-dark" type="button" data-publish="${Number(item.id)}" ${item.is_demo ? "disabled title=\"Review this product before publishing.\"" : ""}>${item.is_demo ? "Review before publishing" : item.active ? "Hide from shop" : "Show in shop"}</button><button class="button button-outline-dark" type="button" data-edit="${Number(item.id)}">Edit product</button><button class="button button-outline-dark admin-delete" type="button" data-delete="${Number(item.id)}">Archive product</button></div></article>`;
  }).join("") + "</div>";
  host.querySelectorAll("[data-edit]").forEach((button) => {
    const item = byProductId(button.dataset.edit);
    if (item) {
      const link = document.createElement("a");
      link.className = "button button-outline-dark";
      link.href = "/product.html?slug=" + encodeURIComponent(item.slug);
      link.target = "_blank";
      link.rel = "noopener";
      link.textContent = "View in Shop";
      button.parentElement.prepend(link);
    }
    button.addEventListener("click", () => openProduct(button.dataset.edit));
  });
  host.querySelectorAll("[data-available]").forEach((button) => button.addEventListener("click", () => patchProduct(button.dataset.available, (item) => ({ ...item, availability_confirmed: true, in_stock: !isAvailableForSale(item), stock_quantity: !isAvailableForSale(item) && Number(item.stock_quantity) === 0 ? null : item.stock_quantity }))));
  host.querySelectorAll("[data-publish]").forEach((button) => button.addEventListener("click", () => patchProduct(button.dataset.publish, (item) => ({ ...item, active: !item.active }))));
  host.querySelectorAll("[data-delete]").forEach((button) => button.addEventListener("click", async () => {
    const item = byProductId(button.dataset.delete);
    if (!item || !confirm(`Archive ${item.name}? It will be hidden from the website. Its photos and quotation history will be kept.`)) return;
    try { await api(`/api/admin/products/${item.id}`, { method: "DELETE" }); await loadProductsPage(); notify("Product archived."); }
    catch (error) { notify(error.message, true); }
  }));
}

async function patchProduct(id, makeBody) {
  const item = byProductId(id);
  if (!item) return;
  try {
    const saved = await api(`/api/admin/products/${item.id}`, { method: "PUT", body: makeBody(item) });
    products[products.findIndex((row) => row.id === saved.id)] = saved;
    await loadProductsPage();
    notify("Furniture updated.");
  } catch (error) { notify(error.message, true); }
}

function googleDriveImageId(value) {
  try {
    const url = new URL(value);
    if (url.hostname.toLowerCase() !== "drive.google.com") return "";
    return url.pathname.match(/^\/file\/d\/([^/]+)/)?.[1] || url.searchParams.get("id") || "";
  } catch { return ""; }
}

function renderImagePreview() {
  const host = $("product-image-list");
  host.replaceChildren();
  activeImages.forEach((src, index) => {
    const chip = document.createElement("span"); chip.className = "image-chip";
    if (index === 0) chip.classList.add("image-chip-primary");
    const image = document.createElement("img"); image.alt = "Furniture photo"; image.loading = "eager"; image.decoding = "async";
    const driveId = googleDriveImageId(src);
    if (driveId) {
      image.src = `https://drive.google.com/thumbnail?id=${encodeURIComponent(driveId)}&sz=w1200`;
      image.dataset.fallbackSrc = `https://drive.google.com/uc?export=view&id=${encodeURIComponent(driveId)}`;
    } else image.src = src;
    const caption = document.createElement("span"); caption.className = "image-chip-label";
    const setCaption = () => { caption.textContent = index === 0 ? "Primary photo · shown first" : `Photo ${index + 1}`; };
    setCaption();
    image.addEventListener("load", () => { setCaption(); chip.classList.remove("image-chip-unavailable"); });
    image.addEventListener("error", () => {
      if (image.dataset.fallbackSrc) { const fallback = image.dataset.fallbackSrc; delete image.dataset.fallbackSrc; image.src = fallback; return; }
      image.hidden = true; chip.classList.add("image-chip-unavailable");
      caption.textContent = `${index === 0 ? "Primary photo" : `Photo ${index + 1}`} could not load. Check the link or upload the image file.`;
    });
    const actions = document.createElement("span"); actions.className = "image-chip-actions";
    const moveEarlier = document.createElement("button"); moveEarlier.type = "button"; moveEarlier.textContent = "↑"; moveEarlier.disabled = index === 0; moveEarlier.setAttribute("aria-label", "Make this photo appear earlier");
    moveEarlier.addEventListener("click", () => { [activeImages[index - 1], activeImages[index]] = [activeImages[index], activeImages[index - 1]]; renderImagePreview(); });
    const moveLater = document.createElement("button"); moveLater.type = "button"; moveLater.textContent = "↓"; moveLater.disabled = index === activeImages.length - 1; moveLater.setAttribute("aria-label", "Move this photo later");
    moveLater.addEventListener("click", () => { [activeImages[index], activeImages[index + 1]] = [activeImages[index + 1], activeImages[index]]; renderImagePreview(); });
    const remove = document.createElement("button"); remove.type = "button"; remove.textContent = "×"; remove.setAttribute("aria-label", "Remove photo");
    remove.addEventListener("click", () => { activeImages.splice(index, 1); renderImagePreview(); });
    actions.append(moveEarlier, moveLater, remove);
    chip.append(image, caption, actions); host.append(chip);
  });
}

function setHomepagePreview(src, caption) {
  const host = $("home-hero-image-preview");
  host.replaceChildren();
  if (!src) return;
  const image = document.createElement("img"); image.src = src; image.alt = caption; image.className = "homepage-image-preview";
  const label = document.createElement("small"); label.textContent = caption;
  host.append(image, label);
}
function clearProductForm() {
  $("product-form").reset(); $("product-id").value = "";
  $("product-active").checked = true; $("product-availability").checked = true; $("product-discount").checked = true;
  activeImages = []; fieldMessage("product-image-link-error"); $("product-form-title").textContent = "Add new product";
  fieldMessage("product-error"); fieldMessage("product-save-feedback"); renderImagePreview();
}
async function openProduct(id = null) {
  await loadCategories().catch(() => {});
  clearProductForm();
  const item = id == null ? null : byProductId(id);
  if (item) {
    $("product-id").value = item.id; $("product-name").value = item.name || "";
    $("product-sku").value = item.sku || "";
    $("product-cost-price").value = item.cost_price_paise != null ? (Number(item.cost_price_paise) / 100).toFixed(2) : "";
    $("product-stock-quantity").value = item.stock_quantity ?? "";
    $("product-category").value = item.category || "Chairs";
    $("product-price").value = (Number(item.price_paise || 0) / 100).toFixed(2);
    $("product-sale-price").value = item.sale_price_paise ? (Number(item.sale_price_paise) / 100).toFixed(2) : "";
    $("product-description").value = item.description || ""; activeImages = [...(item.images || [])];
    $("product-dimensions").value = item.dimensions || "";
    $("product-materials").value = item.materials || "";
    $("product-active").checked = item.active !== false; $("product-availability").checked = isAvailableForSale(item);
    $("product-featured").checked = Boolean(item.featured); $("product-best").checked = Boolean(item.bestseller);
    $("product-new").checked = Boolean(item.new_arrival); $("product-discount").checked = item.discount_eligible !== false;
    $("product-sale-stack").checked = Boolean(item.sale_stack_discounts); $("product-sale-active").checked = Boolean(item.sale_active);
    $("product-sale-start").value = item.sale_start_at ? new Date(item.sale_start_at).toISOString().slice(0, 16) : "";
    $("product-sale-end").value = item.sale_end_at ? new Date(item.sale_end_at).toISOString().slice(0, 16) : "";
    $("product-form-title").textContent = "Edit furniture";
  }
  renderImagePreview(); show($("product-form"), true); $("product-form").scrollIntoView({ behavior: "smooth", block: "start" });
}
function updateSalePreview() {
  const regular = Number($("product-price").value || 0), sale = Number($("product-sale-price").value || 0);
  if (!sale) { $("product-sale-active").checked = false; fieldMessage("sale-preview", "No sale is set. Customers see the regular price."); }
  else if (!regular || sale >= regular) { $("product-sale-active").checked = false; fieldMessage("sale-preview", "Sale price must be lower than the regular price.", true); }
  else { $("product-sale-active").checked = true; fieldMessage("sale-preview", `Customers save ${money(Math.round((regular - sale) * 100))} on this item.`); }
}
async function uploadPhoto(file, kind) {
  if (!/^image\/(jpeg|png|webp)$/.test(file.type)) throw new Error("Choose a JPG, PNG, or WebP photo.");
  if (file.size > 15 * 1024 * 1024) throw new Error("Choose a photo smaller than 15 MB.");
  const form = new FormData(); form.append("file", file); form.append("kind", kind);
  const result = await api("/api/admin/upload-image", { method: "POST", body: form });
  return result.url;
}
function normalizeProductImageLink(value) {
  let url;
  try { url = new URL(value.trim()); } catch { throw new Error("Paste a valid public image link."); }
  if (url.protocol !== "https:" || url.username || url.password) throw new Error("Use a public HTTPS image link.");
  if (url.hostname.toLowerCase() === "drive.google.com") {
    const fileId = googleDriveImageId(url.href);
    if (!fileId || !/^[A-Za-z0-9_-]{5,}$/.test(fileId)) throw new Error("Use a Google Drive link to one image file, not a folder.");
    return `https://drive.google.com/thumbnail?id=${encodeURIComponent(fileId)}&sz=w1200`;
  }
  return url.href;
}
async function saveProduct(event) {
  event.preventDefault();
  const button = $("save-product"); setBusy(button, true, "Saving furniture…");
  try {
    const old = $("product-id").value ? byProductId($("product-id").value) : null;
    const regular = Number($("product-price").value), saleInput = $("product-sale-price").value;
    const sale = saleInput ? Number(saleInput) : null;
    if (sale !== null && (!Number.isFinite(sale) || sale <= 0 || sale >= regular)) throw new Error("Sale price must be lower than the regular price.");
    if (!activeImages.length) throw new Error("Add at least one furniture photo or image link.");
    const start = $("product-sale-start").value, end = $("product-sale-end").value;
    if (start && end && new Date(start) >= new Date(end)) throw new Error("Sale end must be after its start.");
    const body = {
      name: $("product-name").value.trim(), category: $("product-category").value,
      sku: $("product-sku").value.trim(),
      cost_price_paise: $("product-cost-price").value ? Math.round(Number($("product-cost-price").value) * 100) : null,
      stock_quantity: $("product-stock-quantity").value === "" ? null : Number($("product-stock-quantity").value),
      price_paise: Math.round(regular * 100), sale_price_paise: sale === null ? null : Math.round(sale * 100),
      sale_active: Boolean(sale && $("product-sale-active").checked), sale_start_at: start ? new Date(start).toISOString() : null,
      sale_end_at: end ? new Date(end).toISOString() : null, sale_stack_discounts: $("product-sale-stack").checked,
      description: $("product-description").value.trim(), images: activeImages,
      dimensions: $("product-dimensions").value.trim(), materials: $("product-materials").value.trim(),
      availability_confirmed: true, in_stock: $("product-availability").checked,
      featured: $("product-featured").checked,
      bestseller: $("product-best").checked, new_arrival: $("product-new").checked,
      discount_eligible: $("product-discount").checked, active: $("product-active").checked,
      is_demo: false, demo_approved: false,
    };
    const saved = await api(old ? `/api/admin/products/${old.id}` : "/api/admin/products", { method: old ? "PUT" : "POST", body });
    if (!old) productPage = 1;
    await loadProductsPage(); $("product-images").value = ""; show($("product-form"), false);
    notify(old ? "Furniture updated and saved." : "Furniture added and saved.");
  } catch (error) { fieldMessage("product-error", error.message || "Furniture could not be saved. Please try again.", true); }
  finally { setBusy(button, false); }
}

function loadSettings() {
  $("home-heading").value = settings.homepage_heading || "";
  $("home-description").value = settings.hero_description || "";
  $("home-cta-text").value = settings.hero_cta_text || "Shop Furniture";
  $("home-hero-image").value = ""; homepageImage = settings.hero_image || "";
  setHomepagePreview(homepageImage, "Current homepage photo");
  $("home-new-enabled").checked = settings.new_arrivals_enabled !== false;
  $("home-offers-enabled").checked = settings.special_offers_enabled !== false;
  $("setting-name").value = settings.business_name || "";
  $("setting-whatsapp").value = settings.whatsapp_number || "+91 92172 99927";
  $("setting-email").value = settings.email || "";
  $("setting-hours").value = settings.business_hours || "";
  $("setting-address").value = settings.address || "";
}
function loadDiscountSettings() {
  $("max-discount-percent").value = discounts.max_discount_percent ?? 0;
}
function renderOrderCard(row) {
  const total = Number(row.total_paise || 0);
  const paid = Number(row.amount_paid_paise || 0);
  const balance = Number(row.balance_due_paise ?? Math.max(0, total - paid));
  const paymentHistory = row.payments?.length
    ? row.payments.map((payment) => `<li>${escapeHtml(payment.method)} · ${orderMoney(payment.amount_paise, row.currency)} · ${escapeHtml(payment.recorded_at || "")}${payment.reference ? ` · Ref ${escapeHtml(payment.reference)}` : ""}</li>`).join("")
    : "<li>No payments recorded.</li>";
  const paymentForm = balance > 0 && row.status !== "Cancelled" ? `<form class="admin-payment-form" data-order-payment="${escapeHtml(row.id)}"><label class="field-label">Amount (${escapeHtml(row.currency || "INR")})<input class="input" name="amount" type="number" min="0.01" max="${(balance / 100).toFixed(2)}" step="0.01" required /></label><label class="field-label">Method<select class="input" name="method"><option>Cash</option><option>UPI</option><option>Bank transfer</option><option>Card</option><option>Other</option></select></label><label class="field-label">Reference (optional)<input class="input" name="reference" maxlength="120" /></label><label class="field-label">Note (optional)<input class="input" name="notes" maxlength="500" /></label><button class="button button-outline-dark" type="submit">Record payment</button></form>` : "";
  const deliveryTransitions = { Pending: ["Scheduled", "Out for Delivery", "Delivered", "Failed"], Scheduled: ["Out for Delivery", "Delivered", "Failed", "Rescheduled"], "Out for Delivery": ["Delivered", "Failed", "Rescheduled"], Failed: ["Scheduled", "Rescheduled"], Rescheduled: ["Scheduled"] };
  const deliveryOptions = [row.delivery_status || "Pending", ...(deliveryTransitions[row.delivery_status || "Pending"] || [])];
  const deliveryForm = row.status !== "Cancelled" ? `<details><summary>Delivery · ${escapeHtml(row.delivery_status || "Pending")}${row.scheduled_delivery_date ? ` · ${escapeHtml(row.scheduled_delivery_date)}` : ""}</summary><form class="admin-delivery-form" data-order-delivery="${escapeHtml(row.id)}"><label class="field-label">Delivery address<input class="input" name="address" maxlength="1000" value="${escapeHtml(row.address || "")}" /></label><label class="field-label">Scheduled date<input class="input" name="scheduled_date" type="date" value="${escapeHtml(row.scheduled_delivery_date || "")}" /></label><label class="field-label">Delivery status<select class="input" name="status">${deliveryOptions.map((value) => `<option${(row.delivery_status || "Pending") === value ? " selected" : ""}>${value}</option>`).join("")}</select></label><label class="field-label">Delivery notes<input class="input" name="delivery_notes" maxlength="1000" value="${escapeHtml(row.delivery_notes || "")}" /></label><label class="field-label">Delivery confirmation<input class="input" name="confirmation" maxlength="1000" value="${escapeHtml(row.delivery_confirmation || "")}" /></label>${row.delivered_at ? `<small>Delivered ${escapeHtml(row.delivered_at)}</small>` : ""}<button class="button button-outline-dark" type="submit">Save delivery details</button></form></details>` : "";
  const orderStatuses = { "Pending showroom confirmation": ["Confirmed", "Cancelled"], Confirmed: ["Processing", "Cancelled"], Processing: ["Cancelled"] };
  const nextOrderStatuses = orderStatuses[row.status] || [];
  const orderStatusControl = nextOrderStatuses.length ? `<label class="field-label">Order status · ${escapeHtml(row.status)}<select class="input" data-order-status="${escapeHtml(row.id)}"><option value="" selected>Choose next step</option>${nextOrderStatuses.map((value) => `<option value="${value}">${value}</option>`).join("")}</select></label>` : `<p>Order status · ${escapeHtml(row.status)}</p>`;
  return `<article class="admin-inbox-item"><h3>${escapeHtml(row.customer_name)} · ${escapeHtml(row.id)}</h3>${row.quotation_number ? `<p>From quotation ${escapeHtml(row.quotation_number)}</p>` : ""}<p>${escapeHtml(row.phone)} · ${escapeHtml([row.house, row.street, row.landmark, row.city, row.state, row.pincode].filter(Boolean).join(", "))}</p><p>${(row.lines || []).map((line) => `${escapeHtml(line.name)} × ${line.quantity}${line.options ? ` · ${escapeHtml(line.options)}` : ""}`).join("<br>")}</p><strong>${orderMoney(total, row.currency)}</strong><small> · ${escapeHtml(row.payment_status || "Unpaid")}</small><p>Received ${orderMoney(paid, row.currency)} · Balance ${orderMoney(balance, row.currency)}</p><details><summary>Payment history and actions</summary><ul>${paymentHistory}</ul>${paymentForm}</details>${deliveryForm}${orderStatusControl}<small>${escapeHtml(row.created_at || "")}</small></article>`;
}

function renderOrders(rows, pageData) {
  const shown = rows;
  $("orders-error").textContent = "";
  $("admin-orders-list").innerHTML = shown.length ? shown.map(renderOrderCard).join("") : '<div class="empty-state"><h2>No saved orders</h2><p>Orders sent through checkout will appear here.</p></div>';
  shown.forEach((row, index) => {
    const card = $("admin-orders-list").children[index];
    if (!card) return;
    const actions = document.createElement("div"); actions.className = "admin-product-actions";
    const remove = document.createElement("button"); remove.type = "button"; remove.className = "button button-outline-dark admin-delete";
    remove.textContent = "Archive order"; remove.dataset.deleteOrder = row.id;
    actions.append(remove); card.append(actions);
  });
  $("admin-orders-list").querySelectorAll("[data-delete-order]").forEach((button) => button.addEventListener("click", async () => {
    if (!confirm("Archive this order? It will be hidden from the active order list and kept in the database.")) return;
    setBusy(button, true, "Archiving...");
    try {
      await api(`/api/admin/orders/${encodeURIComponent(button.dataset.deleteOrder)}`, { method: "DELETE" });
      await loadOrders();
      notify("Order archived.");
    } catch (error) { notify(error.message, true); }
    finally { setBusy(button, false); }
  }));
  $("admin-orders-list").querySelectorAll("[data-order-status]").forEach((select) => select.addEventListener("change", async () => {
    try { await api(`/api/admin/orders/${encodeURIComponent(select.dataset.orderStatus)}`, { method: "PUT", body: { status: select.value } }); await loadOrders(); notify("Order status saved."); }
    catch (error) { notify(error.message, true); }
  }));
  $("admin-orders-list").querySelectorAll("[data-order-payment]").forEach((form) => {
    form.addEventListener("input", () => { delete form.dataset.idempotencyKey; });
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const button = form.querySelector('[type="submit"]');
      const body = Object.fromEntries(new FormData(form).entries());
      body.idempotency_key = form.dataset.idempotencyKey || crypto.randomUUID();
      form.dataset.idempotencyKey = body.idempotency_key;
      setBusy(button, true, "Saving…");
      try {
        const payment = await api(`/api/admin/orders/${encodeURIComponent(form.dataset.orderPayment)}/payments`, { method: "POST", body });
        await loadOrders();
        notify(payment.already_recorded ? "That payment was already saved." : "Payment recorded.");
      } catch (error) { notify(error.message, true); setBusy(button, false); }
    });
  });
  $("admin-orders-list").querySelectorAll("[data-order-delivery]").forEach((form) => form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector('[type="submit"]');
    setBusy(button, true, "Saving…");
    try {
      await api(`/api/admin/orders/${encodeURIComponent(form.dataset.orderDelivery)}/delivery`, { method: "PUT", body: Object.fromEntries(new FormData(form).entries()) });
      await loadOrders();
      notify("Delivery details saved.");
    } catch (error) { notify(error.message, true); setBusy(button, false); }
  }));
  if (pageData) orderPage = renderBusinessPagination($("admin-orders-list"), pageData, orderPage, (page) => { orderPage = page; return loadOrders(); });
}

async function loadOrders() {
  const query = new URLSearchParams({ page: String(orderPage), per_page: String(orderPageSize), status: $("orders-filter").value });
  const data = await api(`/api/admin/orders/page?${query}`);
  const lastPage = Math.max(1, Math.ceil(data.total / orderPageSize));
  if (orderPage > lastPage) { orderPage = lastPage; return loadOrders(); }
  renderOrders(data.records, data);
}
async function fetchEnquiries() {
  const params = new URLSearchParams({ page: String(enquiryPage), per_page: "20" });
  const result = await api(`/api/admin/enquiries/page?${params}`);
  enquiryRows = result.records;
  enquiryTotal = result.total;
  return result;
}

function renderEnquiries() {
  const pageCount = Math.max(1, Math.ceil(enquiryTotal / 20));
  $("enquiries-count").textContent = `${enquiryTotal} ${enquiryTotal === 1 ? "message" : "messages"}`;
  $("enquiries-page-label").textContent = `Page ${enquiryPage} of ${pageCount}`;
  $("enquiries-previous").disabled = enquiryPage <= 1;
  $("enquiries-next").disabled = enquiryPage >= pageCount;
  $("enquiries-error").textContent = "";
  $("admin-enquiries-list").innerHTML = enquiryRows.length ? enquiryRows.map((row) => {
    let digits = String(row.phone || "").replace(/\D/g, "");
    if (digits.length === 10) digits = `91${digits}`;
    else if (digits.startsWith("0") && digits.length === 11) digits = `91${digits.slice(1)}`;
    const message = `Hello ${row.name || "there"}, about your enquiry${row.subject ? ` on ${row.subject}` : ""}. How can we help?`;
    const whatsapp = `https://wa.me/${encodeURIComponent(digits)}?text=${encodeURIComponent(message)}`;
    return `<article class="admin-inbox-item"><h3>${escapeHtml(row.name || "Customer")}</h3><p>${escapeHtml(row.phone || "No phone number")}</p><p>${escapeHtml(row.message || "")}</p><small>${escapeHtml(row.created_at || "")}</small><div class="admin-product-actions"><a class="button button-outline-dark" href="${whatsapp}" target="_blank" rel="noopener">WhatsApp Reply</a><button class="button button-outline-dark admin-delete" type="button" data-delete-enquiry="${escapeHtml(row.id)}">Delete Message</button></div></article>`;
  }).join("") : '<div class="empty-state"><h2>No customer messages</h2><p>New website messages will appear here.</p></div>';
  $("admin-enquiries-list").querySelectorAll("[data-delete-enquiry]").forEach((button) => button.addEventListener("click", async () => {
    if (!confirm("Delete this customer message? This cannot be undone.")) return;
    setBusy(button, true, "Deleting...");
    try {
      await api(`/api/admin/enquiries/${encodeURIComponent(button.dataset.deleteEnquiry)}`, { method: "DELETE" });
      await refreshEnquiries();
      renderEnquiries();
      notify("Customer message deleted.");
    } catch (error) { notify(error.message, true); }
    finally { setBusy(button, false); }
  }));
}

async function refreshEnquiries() {
  await fetchEnquiries();
  if (!enquiryRows.length && enquiryPage > 1) { enquiryPage--; await fetchEnquiries(); }
}

const BUSINESS_STATUSES = ["New", "Contacted", "Interested", "Quotation Sent", "Converted", "Lost"];
const QUOTE_STATUSES = ["Draft", "Sent", "Accepted", "Rejected", "Expired"];
const dollars = (amount) => {
  const currency = /^[A-Z]{3}$/.test(quoteSettings.currency || "") ? quoteSettings.currency : "INR";
  try { return new Intl.NumberFormat("en-IN", { style: "currency", currency, maximumFractionDigits: 2 }).format(Number(amount || 0)); }
  catch { return `${currency} ${new Intl.NumberFormat("en-IN", { maximumFractionDigits: 2 }).format(Number(amount || 0))}`; }
};
const orderMoney = (minorUnits, currency = "INR") => {
  const code = /^[A-Z]{3}$/.test(currency || "") ? currency : "INR";
  try { return new Intl.NumberFormat("en-IN", { style: "currency", currency: code, maximumFractionDigits: 2 }).format(Number(minorUnits || 0) / 100); }
  catch { return `${code} ${(Number(minorUnits || 0) / 100).toFixed(2)}`; }
};
const dateText = (value) => value ? new Date(value).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" }) : "—";
const option = (value, label) => `<option value="${escapeHtml(value)}">${escapeHtml(label)}</option>`;
function syncCustomerSelectOption(customer) {
  if (!customer?.id) return;
  const label = `${customer.name} · ${customer.phone}`;
  [$("quote-customer"), $("followup-customer")].forEach((select) => {
    if (!select) return;
    let item = [...select.options].find((candidate) => candidate.value === customer.id);
    if (!item) {
      item = new Option(label, customer.id);
      select.add(item);
    } else item.textContent = label;
  });
}
function listError(hostId, message) {
  const host = $(hostId);
  if (host) host.innerHTML = `<div class="empty-state"><h2>Could not load this list</h2><p>${escapeHtml(message)}</p></div>`;
}

async function loadBusinessSummary() {
  const host = $("business-summary");
  try {
    const data = await api("/api/admin/dashboard");
    host.innerHTML = Object.entries({
      total_products: "Total products", active_products: "Active products", available_products: "Available products", total_quotations: "Quotations",
      pending_quotations: "Pending quotations",
      total_customers: "Customers", total_orders: "Sales orders", active_orders: "Active orders",
      unpaid_orders: "Unpaid orders", partially_paid_orders: "Partially paid", paid_orders: "Paid orders",
      total_enquiries: "Website enquiries", new_enquiries: "New enquiries",
      due_followups: "Follow-ups due today", overdue_followups: "Overdue follow-ups",
    }).map(([key, label]) => `<div class="admin-business-stat"><strong>${Number(data.counts?.[key] || 0)}</strong><span>${label}</span></div>`).join("");
    const activity = $("dashboard-activity");
    activity.innerHTML = data.recent_activity?.length ? data.recent_activity.map((row) => `<article class="admin-inbox-item"><small>${escapeHtml(row.kind)} · ${escapeHtml(dateText(row.created_at))}</small><h3>${escapeHtml(row.title)}</h3><p>${escapeHtml(row.detail || "")}</p></article>`).join("") : '<div class="empty-state"><p>Recent customer and business activity will appear here.</p></div>';
    const quotationHost = $("dashboard-quotations");
    quotationHost.innerHTML = data.recent_quotations?.length ? data.recent_quotations.map((row) => `<article class="admin-inbox-item"><h3>${escapeHtml(row.quotation_number)} · ${escapeHtml(row.customer_name)}</h3><p>${escapeHtml(row.status)} · ${escapeHtml(dateText(row.created_at))}</p><strong>${dollars(row.grand_total)}</strong></article>`).join("") : '<div class="empty-state"><p>No quotations have been created yet.</p></div>';
    const orderHost = $("dashboard-orders");
    orderHost.innerHTML = data.recent_orders?.length ? data.recent_orders.map((row) => `<article class="admin-inbox-item"><h3>Order ${escapeHtml(row.id)} · ${escapeHtml(row.customer_name)}</h3><p>${escapeHtml(row.status)} · ${escapeHtml(dateText(row.created_at))}</p><strong>${orderMoney(Number(row.total || 0) * 100, row.currency || "INR")}</strong></article>`).join("") : '<div class="empty-state"><p>No online orders have been received yet.</p></div>';
    const followupHost = $("dashboard-followups");
    followupHost.innerHTML = data.due_followups?.length ? data.due_followups.map((row) => `<article class="admin-inbox-item"><h3>${escapeHtml(row.target_name)}</h3><p>${escapeHtml(dateText(row.due_at))}${row.notes ? ` · ${escapeHtml(row.notes)}` : ""}</p></article>`).join("") : '<div class="empty-state"><p>No follow-ups are due today.</p></div>';
    const customerHost = $("dashboard-customers");
    customerHost.innerHTML = data.recent_customers?.length ? data.recent_customers.map((row) => `<article class="admin-inbox-item"><h3>${escapeHtml(row.name)}</h3><p>${escapeHtml(row.phone)} · ${escapeHtml(dateText(row.created_at))}</p></article>`).join("") : '<div class="empty-state"><p>New customer records will appear here.</p></div>';
  } catch (error) {
    host.innerHTML = `<div class="admin-inline-note">Business records need a configured database. ${escapeHtml(error.message)}</div>`;
    ["dashboard-activity", "dashboard-quotations", "dashboard-orders", "dashboard-followups", "dashboard-customers"].forEach((id) => listError(id, error.message));
  }
}

async function loadCategories() {
  const rows = await api("/api/admin/categories");
  const host = $("admin-categories-list");
  host.innerHTML = rows.length ? rows.map((row) => `<article class="admin-inbox-item"><div class="admin-section-title"><div><h3>${escapeHtml(row.name)}</h3><p>${escapeHtml(row.description || "No description")}</p></div><div class="admin-inbox-actions"><button class="button button-outline-dark" type="button" data-category-edit="${escapeHtml(row.id)}">Edit</button><button class="button button-outline-dark" type="button" data-category-toggle="${escapeHtml(row.id)}" data-active="${row.active}">${row.active ? "Deactivate" : "Activate"}</button></div></div><form class="admin-editor hidden" data-category-form="${escapeHtml(row.id)}"><div class="admin-form-grid"><label class="field-label">Category name<input class="input" name="name" maxlength="100" value="${escapeHtml(row.name)}" required /></label><label class="field-label">Description<input class="input" name="description" maxlength="1000" value="${escapeHtml(row.description || "")}" /></label></div><div class="admin-form-actions"><button class="button button-dark" type="submit">Save category</button><button class="button button-outline-dark" data-category-cancel type="button">Cancel</button></div></form></article>`).join("") : '<div class="empty-state"><h2>No categories yet</h2><p>Add a category such as Sofas, Beds, or Dining Tables.</p></div>';
  const productSelect = $("product-category");
  if (productSelect) {
    const selected = productSelect.value;
    productSelect.innerHTML = rows.filter((row) => row.active).map((row) => option(row.name, row.name)).join("");
    if ([...productSelect.options].some((item) => item.value === selected)) productSelect.value = selected;
  }
  populateProductCategoryFilter(rows);
  host.querySelectorAll("[data-category-toggle]").forEach((button) => button.addEventListener("click", async () => {
    try {
      const active = button.dataset.active !== "true";
      await api(`/api/admin/categories/${encodeURIComponent(button.dataset.categoryToggle)}`, { method: "PUT", body: { active } });
      await loadCategories(); notify(active ? "Category activated." : "Category deactivated.");
    } catch (error) { notify(error.message, true); }
  }));
  host.querySelectorAll("[data-category-edit]").forEach((button) => button.addEventListener("click", () => host.querySelector(`[data-category-form="${CSS.escape(button.dataset.categoryEdit)}"]`).classList.remove("hidden")));
  host.querySelectorAll("[data-category-cancel]").forEach((button) => button.addEventListener("click", (event) => { event.preventDefault(); button.closest("form").classList.add("hidden"); }));
  host.querySelectorAll("[data-category-form]").forEach((form) => form.addEventListener("submit", async (event) => {
    event.preventDefault(); const values = new FormData(form);
    try { await api(`/api/admin/categories/${encodeURIComponent(form.dataset.categoryForm)}`, { method: "PUT", body: Object.fromEntries(values.entries()) }); await loadCategories(); notify("Category updated."); }
    catch (error) { notify(error.message, true); }
  }));
}

async function loadCustomers() {
  const requestVersion = ++customerRequestVersion;
  const query = new URLSearchParams({ q: $("customers-search").value.trim(), include_archived: String($("customers-show-archived").checked), page: String(customerPage), per_page: String(businessPageSize) });
  const data = await api(`/api/admin/customers?${query}`);
  if (requestVersion !== customerRequestVersion) return;
  const lastPage = Math.max(1, Math.ceil(data.total / businessPageSize));
  if (customerPage > lastPage) { customerPage = lastPage; return loadCustomers(); }
  const host = $("admin-customers-list");
  host.innerHTML = data.records.length ? data.records.map((row) => `<article class="admin-inbox-item"><h3>${escapeHtml(row.name)}${row.archived_at ? " (Archived)" : ""}</h3><p>${escapeHtml(row.phone)}${row.email ? ` \u00b7 ${escapeHtml(row.email)}` : ""}</p><p>${escapeHtml([row.city, row.address].filter(Boolean).join(", ") || "No address saved")}</p><p>${Number(row.quotation_count || 0)} quotations \u00b7 ${Number(row.order_count || 0)} orders \u00b7 Last activity ${escapeHtml(dateText(row.last_activity))}</p><div class="admin-inbox-actions"><button class="button button-outline-dark" type="button" data-customer-history="${escapeHtml(row.id)}">View profile</button>${row.archived_at ? `<button class="button button-outline-dark" type="button" data-customer-restore="${escapeHtml(row.id)}">Restore</button>` : `<button class="button button-outline-dark" type="button" data-customer-archive="${escapeHtml(row.id)}">Archive</button>`}</div></article>`).join("") : '<div class="empty-state"><h2>No customers found</h2><p>Use Add Customer to create a record, or try a different search.</p></div>';
  customerPage = renderBusinessPagination(host, data, customerPage, (page) => { customerPage = page; return loadCustomers(); });
  host.querySelectorAll("[data-customer-history]").forEach((button) => button.addEventListener("click", async () => {
    const detailHost = $("customer-detail");
    try {
      const customer = await api(`/api/admin/customers/${encodeURIComponent(button.dataset.customerHistory)}?include_archived=${$("customers-show-archived").checked}`);
      detailHost.innerHTML = `<article class="admin-inbox-item">
        <h3>${escapeHtml(customer.name)} \u00b7 Customer profile</h3>
        <p>${escapeHtml(customer.phone)}${customer.email ? ` \u00b7 ${escapeHtml(customer.email)}` : ""}</p>
        <p>${escapeHtml(customer.address || "")}${customer.city ? ` \u00b7 ${escapeHtml(customer.city)}` : ""}</p>
        <p>${escapeHtml(customer.notes || "No customer notes")}</p>
        <div class="admin-inbox-actions">${customer.archived_at ? "<span>Archived customer</span>" : '<button class="button button-outline-dark" id="edit-customer-details" type="button">Edit customer details</button>'}</div>
        <form class="admin-editor hidden" id="customer-detail-edit"><div class="admin-form-grid">
          <label class="field-label">Name<input class="input" name="name" maxlength="120" value="${escapeHtml(customer.name)}" required /></label>
          <label class="field-label">Phone<input class="input" name="phone" maxlength="40" value="${escapeHtml(customer.phone)}" required /></label>
          <label class="field-label">Email<input class="input" name="email" type="email" maxlength="254" value="${escapeHtml(customer.email)}" /></label>
          <label class="field-label">City<input class="input" name="city" maxlength="120" value="${escapeHtml(customer.city)}" /></label>
          <label class="field-label full-field">Address<input class="input" name="address" maxlength="500" value="${escapeHtml(customer.address)}" /></label>
          <label class="field-label full-field">Notes<textarea class="input" name="notes" rows="2" maxlength="3000">${escapeHtml(customer.notes)}</textarea></label>
        </div><p class="form-error" role="alert"></p><div class="admin-form-actions"><button class="button button-dark" type="submit">Save customer</button><button class="button button-outline-dark" type="button" data-cancel-customer-edit>Cancel</button></div></form>
        <h4>Recent activity</h4>${customer.activity_history?.map((item) => `<p>${dateText(item.created_at)} | <strong>${escapeHtml(item.type)}</strong> | ${escapeHtml(item.details || "")}</p>`).join("") || "<p>No activity recorded yet.</p>"}
        <h4>Quotations (${customer.quotations.length})</h4>${customer.quotations.map((quote) => `<p>${escapeHtml(quote.quotation_number)} \u00b7 ${escapeHtml(quote.status)} \u00b7 ${dollars(quote.grand_total)}</p>`).join("") || "<p>No quotations yet.</p>"}
        <h4>Orders (${customer.orders?.length || 0})</h4>${customer.orders?.map((order) => `<p>${escapeHtml(order.id)} \u00b7 ${escapeHtml(order.status)} \u00b7 ${escapeHtml(order.payment_status)} \u00b7 ${orderMoney(Number(order.total) * 100, order.currency)} \u00b7 Received ${orderMoney(Number(order.amount_paid) * 100, order.currency)} \u00b7 Balance ${orderMoney(Number(order.balance_due) * 100, order.currency)} \u00b7 Delivery ${escapeHtml(order.delivery_status || "Pending")}</p>${order.payments?.length ? `<ul>${order.payments.map((payment) => `<li>${escapeHtml(payment.method)} \u00b7 ${orderMoney(payment.amount_paise, order.currency)} \u00b7 ${escapeHtml(payment.recorded_at || "")}${payment.reference ? ` \u00b7 Ref ${escapeHtml(payment.reference)}` : ""}</li>`).join("")}</ul>` : "<p>No payments recorded.</p>"}`).join("") || "<p>No sales orders yet.</p>"}
        <h4>Website enquiries (${customer.leads.length})</h4>${customer.leads.map((lead) => `<p>${escapeHtml(lead.subject || "Enquiry")} \u00b7 ${escapeHtml(lead.status)}<br>${escapeHtml(lead.message || "")}</p>${lead.activities?.map((activity) => `<p>${escapeHtml(activity.activity_type)} \u00b7 ${escapeHtml(activity.details)} \u00b7 ${escapeHtml(dateText(activity.created_at))}</p>`).join("") || "<p>No enquiry activity recorded.</p>"}`).join("") || "<p>No linked enquiries yet.</p>"}
        <h4>Follow-ups (${customer.followups.length})</h4>${customer.followups.map((item) => `<p>${dateText(item.due_at)} \u00b7 ${escapeHtml(item.status)} \u00b7 ${escapeHtml(item.notes)}</p>`).join("") || "<p>No follow-ups yet.</p>"}
      </article>`;
      const detailForm = $("customer-detail-edit");
      $("edit-customer-details")?.addEventListener("click", () => detailForm.classList.remove("hidden"));
      detailForm.querySelector("[data-cancel-customer-edit]").addEventListener("click", () => detailForm.classList.add("hidden"));
      detailForm.addEventListener("submit", async (event) => {
        event.preventDefault(); const form = event.currentTarget; const data = new FormData(form);
        try {
          const updatedCustomer = await api(`/api/admin/customers/${encodeURIComponent(customer.id)}`, { method: "PUT", body: Object.fromEntries(data.entries()) });
          syncCustomerSelectOption(updatedCustomer);
          detailHost.replaceChildren();
          await loadCustomers();
          host.querySelector(`[data-customer-history="${CSS.escape(customer.id)}"]`)?.click();
          notify("Customer details updated.");
        } catch (error) { form.querySelector(".form-error").textContent = error.message; }
      });
      detailHost.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (error) { listError("customer-detail", error.message); }
  }));
  host.querySelectorAll("[data-customer-archive]").forEach((button) => button.addEventListener("click", async () => {
    const row = data.records.find((item) => item.id === button.dataset.customerArchive);
    if (!row || !confirm(`Archive ${row.name}? It will leave the active customer list. Quotations, orders, payments, and enquiry history will be kept. Use Show archived to restore the record later.`)) return;
    try { await api(`/api/admin/customers/${encodeURIComponent(row.id)}/archive`, { method: "POST" }); await loadCustomers(); $("customer-detail").replaceChildren(); notify("Customer archived. Linked records were kept."); }
    catch (error) { notify(error.message, true); }
  }));
  host.querySelectorAll("[data-customer-restore]").forEach((button) => button.addEventListener("click", async () => {
    try { await api(`/api/admin/customers/${encodeURIComponent(button.dataset.customerRestore)}/restore`, { method: "POST" }); await loadCustomers(); notify("Customer restored."); }
    catch (error) { notify(error.message, true); }
  }));
}

async function fillBusinessSelects() {
  const [customerData, leadData, catalog] = await Promise.all([
    api("/api/admin/customers?page=1&per_page=100"),
    api("/api/admin/leads?page=1&per_page=100"),
    api("/api/admin/products"),
  ]);
  const customerOptions = customerData.records.map((row) => option(row.id, `${row.name} · ${row.phone}`)).join("");
  $("quote-customer").innerHTML = '<option value="">Choose a customer</option>' + customerOptions;
  $("followup-customer").innerHTML = '<option value="">No customer selected</option>' + customerOptions;
  $("followup-lead").innerHTML = '<option value="">No lead selected</option>' + leadData.records.map((row) => option(row.id, `${row.name} · ${row.phone}`)).join("");
  products = catalog;
  return { customers: customerData.records, leads: leadData.records, products: catalog };
}

function addQuoteLine(productId = "", quantity = 1, unitPrice = "", discountPercent = 0) {
  const host = $("quote-items");
  const activeProducts = products.filter((item) => item.active !== false && (!item.is_demo || item.demo_approved));
  const row = document.createElement("div");
  row.className = "admin-quote-line";
  row.innerHTML = `<label class="field-label">Furniture<select class="input quote-product" required><option value="">Choose furniture</option>${activeProducts.map((item) => option(item.id, `${item.name}${item.sku ? ` · ${item.sku}` : ""}`)).join("")}</select></label><label class="field-label">Quantity<input class="input quote-quantity" type="number" min="1" max="999" value="${Number(quantity) || 1}" required /></label><label class="field-label">Unit price (${escapeHtml(quoteSettings.currency || "INR")})<input class="input quote-unit-price" type="number" min="0" step="0.01" value="${escapeHtml(unitPrice)}" required /></label><label class="field-label">Item discount (%)<input class="input quote-item-discount" type="number" min="0" max="100" step="0.01" value="${Number(discountPercent) || 0}" /></label><button class="button button-outline-dark" type="button">Remove</button>`;
  const productSelect = row.querySelector(".quote-product");
  if (productId) productSelect.value = String(productId);
  if (!unitPrice && productId) {
    const item = activeProducts.find((product) => Number(product.id) === Number(productId));
    if (item) row.querySelector(".quote-unit-price").value = (Number(item.price_paise || 0) / 100).toFixed(2);
  }
  productSelect.addEventListener("change", () => {
    const selected = activeProducts.find((item) => Number(item.id) === Number(productSelect.value));
    row.querySelector(".quote-unit-price").value = selected ? (Number(selected.price_paise || 0) / 100).toFixed(2) : "";
    updateQuotePreview();
  });
  row.querySelectorAll("input").forEach((input) => input.addEventListener("input", updateQuotePreview));
  row.querySelector("button").addEventListener("click", () => { row.remove(); updateQuotePreview(); });
  host.append(row);
  updateQuotePreview();
}

function updateQuotePreview() {
  const lines = [...document.querySelectorAll(".admin-quote-line")].map((row) => {
    const quantity = Math.max(0, Number(row.querySelector(".quote-quantity").value || 0));
    const price = Math.max(0, Number(row.querySelector(".quote-unit-price").value || 0));
    const discount = Math.min(100, Math.max(0, Number(row.querySelector(".quote-item-discount").value || 0)));
    return quantity * price * (1 - discount / 100);
  });
  const subtotal = lines.reduce((sum, line) => sum + line, 0);
  const discount = Math.min(subtotal, Math.max(0, Number($("quote-discount").value || 0)));
  const rate = Math.max(0, Math.min(100, Number($("quote-tax-rate").value || 0)));
  const taxable = Math.max(0, subtotal - discount);
  const tax = $("quote-tax-mode").value === "inclusive" ? taxable * rate / (100 + rate || 100) : taxable * rate / 100;
  const total = $("quote-tax-mode").value === "inclusive" ? taxable : taxable + tax;
  $("quote-live-total").textContent = `Estimated total ${dollars(total)} · Subtotal ${dollars(subtotal)} · Tax ${dollars(tax)}. The server confirms the saved amount.`;
}

function printQuotation(row, win, taxSettings = {}) {
  if (!win || win.closed) return;
  win.opener = null;
  const items = (row.items || []).map((item) => {
    const product = byProductId(item.product_id);
    const description = item.description || product?.description || product?.materials || "";
    return `<tr><td><strong>${escapeHtml(item.product_name)}</strong>${item.sku ? `<br><small>SKU ${escapeHtml(item.sku)}</small>` : ""}${description ? `<p class="description">${escapeHtml(description)}</p>` : ""}</td><td>${escapeHtml(item.quantity)}</td><td>${dollars(item.unit_price)}</td><td>${dollars(item.discount_amount)}</td><td>${dollars(item.line_total)}</td></tr>`;
  }).join("");
  const businessName = escapeHtml(settings.business_name || "Furniture business");
  const contact = [settings.address, settings.whatsapp_number, settings.email,
    taxSettings.gstin ? `GSTIN: ${taxSettings.gstin}` : ""].filter(Boolean).map(escapeHtml);
  const customerAddress = [row.customer?.address, row.customer?.city].filter(Boolean).map(escapeHtml).join(", ");
  const taxMode = row.tax_mode === "inclusive" ? "included in prices" : "added";
  const notes = row.notes ? `<section class="notes"><h2>Notes and special instructions</h2><p>${escapeHtml(row.notes)}</p></section>` : "";
  const terms = quoteSettings.footer ? `<section class="notes"><h2>Terms and conditions</h2><p>${escapeHtml(quoteSettings.footer)}</p></section>` : "";
  win.document.write(`<!doctype html><html lang="en"><head><title>${escapeHtml(row.quotation_number)} · Quotation</title><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>
    :root{color:#24241f;background:#f3f1ec;font-family:Arial,Helvetica,sans-serif;font-size:13px}*{box-sizing:border-box}body{max-width:920px;margin:30px auto;padding:34px 42px;background:#fff;box-shadow:0 8px 36px #241b1418;line-height:1.5}.brand{display:flex;align-items:center;gap:18px;padding-bottom:22px;border-bottom:2px solid #9c8155}.logo{width:88px;height:auto}.brand h1{margin:0;color:#332b22;font-family:Georgia,serif;font-size:28px;letter-spacing:.02em}.brand p{margin:5px 0 0;color:#69645c}.title{display:flex;justify-content:space-between;align-items:flex-start;gap:20px;margin:28px 0}.title h2{margin:0;font:30px Georgia,serif;color:#80663f}.quote-number{font-weight:700;font-size:15px}.meta{display:grid;grid-template-columns:1fr 1fr;gap:10px 24px;margin:18px 0 24px}.meta div{padding:10px 12px;background:#f7f5f0;border-left:2px solid #c2a77a}.label{display:block;color:#777166;font-size:10px;text-transform:uppercase;letter-spacing:.09em}.customer{margin-bottom:22px}.customer h3,.notes h2{margin:0 0 6px;font:17px Georgia,serif}.customer p,.notes p{margin:2px 0;color:#504d47;overflow-wrap:anywhere}table{width:100%;border-collapse:collapse;margin:18px 0 20px}thead{display:table-header-group}th{padding:10px 8px;background:#39352e;color:#fff;text-align:left;font-size:11px;text-transform:uppercase;letter-spacing:.04em}td{padding:11px 8px;border-bottom:1px solid #e5e1d8;vertical-align:top}th:nth-child(n+2),td:nth-child(n+2){text-align:right;white-space:nowrap}tr{break-inside:avoid;page-break-inside:avoid}.description{margin:4px 0 0;color:#68645c;font-size:11px;white-space:pre-line}.totals{width:min(100%,380px);margin:16px 0 10px auto}.totals div{display:flex;justify-content:space-between;gap:20px;padding:5px 0;border-bottom:1px solid #eee}.totals .grand{margin-top:5px;padding:11px 0;border-top:2px solid #9c8155;border-bottom:0;font-size:17px;font-weight:bold}.notes{margin-top:22px;padding-top:14px;border-top:1px solid #e6e1d7}.signature{display:flex;justify-content:flex-end;margin-top:48px}.signature div{width:230px;padding-top:8px;border-top:1px solid #777;text-align:center;color:#666;font-size:11px}.print-footer{margin-top:28px;padding-top:12px;border-top:1px solid #ddd;color:#777;font-size:10px;text-align:center;overflow-wrap:anywhere}@page{size:A4;margin:16mm 14mm 18mm} @media(max-width:650px){body{margin:0;padding:22px 16px}.brand h1{font-size:21px}.logo{width:60px}.title{display:block}.meta{grid-template-columns:1fr}table{font-size:11px}th,td{padding:7px 4px}}@media print{ :root{background:#fff}body{max-width:none;margin:0;padding:0;box-shadow:none;font-size:11px;color:#111}.brand{padding-bottom:12px}.brand h1{font-size:23px}.title{margin:17px 0}.title h2{font-size:25px}th{print-color-adjust:exact;-webkit-print-color-adjust:exact}thead{display:table-header-group}tr{break-inside:avoid;page-break-inside:avoid}.notes,.signature{break-inside:avoid;page-break-inside:avoid}.print-footer{margin-top:18px}}
    </style></head><body><header class="brand"><img class="logo" src="/assets/logos/ON_BY_INCENSE_DESIGN_Logo.svg" alt=""><div><h1>${businessName}</h1>${contact.length ? `<p>${contact.join(" · ")}</p>` : ""}</div></header><div class="title"><h2>Quotation</h2><div class="quote-number">${escapeHtml(row.quotation_number)}</div></div><div class="meta"><div><span class="label">Created</span>${escapeHtml(dateText(row.created_at))}</div><div><span class="label">Valid until</span>${escapeHtml(row.valid_until || "—")}</div></div><section class="customer"><h3>Prepared for</h3><p><strong>${escapeHtml(row.customer?.name || "Customer")}</strong></p>${row.customer?.phone ? `<p>${escapeHtml(row.customer.phone)}</p>` : ""}${row.customer?.email ? `<p>${escapeHtml(row.customer.email)}</p>` : ""}${customerAddress ? `<p>${customerAddress}</p>` : ""}</section><table><thead><tr><th>Product and description</th><th>Qty</th><th>Unit price</th><th>Discount</th><th>Line total</th></tr></thead><tbody>${items}</tbody></table><section class="totals"><div><span>Subtotal</span><strong>${dollars(row.subtotal)}</strong></div><div><span>Discount</span><strong>−${dollars(row.discount_amount)}</strong></div><div><span>GST / tax (${escapeHtml(row.tax_rate_percent)}%, ${taxMode})</span><strong>${dollars(row.tax_amount)}</strong></div><div class="grand"><span>Amount payable</span><strong>${dollars(row.grand_total)}</strong></div></section>${notes}${terms}<div class="signature"><div>Authorized signature</div></div><footer class="print-footer">${businessName}${contact.length ? ` · ${contact.join(" · ")}` : ""}</footer><script>window.addEventListener("load",()=>setTimeout(()=>window.print(),300),{once:true});</script></body></html>`);
  win.document.close();
}

function scheduleQuotationLoad(delay = 0) {
  const requestVersion = ++quotationRequestVersion;
  clearTimeout(quotationSearchTimer);
  quotationSearchTimer = setTimeout(() => { loadQuotations(requestVersion).catch(() => {}); }, delay);
}

function quoteStatusControl(row) {
  const next = { Draft: ["Sent"], Sent: ["Accepted", "Rejected", "Expired"] }[row.status] || [];
  if (!next.length) return `<span class="quote-current-status">${escapeHtml(row.status)}</span>`;
  return `<label class="field-label">Status · ${escapeHtml(row.status)}<select class="input admin-status-select" data-quote-status="${escapeHtml(row.id)}"><option value="" selected>Choose next step</option>${next.map((status) => `<option value="${status}">${status === "Sent" ? "Mark as sent" : status}</option>`).join("")}</select></label>`;
}

function quotationActions(row) {
  const orderAction = row.sales_order
    ? `<span class="admin-inline-note">Order ${escapeHtml(row.sales_order.id)} · ${escapeHtml(row.sales_order.status)}</span>`
    : row.status === "Accepted" ? `<button class="button button-dark" type="button" data-quote-convert="${escapeHtml(row.id)}">Create sales order</button>` : "";
  return `${row.status === "Draft" ? `<button class="button button-outline-dark" type="button" data-quote-edit="${escapeHtml(row.id)}">Edit draft</button>` : ""}<button class="button button-outline-dark" type="button" data-quote-duplicate="${escapeHtml(row.id)}">Duplicate as draft</button><button class="button button-outline-dark" type="button" data-quote-print="${escapeHtml(row.id)}">Print / Save as PDF</button>${orderAction}`;
}

async function loadQuotations(requestVersion = ++quotationRequestVersion) {
  const host = $("admin-quotations-list");
  const count = $("quotations-count");
  host.innerHTML = '<div class="loading-state" role="status">Loading quotations…</div>';
  count.textContent = "Loading quotations…";
  const query = new URLSearchParams({ q: $("quotations-search").value.trim(), status: $("quotations-status").value, page: String(quotationPage), per_page: String(businessPageSize) });
  const filters = { date_from: "quotations-from", date_to: "quotations-to", min_total: "quotations-min-total", max_total: "quotations-max-total" };
  for (const [key, id] of Object.entries(filters)) if ($(id).value) query.set(key, $(id).value);
  try {
  const data = await api(`/api/admin/quotations?${query}`);
  if (requestVersion !== quotationRequestVersion) return;
  const lastPage = Math.max(1, Math.ceil(data.total / businessPageSize));
  if (quotationPage > lastPage) { quotationPage = lastPage; return loadQuotations(); }
  count.textContent = `${data.total} quotation${data.total === 1 ? "" : "s"} found`;
  host.innerHTML = data.records.length ? data.records.map((row) => `<article class="admin-inbox-item"><h3>${escapeHtml(row.quotation_number)} ? ${escapeHtml(row.customer.name)}</h3><p>${escapeHtml(row.customer.phone)} ? ${escapeHtml(row.status)} ? Created ${escapeHtml(dateText(row.created_at))} ? Valid until ${escapeHtml(row.valid_until || "?")}</p><p>${row.items.map((item) => `${escapeHtml(item.product_name)} ? ${item.quantity}`).join("<br>")}</p><strong>${dollars(row.grand_total)}</strong><div class="admin-inbox-actions">${quoteStatusControl(row)}${quotationActions(row)}</div></article>`).join("") : '<div class="empty-state"><h2>No quotations match</h2><p>Adjust the filters or create a new quotation.</p></div>';
  quotationPage = renderBusinessPagination(host, data, quotationPage, (page) => { quotationPage = page; return loadQuotations(); });
  host.querySelectorAll("[data-quote-status]").forEach((select) => select.addEventListener("change", async () => {
    if (!select.value) return;
    try { await api(`/api/admin/quotations/${encodeURIComponent(select.dataset.quoteStatus)}/status`, { method: "PATCH", body: { status: select.value } }); }
    catch (error) { notify(error.message, true); await loadQuotations(); return; }
    notify("Quotation status saved.");
    await loadQuotations();
  }));
  host.querySelectorAll("[data-quote-duplicate]").forEach((button) => button.addEventListener("click", async () => {
    try { const revised = await api(`/api/admin/quotations/${encodeURIComponent(button.dataset.quoteDuplicate)}/duplicate`, { method: "POST" }); await loadQuotations(); notify(`Created ${revised.quotation_number} as a new draft. The previous quotation is preserved.`); }
    catch (error) { notify(error.message, true); }
  }));
  host.querySelectorAll("[data-quote-convert]").forEach((button) => button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      const order = await api(`/api/admin/quotations/${encodeURIComponent(button.dataset.quoteConvert)}/convert-to-order`, { method: "POST" });
      await loadQuotations();
      notify(order.already_converted ? `This quotation already has order ${order.id}.` : `Sales order ${order.id} created.`);
    } catch (error) { notify(error.message, true); button.disabled = false; }
  }));
  host.querySelectorAll("[data-quote-edit]").forEach((button) => button.addEventListener("click", async () => {
    try {
      const quote = await api(`/api/admin/quotations/${encodeURIComponent(button.dataset.quoteEdit)}`);
      await fillBusinessSelects(); await loadTaxSettings();
      editingQuoteId = quote.id;
      $("quotation-form").reset(); $("quote-items").replaceChildren();
      $("quote-customer").value = quote.customer_id;
      $("quote-valid-until").value = quote.valid_until || "";
      $("quote-discount").value = quote.additional_discount_amount || "0";
      $("quote-tax-rate").value = quote.tax_rate_percent;
      $("quote-tax-mode").value = quote.tax_mode;
      $("quote-notes").value = quote.notes || "";
      quote.items.forEach((item) => addQuoteLine(item.product_id || "", item.quantity, item.unit_price, item.discount_percent));
      $("quotation-form").querySelector("h3").textContent = `Edit ${quote.quotation_number}`;
      $("save-quotation").textContent = "Save quotation";
      $("quotation-form").classList.remove("hidden"); updateQuotePreview();
      $("quotation-form").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (error) { notify(error.message, true); }
  }));
  host.querySelectorAll("[data-quote-print]").forEach((button) => button.addEventListener("click", async () => {
    const printWindow = window.open("", "_blank", "width=900,height=900");
    if (!printWindow) { notify("Allow pop-ups to print this quotation.", true); return; }
    printWindow.document.write("<!doctype html><title>Preparing quotation…</title><p style='font:16px Arial;padding:32px'>Preparing quotation for printing…</p>");
    try {
      const [quote, taxSettings] = await Promise.all([
        api(`/api/admin/quotations/${encodeURIComponent(button.dataset.quotePrint)}`),
        api("/api/admin/tax-settings"),
      ]);
      printQuotation(quote, printWindow, taxSettings);
    }
    catch (error) { printWindow.close(); notify(error.message, true); }
  }));
  } catch (error) {
    if (requestVersion !== quotationRequestVersion) return;
    count.textContent = "Could not load quotations";
    listError("admin-quotations-list", error.message);
    throw error;
  }
}

async function loadLeads() {
  const query = new URLSearchParams({ q: $("leads-search").value.trim(), status: $("leads-status").value, source: $("leads-source").value, page: String(leadPage), per_page: String(businessPageSize) });
  const data = await api(`/api/admin/leads?${query}`);
  const lastPage = Math.max(1, Math.ceil(data.total / businessPageSize));
  if (leadPage > lastPage) { leadPage = lastPage; return loadLeads(); }
  const host = $("admin-leads-list");
  host.innerHTML = data.records.length ? data.records.map((row) => `<article class="admin-inbox-item"><h3>${escapeHtml(row.name)} · ${escapeHtml(row.source)}</h3><p>${escapeHtml(row.phone)}${row.email ? ` · ${escapeHtml(row.email)}` : ""} · ${escapeHtml(dateText(row.created_at))}</p><p><strong>${escapeHtml(row.subject || "Enquiry")}</strong><br>${escapeHtml(row.message || "")}</p><label class="field-label">Status<select class="input admin-status-select" data-lead-status="${escapeHtml(row.id)}">${BUSINESS_STATUSES.filter((item) => row.customer_id || item !== "Converted").map((item) => `<option${row.status === item ? " selected" : ""}>${item}</option>`).join("")}</select></label><div class="admin-form-actions"><input class="input" data-lead-note="${escapeHtml(row.id)}" maxlength="2000" placeholder="Add a call or contact note" /><button class="button button-outline-dark" type="button" data-save-lead-note="${escapeHtml(row.id)}">Save note</button><button class="button button-outline-dark" type="button" data-lead-history="${escapeHtml(row.id)}">View contact history</button>${row.customer_id ? "<span>Customer linked</span>" : `<button class="button button-outline-dark" type="button" data-convert-lead="${escapeHtml(row.id)}">Convert to customer</button>`}</div><p>${escapeHtml(row.notes || "")}</p><div class="admin-lead-history" data-lead-history-list="${escapeHtml(row.id)}"></div></article>`).join("") : '<div class="empty-state"><h2>No matching enquiries</h2><p>Website enquiries will appear here when the database is connected.</p></div>';
  leadPage = renderBusinessPagination(host, data, leadPage, (page) => { leadPage = page; return loadLeads(); });
  host.querySelectorAll("[data-lead-status]").forEach((select) => select.addEventListener("change", async () => {
    try { await api(`/api/admin/leads/${encodeURIComponent(select.dataset.leadStatus)}`, { method: "PUT", body: { status: select.value } }); notify("Lead status saved."); }
    catch (error) { notify(error.message, true); await loadLeads(); }
  }));
  host.querySelectorAll("[data-convert-lead]").forEach((button) => button.addEventListener("click", async () => {
    try { const result = await api(`/api/admin/leads/${encodeURIComponent(button.dataset.convertLead)}/convert`, { method: "POST" }); syncCustomerSelectOption(result.customer); await loadLeads(); notify(result.already_converted ? "This enquiry is already linked to a customer." : "Customer created and linked. Enquiry history is preserved."); }
    catch (error) { notify(error.message, true); }
  }));
  host.querySelectorAll("[data-save-lead-note]").forEach((button) => button.addEventListener("click", async () => {
    const input = host.querySelector(`[data-lead-note="${CSS.escape(button.dataset.saveLeadNote)}"]`);
    const details = input.value.trim();
    if (!details) return;
    try { await api(`/api/admin/leads/${encodeURIComponent(button.dataset.saveLeadNote)}/activities`, { method: "POST", body: { activity_type: "Note", details } }); input.value = ""; await loadLeads(); notify("Contact note saved."); }
    catch (error) { notify(error.message, true); }
  }));
  host.querySelectorAll("[data-lead-history]").forEach((button) => button.addEventListener("click", async () => {
    try {
      const lead = await api(`/api/admin/leads/${encodeURIComponent(button.dataset.leadHistory)}`);
      const history = host.querySelector(`[data-lead-history-list="${CSS.escape(lead.id)}"]`);
      history.innerHTML = lead.activities.length ? `<h4>Contact history</h4>${lead.activities.map((item) => `<p>${escapeHtml(item.activity_type)} · ${escapeHtml(dateText(item.created_at))} · ${escapeHtml(item.details)}</p>`).join("")}` : "<p>No contact notes have been recorded.</p>";
      history.innerHTML += lead.followups.length ? `<h4>Follow-ups</h4>${lead.followups.map((item) => `<p>${escapeHtml(dateText(item.due_at))} · ${escapeHtml(item.status)} · ${escapeHtml(item.notes)}</p>`).join("")}` : "";
    } catch (error) { notify(error.message, true); }
  }));
}

async function loadFollowups() {
  const period = $("followups-period").value;
  const data = await api(`/api/admin/followups?period=${encodeURIComponent(period)}&page=${followupPage}&per_page=${businessPageSize}`);
  const lastPage = Math.max(1, Math.ceil(data.total / businessPageSize));
  if (followupPage > lastPage) { followupPage = lastPage; return loadFollowups(); }
  const host = $("admin-followups-list");
  host.innerHTML = data.records.length ? data.records.map((row) => `<article class="admin-inbox-item"><h3>${escapeHtml(dateText(row.due_at))} · ${escapeHtml(row.status)}</h3><p>${escapeHtml(row.notes || "Follow-up")}</p><div class="admin-inbox-actions">${row.status === "Pending" ? `<label class="field-label">Reschedule<input class="input" type="datetime-local" data-followup-date="${escapeHtml(row.id)}" value="${escapeHtml(new Date(row.due_at).toISOString().slice(0, 16))}" /></label><button class="button button-outline-dark" type="button" data-followup-reschedule="${escapeHtml(row.id)}">Save new date</button><button class="button button-outline-dark" type="button" data-followup-done="${escapeHtml(row.id)}">Mark completed</button>` : ""}</div></article>`).join("") : `<div class="empty-state"><h2>No ${escapeHtml(period)} follow-ups</h2><p>New due dates will appear here.</p></div>`;
  followupPage = renderBusinessPagination(host, data, followupPage, (page) => { followupPage = page; return loadFollowups(); });
  host.querySelectorAll("[data-followup-done]").forEach((button) => button.addEventListener("click", async () => {
    try { await api(`/api/admin/followups/${encodeURIComponent(button.dataset.followupDone)}`, { method: "PUT", body: { status: "Completed" } }); await loadFollowups(); notify("Follow-up marked completed."); }
    catch (error) { notify(error.message, true); }
  }));
  host.querySelectorAll("[data-followup-reschedule]").forEach((button) => button.addEventListener("click", async () => {
    const input = host.querySelector(`[data-followup-date="${CSS.escape(button.dataset.followupReschedule)}"]`);
    if (!input.value) return;
    try { await api(`/api/admin/followups/${encodeURIComponent(button.dataset.followupReschedule)}`, { method: "PUT", body: { due_at: new Date(input.value).toISOString() } }); await loadFollowups(); notify("Follow-up date updated."); }
    catch (error) { notify(error.message, true); }
  }));
}

async function loadTaxSettings() {
  const data = await api("/api/admin/tax-settings");
  $("gst-enabled").checked = data.gst_enabled;
  $("gst-rate").value = data.gst_rate_percent;
  $("gst-mode").value = data.gst_mode;
  $("gstin").value = data.gstin || "";
  $("quote-tax-rate").value = data.gst_enabled ? data.gst_rate_percent : "0";
  $("quote-tax-mode").value = data.gst_mode;
  updateQuotePreview();
}

async function loadQuotationSettings() {
  quoteSettings = await api("/api/admin/quotation-settings");
  $("quotation-currency").value = quoteSettings.currency || "INR";
  $("quotation-default-notes").value = quoteSettings.default_notes || "";
  $("quotation-footer").value = quoteSettings.footer || "";
  $("quote-discount-currency").textContent = quoteSettings.currency || "INR";
}

async function loadBusinessPanel(name) {
  try {
    if (name === "products") await loadProductsPage();
    if (name === "orders") await loadOrders();
    if (name === "categories") await loadCategories();
    if (name === "customers") await loadCustomers();
    if (name === "quotations") { await fillBusinessSelects(); await loadQuotationSettings(); await loadQuotations(); }
    if (name === "leads") await loadLeads();
    if (name === "followups") { await fillBusinessSelects(); await loadFollowups(); }
    if (name === "tax-settings") await loadTaxSettings();
    if (name === "quotation-settings") await loadQuotationSettings();
  } catch (error) {
    const target = { orders: "admin-orders-list", categories: "admin-categories-list", customers: "admin-customers-list", quotations: "admin-quotations-list", leads: "admin-leads-list", followups: "admin-followups-list" }[name];
    if (target) listError(target, error.message);
    else if (name === "quotation-settings") fieldMessage("quotation-settings-error", error.message, true);
    else fieldMessage("tax-settings-error", error.message, true);
  }
}

const PANEL_META = {
  overview: ["BUSINESS OVERVIEW", "Dashboard", "A clear view of today’s work and recent customer activity."],
  products: ["PRODUCTS & CATALOG", "Products", "Search, update, and organize the furniture shown in your shop."],
  categories: ["PRODUCTS & CATALOG", "Categories", "Group furniture so customers and staff can find it easily."],
  quotations: ["CUSTOMER PRICING", "Quotations", "Prepare, update, and print customer quotations."],
  customers: ["CUSTOMER RECORDS", "Customers", "Keep contact details and customer history together."],
  leads: ["ENQUIRIES & LEADS", "Enquiries and leads", "Review questions, record contact notes, and plan next steps."],
  followups: ["ENQUIRIES & LEADS", "Follow-ups", "See due work and keep promised callbacks on schedule."],
  orders: ["ONLINE ORDERS", "Online orders", "Review checkout requests and update their progress."],
  settings: ["BUSINESS SETTINGS", "Business and contact details", "Keep the store’s public details up to date."],
  "tax-settings": ["BUSINESS SETTINGS", "GST / tax settings", "Set the tax default used for new quotations."],
  "quotation-settings": ["BUSINESS SETTINGS", "Quotation settings", "Choose the currency and default text shown on quotations."],
  homepage: ["BUSINESS SETTINGS", "Homepage", "Update the welcome message and main photo."],
  discounts: ["BUSINESS SETTINGS", "Offers", "Set the current automatic offer for eligible furniture."],
  password: ["BUSINESS SETTINGS", "Account access", "Change the password used to protect this workspace."],
};

async function navigatePanel(name, { load = true } = {}) {
  if (!PANEL_META[name]) return;
  document.querySelectorAll("[data-panel]").forEach((panel) => show(panel, panel.dataset.panel === name));
  document.querySelectorAll("[data-panel-link]").forEach((button) => {
    const active = button.dataset.panelLink === name;
    button.classList.toggle("active", active);
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  const [kicker, title, subtitle] = PANEL_META[name];
  $("admin-page-kicker").textContent = kicker;
  $("admin-page-title").textContent = title;
  $("admin-page-subtitle").textContent = subtitle;
  $("admin-sidebar").classList.remove("is-open");
  $("admin-menu-toggle").setAttribute("aria-expanded", "false");
  if (!load) return;
  if (name === "overview") await loadBusinessSummary();
  else await loadBusinessPanel(name);
}

async function prepareNewQuotation() {
  try {
    await fillBusinessSelects();
    await loadQuotationSettings();
    editingQuoteId = null;
    $("quotation-form").reset(); $("quote-items").replaceChildren();
    $("quotation-form").querySelector("h3").textContent = "New quotation";
    $("save-quotation").textContent = "Save draft";
    $("quote-notes").value = quoteSettings.default_notes || "";
    await loadTaxSettings();
    $("quote-valid-until").value = new Date(Date.now() + 30 * 86400000).toISOString().slice(0, 10);
    $("quotation-form").classList.remove("hidden"); fieldMessage("quotation-error"); addQuoteLine();
    $("quotation-form").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (error) { fieldMessage("quotation-error", error.message, true); }
}

async function initialize() {
  $("admin-login-form").addEventListener("submit", async (event) => {
    event.preventDefault(); const button = $("login-button"); setBusy(button, true, "Checking…");
    try {
      await api("/api/admin/login", { method: "POST", body: { password: $("admin-password").value } });
      $("admin-password").value = ""; await loadDashboard(); showDashboard(); notify("You are signed in. Changes are saved to the website.");
    } catch (error) { fieldMessage("login-error", error.message, true); }
    finally { setBusy(button, false); }
  });
  $("toggle-admin-password").addEventListener("click", () => {
    const input = $("admin-password"); input.type = input.type === "password" ? "text" : "password";
    $("toggle-admin-password").textContent = input.type === "password" ? "Show" : "Hide";
  });
  $("admin-logout").addEventListener("click", async () => { try { await api("/api/admin/logout", { method: "POST" }); } finally { showLogin("You are signed out."); } });
  $("product-form").addEventListener("submit", saveProduct);
  $("add-product").addEventListener("click", () => openProduct());
  $("cancel-product").addEventListener("click", () => show($("product-form"), false));
  $("close-product-form").addEventListener("click", () => show($("product-form"), false));
  $("product-images").addEventListener("change", async (event) => {
    const files = Array.from(event.currentTarget.files || []); event.currentTarget.value = "";
    const button = $("save-product"); setBusy(button, true, "Uploading photos…");
    try { for (const file of files) activeImages.push(await uploadPhoto(file, "product")); renderImagePreview(); fieldMessage("product-error"); }
    catch (error) { fieldMessage("product-error", error.message, true); }
    finally { setBusy(button, false); }
  });
  $("add-product-image-link").addEventListener("click", () => {
    try {
      const source = normalizeProductImageLink($("product-image-url").value);
      if (activeImages.includes(source)) throw new Error("This image is already added.");
      if (activeImages.length >= 12) throw new Error("A product can have up to 12 photos.");
      activeImages.push(source);
      $("product-image-url").value = "";
      renderImagePreview();
      fieldMessage("product-image-link-error");
      fieldMessage("product-error");
    } catch (error) { fieldMessage("product-image-link-error", error.message, true); }
  });
  $("home-hero-image").addEventListener("change", async (event) => {
    const file = event.currentTarget.files?.[0]; if (!file) return;
    fieldMessage("homepage-error", "Uploading homepage photo…");
    try { homepageImage = await uploadPhoto(file, "homepage"); setHomepagePreview(homepageImage, "New homepage photo"); fieldMessage("homepage-error", "Photo uploaded. Save homepage to publish it."); }
    catch (error) { fieldMessage("homepage-error", error.message, true); }
  });
  ["product-price", "product-sale-price"].forEach((id) => $(id).addEventListener("input", updateSalePreview));
  $("admin-product-search").addEventListener("input", () => {
    productPage = 1;
    clearTimeout(productSearchTimer);
    productSearchTimer = setTimeout(() => loadProductsPage().catch((error) => listError("products-error", error.message)), 250);
  });
  ["admin-product-filter", "admin-product-category-filter"].forEach((id) => $(id).addEventListener("change", () => {
    productPage = 1;
    loadProductsPage().catch((error) => listError("products-error", error.message));
  }));
  $("products-previous").addEventListener("click", () => {
    productPage = Math.max(1, productPage - 1);
    loadProductsPage().catch((error) => listError("products-error", error.message));
  });
  $("products-next").addEventListener("click", () => {
    productPage += 1;
    loadProductsPage().catch((error) => listError("products-error", error.message));
  });
  document.querySelectorAll("[data-panel-link]").forEach((button) => button.addEventListener("click", () => {
    navigatePanel(button.dataset.panelLink);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }));
  document.querySelectorAll("[data-quick]").forEach((button) => button.addEventListener("click", async () => {
    const task = button.dataset.quick;
    if (task === "add") { await navigatePanel("products", { load: false }); await openProduct(); }
    else if (task === "create-quotation") { await navigatePanel("quotations"); await prepareNewQuotation(); }
    else await navigatePanel(task);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }));
  $("admin-menu-toggle").addEventListener("click", () => {
    const sidebar = $("admin-sidebar");
    const open = sidebar.classList.toggle("is-open");
    $("admin-menu-toggle").setAttribute("aria-expanded", String(open));
  });

  $("category-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    try {
      await api("/api/admin/categories", { method: "POST", body: { name: $("category-name").value.trim(), description: $("category-description").value.trim() } });
      form.reset(); fieldMessage("category-error"); await loadCategories(); notify("Category added.");
    } catch (error) { fieldMessage("category-error", error.message, true); }
  });
  $("customer-add-toggle").addEventListener("click", () => {
    const form = $("customer-form");
    const opening = form.classList.contains("hidden");
    form.classList.toggle("hidden", !opening);
    $("customer-add-toggle").setAttribute("aria-expanded", String(opening));
    if (opening) $("customer-name").focus();
  });
  $("customer-cancel").addEventListener("click", () => {
    $("customer-form").reset();
    $("customer-form").classList.add("hidden");
    $("customer-add-toggle").setAttribute("aria-expanded", "false");
    fieldMessage("customer-error");
  });
  $("customer-form").addEventListener("submit", async (event) => {
    event.preventDefault(); const form = event.currentTarget; const button = form.querySelector('[type="submit"]'); setBusy(button, true, "Saving customer...");
    try {
      const result = await api("/api/admin/customers", { method: "POST", body: { name: $("customer-name").value.trim(), phone: $("customer-phone").value.trim(), email: $("customer-email").value.trim(), city: $("customer-city").value.trim(), address: $("customer-address").value.trim(), notes: $("customer-notes").value.trim() } });
      syncCustomerSelectOption(result);
      form.reset(); form.classList.add("hidden"); $("customer-add-toggle").setAttribute("aria-expanded", "false");
      $("customers-search").value = result.name;
      clearTimeout(customerSearchTimer);
      customerPage = 1; fieldMessage("customer-error"); await loadCustomers();
      const profileButton = $("admin-customers-list").querySelector(`[data-customer-history="${CSS.escape(result.id)}"]`);
      if (result.already_exists) {
        notify(profileButton ? "That phone number already belongs to a customer. Opened the existing profile." : "That phone number already belongs to an existing customer.");
      } else notify("Customer saved.");
      profileButton?.click();
    } catch (error) { fieldMessage("customer-error", error.message, true); }
    finally { setBusy(button, false); }
  });
  $("customers-search").addEventListener("input", () => {
    customerPage = 1;
    clearTimeout(customerSearchTimer);
    customerSearchTimer = setTimeout(() => loadCustomers().catch((error) => listError("admin-customers-list", error.message)), 200);
  });
  $("customers-show-archived").addEventListener("change", () => {
    customerPage = 1;
    loadCustomers().catch((error) => listError("admin-customers-list", error.message));
  });

  $("new-quotation").addEventListener("click", prepareNewQuotation);
  $("quote-add-line").addEventListener("click", () => addQuoteLine());
  $("cancel-quotation").addEventListener("click", () => { editingQuoteId = null; $("quotation-form").classList.add("hidden"); });
  ["quote-discount", "quote-tax-rate", "quote-tax-mode"].forEach((id) => $(id).addEventListener("input", updateQuotePreview));
  $("quote-tax-mode").addEventListener("change", updateQuotePreview);
  $("quotation-form").addEventListener("submit", async (event) => {
    event.preventDefault(); const button = $("save-quotation"); setBusy(button, true, "Calculating and saving…");
    try {
      const items = [...document.querySelectorAll(".admin-quote-line")].map((row) => ({ product_id: Number(row.querySelector(".quote-product").value), quantity: Number(row.querySelector(".quote-quantity").value), unit_price: row.querySelector(".quote-unit-price").value, discount_percent: row.querySelector(".quote-item-discount").value || "0" }));
      if (!$("quote-customer").value) throw new Error("Choose a customer first.");
      if (items.some((item) => !item.product_id)) throw new Error("Choose a product on each quotation line.");
      const endpoint = editingQuoteId ? `/api/admin/quotations/${encodeURIComponent(editingQuoteId)}` : "/api/admin/quotations";
      await api(endpoint, { method: editingQuoteId ? "PUT" : "POST", body: { customer_id: $("quote-customer").value, valid_until: $("quote-valid-until").value || null, items, discount_amount: $("quote-discount").value || "0", tax_rate_percent: $("quote-tax-rate").value || "0", tax_mode: $("quote-tax-mode").value, notes: $("quote-notes").value.trim() } });
      const wasEditing = Boolean(editingQuoteId); editingQuoteId = null;
      $("quotation-form").reset(); $("quotation-form").classList.add("hidden"); await loadQuotations(); notify(wasEditing ? "Draft quotation updated." : "Quotation saved as a draft.");
    } catch (error) { fieldMessage("quotation-error", error.message, true); }
    finally { setBusy(button, false); }
  });
  $("quotations-search").addEventListener("input", () => { quotationPage = 1; scheduleQuotationLoad(250); });
  ["quotations-status", "quotations-from", "quotations-to", "quotations-min-total", "quotations-max-total"].forEach((id) => $(id).addEventListener("change", () => { quotationPage = 1; scheduleQuotationLoad(); }));
  $("quotations-clear").addEventListener("click", () => {
    ["quotations-search", "quotations-status", "quotations-from", "quotations-to", "quotations-min-total", "quotations-max-total"].forEach((id) => { $(id).value = ""; });
    quotationPage = 1;
    scheduleQuotationLoad();
  });

  ["leads-search", "leads-status", "leads-source"].forEach((id) => $(id).addEventListener(id.endsWith("search") ? "input" : "change", () => { leadPage = 1; loadLeads().catch((error) => listError("admin-leads-list", error.message)); }));
  $("leads-refresh").addEventListener("click", () => loadBusinessPanel("leads"));
  $("lead-form").addEventListener("submit", async (event) => {
    event.preventDefault(); const form = event.currentTarget; const button = form.querySelector('[type="submit"]'); setBusy(button, true, "Saving enquiry…");
    try {
      await api("/api/admin/leads", { method: "POST", body: { name: $("lead-name").value.trim(), phone: $("lead-phone").value.trim(), source: $("lead-source-input").value, assigned_to: $("lead-assigned").value.trim(), message: $("lead-message").value.trim(), notes: $("lead-notes").value.trim() } });
      form.reset(); leadPage = 1; fieldMessage("lead-form-error"); await loadLeads(); notify("Enquiry saved.");
    } catch (error) { fieldMessage("lead-form-error", error.message, true); }
    finally { setBusy(button, false); }
  });
  $("followups-period").addEventListener("change", () => { followupPage = 1; loadFollowups().catch((error) => listError("admin-followups-list", error.message)); });
  $("followups-refresh").addEventListener("click", () => loadBusinessPanel("followups"));
  $("followup-form").addEventListener("submit", async (event) => {
    event.preventDefault(); const form = event.currentTarget; const customerId = $("followup-customer").value, leadId = $("followup-lead").value;
    if (!customerId && !leadId) return fieldMessage("followup-error", "Choose a customer or lead.", true);
    const button = event.currentTarget.querySelector('[type="submit"]'); setBusy(button, true, "Scheduling…");
    try {
      await api("/api/admin/followups", { method: "POST", body: { customer_id: customerId || null, lead_id: leadId || null, due_at: new Date($("followup-due").value).toISOString(), notes: $("followup-notes").value.trim() } });
      form.reset(); followupPage = 1; fieldMessage("followup-error"); await loadFollowups(); notify("Follow-up scheduled.");
    } catch (error) { fieldMessage("followup-error", error.message, true); }
    finally { setBusy(button, false); }
  });
  $("tax-settings-form").addEventListener("submit", async (event) => {
    event.preventDefault(); const button = event.currentTarget.querySelector('[type="submit"]'); setBusy(button, true, "Saving tax defaults…");
    try {
      await api("/api/admin/tax-settings", { method: "PUT", body: { gst_enabled: $("gst-enabled").checked, gst_rate_percent: $("gst-rate").value, gst_mode: $("gst-mode").value, gstin: $("gstin").value.trim() } });
      fieldMessage("tax-settings-error"); notify("Quotation tax defaults saved.");
    } catch (error) { fieldMessage("tax-settings-error", error.message, true); }
    finally { setBusy(button, false); }
  });
  $("quotation-settings-form").addEventListener("submit", async (event) => {
    event.preventDefault(); const button = event.currentTarget.querySelector('[type="submit"]'); setBusy(button, true, "Saving quotation settings…");
    try {
      quoteSettings = await api("/api/admin/quotation-settings", { method: "PUT", body: { currency: $("quotation-currency").value.trim().toUpperCase(), default_notes: $("quotation-default-notes").value.trim(), footer: $("quotation-footer").value.trim() } });
      $("quote-discount-currency").textContent = quoteSettings.currency;
      fieldMessage("quotation-settings-error"); notify("Quotation settings saved.");
    } catch (error) { fieldMessage("quotation-settings-error", error.message, true); }
    finally { setBusy(button, false); }
  });
  $("homepage-form").addEventListener("submit", async (event) => {
    event.preventDefault(); const button = $("save-homepage"); setBusy(button, true, "Saving homepage…");
    try {
      const body = { homepage_heading: $("home-heading").value.trim(), hero_description: $("home-description").value.trim(), hero_cta_text: $("home-cta-text").value.trim(), hero_cta_url: "/shop.html", hero_image: homepageImage.split("?", 1)[0], new_arrivals_enabled: $("home-new-enabled").checked, special_offers_enabled: $("home-offers-enabled").checked };
      settings = await api("/api/admin/settings", { method: "PUT", body }); homepageImage = settings.hero_image + `?v=${Date.now()}`; setHomepagePreview(homepageImage, "Saved homepage photo"); fieldMessage("homepage-error"); notify("Homepage changes saved.");
    } catch (error) { fieldMessage("homepage-error", error.message, true); }
    finally { setBusy(button, false); }
  });
  $("settings-form").addEventListener("submit", async (event) => {
    event.preventDefault(); const button = $("save-settings"); setBusy(button, true, "Saving store details…");
    try {
      settings = await api("/api/admin/settings", { method: "PUT", body: { business_name: $("setting-name").value.trim(), whatsapp_number: $("setting-whatsapp").value.replace(/\D/g, ""), phone: $("setting-whatsapp").value.trim(), email: $("setting-email").value.trim(), business_hours: $("setting-hours").value.trim(), address: $("setting-address").value.trim() } });
      fieldMessage("settings-error"); notify("Store details saved.");
    } catch (error) { fieldMessage("settings-error", error.message, true); }
    finally { setBusy(button, false); }
  });
  $("discount-form").addEventListener("submit", async (event) => {
    event.preventDefault(); const button = event.submitter || $("discount-form").querySelector("[type=submit]"); setBusy(button, true, "Saving offers…");
    try {
      discounts = await api("/api/admin/discounts", { method: "PUT", body: { max_discount_percent: Number($("max-discount-percent").value) } });
      fieldMessage("discount-error"); notify("Offers saved.");
    } catch (error) { fieldMessage("discount-error", error.message, true); }
    finally { setBusy(button, false); }
  });
  $("password-form").addEventListener("submit", async (event) => {
    event.preventDefault(); const next = $("new-password").value;
    if (next !== $("confirm-password").value) return fieldMessage("password-error", "The new passwords do not match.", true);
    const button = $("save-password"); setBusy(button, true, "Updating password…");
    try { await api("/api/admin/change-password", { method: "POST", body: { current_password: $("current-password").value, new_password: next } }); $("password-form").reset(); fieldMessage("password-error"); notify("Password changed successfully."); }
    catch (error) { fieldMessage("password-error", error.message, true); }
    finally { setBusy(button, false); }
  });
  $("use-master-recovery").addEventListener("click", () => {
    recoveryFromDashboard = true;
    show($("admin-app-view"), false);
    show($("admin-recovery-view"), true);
    $("recovery-form").reset(); fieldMessage("recovery-error");
  });
  $("orders-refresh")?.addEventListener("click", async () => { try { await loadOrders(); } catch (e) { fieldMessage("orders-error", e.message, true); } });
  $("orders-filter")?.addEventListener("change", async () => { orderPage = 1; try { await loadOrders(); } catch (e) { fieldMessage("orders-error", e.message, true); } });
  $("enquiries-refresh")?.addEventListener("click", async () => { try { enquiryPage = 1; await fetchEnquiries(); renderEnquiries(); } catch (error) { fieldMessage("enquiries-error", error.message, true); } });
  $("enquiries-previous")?.addEventListener("click", async () => { if (enquiryPage > 1) { enquiryPage--; await fetchEnquiries(); renderEnquiries(); } });
  $("enquiries-next")?.addEventListener("click", async () => { if (enquiryPage * 20 < enquiryTotal) { enquiryPage++; await fetchEnquiries(); renderEnquiries(); } });
  $("show-recovery").addEventListener("click", () => { recoveryFromDashboard = false; show($("admin-login-view"), false); show($("admin-recovery-view"), true); });
  $("cancel-recovery").addEventListener("click", () => {
    show($("admin-recovery-view"), false);
    if (recoveryFromDashboard) { recoveryFromDashboard = false; showDashboard(); }
    else show($("admin-login-view"), true);
  });
  $("recovery-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if ($("recovery-new-password").value !== $("recovery-confirm-password").value) return fieldMessage("recovery-error", "The new passwords do not match.", true);
    const button = $("recovery-submit"); setBusy(button, true, "Changing password…");
    try {
      // Recovery passwords are secrets, not search text; preserve intentional spaces.
      const result = await api("/api/admin/recover", { method: "POST", body: { recovery_password: $("recovery-secret").value, new_password: $("recovery-new-password").value } });
      $("recovery-form").reset(); recoveryFromDashboard = false; showDashboard(); await loadDashboard();
      if (result.recovery_code) alert(`Password changed. Save this replacement recovery code now; it will only be shown once:\n\n${result.recovery_code}`);
      notify(result.recovered_with_master_password ? "Admin password reset. Your master recovery password is still active." : "Password changed. Your replacement recovery code was shown once.");
    } catch (error) { fieldMessage("recovery-error", error.message, true); }
    finally { setBusy(button, false); }
  });

  $("admin-first-setup-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const password = $("first-admin-password").value;
    if (password !== $("first-admin-confirm").value) return fieldMessage("first-admin-error", "The passwords do not match.", true);
    const masterPassword = $("first-admin-master-password").value;
    if (masterPassword !== $("first-admin-master-confirm").value) return fieldMessage("first-admin-error", "The master recovery passwords do not match.", true);
    if (password === masterPassword) return fieldMessage("first-admin-error", "Choose different Admin and master recovery passwords.", true);
    const button = $("first-admin-submit"); setBusy(button, true, "Saving password…");
    try {
      const result = await api("/api/admin/setup", { method: "POST", body: { password, master_password: masterPassword } });
      $("admin-first-setup-form").reset();
      await loadDashboard(); showDashboard();
      alert(`Admin and master recovery passwords saved. Store this one-time backup code somewhere private. It is shown only once:\n\n${result.recovery_code}`);
      notify("Admin setup is complete.");
    } catch (error) { fieldMessage("first-admin-error", error.message, true); }
    finally { setBusy(button, false); }
  });

  try {
    const status = await api("/api/admin/status");
    if (!status.initialized) showFirstAdminSetup();
    else if (status.authenticated) { await loadDashboard(); showDashboard(); }
  } catch (error) { fieldMessage("login-error", error.message || "The store server is not reachable. Run start-server.bat and open http://127.0.0.1:8000/admin.html.", true); }
}

initialize().catch((error) => { console.error(error); showLogin("The admin page could not connect to the store server. Start the FastAPI server and refresh."); });
