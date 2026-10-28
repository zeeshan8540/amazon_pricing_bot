(async () => {
  const job = globalThis.__amazonBusinessBridgeJob;
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const visible = (element) => Boolean(element && element.getClientRects().length);
  const compact = (value) => String(value || "").replace(/\s+/g, " ").trim();

  function cleanPrice(value) {
    const match = compact(value).match(/(?:US\$|\$)?\s*(\d[\d,]*(?:\.\d{1,2})?)/);
    return match ? Number(match[1].replaceAll(",", "")) : 0;
  }

  function cleanSeller(value) {
    let seller = compact(value) || "";
    const soldByMatch = seller.match(/sold\s+by\s*:?[\s-]*(.+)/i);
    if (soldByMatch) seller = soldByMatch[1].trim();
    seller = seller.split(/\s+(?:ships from|fulfilled by|returns|payment|condition|details)\b/i)[0].trim();
    if (seller.includes("(")) seller = seller.split("(")[0].trim();
    seller = seller.replace(/\.$/, "").trim();
    if (/^(amazon(?:\.com)?|amazon services)$/i.test(seller)) return "Amazon";
    if (/^(details|see details|more details|return policy|customer service|learn more|terms)$/i.test(seller)) return "";
    return seller;
  }

  function sellerFromSoldByText(value) {
    const raw = String(value || "").replace(/\r/g, "");
    const lineMatch = raw.match(/sold\s+by\s*:?[ \t]*\n?[ \t]*([^\n|.]+)/i);
    return lineMatch ? cleanSeller(lineMatch[1]) : "";
  }

  function firstVisible(selectors, root = document) {
    for (const selector of selectors) {
      const found = [...root.querySelectorAll(selector)].find(visible);
      if (found) return found;
    }
    return null;
  }

  function activePrice(root = document) {
    const selectors = [
      "#price_inside_buybox", "#newBuyBoxPrice",
      "#corePrice_desktop .a-price .a-offscreen",
      "#corePrice_feature_div .a-price .a-offscreen",
      "#apex_desktop .a-price .a-offscreen",
      ".a-price .a-offscreen", ".a-color-price",
    ];
    for (const selector of selectors) {
      for (const element of root.querySelectorAll(selector)) {
        const value = cleanPrice(element.textContent);
        if (value > 0) return value;
      }
    }
    return 0;
  }

  async function expandOfferDetails(root) {
    if (!root) return;
    try {
      const expanders = root.querySelectorAll(
        '.a-expander-prompt, [data-action="a-expander-toggle"], a.a-expander-header, [id*="see-more" i], [id*="show-more" i]'
      );
      for (const el of expanders) {
        const text = (el.textContent || '').trim().toLowerCase();
        if (text.includes('see more') || text.includes('show more')) {
          el.click();
          await sleep(350);
          return;
        }
      }
      const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
      let node;
      while ((node = walker.nextNode())) {
        const text = (node.textContent || '').trim().toLowerCase();
        if (text === 'see more' || text === 'v see more' || text.startsWith('see more')) {
          const target = node.closest('a, button, [data-action], span') || node;
          target.click();
          await sleep(350);
          return;
        }
      }
    } catch (_) {}
  }

  function activeSeller(root = document) {
    const directSeller = firstVisible([
      "#aod-offer-soldBy a[href*='seller']",
      "#aod-offer-soldBy a[href*='/sp?']",
      "#aod-offer-soldBy a",
      "#aod-pinned-offer-soldBy a[href*='seller']",
      "#aod-pinned-offer-soldBy a",
      "[id*='aod-offer-soldBy'] a[href*='seller']",
      "[id*='aod-offer-soldBy'] a[href*='/sp?']",
      "[id*='aod-offer-soldBy'] a",
      "a[id*='sellerProfileTriggerId']", "#sellerProfileTriggerId",
      "a[href*='/sp?seller=']",
      "a[href*='seller=']",
      "a[href*='/shops/']",
      "[tabular-attribute-name='Sold by'] a",
      "[tabular-attribute-name='Sold by'] span",
      "#merchant-info a[href*='seller']",
      "#merchant-info a[href*='/sp?']",
      "#merchant-info a[id*='seller']",
      "#tabular-buybox [data-behavior='delivery-options-merchant-name']",
      "#tabular-buybox-container .tabular-buybox-text",
    ], root);
    const directName = cleanSeller(
      directSeller?.innerText || directSeller?.textContent
    );
    if (directName && !/^(details|see details|unknown|unknown seller)$/i.test(directName)) {
      return directName;
    }

    const sellerContainers = [
      "#aod-offer-soldBy", "[id*='aod-offer-soldBy']",
      "#merchant-info", "[data-csa-c-content-id='merchant-info']",
      "#tabular-buybox", "#tabular-buybox-container",
      "[id*='soldBy']", "[class*='soldBy']",
    ];
    for (const selector of sellerContainers) {
      for (const element of root.querySelectorAll(selector)) {
        const name = sellerFromSoldByText(
          element.innerText || element.textContent
        );
        if (name && !/^(details|see details|unknown|unknown seller)$/i.test(name)) {
          return name;
        }
      }
    }

    // Some Amazon layouts keep the merchant only in embedded state JSON.
    for (const script of root.querySelectorAll("script")) {
      const source = script.textContent || "";
      for (const pattern of [
        /"sellerDisplayName"\s*:\s*"([^"]+)"/i,
        /"merchantName"\s*:\s*"([^"]+)"/i,
        /"sellerName"\s*:\s*"([^"]+)"/i,
      ]) {
        const match = source.match(pattern);
        const name = cleanSeller(match?.[1]);
        if (name && !/^(details|see details|unknown|unknown seller)$/i.test(name)) {
          return name;
        }
      }
    }

    const scopedText = String(root.innerText || root.textContent || "");
    if (/sold\s+by\s+(?:amazon(?:\.com)?)/i.test(scopedText)) return "Amazon";
    return "Unknown Seller";
  }

  function setNativeValue(element, value) {
    const prototype = element instanceof HTMLSelectElement
      ? HTMLSelectElement.prototype
      : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(prototype, "value")?.set;
    if (setter) setter.call(element, String(value));
    else element.value = String(value);
    element.dispatchEvent(new Event("input", {bubbles: true}));
    element.dispatchEvent(new Event("change", {bubbles: true}));
  }

  async function enterQuantity(element, qty) {
    element.scrollIntoView({block: "center", inline: "center"});
    element.click();
    element.focus();
    // The background debugger performs Ctrl+A, Backspace, types this quantity,
    // and presses Enter using real browser-level key events every time.
    document.documentElement.setAttribute(
      "data-amazon-quantity-enter",
      String(qty)
    );
    // The browser-level keypress is asynchronous. Amazon updates the offers
    // panel in place, so do not refresh or wait for a navigation response.
    await sleep(3000);
  }

  function isZipOrCityMatch(text, zipCode) {
    if (!text) return false;
    const clean = String(text)
      .replace(/[\u200B-\u200D\uFEFF\u00A0]/g, " ")
      .replace(/\s+/g, " ")
      .trim()
      .toLowerCase();
    const targetZip = String(zipCode || "77713").trim().toLowerCase();
    if (clean.includes(targetZip)) return true;
    if ((targetZip === "77713" || targetZip.includes("77713")) && clean.includes("beaumont")) return true;
    return false;
  }

  function readCurrentLocationText() {
    const candidates = [
      "#glow-ingress-line2",
      "#glow-ingress-block",
      "#nav-global-location-slot",
      "#contextualIngressPtLabel_deliveryShortLine",
      "#nav-global-location-popover-link",
      "[data-csa-c-slot-id='nav-global-location-slot']"
    ];
    for (const sel of candidates) {
      const el = document.querySelector(sel);
      if (el) {
        const txt = el.textContent || el.getAttribute("aria-label") || "";
        if (txt.trim()) return txt;
      }
    }
    return "";
  }

  async function ensureLocation(zipCode) {
    const targetZip = String(zipCode || "77713").trim();

    // 1. If already verified in this session, skip entirely without clicking
    try {
      if (sessionStorage.getItem("amazon_location_verified") === targetZip) {
        return true;
      }
    } catch (_e) {}

    // 2. Check if current page location already displays matching zip or city name
    for (let attempt = 0; attempt < 5; attempt += 1) {
      const currentLoc = readCurrentLocationText();
      if (isZipOrCityMatch(currentLoc, targetZip)) {
        try { sessionStorage.setItem("amazon_location_verified", targetZip); } catch (_e) {}
        return true;
      }
      if (attempt < 4) await sleep(300);
    }

    // 3. Only click and open the location picker if location is confirmed NOT matching
    const trigger = document.querySelector("#nav-global-location-slot, #glow-ingress-block, #nav-global-location-popover-link");
    if (!trigger) return false;
    trigger.click();
    for (let i = 0; i < 20; i += 1) {
      await sleep(250);
      const input = document.querySelector("#GLUXZipUpdateInput");
      if (!input) continue;
      setNativeValue(input, targetZip);
      const apply = document.querySelector("#GLUXZipUpdate");
      if (!apply) return false;
      apply.click();
      await sleep(2500);
      const done = firstVisible([
        "#GLUXConfirmClose", ".a-popover-footer .a-button-input",
        ".a-popover-footer input[type='submit']",
      ]);
      if (done) {
        done.click();
        await sleep(1000);
      }
      try { sessionStorage.setItem("amazon_location_verified", targetZip); } catch (_e) {}
      return true;
    }
    return false;
  }

  function authStatus() {
    const title = document.title.toLowerCase();
    const body = compact(document.body?.innerText).toLowerCase();
    if (title.includes("captcha") || title.includes("robot check") || body.includes("type the characters")) return "CAPTCHA";
    if (title.includes("sign in") || title.includes("signin") || body.includes("enter your email")) return "LOGIN";
    if (title.includes("sorry! we couldn't find that page") || body.includes("page not found")) return "NOT_FOUND";
    return "OK";
  }

  function addRange(ranges, qty, price, seller) {
    if (!(price > 0)) return false;
    const current = ranges[ranges.length - 1];
    if (Math.abs(current.price - price) < 0.001 && current.seller === seller) {
      current.end_qty = qty;
      return false;
    } else {
      ranges.push({start_qty: qty, end_qty: qty, price, seller});
      return true;
    }
  }

  function isContinueShoppingPage() {
    const bodyText = (document.body ? document.body.innerText || "" : "").toLowerCase();
    if (bodyText.includes("check the box to continue") || bodyText.includes("i am human")) return true;
    if (bodyText.includes("click the button below to continue shopping")) return true;
    if (bodyText.includes("continue shopping") && (bodyText.includes("click the button") || bodyText.includes("check the box") || bodyText.length < 2500)) {
      return true;
    }
    return false;
  }

  function checkIAmHumanCheckbox() {
    try {
      const cbs = document.querySelectorAll("input[type='checkbox'], [role='checkbox'], .a-checkbox input");
      for (const cb of cbs) {
        if (!cb.checked && cb.getAttribute('aria-checked') !== 'true') {
          cb.click();
          cb.checked = true;
          return true;
        }
      }
      const els = document.querySelectorAll("label, span, div, p");
      for (const el of els) {
        if ((el.textContent || "").toLowerCase().includes("human")) {
          const cb = el.closest("label, div")?.querySelector("input[type='checkbox']") || el;
          cb.click();
          return true;
        }
      }
    } catch (_e) {}
    return false;
  }

  function findContinueShoppingButton() {
    const candidates = document.querySelectorAll(
      "input[type='submit'], button, .a-button-input, form button, a, input[type='button'], [role='button'], .a-button-text, span.a-button-inner"
    );
    for (const el of candidates) {
      if (!visible(el)) continue;
      const txt = compact(el.textContent || el.value || el.getAttribute("aria-label") || "").toLowerCase();
      if (txt.includes("continue shopping")) return el;
    }
    return null;
  }

  function clickContinueShoppingButton() {
    checkIAmHumanCheckbox();
    const submitInputs = document.querySelectorAll(
      "input[type='submit'], button[type='submit'], .a-button-input, form button"
    );
    for (const btn of submitInputs) {
      try {
        btn.focus();
        btn.click();
        return true;
      } catch (_e) {}
    }
    const candidates = document.querySelectorAll(
      "button, a, input, [role='button'], .a-button, span.a-button-inner, span"
    );
    for (const el of candidates) {
      const txt = compact(el.textContent || el.value || el.getAttribute("aria-label") || "").toLowerCase();
      if (txt.includes("continue shopping")) {
        const form = el.closest("form");
        const clickable =
          el.closest("button, a, [role='button']") ||
          el.querySelector("button, input") ||
          (form ? form.querySelector("input[type='submit'], button, .a-button-input") : null) ||
          el;
        try {
          clickable.click();
          return true;
        } catch (_e) {}
        if (form) {
          try {
            form.submit();
            return true;
          } catch (_e) {}
        }
      }
    }
    if (document.forms.length > 0) {
      try {
        document.forms[0].submit();
        return true;
      } catch (_e) {}
    }
    return false;
  }

  try {
    if (!job || !job.asin) throw new Error("Missing bridge job");
    await sleep(1200);
    if (isContinueShoppingPage()) {
      window.__useSboMode = true;
      clickContinueShoppingButton();
      await sleep(3500);
      const sboUrl = `https://www.amazon.com/dp/${job.asin}?th=1&qty=1&sbo=RZvfv%2F%2FHxDF%2BO5021pAnSA%3D%3D`;
      if (window.location.href !== sboUrl) {
        window.location.href = sboUrl;
        await sleep(2500);
      }
    }
    if (!await ensureLocation(job.zip_code || "77713")) {
      return {status: "FAILED", error_msg: "Could not set Amazon delivery ZIP code"};
    }
    const blocked = authStatus();
    if (blocked !== "OK") {
      if (isContinueShoppingPage() || blocked === "CAPTCHA") {
        window.__useSboMode = true;
      }
      if (isContinueShoppingPage()) {
        clickContinueShoppingButton();
        await sleep(3500);
      }
      return {status: blocked, error_msg: `Verification block: ${blocked}`};
    }

    const maxQuantity = Math.max(
      1,
      Math.min(30, Number.parseInt(job.max_quantity, 10) || 30)
    );
    const testQtys = Array.from(
      {length: Math.max(0, maxQuantity - 1)},
      (_unused, index) => index + 2
    );
    let basePrice = 0;
    let baseSeller = "Amazon";
    let ranges = [];
    let observations = [];

    let sidePanel = visible(document.querySelector("#aod-offer-list"));
    if (!sidePanel && !window.__useSboMode) {
      let offerTrigger = firstVisible([
        "#buybox-seeAllBuyingOffer",
        "#buybox-seeAllBuyingOffer-announce",
        "#all-buying-options-announce",
        "#all-buying-options",
        "a[href*='buyingOptions']",
        "a[href*='all-buying-options']",
        "a[href*='aod=1']",
        "a[href*='bulk']",
        "input[name='submit.see-all-buying-choices']",
        "#unqualifiedBuyBox_feature_div a",
        "#unqualifiedBuyBox_feature_div button",
        "[data-action='show-all-offers-display']",
        "#aod-ingress-link",
        "#olpLinkWidget_feature_div a",
        "#moreBuyingChoices_feature_div a",
        "#olp-upd-new a",
        "a[href*='olp']",
        "#exports_desktop_qualifiedBuybox_buyNow_feature_div ~ div a",
        "#desktop_buybox a[href*='buyingOptions']",
        "#desktop_buybox a[href*='offer-listing']",
      ]);
      if (!offerTrigger) {
        const candidates = document.querySelectorAll(
          "#unqualifiedBuyBox_feature_div a, #unqualifiedBuyBox_feature_div button, #desktop_buybox button, #desktop_buybox a, #buybox button, #buybox a, #exports_desktop_qualifiedBuybox_buyNow_feature_div a, #tabular-buybox a"
        );
        for (const el of candidates) {
          const text = (el.textContent || el.value || "").trim().toLowerCase();
          if (
            text.includes("see all buying option") ||
            text.includes("all buying option") ||
            text.includes("buying choices") ||
            text.includes("buying in bulk") ||
            text.includes("buy in bulk") ||
            text.includes("other sellers on amazon")
          ) {
            offerTrigger = el;
            break;
          }
        }
      }
      if (offerTrigger) {
        offerTrigger.scrollIntoView({block: "center"});
        offerTrigger.click();
        for (let i = 0; i < 20 && !visible(document.querySelector("#aod-offer-list")); i += 1) {
          await sleep(250);
        }
      }
      sidePanel = visible(document.querySelector("#aod-offer-list"));
      if (!sidePanel && !window.location.href.includes("aod=1")) {
        const aodUrl = `https://www.amazon.com/dp/${job.asin}/ref=olp-opf-redir?aod=1&th=1`;
        window.location.href = aodUrl;
        await sleep(3000);
        sidePanel = visible(document.querySelector("#aod-offer-list"));
      }
    }

    if (sidePanel) {
      let firstOffer = document.querySelector("#aod-pinned-offer, #aod-offer");
      if (!firstOffer) return {status: "FAILED", error_msg: "Empty offers panel"};
      await expandOfferDetails(firstOffer);
      basePrice = activePrice(firstOffer);
      baseSeller = activeSeller(firstOffer);
      if (!(basePrice > 0)) basePrice = activePrice();
      if (!baseSeller || baseSeller === "Amazon") {
        const mainSeller = activeSeller();
        if (mainSeller && mainSeller !== "Amazon") baseSeller = mainSeller;
      }
      if (!(basePrice > 0)) return {status: "FAILED", error_msg: "Base price not found in offers panel"};
      ranges = [{start_qty: 1, end_qty: 1, price: basePrice, seller: baseSeller}];
      observations = [{qty: 1, price: basePrice, seller: baseSeller}];

      for (const qty of testQtys) {
        if (ranges.length >= 5) break;
        const input = document.querySelector("#aod-qty-selector");
        if (!input) break;
        await enterQuantity(input, qty);
        firstOffer = document.querySelector("#aod-pinned-offer, #aod-offer");
        if (firstOffer) {
          await expandOfferDetails(firstOffer);
          const price = activePrice(firstOffer);
          const seller = activeSeller(firstOffer);
          if (price > 0) observations.push({qty, price, seller});
          addRange(ranges, qty, price, seller);
        }
      }
      const input = document.querySelector("#aod-qty-selector");
      if (input) await enterQuantity(input, 1);
    } else {
      basePrice = activePrice();
      baseSeller = activeSeller();
      if (!(basePrice > 0)) return {status: "FAILED", error_msg: "Base price not found"};
      ranges = [{start_qty: 1, end_qty: 1, price: basePrice, seller: baseSeller}];
      observations = [{qty: 1, price: basePrice, seller: baseSeller}];

      const select = document.querySelector("#quantity");
      let quantities = testQtys;
      if (select) {
        const options = [...select.options]
          .map((option) => Number(option.value))
          .filter((qty) => (
            Number.isInteger(qty) && qty > 1 && qty <= maxQuantity
          ));
        if (options.length) quantities = options;
      }

      for (const qty of quantities) {
        if (ranges.length >= 5) break;
        const input = firstVisible([
          "input[id*='quantityTextInput']",
          "input.quantity-text-input-with-label",
          "input[name*='quantity']",
        ]);
        if (input) await enterQuantity(input, qty);
        else if (select) {
          setNativeValue(select, qty);
          await sleep(2200);
        } else break;
        const price = activePrice();
        const seller = activeSeller();
        if (price > 0) observations.push({qty, price, seller});
        addRange(ranges, qty, price, seller);
      }
      const input = firstVisible([
        "input[id*='quantityTextInput']",
        "input.quantity-text-input-with-label",
        "input[name*='quantity']",
      ]);
      if (input) await enterQuantity(input, 1);
      else if (select) setNativeValue(select, 1);
    }

    const b2bTiers = ranges.slice(1, 6).map((range, index) => {
      const isLast = index === ranges.slice(1, 6).length - 1;
      const scanReachedLimit = observations.at(-1)?.qty === maxQuantity;
      const qtyText = range.start_qty === range.end_qty
        ? (isLast && scanReachedLimit ? `${range.start_qty}++` : String(range.start_qty))
        : (isLast && scanReachedLimit ? `${range.start_qty}++` : `${range.start_qty}-${range.end_qty}`);
      return {
        qty: range.start_qty,
        price: range.price,
        desc: `QTY ${qtyText} | $${range.price.toFixed(2)} | ${range.seller}`,
      };
    });
    return {
      status: "SUCCESS",
      asin: job.asin,
      price: basePrice,
      seller: baseSeller,
      b2b_tiers: b2bTiers,
      observations,
      scan_complete: observations.at(-1)?.qty === maxQuantity,
      error_msg: "",
    };
  } catch (error) {
    return {
      status: "FAILED",
      error_msg: String(error && error.message ? error.message : error),
    };
  }
})();
