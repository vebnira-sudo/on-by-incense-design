import {
  addToCart,
  activeSale,
  api,
  currentPrice,
  bootChrome,
  cartItemsForQuote,
  escapeHtml,
  getCart,
  isAvailableForSale,
  money,
  productCard,
  productPriceMarkup,
  productVisual,
  saveCart,
  setCartQuantity,
  toast,
} from "./store.js";
import { initScrollReveals } from "./motion.js";

let settings = {};
let productCache = [];
let productLoadError = "";

function byId(id) {
  return document.getElementById(id);
}

function setMeta(name, value) {
  let meta = document.querySelector('meta[name="' + name + '"]');
  if (!meta) {
    meta = document.createElement("meta");
    meta.name = name;
    document.head.appendChild(meta);
  }
  meta.content = value;
}

function setBusinessJsonLd() {
  const schema = {
    "@context": "https://schema.org",
    "@type": "FurnitureStore",
    name: settings.business_name || "ON BY INCENSE DESIGN",
    description:
      settings.tagline ||
      "Imported & Indian Furniture | Interior Design Studio",
    address: {
      "@type": "PostalAddress",
      streetAddress:
        settings.address || "7/27, Block 7, Kirti Nagar Industrial Area",
      addressLocality: "New Delhi",
      postalCode: "110015",
      addressCountry: "IN",
    },
    openingHours: "Mo-Su 09:00-21:00",
  };
  if (settings.email) schema.email = settings.email;
  let element = document.getElementById("business-jsonld");
  if (!element) {
    element = document.createElement("script");
    element.type = "application/ld+json";
    element.id = "business-jsonld";
    document.head.appendChild(element);
  }
  element.textContent = JSON.stringify(schema);
}

function whatsappNumber() {
  const digits = String(settings.whatsapp_number || "+91 92172 99927").replace(/\D/g, "");
  return digits.length === 10 ? "91" + digits : digits;
}

function setWhatsAppLinks() {
  document.querySelectorAll("[data-whatsapp]").forEach(function (anchor) {
    anchor.href = "https://wa.me/" + whatsappNumber();
  });
}

function setHeroHeading() {
  const target = byId("hero-heading");
  if (!target || !settings.homepage_heading) return;
  const heading = String(settings.homepage_heading).trim();
  const parts = heading.split(/\s+/);
  const last = parts.pop() || "";
  target.innerHTML =
    escapeHtml(parts.join(" ")) +
    (parts.length ? " " : "") +
    "<em>" +
    escapeHtml(last) +
    "</em>";
}

function safeStoreHref(value, fallback) {
  const href = String(value || "").trim();
  if (href.startsWith("/") && !href.startsWith("//")) return href;
  if (/^https:\/\//i.test(href)) return href;
  return fallback;
}

function configureHeroImage(value) {
  const heroArt = byId("hero-art");
  const heroImage = byId("hero-image");
  if (heroArt) heroArt.style.removeProperty("background-image");
  if (!heroImage) return;

  const clearHero = () => {
    heroImage.classList.remove("is-loaded");
    heroImage.removeAttribute("src");
    heroImage.removeAttribute("srcset");
    heroImage.removeAttribute("sizes");
    delete heroImage.dataset.expectedSrc;
    document.querySelector('link[data-home-hero-preload="true"]')?.remove();
  };
  const image = String(value || "").trim();
  const localImage = /^images\/[A-Za-z0-9 _().-]+\.(jpe?g|png|webp|avif)$/i.test(image);
  const rootRelativeImage = image.startsWith("/") && !image.startsWith("//");
  const remoteImage = /^https:\/\//i.test(image);
  if (!image || !(localImage || rootRelativeImage || remoteImage)) {
    clearHero();
    return;
  }

  let imageUrl;
  try {
    imageUrl = new URL(image, window.location.href).href;
  } catch (_error) {
    clearHero();
    return;
  }

  const matchesExpectedImage = () => {
    const expectedUrl = heroImage.dataset.expectedSrc;
    if (!expectedUrl || !heroImage.currentSrc) return false;
    try {
      return new URL(heroImage.currentSrc, window.location.href).href === expectedUrl;
    } catch (_error) {
      return false;
    }
  };
  const revealLoadedImage = () => {
    if (matchesExpectedImage() && heroImage.complete && heroImage.naturalWidth > 0) {
      heroImage.classList.add("is-loaded");
    }
  };

  if (heroImage.dataset.loadHandlersReady !== "true") {
    heroImage.addEventListener("load", revealLoadedImage);
    heroImage.addEventListener("error", () => {
      if (matchesExpectedImage()) heroImage.classList.remove("is-loaded");
    });
    heroImage.dataset.loadHandlersReady = "true";
  }

  if (heroImage.dataset.expectedSrc === imageUrl) {
    revealLoadedImage();
    return;
  }

  heroImage.classList.remove("is-loaded");
  heroImage.dataset.expectedSrc = imageUrl;
  document.querySelector('link[data-home-hero-preload="true"]')?.remove();
  const preload = document.createElement("link");
  preload.rel = "preload";
  preload.as = "image";
  preload.href = imageUrl;
  preload.fetchPriority = "high";
  preload.dataset.homeHeroPreload = "true";
  document.head.appendChild(preload);
  heroImage.removeAttribute("srcset");
  heroImage.removeAttribute("sizes");
  heroImage.src = imageUrl;
  revealLoadedImage();
}

function configureHomeContent() {
  const description = byId("hero-description");
  if (description && settings.hero_description) description.textContent = settings.hero_description;
  configureHeroImage(settings.hero_image);
  const cta = byId("hero-primary-cta");
  if (cta) {
    cta.href = safeStoreHref(settings.hero_cta_url, "/shop.html");
    if (settings.hero_cta_text && cta.firstChild) cta.firstChild.textContent = settings.hero_cta_text + " ";
  }
  const discount = settings.discounts || {};
  const percent = Number(discount.automatic_discount_percent);
  const offerActive = discount.automatic_discount_enabled === true && Number.isFinite(percent) && percent > 0;
  const offerSection = byId("home-auto-discount");
  if (offerSection) offerSection.classList.toggle("hidden", !offerActive);
  const promoCopy = byId("home-promo-copy");
  if (promoCopy && offerActive) promoCopy.textContent = percent + "% off eligible furniture. Applied automatically in your cart.";
  const address = byId("home-showroom-address");
  if (address && settings.address) address.textContent = settings.address;
  const hours = byId("home-showroom-hours");
  if (hours && settings.business_hours) hours.textContent = settings.business_hours;
}

function configureAboutContent() {
  const tagline = byId("about-tagline");
  if (tagline) tagline.textContent = settings.tagline || "Imported & Indian Furniture | Interior Design Studio";
  const address = String(settings.address || "7/27, Block 7, Kirti Nagar Industrial Area, New Delhi 110015").trim();
  const addressNode = byId("about-address");
  if (addressNode) addressNode.textContent = address;
  const hours = byId("about-hours");
  if (hours) hours.textContent = settings.business_hours || "Contact the showroom to confirm opening hours.";
  const mapLink = byId("about-map-link");
  if (mapLink) mapLink.href = "https://www.google.com/maps/search/?api=1&query=" + encodeURIComponent(address);
}

function wireAddButtons(products) {
  document.querySelectorAll("[data-add-to-cart]").forEach(function (button) {
    button.addEventListener("click", function () {
      const product = products.find(function (item) {
        return item.id === Number(button.dataset.addToCart);
      });
      if (!product) return;
      if (!isAvailableForSale(product)) return;
      addToCart(product.id, 1);
      toast(product.name + " added to your cart.", {
        label: "View Cart",
        href: "/cart.html",
      });
    });
  });
}

async function fetchProducts() {
  try {
    productCache = await api("/api/products");
    productLoadError = "";
    return productCache;
  } catch (error) {
    productCache = [];
    productLoadError =
      "The furniture list could not load from the store server. Run start-server.bat and open this page at http://127.0.0.1:8000, then try again.";
    console.error("Furniture catalog request failed", error);
    toast(productLoadError);
    return [];
  }
}

function pickDiverseProducts(products, count, excludedIds) {
  const remaining = products.filter((product) => !excludedIds.has(Number(product.id)));
  const categories = Array.from(new Set(remaining.map((product) => product.category)));
  const selected = [];
  while (remaining.length && selected.length < count) {
    let added = false;
    categories.forEach((category) => {
      if (selected.length >= count) return;
      const index = remaining.findIndex((product) => product.category === category);
      if (index < 0) return;
      selected.push(remaining.splice(index, 1)[0]);
      added = true;
    });
    if (!added) break;
  }
  return selected;
}

function renderHome(products) {
  const publicProducts = products.filter((product) => !product.is_demo);
  const productById = new Map(publicProducts.map((product) => [Number(product.id), product]));
  const pinnedFeatured = Array.isArray(settings.featured_products)
    ? settings.featured_products.map((id) => productById.get(Number(id))).filter(Boolean)
    : [];
  const featuredCandidates = pinnedFeatured.concat(publicProducts.filter((product) => product.featured));
  const featured = [];
  const seenIds = new Set();
  for (const product of featuredCandidates) {
    const id = Number(product.id);
    if (seenIds.has(id) || featured.length >= 4) continue;
    featured.push(product);
    seenIds.add(id);
  }
  if (featured.length < 4) {
    for (const product of pickDiverseProducts(publicProducts, 4 - featured.length, seenIds)) {
      featured.push(product);
      seenIds.add(Number(product.id));
    }
  }
  const offers = settings.special_offers_enabled
    ? pickDiverseProducts(publicProducts.filter((product) => activeSale(product)), 4, seenIds)
    : [];
  offers.forEach((product) => seenIds.add(Number(product.id)));
  const favorites = pickDiverseProducts(publicProducts.filter((product) => product.bestseller), 4, seenIds);
  favorites.forEach((product) => seenIds.add(Number(product.id)));
  const arrivals = settings.new_arrivals_enabled
    ? publicProducts
      .filter((product) => product.new_arrival && !seenIds.has(Number(product.id)))
      .sort((a, b) => Date.parse(b.created_at || 0) - Date.parse(a.created_at || 0))
      .slice(0, 4)
    : [];
  arrivals.forEach((product) => seenIds.add(Number(product.id)));
  const moreFurniture = pickDiverseProducts(publicProducts, 4, seenIds);
  const featuredSection = byId("home-featured-section");
  const showFeatured = featured.length > 0 || Boolean(productLoadError);
  if (featuredSection) featuredSection.classList.toggle("hidden", !showFeatured);
  if (byId("home-featured")) {
    byId("home-featured").innerHTML = featured.length
      ? featured.map(function (product) { return productCard(product, settings.discounts); }).join("")
      : productLoadError
        ? '<div class="empty-inline">' + escapeHtml(productLoadError) + ' <button class="button button-outline-dark" type="button" data-retry-products>Try again</button></div>'
        : "";
  }
  document.querySelectorAll("[data-retry-products]").forEach((button) => button.addEventListener("click", () => window.location.reload()));
  if (byId("home-bestsellers")) {
    const section = byId("home-bestsellers").closest(".bestseller-section");
    if (section) section.classList.toggle("hidden", !favorites.length);
    byId("home-bestsellers").innerHTML = favorites.map((product) => productCard(product, settings.discounts)).join("");
  }
  const offersSection = byId("home-offers");
  if (offersSection) {
    const showOffers = Boolean(settings.special_offers_enabled) && offers.length > 0;
    offersSection.classList.toggle("hidden", !showOffers);
    byId("home-offers-products").innerHTML = offers.map((product) => productCard(product, settings.discounts)).join("");
  }
  if (byId("home-new")) {
    const section = byId("home-new-section");
    const showArrivals = Boolean(settings.new_arrivals_enabled) && arrivals.length > 0;
    if (section) section.classList.toggle("hidden", !showArrivals);
    byId("home-new").innerHTML = arrivals.map((product) => productCard(product, settings.discounts)).join("");
  }
  const moreSection = byId("home-more-section");
  if (moreSection) {
    moreSection.classList.toggle("hidden", !moreFurniture.length);
    byId("home-more").innerHTML = moreFurniture.map((product) => productCard(product, settings.discounts)).join("");
  }
  wireAddButtons(products);
}

function initShop(products) {
  const grid = byId("shop-products");
  if (!grid) return;
  const discountHost = byId("shop-discount-progress");
  const discountSection = byId("shop-offer");
  const query = new URLSearchParams(window.location.search);
  const filterPanel = byId("shop-filter-panel");
  if (filterPanel && window.matchMedia("(max-width: 900px)").matches && !query.has("category") && !query.has("search")) {
    filterPanel.open = false;
  }
  async function updateShopDiscount() {
    if (!discountHost) return;
    const discount = settings.discounts || {};
    const percent = Number(discount.automatic_discount_percent);
    const offerActive = discount.automatic_discount_enabled === true && Number.isFinite(percent) && percent > 0;
    if (discountSection) discountSection.classList.toggle("hidden", !offerActive);
    if (!offerActive) return;
    const cart = getCart();
    if (cart.length) {
      try {
        discountHost.innerHTML = renderProgress(await getCartQuote(cart));
      } catch (_error) {
        discountHost.innerHTML = '<p class="shop-discount-message">' + percent + '% off eligible furniture. Applied automatically in your cart.</p>';
      }
      return;
    }
    discountHost.innerHTML = '<p class="shop-discount-message"><strong>' + percent + '% off eligible furniture.</strong> Applied automatically in your cart.</p>';
  }
  updateShopDiscount();
  window.addEventListener("onby:cartchange", updateShopDiscount);
  if (productLoadError) {
    byId("shop-count").textContent = "Collection unavailable";
    grid.innerHTML = '<div class="empty-inline">' + escapeHtml(productLoadError) + ' <button class="button button-outline-dark" type="button" data-retry-products>Try again</button></div>';
    grid.querySelector("[data-retry-products]").addEventListener("click", () => window.location.reload());
    byId("shop-empty").classList.add("hidden");
    return;
  }
  const search = byId("shop-search");
  const category = byId("category-filter");
  const price = byId("price-filter");
  const availability = byId("availability-filter");
  const sort = byId("sort-filter");
  const loadMore = byId("shop-load-more");
  const paginationStatus = byId("shop-pagination-status");
  const pageSize = 24;
  let visibleLimit = pageSize;
  let currentResults = [];
  search.value = query.get("search") || "";
  const requestedCategory = query.get("category") || "";
  if (
    requestedCategory &&
    !Array.from(category.options).some(function (option) {
      return option.value === requestedCategory;
    })
  ) {
    const option = document.createElement("option");
    option.value = requestedCategory;
    option.textContent = requestedCategory;
    category.appendChild(option);
  }
  category.value = requestedCategory;
  const categories = Array.from(
    new Set(
      products.map(function (item) {
        return item.category;
      }),
    ),
  );
  categories.forEach(function (value) {
    if (
      !Array.from(category.options).some(function (option) {
        return option.value === value;
      })
    ) {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = value;
      category.appendChild(option);
    }
  });

  function renderResults() {
    const visible = currentResults.slice(0, visibleLimit);
    grid.innerHTML = visible.map(function (product) {
      return productCard(product, settings.discounts);
    }).join("");
    byId("shop-empty").classList.toggle("hidden", currentResults.length > 0);
    grid.classList.toggle("hidden", currentResults.length === 0);
    loadMore.classList.toggle("hidden", currentResults.length <= visibleLimit);
    paginationStatus.textContent = currentResults.length > visibleLimit
      ? "Showing " + visible.length + " of " + currentResults.length + " pieces"
      : "";
    wireAddButtons(products);
  }

  function applyFilters() {
    const term = search.value.trim().toLowerCase();
    const selectedCategory = category.value;
    const maxPaise =
      Number(price.value) > 0 ? Number(price.value) * 100 : Infinity;
    const selectedAvailability = availability.value;
    const filtered = products.filter(function (product) {
      const matchesTerm =
        !term ||
        (product.name + " " + product.category).toLowerCase().includes(term);
      const matchesCategory =
        !selectedCategory || product.category === selectedCategory;
      const matchesPrice = currentPrice(product) <= maxPaise;
      const matchesAvailability =
        selectedAvailability === "" ||
        (selectedAvailability === "in" && isAvailableForSale(product)) ||
        (selectedAvailability === "out" &&
          product.availability_confirmed &&
          !isAvailableForSale(product));
      return (
        matchesTerm && matchesCategory && matchesPrice && matchesAvailability
      );
    });
    if (sort.value === "price-asc")
      filtered.sort(function (a, b) {
        return currentPrice(a) - currentPrice(b);
      });
    else if (sort.value === "price-desc")
      filtered.sort(function (a, b) {
        return currentPrice(b) - currentPrice(a);
      });
    else if (sort.value === "name")
      filtered.sort(function (a, b) {
        return a.name.localeCompare(b.name);
      });
    else
      filtered.sort(function (a, b) {
        return Number(b.featured) - Number(a.featured) || a.id - b.id;
      });
    byId("shop-count").textContent =
      filtered.length + (filtered.length === 1 ? " piece" : " pieces");
    currentResults = filtered;
    visibleLimit = pageSize;
    renderResults();
  }

  [search, category, price, availability, sort].forEach(function (input) {
    input.addEventListener(
      input === search || input === price ? "input" : "change",
      applyFilters,
    );
  });
  function clearFilters() {
    search.value = "";
    category.value = "";
    price.value = "";
    availability.value = "";
    sort.value = "featured";
    applyFilters();
  }
  byId("clear-filters").addEventListener("click", clearFilters);
  byId("empty-clear").addEventListener("click", clearFilters);
  loadMore.addEventListener("click", function () {
    visibleLimit += pageSize;
    renderResults();
  });
  applyFilters();
}

function recentProductIds(productId) {
  let recent = [];
  try {
    recent = JSON.parse(sessionStorage.getItem("onby_recent_v1") || "[]");
  } catch (_error) {}
  recent = [productId]
    .concat(
      recent.filter(function (id) {
        return Number(id) !== Number(productId);
      }),
    )
    .slice(0, 6);
  try { sessionStorage.setItem("onby_recent_v1", JSON.stringify(recent)); } catch (_error) {}
  return recent;
}

function setProductSchema(product) {
  const schema = {
    "@context": "https://schema.org",
    "@type": "Product",
    name: product.name,
    category: product.category,
    description:
      product.description || "Contact us for dimensions, materials, and other product details.",
    brand: {
      "@type": "Brand",
      name: settings.business_name || "ON BY INCENSE DESIGN",
    },
  };
  if (product.images && product.images.length) schema.image = product.images;
  let element = document.getElementById("product-jsonld");
  if (!element) {
    element = document.createElement("script");
    element.type = "application/ld+json";
    element.id = "product-jsonld";
    document.head.appendChild(element);
  }
  element.textContent = JSON.stringify(schema);
}

async function initProduct(products) {
  const host = byId("product-detail");
  if (!host) return;
  const slug = window.location.pathname.split("/").filter(Boolean)[1] ||
    new URLSearchParams(window.location.search).get("slug");
  if (!slug) {
    host.innerHTML =
      '<div class="empty-state"><span>—</span><h2>Choose a piece</h2><p>Browse the collection to see product details.</p><a class="button button-dark" href="/shop.html">Explore furniture</a></div>';
    return;
  }
  try {
    let product = products.find((item) => item.slug === slug);
    if (!product) product = await api("/api/products/" + encodeURIComponent(slug));
    if (!product) throw Object.assign(new Error("That product could not be found."), { status: 404 });
    recentProductIds(product.id);
    document.title =
      product.name + " | " + (settings.business_name || "ON BY INCENSE DESIGN");
    setMeta(
      "description",
      product.name +
        " from " +
        (settings.business_name || "ON BY INCENSE DESIGN") +
        ". Confirm product details and availability with the showroom.",
    );
    setProductSchema(product);
    byId("breadcrumb-product").textContent = product.name;
    const images = Array.isArray(product.images) ? product.images : [];
    const availableForSale = isAvailableForSale(product);
    const stockText = availableForSale
      ? "Available for sale"
      : product.availability_confirmed
        ? "Currently Unavailable"
        : "Check availability with the showroom";
    const discountEligible = product.discount_eligible &&
      (!activeSale(product) || product.sale_stack_discounts) &&
      currentPrice(product) >= Number(settings.discounts ? settings.discounts.min_eligible_price_paise : 0);
    const discountPercent = Number(settings.discounts && settings.discounts.automatic_discount_percent);
    const discountLabel = settings.discounts && settings.discounts.automatic_discount_enabled === true && discountPercent > 0
      ? (discountEligible ? discountPercent + "% automatic discount applies in your cart" : "Not eligible for the automatic discount")
      : "";
    const stockClass = availableForSale ? "stock-line" : "stock-line out";
    const thumbs =
      images.length > 1
        ? '<div class="gallery-thumbnails">' +
          images
            .map(function (src, index) {
              return (
                '<button class="gallery-thumbnail' +
                (index === 0 ? " active" : "") +
                '" type="button" data-gallery-index="' +
                index +
                '" aria-label="View photograph ' +
                (index + 1) +
                '"><img src="' +
                escapeHtml(src) +
                '" alt="" loading="lazy"></button>'
              );
            })
            .join("") +
          "</div>"
        : "";
    const productDetails = [
      product.dimensions ? `Dimensions: ${product.dimensions}` : "",
      product.materials ? `Materials: ${product.materials}` : "",
    ].filter(Boolean);
    host.innerHTML =
      '<div class="product-gallery"><div class="product-gallery-main" id="gallery-main">' +
      productVisual(product, "gallery-visual", "eager") +
      (images.length
        ? '<button class="zoom-button" type="button" aria-label="Enlarge product photograph">⌕</button>'
        : "") +
      "</div>" +
      thumbs +
      '</div><div class="product-detail-copy"><p class="eyebrow">ON BY INCENSE DESIGN</p><p class="product-detail-category">' +
      escapeHtml(product.category) +
      "</p>" +
      "<h1>" +
      escapeHtml(product.name) +
      '</h1><p class="detail-price">' +
      productPriceMarkup(product, true) +
      '</p><p class="detail-price-note">Prices shown are guides. The showroom will confirm your final price before you order.</p>' +
      '<p class="detail-description">' +
      escapeHtml(
        product.description ||
          (productDetails.length ? "" : "Contact us for dimensions, materials, and other product details."),
      ) +
      "</p>" +
      (productDetails.length ? '<p class="detail-product-facts">' + productDetails.map(escapeHtml).join("<br>") + "</p>" : "") +
      '<p class="' +
      stockClass +
      '">' +
      escapeHtml(stockText) +
      '</p>' +
      (discountLabel ? '<p class="detail-offer-label' + (discountEligible ? "" : " excluded") + '">' + escapeHtml(discountLabel) + "</p>" : "") +
      '<div class="quantity-row"><span class="field-label">Quantity</span><div class="quantity-control"><button type="button" id="qty-minus" aria-label="Decrease quantity">−</button><span id="detail-qty">1</span><button type="button" id="qty-plus" aria-label="Increase quantity">+</button></div></div>' +
      '<div class="detail-actions"><button class="button button-dark" id="detail-add" type="button"' +
      (!availableForSale ? " disabled" : "") +
      '>Add to Cart <span aria-hidden="true">+</span></button><button class="button button-outline-dark" id="detail-buy" type="button"' +
      (!availableForSale ? " disabled" : "") +
      '>Request this item <span aria-hidden="true">↗</span></button></div>' +
      '<a class="detail-whatsapp" id="product-whatsapp" target="_blank" rel="noopener noreferrer">Ask about this item on WhatsApp ↗</a></div>';
    let quantity = 1;
    byId("qty-minus").addEventListener("click", function () {
      quantity = Math.max(1, quantity - 1);
      byId("detail-qty").textContent = String(quantity);
    });
    byId("qty-plus").addEventListener("click", function () {
      quantity = Math.min(99, quantity + 1);
      byId("detail-qty").textContent = String(quantity);
    });
    byId("detail-add").addEventListener("click", function () {
      addToCart(product.id, quantity);
      toast(product.name + " added to your cart.", {
        label: "View Cart",
        href: "/cart.html",
      });
    });
    byId("detail-buy").addEventListener("click", function () {
      addToCart(product.id, quantity);
      window.location.href = "/checkout.html";
    });
    const whatsappText =
      "Hello " +
      (settings.business_name || "ON BY INCENSE DESIGN") +
      ", I would like to ask about " +
      product.name +
      ".";
    byId("product-whatsapp").href =
      "https://wa.me/" +
      whatsappNumber() +
      "?text=" +
      encodeURIComponent(whatsappText);
    if (images.length) {
      const zoom = document.createElement("dialog");
      zoom.className = "product-zoom";
      zoom.setAttribute("aria-label", "Enlarged product photograph");
      zoom.innerHTML =
        '<form method="dialog"><button class="drawer-close" aria-label="Close enlarged photograph">×</button></form><img src="' +
        escapeHtml(images[0]) +
        '" alt="' +
        escapeHtml(product.name) +
        ' furniture photograph">';
      document.body.appendChild(zoom);
      byId("gallery-main")
        .querySelector(".zoom-button")
        .addEventListener("click", function () {
          zoom.showModal();
        });
      zoom.querySelector("img").addEventListener("click", function () {
        zoom.close();
      });
    }
    let gallerySwapTimer = 0;
    const galleryThumbnails = Array.from(host.querySelectorAll("[data-gallery-index]"));
    galleryThumbnails.forEach(function (button) {
      button.addEventListener("click", function () {
        const index = Number(button.dataset.galleryIndex);
        const mainImage = byId("gallery-main").querySelector(".product-photo");
        if (!mainImage) return;
        if (gallerySwapTimer) window.clearTimeout(gallerySwapTimer);
        if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
          mainImage.src = images[index];
        } else {
          mainImage.classList.add("gallery-switching");
          gallerySwapTimer = window.setTimeout(function () {
            mainImage.src = images[index];
            window.requestAnimationFrame(function () {
              mainImage.classList.remove("gallery-switching");
            });
          }, 100);
        }
        host.querySelectorAll(".gallery-thumbnail").forEach(function (thumb) {
          thumb.classList.toggle("active", thumb === button);
        });
        const zoomImage = document.querySelector(".product-zoom img");
        if (zoomImage) zoomImage.src = images[index];
      });
    });
    if (galleryThumbnails.length > 1) {
      const galleryMain = byId("gallery-main");
      let swipeStart = null;
      galleryMain.addEventListener("pointerdown", function (event) {
        if (event.pointerType === "mouse" && event.button !== 0) return;
        swipeStart = { x: event.clientX, y: event.clientY };
      });
      galleryMain.addEventListener("pointerup", function (event) {
        if (!swipeStart) return;
        const deltaX = event.clientX - swipeStart.x;
        const deltaY = event.clientY - swipeStart.y;
        swipeStart = null;
        if (Math.abs(deltaX) < 48 || Math.abs(deltaX) < Math.abs(deltaY) * 1.25) return;
        event.preventDefault();
        const activeIndex = galleryThumbnails.findIndex(function (button) {
          return button.classList.contains("active");
        });
        const nextIndex = (activeIndex + (deltaX < 0 ? 1 : -1) + galleryThumbnails.length) % galleryThumbnails.length;
        galleryThumbnails[nextIndex].click();
      });
      galleryMain.addEventListener("pointercancel", function () {
        swipeStart = null;
      });
    }
    const related = byId("related-products");
    let visited = [];
    try {
      visited = JSON.parse(
        sessionStorage.getItem("onby_recent_v1") || "[]",
      ).map(Number);
    } catch (_error) {}
    const relatedProducts = products
      .filter(function (item) {
        return item.id !== product.id;
      })
      .sort(function (a, b) {
        const ai = visited.indexOf(a.id);
        const bi = visited.indexOf(b.id);
        const ar = ai === -1 ? 100 : ai;
        const br = bi === -1 ? 100 : bi;
        return ar - br;
      })
      .slice(0, 4);
    related.innerHTML = relatedProducts.map(function (item) {
      return productCard(item, settings.discounts);
    }).join("");
    wireAddButtons(products);
  } catch (error) {
    const notFound = Number(error && error.status) === 404;
    host.innerHTML = '<div class="empty-state"><span>—</span><h2>' +
      (notFound ? "Product not found" : "Product details are temporarily unavailable") +
      '</h2><p>' +
      (notFound
        ? "This item is no longer available. Browse the collection to find another option."
        : "We could not load this item. Check your connection and try again.") +
      '</p><div class="detail-error-actions">' +
      (notFound ? "" : '<button class="button button-outline-dark" id="product-retry" type="button">Try again</button>') +
      '<a class="button button-dark" href="/shop.html">Return to the collection</a></div></div>';
    const retry = byId("product-retry");
    if (retry) retry.addEventListener("click", function () { initProduct(products); });
  }
}

function cartProduct(productId, products) {
  return products.find(function (product) {
    return product.id === Number(productId);
  });
}

function renderProgress(quote) {
  if (!quote.automatic_discount_enabled || Number(quote.discount_percent) <= 0) return "";
  const applied = Number(quote.discount_paise) > 0
    ? " " + money(quote.discount_paise) + " has been applied."
    : " Items that qualify receive it automatically.";
  return '<div class="summary-progress"><p>' + Number(quote.discount_percent) + "% off eligible furniture is applied automatically." + applied + "</p></div>";
}

function summaryMarkup(quote, checkout) {
  const lines = checkout
    ? quote.lines.map(function (line) {
        return '<div class="summary-line"><span>' + escapeHtml(line.name) + ' &times; ' + line.quantity +
          '<small>' + money(line.price_paise) + ' each · Item subtotal ' + money(line.line_total_paise) + '</small></span><strong>' +
          money(line.total_after_discount_paise) + '</strong></div>' +
          (Number(line.discount_paise) > 0 ? '<div class="summary-row summary-line-discount"><span>Item discount</span><strong>&minus; ' + money(line.discount_paise) + '</strong></div>' : '');
      }).join("")
    : "";
  return '<h2>' + (checkout ? 'Your order' : 'Your Cart') + '</h2>' + lines +
    '<div class="summary-row"><span>Subtotal</span><strong>' + money(quote.subtotal_paise) + '</strong></div>' +
    (quote.automatic_discount_enabled ? '<div class="summary-row discount"><span>Furniture discount (' + quote.discount_percent + '%)</span><strong>&minus; ' + money(quote.discount_paise) + '</strong></div>' : '') +
    '<div class="summary-row total"><span>Merchandise total</span><strong>' + money(quote.total_paise) + '</strong></div>' +
    '<p class="summary-note">' + (Number(quote.discount_paise) > 0 ? 'Automatic furniture savings of ' + money(quote.discount_paise) + ' are included. ' : '') +
    escapeHtml(quote.delivery_note) + ' The showroom will confirm the final price before you decide.</p>' +
    renderProgress(quote) +
    (checkout ? '' : '<a class="button button-dark button-wide" href="/checkout.html">Continue to checkout <span aria-hidden="true">&rarr;</span></a><a class="text-link" href="/shop.html">Continue shopping <span aria-hidden="true">&rarr;</span></a>');
}
async function getCartQuote(cart) {
  return api("/api/cart/quote", {
    method: "POST",
    body: { items: cartItemsForQuote(cart) },
  });
}

function wireCartActions(host) {
  host.querySelectorAll("[data-cart-qty]").forEach(function (button) {
    button.addEventListener("click", function () {
      const item = getCart().find((row) => row.id === Number(button.dataset.cartQty));
      if (item) setCartQuantity(item.id, item.quantity + Number(button.dataset.step));
    });
  });
  host.querySelectorAll("[data-cart-remove]").forEach(function (button) {
    button.addEventListener("click", function () {
      saveCart(getCart().filter((item) => item.id !== Number(button.dataset.cartRemove)));
    });
  });
  const summary = byId("cart-summary");
  if (summary && !byId("clear-cart")) {
    const clearButton = document.createElement("button");
    clearButton.className = "button button-outline-dark button-wide";
    clearButton.id = "clear-cart";
    clearButton.type = "button";
    clearButton.textContent = "Clear cart";
    summary.append(clearButton);
  }
  const clearButton = byId("clear-cart");
  if (clearButton) clearButton.addEventListener("click", function () {
    if (window.confirm("Clear all items from your cart?")) saveCart([]);
  });
}

async function renderCart(products) {
  const itemsHost = byId("cart-items");
  const summaryHost = byId("cart-summary");
  if (!itemsHost || !summaryHost) return;
  const cart = getCart();
  if (!cart.length) {
    itemsHost.innerHTML =
      '<div class="cart-empty"><h2>Your cart is empty.</h2><p>Browse the collection and add furniture you like.</p><a class="button button-dark" href="/shop.html">Browse furniture</a></div>';
    summaryHost.innerHTML = "";
    return;
  }
  if (productLoadError) {
    itemsHost.innerHTML = '<div class="empty-state"><h2>We could not load your cart details</h2><p>Your cart is saved on this device. Check your connection and try again, or remove an item below.</p></div>' + cart.map((item) => '<article class="cart-row"><div><p class="cart-category">SAVED CART ITEM</p><h2>Furniture item</h2><p>Quantity: ' + item.quantity + '</p></div><button class="remove-item" type="button" data-cart-remove="' + item.id + '">Remove</button></article>').join("");
    summaryHost.innerHTML = '<div class="empty-state"><h2>Prices are unavailable right now</h2><p>Check your connection and try again. Your saved cart is still here.</p><button class="button button-outline-dark" id="cart-retry-catalog" type="button">Try again</button><a class="button button-dark" href="/shop.html">Continue shopping</a></div>';
    wireCartActions(itemsHost);
    byId("cart-retry-catalog").addEventListener("click", async function () {
      await fetchProducts();
      if (productLoadError) return renderCart([]);
      renderCart(productCache);
    });
    return;
  }
  try {
    const valid = cart.filter(function (item) {
      return cartProduct(item.id, products);
    });
    if (valid.length !== cart.length) saveCart(valid);
    if (!valid.length) return renderCart(products);
    const quote = await getCartQuote(valid);
    const lineMap = new Map(
      quote.lines.map(function (line) {
        return [line.product_id, line];
      }),
    );
    itemsHost.innerHTML = valid
      .map(function (item) {
        const product = cartProduct(item.id, products);
        const line = lineMap.get(item.id);
        return (
          '<article class="cart-row" data-cart-row="' +
          product.id +
          '">' +
          productVisual(product) +
          '<div><p class="cart-category">' +
          escapeHtml(product.category) +
          '</p><h2><a href="/product.html?slug=' +
          encodeURIComponent(product.slug) +
          '">' +
          escapeHtml(product.name) +
          '</a></h2><p class="cart-price">' +
          money(line.price_paise) + ' <small>unit price</small></p>' +
          '<p class="cart-line-subtotal">Item subtotal ' + money(line.line_total_paise) + '</p>' +
          (Number(line.discount_paise) > 0 ? '<p class="cart-offer-note">Automatic discount &minus; ' + money(line.discount_paise) + '</p>' : (quote.automatic_discount_enabled && !line.discount_eligible ? '<p class="cart-offer-note excluded">Not eligible for the automatic discount</p>' : "")) +
          '</div><div class="cart-row-actions"><div class="quantity-control"><button type="button" data-cart-qty="' +
          product.id +
          '" data-step="-1" aria-label="Decrease ' +
          escapeHtml(product.name) +
          ' quantity">−</button><span>' +
          item.quantity +
          '</span><button type="button" data-cart-qty="' +
          product.id +
          '" data-step="1" aria-label="Increase ' +
          escapeHtml(product.name) +
          ' quantity">+</button></div><span class="cart-row-total">' +
          money(line.total_after_discount_paise) +
          '</span><button class="remove-item" type="button" data-cart-remove="' +
          product.id +
          '">Remove</button></div></article>'
        );
      })
      .join("");
    summaryHost.innerHTML = summaryMarkup(quote, false);
    wireCartActions(itemsHost);
  } catch (error) {
    const savedItems = getCart();
    itemsHost.innerHTML = savedItems.map(function (item) {
      const product = cartProduct(item.id, products);
      if (!product) return "";
      const currentlyUnavailable = !isAvailableForSale(product);
      return '<article class="cart-row" data-cart-row="' + product.id + '">' + productVisual(product) + '<div><p class="cart-category">' + escapeHtml(product.category) + '</p><h2><a href="/product.html?slug=' + encodeURIComponent(product.slug) + '">' + escapeHtml(product.name) + '</a></h2><p class="cart-price">' + productPriceMarkup(product) + ' <small>guide price each</small></p><p>' + (currentlyUnavailable ? 'This item is not available for sale right now.' : 'We could not refresh this price. Try again shortly.') + '</p></div><div class="cart-row-actions"><div class="quantity-control"><button type="button" data-cart-qty="' + product.id + '" data-step="-1" aria-label="Decrease ' + escapeHtml(product.name) + ' quantity">−</button><span>' + item.quantity + '</span><button type="button" data-cart-qty="' + product.id + '" data-step="1" aria-label="Increase ' + escapeHtml(product.name) + ' quantity">+</button></div><button class="remove-item" type="button" data-cart-remove="' + product.id + '">Remove</button></div></article>';
    }).join("");
    console.error("Cart quote refresh failed", error);
    summaryHost.innerHTML = '<div class="empty-state"><h2>We could not refresh your prices</h2><p>Check your connection and try again. Your cart is still saved.</p><button class="button button-outline-dark" id="cart-retry-quote" type="button">Try again</button><a class="button button-dark" href="/shop.html">Continue shopping</a></div>';
    wireCartActions(itemsHost);
    byId("cart-retry-quote").addEventListener("click", () => renderCart(products));
  }
}

async function initCheckout() {
  const form = byId("checkout-form");
  const summaryHost = byId("checkout-summary");
  if (!form || !summaryHost) return;
  const cart = getCart();
  if (!cart.length) {
    form.innerHTML = '<div class="cart-empty"><h2>Your cart is empty.</h2><a class="button button-dark" href="/shop.html">Shop Furniture</a></div>';
    summaryHost.innerHTML = "";
    return;
  }

  const draftKey = "onby_checkout_draft_v1";
  const requestKey = "onby_checkout_request_v1";
  try {
    const draft = JSON.parse(sessionStorage.getItem(draftKey) || "{}");
    Object.entries(draft).forEach(([name, value]) => {
      const field = form.elements.namedItem(name);
      if (field && typeof value === "string") field.value = value;
    });
  } catch (_error) {}
  function saveDraft() {
    const draft = Object.fromEntries(new FormData(form).entries());
    try {
      const serialized = JSON.stringify(draft);
      const previous = sessionStorage.getItem(draftKey);
      if (previous && previous !== serialized) sessionStorage.removeItem(requestKey);
      sessionStorage.setItem(draftKey, serialized);
    } catch (_error) {}
  }
  form.addEventListener("input", saveDraft);
  let submitting = false;

  try {
    const quote = await getCartQuote(cart);
    summaryHost.innerHTML = summaryMarkup(quote, true);
  } catch (error) {
    byId("checkout-error").textContent = error.message || "We could not prepare your order summary.";
  }
  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    if (submitting || !form.reportValidity()) return;
    const currentCart = getCart();
    if (!currentCart.length) return window.location.assign("/cart.html");
    saveDraft();
    const popup = window.open("about:blank", "_blank");
    const values = new FormData(form);
    const customer = {
      name: String(values.get("customer_name") || "").trim(),
      phone: String(values.get("phone") || "").trim(),
      house: String(values.get("house") || "").trim(),
      street: String(values.get("street") || "").trim(),
      landmark: String(values.get("landmark") || "").trim(),
      city: String(values.get("city") || "").trim(),
      state: String(values.get("state") || "").trim(),
      pincode: String(values.get("pincode") || "").trim(),
      delivery_notes: String(values.get("delivery_notes") || "").trim(),
    };
    const button = byId("place-order");
    const errorHost = byId("checkout-error");
    submitting = true;
    button.disabled = true;
    button.textContent = "Saving your request…";
    errorHost.textContent = "";
    try {
      let key = "";
      try { key = sessionStorage.getItem(requestKey) || ""; } catch (_error) {}
      if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(key)) {
        const bytes = new Uint8Array(16);
        crypto.getRandomValues(bytes);
        bytes[6] = (bytes[6] & 15) | 64;
        bytes[8] = (bytes[8] & 63) | 128;
        const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
        key = hex.slice(0, 8) + "-" + hex.slice(8, 12) + "-" + hex.slice(12, 16) + "-" + hex.slice(16, 20) + "-" + hex.slice(20);
        try { sessionStorage.setItem(requestKey, key); } catch (_error) {}
      }
      const result = await api("/api/orders", { method: "POST", body: { customer, idempotency_key: key, items: cartItemsForQuote(currentCart) } });
      try { sessionStorage.removeItem(draftKey); sessionStorage.removeItem(requestKey); } catch (_error) {}
      if (popup && !popup.closed) { popup.location.href = result.whatsapp_url; popup.opener = null; }
      else window.location.href = result.whatsapp_url;
      form.innerHTML = '<div class="order-reference"><span>WHATSAPP ORDER REQUEST</span><strong>Request saved · unpaid</strong><span class="order-status-pill">' + escapeHtml(result.id) + '</span></div><p class="confirmation-copy">Your request is pending showroom confirmation. WhatsApp opened with the order details; press Send there to contact the showroom.</p><p class="checkout-legal">Delivery charges and final price will be confirmed by the showroom. No payment has been collected.</p>';
    } catch (error) {
      if (popup && !popup.closed) popup.close();
      if (error.status === 409) {
        try { sessionStorage.removeItem(requestKey); } catch (_storageError) {}
      }
      submitting = false;
      button.disabled = false;
      button.textContent = "Send order request on WhatsApp";
      errorHost.textContent = error.message || "We could not prepare the WhatsApp message. Please try again.";
    }
  });
}
function initConfirmation() {
  if (!byId("confirmation-ref")) return;
  byId("confirmation-ref").textContent = "WhatsApp request";
  const sendWhatsApp = byId("send-whatsapp");
  if (sendWhatsApp) {
    sendWhatsApp.href = "https://wa.me/" + whatsappNumber();
    sendWhatsApp.classList.remove("hidden");
  }
  const note = byId("confirmation-note");
  if (note) note.textContent = "Your order request is saved when you continue to WhatsApp. Press Send there to contact the showroom. No payment is collected here.";
}

function initContact() {
  const address = byId("contact-address");
  const hours = byId("contact-hours");
  const maps = byId("map-link");
  const email = byId("contact-email");
  if (address) address.textContent = settings.address || "";
  if (hours) hours.textContent = "Open every day · " + (settings.business_hours || "9:00 AM – 9:00 PM");
  if (maps) maps.href = "https://www.google.com/maps/search/?api=1&query=" + encodeURIComponent(settings.address || "");
  const emailLine = email && email.closest(".contact-email-line");
  if (email && settings.email) {
    email.textContent = settings.email;
    email.href = "mailto:" + encodeURIComponent(settings.email);
    if (emailLine) emailLine.hidden = false;
  } else if (emailLine) emailLine.hidden = true;
  const enquiryForm = byId("contact-enquiry-form");
  if (enquiryForm) enquiryForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    if (!enquiryForm.reportValidity()) return;
    const values = new FormData(enquiryForm);
    const submit = enquiryForm.querySelector('[type="submit"]');
    const popup = window.open("about:blank", "_blank");
    submit.disabled = true;
    byId("enquiry-error").textContent = "";
    byId("enquiry-success").textContent = "";
    try {
      const result = await api("/api/enquiries", { method: "POST", body: {
        name: String(values.get("name") || "").trim(),
        phone: String(values.get("phone") || "").trim(),
        email: String(values.get("email") || "").trim(),
        subject: String(values.get("subject") || "").trim(),
        message: String(values.get("message") || "").trim(),
        website: String(values.get("website") || ""),
      } });
      if (popup && !popup.closed) { popup.location.href = result.whatsapp_url; popup.opener = null; }
      else window.location.href = result.whatsapp_url;
      enquiryForm.reset();
      byId("enquiry-success").textContent = "Your message has been saved. WhatsApp opened; press Send there to contact the showroom.";
    } catch (error) {
      if (popup && !popup.closed) popup.close();
      byId("enquiry-error").textContent = error.message || "We could not save your message. Please try again.";
    } finally { submit.disabled = false; }
  });
}
async function initialize() {
  const page = document.body.dataset.page;
  const settingsPromise = bootChrome();
  const needsProducts = ["home", "shop", "product"].includes(page) || (page === "cart" && getCart().length > 0);
  const productsPromise = needsProducts ? fetchProducts() : Promise.resolve([]);
  settings = await settingsPromise;
  setWhatsAppLinks();
  setBusinessJsonLd();
  setHeroHeading();
  configureHomeContent();
  configureAboutContent();
  const products = await productsPromise;
  if (page === "home") renderHome(products);
  if (page === "shop") initShop(products);
  if (page === "product") await initProduct(products);
  if (page === "cart") {
    await renderCart(products);
    window.addEventListener("onby:cartchange", function () { renderCart(productCache); });
  }
  if (page === "checkout") await initCheckout();
  if (page === "contact") initContact();
  if (page === "confirmation") initConfirmation();
  initScrollReveals();
}

window.addEventListener("pageshow", function (event) {
  if (!event.persisted || document.body.dataset.page !== "home") return;
  const heroImage = byId("hero-image");
  if (heroImage) {
    heroImage.classList.remove("is-loaded");
    heroImage.removeAttribute("src");
    delete heroImage.dataset.expectedSrc;
  }
  api("/api/settings", { cache: "no-store" })
    .then(function (latestSettings) {
      settings = { ...settings, ...latestSettings };
      configureHomeContent();
    })
    .catch(function () {});
});

initialize().catch(function (error) {
  console.error("Storefront initialization failed", error);
});
