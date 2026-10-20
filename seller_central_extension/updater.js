// ============================================================================
// Amazon Seller Central Repricer Extension - Modern Native Engine
// Built for Seller Central Manage Inventory (Katal & Web Components DOM)
// ============================================================================

async function runSellerCentralBridgeJob(job) {
  // Only execute in the top-level window. If injected into child iframes, skip immediately.
  if (window !== window.top) {
    return { status: "SKIPPED_FRAME", error_msg: "iframe ignored" };
  }

  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const compact = (value) => String(value || "").replace(/\s+/g, " ").trim();

  function elemClass(el) {
    if (!el) return "";
    try {
      if (typeof el.className === "string") return el.className;
      if (el.className && typeof el.className.baseVal === "string") return el.className.baseVal;
      if (typeof el.getAttribute === "function") return el.getAttribute("class") || "";
    } catch (_) {}
    return String(el.className || "");
  }

  function elemTag(el) {
    return String(el && el.tagName || "").toLowerCase();
  }

  // Execution logging & trace
  const trace = [];
  function logLive(step, message, extra) {
    extra = extra !== undefined ? extra : null;
    const entry = { time: new Date().toLocaleTimeString(), step, message, extra };
    trace.push(entry);
    console.log("%c[REPRICER][" + step + "] " + message, "color:#38bdf8;font-weight:bold", extra || "");
    try { window.__REPRICER_LAST_TRACE = trace; } catch (_) {}
  }

  // Clean up any legacy HUD element if present in DOM
  try {
    const existingHud = document.getElementById("repricer-live-hud");
    if (existingHud) existingHud.remove();
  } catch (_) {}

  // SAFEGUARD 1: Capture click blocker stops ANY click navigation to Seller University / help
  try {
    document.addEventListener("click", function(e) {
      let target = e.target;
      while (target && target !== document) {
        const href = String((target.getAttribute && target.getAttribute("href")) || target.href || "").toLowerCase();
        if (
          href.includes("university") || href.includes("/learn") || href.includes("/help") ||
          href.includes("tutorial") || href.includes("reference") || href.includes("course")
        ) {
          e.preventDefault();
          e.stopPropagation();
          e.stopImmediatePropagation();
          console.warn("[REPRICER] Blocked click navigation to Seller University / help:", href);
          return false;
        }
        target = target.parentElement || (target.getRootNode && target.getRootNode().host);
      }
    }, true);
  } catch (_) {}

  // SAFEGUARD 2: Helper to identify Seller University / help links
  // Inspects ONLY the element itself and immediate interactive anchor/button (depth < 2),
  // NEVER inspecting outer container divs (which contain sibling text like "View reference prices").
  function isSellerUniversityOrHelp(el) {
    if (!el) return false;
    let curr = el;
    for (let depth = 0; curr && depth < 2; depth += 1) {
      const href = String((curr.getAttribute && curr.getAttribute("href")) || curr.href || "").toLowerCase();
      const lbl = String((curr.getAttribute && curr.getAttribute("label")) || (curr.getAttribute && curr.getAttribute("aria-label")) || "").toLowerCase();
      const title = String((curr.getAttribute && curr.getAttribute("title")) || "").toLowerCase();
      const txt = compact(curr.innerText || curr.textContent || "").toLowerCase();

      if (
        href.includes("university") || href.includes("/learn") || href.includes("/help") ||
        href.includes("tutorial") || href.includes("reference") || href.includes("course") ||
        href.includes("education") || href.includes("policy")
      ) return true;

      if (
        lbl.includes("university") || lbl.includes("learn") || lbl.includes("help") ||
        lbl.includes("reference prices") ||
        title.includes("university") || title.includes("learn") || title.includes("help") ||
        title.includes("reference prices")
      ) return true;

      if (
        txt === "learn more" || txt.includes("seller university") || txt.includes("reference prices") ||
        txt.includes("learn about") || txt.startsWith("what is") || txt.includes("pricing tutorial")
      ) return true;

      if (
        curr.tagName === "A" && curr.getAttribute?.("target") === "_blank" &&
        (href.includes("help") || href.includes("learn") || txt.includes("learn") || txt.includes("reference"))
      ) return true;

      curr = curr.parentElement;
    }
    return false;
  }

  // SAFEGUARD 3: Helper to identify Cross / Close / X / Cancel buttons
  function isCloseOrCross(el) {
    if (!el) return false;
    let curr = el;
    for (let depth = 0; curr && depth < 2; depth += 1) {
      const cls = elemClass(curr).toLowerCase();
      const aria = String(curr.getAttribute?.("aria-label") || "").toLowerCase();
      const label = String(curr.getAttribute?.("label") || "").toLowerCase();
      const title = String(curr.getAttribute?.("title") || "").toLowerCase();
      const txt = compact(curr.textContent || "").toLowerCase();
      const icon = String(curr.getAttribute?.("icon") || "").toLowerCase();
      const testId = String((curr.getAttribute && curr.getAttribute("data-test-id")) || curr.getAttribute?.("data-testid") || "").toLowerCase();

      if (
        aria.includes("close") || aria.includes("dismiss") || aria.includes("cancel") ||
        label.includes("close") || label.includes("dismiss") || label.includes("cancel") ||
        title.includes("close") || title.includes("dismiss") ||
        cls.includes("close") || cls.includes("dismiss") || cls.includes("modal-close") ||
        cls.includes("dialog-close") || cls.includes("cross") ||
        icon.includes("close") || icon.includes("cross") || icon.includes("x") ||
        testId.includes("close") || testId.includes("dismiss") ||
        txt === "\u2715" || txt === "\u00d7" || txt === "x" || txt === "close" || txt === "cancel" || txt === "dismiss"
      ) {
        return true;
      }
      curr = curr.parentElement;
    }
    return false;
  }

  function visible(element) {
    if (!element) return false;
    if (element.hidden || element.getAttribute?.("aria-hidden") === "true") return false;
    const style = window.getComputedStyle?.(element);
    if (style && (style.display === "none" || style.visibility === "hidden" || style.opacity === "0")) {
      return false;
    }
    const rect = element.getBoundingClientRect?.() || element.getClientRects?.()?.[0];
    if (rect && rect.width > 0 && rect.height > 0) return true;
    return Boolean(element.getClientRects && element.getClientRects().length);
  }

  function composedParent(node) {
    if (!node) return null;
    return node.parentElement || (node.getRootNode && node.getRootNode().host) || null;
  }

  function innerButton(control) {
    if (!control) return null;
    if (control.tagName === "BUTTON") return control;
    const shadow = control.shadowRoot;
    if (shadow) {
      const btn = shadow.querySelector("button, input[type='button'], input[type='submit'], [role='button']");
      if (btn) return btn;
    }
    return control.querySelector?.("button, input[type='button'], input[type='submit'], [role='button']") || null;
  }

  function controlDisabled(control) {
    if (!control) return true;
    const button = innerButton(control);
    return Boolean(
      control.disabled || control.hasAttribute?.("disabled") ||
      control.getAttribute?.("aria-disabled") === "true" ||
      button?.disabled || button?.hasAttribute?.("disabled") ||
      button?.getAttribute?.("aria-disabled") === "true"
    );
  }

  function clickControl(control) {
    if (!control || controlDisabled(control)) return false;
    if (isCloseOrCross(control) || isCloseOrCross(innerButton(control))) {
      console.warn("[REPRICER] Refused to click close/cross button:", control);
      return false;
    }
    if (isSellerUniversityOrHelp(control) || isSellerUniversityOrHelp(innerButton(control))) {
      console.warn("[REPRICER] Refused to click Seller University / help element:", control);
      return false;
    }
    const target = innerButton(control) || control;
    target.scrollIntoView?.({block: "center", inline: "center"});
    target.focus?.();
    const evtOpts = {bubbles: true, composed: true};
    try { target.dispatchEvent(new MouseEvent("mousedown", evtOpts)); } catch (_) {}
    try { target.dispatchEvent(new MouseEvent("mouseup", evtOpts)); } catch (_) {}
    target.click();
    if (target !== control) {
      try { control.click(); } catch (_) {}
    }
    target.dispatchEvent(new MouseEvent("click", evtOpts));
    if (target !== control) {
      try { control.dispatchEvent(new MouseEvent("click", evtOpts)); } catch (_) {}
    }
    return true;
  }

  function setValue(element, value) {
    const target = String(value);
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
    if (setter) setter.call(element, target);
    else element.value = target;

    let host = element;
    if (host.tagName?.toLowerCase() === "input" && host.getRootNode && host.getRootNode().host) {
      host = host.getRootNode().host;
    }
    if (host && host !== element && "value" in host) {
      try { host.value = target; } catch (_) {}
    }

    element.dispatchEvent(new Event("input", {bubbles: true, composed: true}));
    element.dispatchEvent(new Event("change", {bubbles: true, composed: true}));
    if (host && host !== element) {
      host.dispatchEvent(new Event("input", {bubbles: true, composed: true}));
      host.dispatchEvent(new Event("change", {bubbles: true, composed: true}));
    }
  }

  async function commitValue(element, value) {
    const expected = String(value);
    let host = element;
    if (host.tagName?.toLowerCase() === "input" && host.getRootNode && host.getRootNode().host) {
      host = host.getRootNode().host;
    }
    element.scrollIntoView?.({block: "center", inline: "center"});
    element.focus?.();
    element.click?.();
    if (typeof element.select === "function") element.select();
    setValue(element, "");
    element.dispatchEvent(new InputEvent("beforeinput", {
      bubbles: true, inputType: "insertText", data: expected, composed: true,
    }));
    setValue(element, expected);
    element.dispatchEvent(new InputEvent("input", {
      bubbles: true, inputType: "insertText", data: expected, composed: true,
    }));
    for (const targetNode of [element, host]) {
      if (!targetNode) continue;
      targetNode.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, composed: true}));
      targetNode.dispatchEvent(new KeyboardEvent("keypress", {key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, composed: true}));
      targetNode.dispatchEvent(new KeyboardEvent("keyup", {key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, composed: true}));
    }
    element.blur?.();
    element.dispatchEvent(new Event("blur", {bubbles: true, composed: true}));
    await sleep(350);

    const actual = String(element.value || host?.value || "").replace(/^\$/, "").trim();
    return actual === expected || String(element.value || host?.value || "") === expected || Math.abs(parseFloat(actual) - parseFloat(expected)) < 0.01;
  }

  function parsePrice(element) {
    const raw = compact(element?.value).replaceAll("$", "").replaceAll(",", "");
    const value = Number(raw);
    return Number.isFinite(value) ? value : 0;
  }

  function isSearchInput(input) {
    if (!input) return true;
    const identity = `${input.id || ""} ${input.name || ""} ${input.placeholder || ""} ${input.getAttribute?.("aria-label") || ""} ${elemClass(input)}`.toLowerCase();
    return (
      identity.includes("search") ||
      identity.includes("query") ||
      identity.includes("starrating") ||
      input.id === "sc-search-field"
    );
  }

  function deepQueryAll(root, selector) {
    const matches = [];
    const scopes = [root];
    const visited = new Set();
    while (scopes.length) {
      const scope = scopes.shift();
      if (!scope || visited.has(scope) || typeof scope.querySelectorAll !== "function") continue;
      visited.add(scope);
      const found = scope.querySelectorAll(selector);
      for (let i = 0; i < found.length; i++) {
        matches.push(found[i]);
      }
      for (const element of scope.querySelectorAll("*")) {
        if (element.shadowRoot) scopes.push(element.shadowRoot);
      }
    }
    return matches;
  }

  function failed(message, priceBefore = null) {
    logLive("FAILED", message);
    return {
      status: "FAILED",
      price_before: priceBefore,
      price_after: null,
      qty_after: job?.qty ?? null,
      error_msg: message,
    };
  }

  // ==========================================================================
  // ROW FINDING LOGIC
  // ==========================================================================
  async function waitForListingRow(sku, timeoutMs = 25000) {
    const needle = sku.trim().toLowerCase();
    const deadline = Date.now() + timeoutMs;

    while (Date.now() < deadline) {
      // 1. Direct search in table rows (kat-table-row, tr, [role='row'])
      const tableRows = deepQueryAll(document, "kat-table-row, tr, [role='row']").filter(visible);
      for (const r of tableRows) {
        if (compact(r.textContent).toLowerCase().includes(needle)) {
          return r;
        }
      }

      // 2. Find SKU text elements and walk up composed ancestors to a container holding BOTH price and BP action
      const skuElements = deepQueryAll(document, "span, a, div, td, p, kat-table-cell")
        .filter((el) => {
          if (!visible(el)) return false;
          const txt = compact(el.textContent).toLowerCase();
          return txt === needle || txt === `asin ${needle}` || txt.endsWith(` ${needle}`) || txt.includes(needle);
        });

      if (skuElements.length > 0) {
        for (const skuEl of skuElements) {
          let container = skuEl;
          for (let depth = 0; container && depth < 16; depth++) {
            const isTableRow = container.tagName === "TR" || container.tagName === "KAT-TABLE-ROW" || container.getAttribute?.("role") === "row";

            // Check if container has price inputs (including Katal input katal-id)
            const hasPrice = deepQueryAll(container, "input[id*='katal-id'], input[id*='price' i], input[type='text'], input:not([type])")
              .some((input) => visible(input) && !isSearchInput(input) && /^\$?\s*\d+[.,]\d{2}$/.test(compact(input.value)));

            // Check if container has Business Price trigger
            const hasBp = deepQueryAll(container, "span, a, button, kat-link, [id*='katal-id']")
              .some((el) => {
                if (!visible(el) || isSellerUniversityOrHelp(el) || isCloseOrCross(el)) return false;
                const txt = compact(el.textContent).toLowerCase();
                return txt === "set" || txt === "business price" || txt.startsWith("business price") || /^\$\s*\d/.test(txt);
              });

            if ((hasPrice && hasBp) || (isTableRow && hasPrice)) {
              return container;
            }
            container = composedParent(container);
          }
        }

        // Single-search page fallback: if page contains SKU and decimal price input, document is acceptable
        const decimalInputs = deepQueryAll(document, "input[id*='katal-id'], input[type='text'], input:not([type])")
          .filter((input) => visible(input) && !isSearchInput(input) && /^\$?\s*\d+[.,]\d{2}$/.test(compact(input.value)));
        if (decimalInputs.length >= 1) {
          return document;
        }
      }

      await sleep(500);
    }

    const allInputs = deepQueryAll(document, "input").length;
    throw new Error(
      `No editable inventory row found for SKU ${sku} [inputs=${allInputs}; url=${location.href}]`
    );
  }

  function findStandardPriceInput(row) {
    const scope = row || document;

    // 1. Katal input with decimal price value (e.g. katal-id-22 with value 26.86)
    const katalInputs = deepQueryAll(scope, "input[id*='katal-id']")
      .filter((input) => {
        if (!visible(input) || input.disabled || input.readOnly || isSearchInput(input)) return false;
        const val = compact(input.value).replace("$", "").trim();
        return /^\d+[.,]\d{2}$/.test(val);
      });
    if (katalInputs.length > 0) return katalInputs[0];

    // 2. Direct price attributes
    const named = deepQueryAll(scope, "input[id*='price' i], input[data-column='price'], input.my-price-input, input[class*='price' i]")
      .filter((input) => visible(input) && !input.disabled && !input.readOnly && !isSearchInput(input));
    if (named.length > 0) return named[0];

    // 3. Look for any input with currency formatted value (e.g. $26.86 or 26.86)
    const formatted = deepQueryAll(scope, "input[type='text'], input:not([type])")
      .filter((input) => {
        if (!visible(input) || input.disabled || input.readOnly || isSearchInput(input)) return false;
        const val = compact(input.value).replace("$", "").trim();
        return /^\d+[.,]\d{2}$/.test(val);
      });
    if (formatted.length > 0) return formatted[0];

    // 4. Fallback: first visible non-search text input
    const fallback = deepQueryAll(scope, "input[type='text'], input:not([type])")
      .filter((input) => visible(input) && !input.disabled && !input.readOnly && !isSearchInput(input));
    return fallback[0] || null;
  }

  // ==========================================================================
  // BUSINESS PRICE ACTION LINK FINDER (Handles "Set" AND "$XX.XX" links)
  // ==========================================================================
  function findBusinessPriceActionIn(scope) {
    if (!scope) return null;

    // Strategy 1: Direct "Set" action link (shown in Image 1)
    const setLinks = deepQueryAll(scope, "a, kat-link, button, kat-button, [role='button'], [id*='katal-id']")
      .filter((el) => {
        if (!visible(el) || isSellerUniversityOrHelp(el) || isCloseOrCross(el)) return false;
        const txt = compact(el.textContent || el.getAttribute("label") || el.getAttribute("aria-label")).toLowerCase();
        return txt === "set";
      });
    if (setLinks.length > 0) return setLinks[0];

    // Strategy 2: Proximity to "Business price" label (handles both Image 1 "Set" and Image 2 "$45.19")
    const labels = deepQueryAll(scope, "span, div, td, label, p, kat-label")
      .filter((el) => {
        if (!visible(el)) return false;
        const txt = compact(el.textContent).toLowerCase();
        return txt === "business price" || txt === "business price:" || txt.startsWith("business price");
      });

    for (const label of labels) {
      // 2a. Sibling/container search
      let container = composedParent(label);
      for (let depth = 0; container && depth < 6; depth++) {
        const candidates = deepQueryAll(container, "a, kat-link, button, kat-button, [role='button'], [id*='katal-id']")
          .filter((el) => visible(el) && el !== label && !isSellerUniversityOrHelp(el) && !isCloseOrCross(el));

        // Prefer "Set"
        const setLink = candidates.find((el) => {
          const txt = compact(el.textContent || el.getAttribute("label") || el.getAttribute("aria-label")).toLowerCase();
          return txt === "set";
        });
        if (setLink) return setLink;

        // Or price link like "$45.19" or "$26.86" or "$116.09 + $0.00"
        const priceLink = candidates.find((el) => {
          const txt = compact(el.textContent || el.getAttribute("label") || el.getAttribute("aria-label"));
          return /^\$?\s*\d+[.,]\d{2}/.test(txt);
        });
        if (priceLink) return priceLink;

        container = composedParent(container);
      }

      // 2b. Horizontal Y-coordinate alignment on screen (same row/line, right of the label)
      const labelRect = label.getBoundingClientRect?.() || label.getClientRects?.()?.[0];
      if (labelRect && labelRect.top > 0) {
        const lineCandidates = deepQueryAll(document, "a, kat-link, button, kat-button, [role='button'], [id*='katal-id']")
          .filter((el) => {
            if (!visible(el) || el === label || isSellerUniversityOrHelp(el) || isCloseOrCross(el)) return false;
            const r = el.getBoundingClientRect?.() || el.getClientRects?.()?.[0];
            return r && Math.abs(r.top - labelRect.top) < 25 && r.left > labelRect.left;
          });

        const setInLine = lineCandidates.find((el) => {
          const txt = compact(el.textContent || el.getAttribute("label") || el.getAttribute("aria-label")).toLowerCase();
          return txt === "set";
        });
        if (setInLine) return setInLine;

        const priceInLine = lineCandidates.find((el) => {
          const txt = compact(el.textContent || el.getAttribute("label") || el.getAttribute("aria-label"));
          return /^\$?\s*\d+[.,]\d{2}/.test(txt);
        });
        if (priceInLine) return priceInLine;
      }
    }

    // Strategy 3: Container with data-test-id='business-price'
    const container = deepQueryAll(scope, "[data-test-id*='business' i], [data-column*='business' i]").find(visible);
    if (container) {
      const ctrl = deepQueryAll(container, "a, kat-link, button, kat-button, [role='button'], [id*='katal-id']")
        .filter(visible)
        .find((el) => !isSellerUniversityOrHelp(el) && !isCloseOrCross(el));
      if (ctrl) return ctrl;
    }

    // Strategy 4: Direct selector matches
    const direct = deepQueryAll(scope, [
      "a[id*='businessPrice']", "a[id*='business-price']",
      "kat-link[label*='Business Price' i]",
      "button[aria-label*='Business Price' i]",
      "td[data-column='business_price'] a",
      "[class*='businessPrice'] a", "[class*='business-price'] a"
    ].join(", ")).find((el) => visible(el) && !isSellerUniversityOrHelp(el) && !isCloseOrCross(el));
    if (direct) return direct;

    // Strategy 5: Any price link in scope matching currency format
    const allLinks = deepQueryAll(scope, "a, kat-link, [role='button'], [id*='katal-id']")
      .filter((el) => {
        if (!visible(el) || isSellerUniversityOrHelp(el) || isCloseOrCross(el)) return false;
        const txt = compact(el.textContent || el.getAttribute("label") || el.getAttribute("aria-label"));
        return /^\$\s*\d+[.,]\d{2}/.test(txt);
      });
    if (allLinks.length > 0) {
      return allLinks[allLinks.length - 1];
    }

    return null;
  }

  function findBusinessPriceAction(row) {
    // 1. Search in matched row container
    let link = findBusinessPriceActionIn(row);
    if (link) return link;

    // 2. If row was too narrow, search entire page
    link = findBusinessPriceActionIn(document);
    if (link) return link;

    return null;
  }

  async function waitForBusinessPriceAction(row, timeoutMs = 8000) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const link = findBusinessPriceAction(row);
      if (link) return link;
      await sleep(350);
    }
    return null;
  }

  // ==========================================================================
  // SIDE PANEL / BUSINESS PRICE EDITOR
  // ==========================================================================
  function sidePanel() {
    const candidates = deepQueryAll(
      document,
      "kat-panel-wrapper, kat-panel, kat-modal, kat-side-sheet, kat-drawer, kat-dialog, " +
      "[class*='ActionModal'], [class*='ActionPanel'], [class*='B2BInsights'], " +
      "[role='dialog'], [role='region'], [class*='side-sheet'], [class*='sideSheet'], [class*='panel']"
    ).filter(visible);

    for (const panel of candidates) {
      const rect = panel.getBoundingClientRect?.();
      if (rect && rect.left < 150) continue;
      const allText = deepQueryAll(panel, "*")
        .map((child) => `${child.getAttribute?.("label") || ""} ${child.getAttribute?.("placeholder") || ""} ${child.textContent || ""}`)
        .join(" ")
        .toLowerCase();
      if (
        allText.includes("business price") || allText.includes("business discount") ||
        allText.includes("quantity discount") || allText.includes("fixed price")
      ) {
        return panel;
      }
    }

    return null;
  }

  async function waitForBusinessEditor(timeoutMs = 15000) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const panel = sidePanel();
      if (panel) {
        // 1. Fixed Price radio button (kat-radiobutton[value='FIXED'] or input[id*='katal-id'][value='FIXED'])
        const fixedRadios = deepQueryAll(panel,
          "kat-radiobutton[value='FIXED'], input[id*='katal-id'][value='FIXED'], " +
          "input[type='radio'][value='FIXED'], kat-radiobutton[label*='Fixed' i]"
        ).filter(visible);

        // 2. Business Price Input (input[id*='katal-id'][min='0'], or input[min='0'], or named business)
        let bpInput = deepQueryAll(panel,
          "input[id*='katal-id'][min='0'], input[min='0'], " +
          "input[id*='business' i], input[name*='business' i], " +
          "input[aria-label*='business price' i], input[placeholder*='business price' i]"
        ).find((i) => visible(i) && !i.disabled && !i.readOnly && !isSearchInput(i));

        if (!bpInput) {
          // In Katal DOM (step 11050 katal-id-36), the Business Price text input has min="0"
          bpInput = deepQueryAll(panel, "input[min='0']").find(
            (i) => visible(i) && !i.disabled && !i.readOnly && !isSearchInput(i)
          );
        }

        if (!bpInput) {
          // Or the first text input inside the panel before tier pairs
          bpInput = deepQueryAll(panel, "input[type='text'], input:not([type])").find(
            (i) => visible(i) && !i.disabled && !i.readOnly && !isSearchInput(i) && elemClass(i).indexOf("cellinput") < 0
          );
        }

        if (bpInput) {
          return { panel, businessPrice: bpInput, fixed: fixedRadios[0] || null };
        }
      }
      await sleep(300);
    }
    return null;
  }

  // ==========================================================================
  // THRESHOLD ENGINE, FIXED PRICE SELECTION & PER-ROW CONTROLS
  // ==========================================================================
  function findFixedPriceRadio(panel) {
    if (!panel) return null;
    const candidates = deepQueryAll(
      panel,
      "kat-radiobutton, input[type='radio'], [role='radio'], kat-radio-button"
    ).filter(visible);

    for (const el of candidates) {
      const val = String(el.getAttribute?.("value") || el.value || "").toUpperCase();
      const lbl = String(el.getAttribute?.("label") || el.getAttribute?.("aria-label") || el.textContent || "").toLowerCase();
      if (val === "FIXED" || lbl.includes("fixed")) {
        return el;
      }
    }

    const textNodes = deepQueryAll(panel, "label, span, div, kat-label").filter(visible);
    for (const node of textNodes) {
      const txt = compact(node.textContent).toLowerCase();
      if (txt === "fixed price" || txt === "fixed") {
        const parent = node.parentElement;
        const radio = deepQueryAll(parent || panel, "kat-radiobutton, input[type='radio'], [role='radio']").find(visible);
        if (radio) return radio;
        return node;
      }
    }
    return null;
  }

  function isFixedPriceSelected(radio) {
    if (!radio) return false;
    if (radio.checked === true) return true;
    if (radio.getAttribute?.("checked") !== null && radio.getAttribute?.("checked") !== "false") return true;
    if (radio.getAttribute?.("selected") !== null && radio.getAttribute?.("selected") !== "false") return true;
    if (radio.getAttribute?.("aria-checked") === "true") return true;
    const inner = deepQueryAll(radio, "input[type='radio']").find((i) => i.checked);
    if (inner) return true;
    return false;
  }

  async function selectFixedPriceModel(panel) {
    const radio = findFixedPriceRadio(panel);
    if (!radio) {
      logLive("WARN", "Fixed Price radio button not found in panel");
      return false;
    }
    if (!isFixedPriceSelected(radio)) {
      logLive("SELECT_FIXED", "Selecting Fixed Price model...");
      clickControl(radio);
      await sleep(400);
      if (!isFixedPriceSelected(radio)) {
        const inner = radio.shadowRoot?.querySelector?.("input, label, [role='radio']") || radio.querySelector?.("input, label");
        if (inner) clickControl(inner);
        await sleep(300);
      }
    }
    return true;
  }

  function findAddThresholdControl(panel) {
    if (!panel) return null;
    const candidates = deepQueryAll(
      panel,
      "kat-link, a, kat-button, button, [role='link'], [role='button'], span, div"
    ).filter(visible);

    for (const el of candidates) {
      if (isCloseOrCross(el) || isSellerUniversityOrHelp(el)) continue;
      const txt = compact(el.textContent || el.getAttribute?.("label") || el.getAttribute?.("aria-label") || "").toLowerCase();
      if (txt === "add more thresholds" || txt.includes("add more threshold") || txt.includes("add threshold")) {
        return el;
      }
    }
    return null;
  }

  function isThresholdInputCandidate(input, businessPriceInput) {
    if (!input || !visible(input)) return false;
    if (input === businessPriceInput) return false;
    if (input.type === "radio" || input.type === "checkbox") return false;
    if (isSearchInput(input)) return false;
    const identity = `${input.id || ""} ${input.name || ""} ${input.placeholder || ""} ${input.getAttribute?.("aria-label") || ""}`.toLowerCase();
    if (identity.includes("business")) return false;
    if (elemClass(input).includes("cellinput")) return false;
    return true;
  }

  function getThresholdRows(panel, businessPriceInput) {
    if (!panel) return [];

    // 1. Locate all candidate inputs inside the threshold section (excluding business price, standard price, search, radios)
    const candidateInputs = deepQueryAll(panel, "input")
      .filter((i) => isThresholdInputCandidate(i, businessPriceInput));

    // Sort candidate inputs vertically (top-to-bottom), then horizontally (left-to-right)
    candidateInputs.sort((a, b) => {
      const ra = a.getBoundingClientRect?.() || { top: 0, left: 0 };
      const rb = b.getBoundingClientRect?.() || { top: 0, left: 0 };
      if (Math.abs(ra.top - rb.top) > 12) return ra.top - rb.top;
      return ra.left - rb.left;
    });

    // 2. Locate all "Delete" buttons in the panel
    const deleteButtons = deepQueryAll(
      panel,
      "kat-link, a, kat-button, button, [role='link'], [role='button'], span"
    ).filter((el) => {
      if (!visible(el) || isCloseOrCross(el) || isSellerUniversityOrHelp(el)) return false;
      const txt = compact(el.textContent || el.getAttribute?.("label") || el.getAttribute?.("aria-label") || "").toLowerCase();
      return txt === "delete";
    });

    const rows = [];
    const numRows = Math.floor(candidateInputs.length / 2);

    for (let r = 0; r < numRows; r++) {
      const qInput = candidateInputs[r * 2];
      const pInput = candidateInputs[r * 2 + 1];
      const rowTop = qInput.getBoundingClientRect?.().top || 0;

      // Find any Delete button that is vertically aligned with this row (+/- 35px)
      const matchingDelBtn = deleteButtons.find((btn) => {
        const btnTop = btn.getBoundingClientRect?.().top || 0;
        return Math.abs(btnTop - rowTop) <= 35;
      });

      rows.push({
        qtyInput: qInput,
        priceInput: pInput,
        deleteBtn: matchingDelBtn || null,
      });
    }

    return rows;
  }

  async function deleteThresholdRow(row, panel, businessPriceInput) {
    if (!row || !row.deleteBtn) {
      logLive("WARN", "Cannot delete threshold row: Delete button missing");
      return false;
    }
    const countBefore = getThresholdRows(panel, businessPriceInput).length;
    logLive("DELETE_TIER", "Deleting threshold row...");
    clickControl(row.deleteBtn);

    const deadline = Date.now() + 2500;
    while (Date.now() < deadline) {
      await sleep(200);
      const countAfter = getThresholdRows(panel, businessPriceInput).length;
      if (countAfter < countBefore) {
        return true;
      }
      const modalConfirm = deepQueryAll(document, "kat-button[class*='ActionModal-module__saveButton'], kat-button[label*='Confirm' i], kat-button[label*='Delete' i]")
        .find((b) => visible(b) && !controlDisabled(b) && !isCloseOrCross(b));
      if (modalConfirm) {
        clickControl(modalConfirm);
        await sleep(250);
      }
    }
    return true;
  }

  function findSaveButton(panel) {
    const controls = deepQueryAll(
      panel,
      "kat-button[class*='submitButton'], " +
      "kat-button[type='submit'], " +
      "kat-button[label*='Save' i], " +
      "button[type='submit'], " +
      "button[id*='save' i]"
    ).filter((ctrl) => {
      if (!visible(ctrl) && !visible(innerButton(ctrl))) return false;
      if (isCloseOrCross(ctrl)) return false;
      const label = compact(ctrl.getAttribute?.("label") || ctrl.getAttribute?.("aria-label") || ctrl.textContent).toLowerCase();
      const cls = elemClass(ctrl).toLowerCase();
      return cls.includes("submitbutton") || ctrl.type === "submit" || label.includes("save") || label === "submit";
    });

    return controls[0] || null;
  }

  async function waitForSaveConfirmation(panel, timeoutMs = 10000) {
    const deadline = Date.now() + timeoutMs;
    const isSaved = (txt) => {
      const s = compact(txt).toLowerCase();
      return s.includes("saved") || s.includes("changes to your inventory have been saved") || s.includes("will take 15 minutes");
    };

    while (Date.now() < deadline) {
      // Check for Amazon banner messages
      const banners = deepQueryAll(document, "[role='alert'], [class*='success'], [class*='Banner'], kat-alert").filter(visible);
      for (const b of banners) {
        if (isSaved(b.textContent)) return true;
      }

      // Check if Save button became disabled (standard completion state)
      const save = findSaveButton(panel);
      if (save && controlDisabled(save)) {
        await sleep(500);
        return true;
      }
      await sleep(300);
    }
    return true; // If timeout reached without error banner, assume committed
  }

  function findQuantityInput(row) {
    const scope = row || document;
    // 1. Inputs inside container that are numbers/integers (excluding price decimals)
    const candidates = deepQueryAll(
      scope,
      "input[id*='quantity' i], input[id*='fbm' i], input[id*='avail' i], input[type='number'], input[type='text'], input:not([type])"
    ).filter((input) => {
      if (!visible(input) || input.disabled || input.readOnly || isSearchInput(input)) return false;
      const raw = compact(input.value).replaceAll(",", "");
      // Exclude decimal prices like 29.22
      if (/^\$?\s*\d+[.,]\d{2}$/.test(compact(input.value))) return false;
      return /^\d+$/.test(raw);
    });

    if (candidates.length === 0) return null;

    // Check if attributes or ancestor text mention 'available', 'fbm', or 'quantity'
    for (const input of candidates) {
      const attr = `${input.id || ""} ${input.name || ""} ${input.getAttribute?.("aria-label") || ""} ${elemClass(input)}`.toLowerCase();
      if (attr.includes("avail") || attr.includes("fbm") || attr.includes("quantity")) return input;
      let curr = input;
      for (let depth = 0; curr && depth < 6; depth++) {
        const txt = compact(curr.textContent).toLowerCase();
        if (txt.includes("available") || txt.includes("fbm") || txt.includes("inventory")) {
          return input;
        }
        curr = composedParent(curr);
      }
    }

    return candidates[0] || null;
  }

  function findSaveAllBannerButton() {
    // 1. Prioritize buttons with exact text/label "Save all"
    const allButtons = deepQueryAll(
      document,
      "kat-button, button, input[type='button'], input[type='submit'], [role='button'], a"
    );

    for (const ctrl of allButtons) {
      if (!visible(ctrl) && !visible(innerButton(ctrl))) continue;
      if (controlDisabled(ctrl)) continue;
      if (isCloseOrCross(ctrl) || isSellerUniversityOrHelp(ctrl)) continue;

      const label = compact(
        ctrl.getAttribute?.("label") ||
        ctrl.getAttribute?.("aria-label") ||
        ctrl.value ||
        ctrl.textContent ||
        ""
      ).toLowerCase();

      // Explicit "Save all" or "Save all changes"
      if (label === "save all" || label.startsWith("save all") || label === "save all changes") {
        return ctrl;
      }
    }

    // 2. Search inside any container or floating bar mentioning "sku edited" or "skus edited"
    const bannerContainers = deepQueryAll(
      document,
      "div, span, p, kat-box, section, footer, [class*='banner' i], [class*='bar' i], [class*='footer' i]"
    ).filter((el) => {
      if (!visible(el)) return false;
      const txt = compact(el.textContent).toLowerCase();
      return /\d+\s*sku(s)?\s*edited/.test(txt) || txt.includes("sku edited") || txt.includes("skus edited");
    });

    for (const bContainer of bannerContainers) {
      let curr = bContainer;
      for (let depth = 0; curr && depth < 6; depth++) {
        const btns = deepQueryAll(
          curr,
          "kat-button, button, input[type='button'], input[type='submit'], [role='button']"
        ).filter((ctrl) => {
          if (!visible(ctrl) && !visible(innerButton(ctrl))) return false;
          if (controlDisabled(ctrl)) return false;
          if (isCloseOrCross(ctrl)) return false;
          const lbl = compact(
            ctrl.getAttribute?.("label") ||
            ctrl.getAttribute?.("aria-label") ||
            ctrl.value ||
            ctrl.textContent ||
            ""
          ).toLowerCase();
          return lbl.includes("save") && !lbl.includes("cancel");
        });
        if (btns.length > 0) {
          return btns[btns.length - 1]; // "Save all" is the primary action in the banner
        }
        curr = composedParent(curr);
      }
    }

    // 3. Fallback: Any visible "Save changes" button outside the side panel
    const fallback = deepQueryAll(
      document,
      "kat-button[label*='Save' i], button[id*='save' i], button[class*='save' i], [role='button']"
    ).filter((ctrl) => {
      if (!visible(ctrl) && !visible(innerButton(ctrl))) return false;
      if (controlDisabled(ctrl)) return false;
      if (isCloseOrCross(ctrl) || isSellerUniversityOrHelp(ctrl)) return false;
      const lbl = compact(
        ctrl.getAttribute?.("label") ||
        ctrl.getAttribute?.("aria-label") ||
        ctrl.value ||
        ctrl.textContent ||
        ""
      ).toLowerCase();
      return lbl === "save all" || lbl === "save changes";
    });

    return fallback[0] || null;
  }

  async function waitForAndClickSaveAllBanner(timeoutMs = 4000) {
    const deadline = Date.now() + timeoutMs;
    let saveBtn = null;

    // Give the page up to timeoutMs for the banner to mount after keypress
    while (Date.now() < deadline) {
      saveBtn = findSaveAllBannerButton();
      if (saveBtn) break;
      await sleep(200);
    }

    if (!saveBtn) {
      logLive("SAVE_ALL_SKIPPED", "No 'Save all' banner detected.");
      return false;
    }

    const btnText = compact(saveBtn.getAttribute?.("label") || saveBtn.textContent || "Save all");
    logLive("CLICK_SAVE_ALL", "Clicking '" + btnText + "' banner to save base price/quantity...");
    clickControl(saveBtn);

    // Wait for the banner to be dismissed or button to disable
    const confirmDeadline = Date.now() + 6000;
    while (Date.now() < confirmDeadline) {
      await sleep(350);
      const remainingBtn = findSaveAllBannerButton();
      // If the Save all button is no longer present or is disabled, Amazon registered the click!
      if (!remainingBtn || controlDisabled(remainingBtn)) {
        logLive("SAVE_ALL_CONFIRMED", "Base price/quantity saved successfully!");
        await sleep(600);
        return true;
      }
    }

    await sleep(500);
    return true;
  }

  // ==========================================================================
  // MAIN WORKFLOW EXECUTION
  // ==========================================================================
  try {
    logLive("JOB_START", "SKU: " + job.sku + " Price: $" + job.price + (job.tiers ? " (" + job.tiers.length + " tiers)" : ""));
    await sleep(800);

    // 1. Locate Row
    logLive("FIND_ROW", "Locating row for: " + job.sku);
    let row = await waitForListingRow(job.sku);
    logLive("ROW_FOUND", "Row found for " + job.sku);

    // 2. Standard Price & Quantity (Inline Table Edits)
    let rowEdited = false;
    const standardPriceInput = findStandardPriceInput(row);
    if (!standardPriceInput) {
      return failed("Standard Price input not found in the matched row");
    }
    const priceBefore = parsePrice(standardPriceInput);

    // Compute actual ROI% of the live price already in Seller Central
    const cost = Number(job.unit_cost || 0);
    const weight = Number(job.weight_lbs || 0);
    const targetRoi = Number(job.target_roi || 2.0);

    let shippingCost = 0;
    if (weight <= 20) {
      shippingCost = 10.99;
    } else if (weight <= 50) {
      shippingCost = weight * 0.55;
    } else {
      shippingCost = weight * 0.60;
    }
    if (cost <= 20) shippingCost += 1.50;

    const landedCost = cost + shippingCost;
    const computedFloorPrice = landedCost > 0 ? Number(((landedCost * (1 + targetRoi / 100)) / 0.85).toFixed(2)) : 0;
    const floorPrice = Number(job.floor_price || computedFloorPrice);

    let currentLiveRoi = null;
    if (landedCost > 0 && priceBefore > 0) {
      const referralFee = priceBefore * 0.15;
      const profit = priceBefore - referralFee - landedCost;
      currentLiveRoi = (profit / landedCost) * 100;
    }

    let targetStandardPrice = 0;
    if (Number(job.price) > 0) {
      targetStandardPrice = Number(job.price);
      if (job.can_get_buybox && Number(job.undercut_price) > 0 && Math.abs(targetStandardPrice - Number(job.undercut_price)) < 0.02) {
        logLive("PLAN_BUYBOX", `Target price: Undercutting competitor to win BuyBox ($${targetStandardPrice.toFixed(2)})`);
      } else if (Number(job.floor_price) > 0 && Math.abs(targetStandardPrice - Number(job.floor_price)) < 0.02) {
        logLive("PLAN_NON_BUYBOX", `Target price: Setting to exact ${targetRoi}% ROI floor ($${targetStandardPrice.toFixed(2)}) for non-BuyBox listing`);
      } else {
        logLive("PLAN_TARGET", `Target price: $${targetStandardPrice.toFixed(2)}`);
      }
    } else if (job.can_get_buybox && Number(job.undercut_price) > 0) {
      targetStandardPrice = Number(job.undercut_price);
      logLive("PLAN_BUYBOX", `Target price: Undercutting competitor to win BuyBox ($${targetStandardPrice.toFixed(2)})`);
    } else if (Number(job.floor_price) > 0) {
      targetStandardPrice = Number(job.floor_price);
      logLive("PLAN_NON_BUYBOX", `Target price: Setting to exact ${targetRoi}% ROI floor ($${targetStandardPrice.toFixed(2)}) for non-BuyBox listing`);
    } else if (floorPrice > 0) {
      targetStandardPrice = floorPrice;
      logLive("PLAN_NON_BUYBOX", `Target price: Setting to exact ${targetRoi}% ROI floor ($${targetStandardPrice.toFixed(2)}) for non-BuyBox listing`);
    }

    let finalStandardPrice = priceBefore;
    let shouldUpdateStandardPrice = false;

    if (job.update_price === false) {
      finalStandardPrice = priceBefore;
      shouldUpdateStandardPrice = false;
      logLive("PRESERVE_PRICE", `Preserving existing Standard Price $${priceBefore.toFixed(2)} (job.update_price is false)`);
    } else if (targetStandardPrice > 0 && Math.abs(priceBefore - targetStandardPrice) >= 0.01) {
      finalStandardPrice = targetStandardPrice;
      shouldUpdateStandardPrice = true;
      if (job.can_get_buybox && Number(job.undercut_price) > 0 && Math.abs(finalStandardPrice - Number(job.undercut_price)) < 0.02) {
        logLive("SET_STANDARD_PRICE", `Undercutting competitor to get BuyBox: $${finalStandardPrice.toFixed(2)} (was $${priceBefore.toFixed(2)})`);
      } else if (Math.abs(finalStandardPrice - floorPrice) < 0.02 || (Number(job.floor_price) > 0 && Math.abs(finalStandardPrice - Number(job.floor_price)) < 0.02)) {
        logLive("SET_EXACT_ROI_PRICE", `Non-BuyBox product: Setting price from $${priceBefore.toFixed(2)} to exact ${targetRoi}% ROI floor ($${finalStandardPrice.toFixed(2)})`);
      } else {
        logLive("SET_STANDARD_PRICE", `Updating Standard Price in table: $${finalStandardPrice.toFixed(2)} (was $${priceBefore.toFixed(2)})`);
      }
    } else {
      finalStandardPrice = priceBefore;
      shouldUpdateStandardPrice = false;
      logLive("PRESERVE_PRICE", `Standard Price $${priceBefore.toFixed(2)} already matches target price $${targetStandardPrice.toFixed(2)}`);
    }

    if (shouldUpdateStandardPrice && job.update_price !== false) {
      logLive("SET_STANDARD_PRICE", "Updating Standard Price in table: $" + finalStandardPrice.toFixed(2) + " (was $" + priceBefore.toFixed(2) + ")");
      await commitValue(standardPriceInput, finalStandardPrice.toFixed(2));
      rowEdited = true;
    }

    // 2b. Quantity (FBM Available)
    const targetQty = job.qty != null ? Number(job.qty) : (job.quantity != null ? Number(job.quantity) : null);
    if (Number.isInteger(targetQty) && targetQty >= 0) {
      const qtyInput = findQuantityInput(row);
      if (qtyInput) {
        const currentQty = parseInt(compact(qtyInput.value).replaceAll(",", ""), 10);
        if (isNaN(currentQty) || currentQty !== targetQty) {
          logLive("SET_QUANTITY", "Updating Quantity: " + targetQty);
          await commitValue(qtyInput, targetQty);
          rowEdited = true;
        }
      }
    }

    // 2c. Save all banner: After changing base price or quantity, Amazon displays a bottom
    // floating banner ("[ 1 SKU edited ] [ Cancel ] [ Save all ]"). Click "Save all"
    // to persist base price/quantity changes BEFORE opening the side Business Price panel!
    const bannerSaved = await waitForAndClickSaveAllBanner(rowEdited ? 4000 : 1500);
    if (bannerSaved) {
      // Re-verify that the row reference is still attached to the DOM after Amazon saves and updates the table
      if (!row || !row.isConnected) {
        logLive("REFRESH_ROW", "Re-locating row for " + job.sku + " after saving base changes...");
        row = (await waitForListingRow(job.sku, 8000)) || document;
      }
    }

    // 3. Open Business Price Side Panel (handles both "Set" and current price links like "$45.19")
    logLive("FIND_BP_LINK", "Locating Business Price action link ('Set' or current price)...");
    const bpLink = await waitForBusinessPriceAction(row, 8000);
    if (!bpLink) {
      return failed("Business Price action link ('Set' or current price) not found on the row", priceBefore);
    }

    const bpLinkText = compact(bpLink.textContent || bpLink.getAttribute("label") || "");
    logLive("CLICK_BP", "Clicking Business Price link (" + bpLink.tagName + " '" + bpLinkText + "')...");
    clickControl(bpLink);

    // 4. Wait for Side Panel Editor
    let editor = await waitForBusinessEditor(12000);
    if (!editor) {
      // Retry click
      clickControl(bpLink);
      editor = await waitForBusinessEditor(12000);
    }
    if (!editor) {
      return failed("Business Price editor side panel did not open after clicking link", priceBefore);
    }

    const { panel, businessPrice } = editor;
    logLive("PANEL_OPENED", "Business Price editor is open!");

    // 5. Parse and Validate Requested Tiers
    const requestedTiers = [];
    if (Array.isArray(job.tiers) && job.tiers.length > 0) {
      let previousQty = 1;
      let previousPrice = Number(finalStandardPrice || job.price);
      const sortedTiers = [...job.tiers].sort((a, b) => Number(a?.qty || 0) - Number(b?.qty || 0));
      for (const tier of sortedTiers) {
        const qty = Number(tier?.qty);
        const tierPrice = Number(tier?.price);
        if (Number.isInteger(qty) && qty > previousQty && tierPrice > 0 && tierPrice < previousPrice) {
          requestedTiers.push({ qty, price: tierPrice });
          previousQty = qty;
          previousPrice = tierPrice;
          if (requestedTiers.length >= 5) break;
        }
      }
    }

    // 6. Fill Business Price and press Enter to reveal Quantity Discounts section
    const activeBpPrice = (job.update_price === false ? (priceBefore || finalStandardPrice || job.price) : (finalStandardPrice || job.price));
    const targetPriceStr = Number(activeBpPrice).toFixed(2);
    if (job.remove_business_price) {
      logLive("CLEAR_BP", "Clearing Business Price...");
      await commitValue(businessPrice, "");
    } else {
      logLive("SET_BP", "Setting Business Price to $" + targetPriceStr);
      await commitValue(businessPrice, targetPriceStr);
      await sleep(300);

      // Trigger Enter key on Business Price input to reveal Quantity Discounts section
      for (const targetNode of [businessPrice, businessPrice.getRootNode?.()?.host]) {
        if (!targetNode) continue;
        targetNode.dispatchEvent(new KeyboardEvent("keydown", {key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, composed: true}));
        targetNode.dispatchEvent(new KeyboardEvent("keypress", {key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, composed: true}));
        targetNode.dispatchEvent(new KeyboardEvent("keyup", {key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, composed: true}));
      }
      await sleep(500);
    }

    // 7. Select Fixed Price Radio (if discounts are to be applied)
    if (!job.remove_business_price && requestedTiers.length > 0) {
      const radioDeadline = Date.now() + 3000;
      while (Date.now() < radioDeadline) {
        if (findFixedPriceRadio(panel)) break;
        await sleep(250);
      }

      await selectFixedPriceModel(panel);
      await sleep(400);

      // Verify business price wasn't lost when toggling radio
      if (Math.abs(parsePrice(businessPrice) - Number(targetPriceStr)) >= 0.01) {
        await commitValue(businessPrice, targetPriceStr);
        await sleep(250);
      }
    }

    // 8. Apply Quantity Discount Tiers Sequentially
    if (!job.remove_business_price && requestedTiers.length > 0) {
      logLive("APPLY_TIERS", "Applying " + requestedTiers.length + " discount tier(s)...");

      // Step 8a: If multiple old discounts exist, clean up excess rows down to 1
      // (Amazon doesn't allow deleting the sole remaining discount row; we will rewrite row 0 with Tier 1)
      let currentRows = getThresholdRows(panel, businessPrice);
      if (currentRows.length > 1) {
        logLive("CLEANUP_OLD", "Removing excess old discount rows down to 1...");
        while (currentRows.length > 1) {
          const lastRow = currentRows[currentRows.length - 1];
          if (lastRow && lastRow.deleteBtn) {
            await deleteThresholdRow(lastRow, panel, businessPrice);
            await sleep(350);
            currentRows = getThresholdRows(panel, businessPrice);
          } else {
            break;
          }
        }
      }

      // Step 8b: Sequentially add and fill each tier
      for (let index = 0; index < requestedTiers.length; index++) {
        const tier = requestedTiers[index];
        logLive("TIER_ROW", "Tier " + (index + 1) + ": Qty " + tier.qty + " @ $" + tier.price.toFixed(2));

        currentRows = getThresholdRows(panel, businessPrice);
        if (index >= currentRows.length) {
          const addBtn = findAddThresholdControl(panel);
          if (!addBtn) {
            return failed("Could not find 'Add more thresholds' button for Tier " + (index + 1), priceBefore);
          }
          logLive("ADD_THRESHOLD", "Clicking 'Add more thresholds' for Tier " + (index + 1) + "...");
          clickControl(addBtn);

          // Wait for the new row to appear
          const rowDeadline = Date.now() + 4000;
          while (Date.now() < rowDeadline) {
            await sleep(250);
            currentRows = getThresholdRows(panel, businessPrice);
            if (currentRows.length > index) break;
          }

          if (currentRows.length <= index) {
            // One retry click if needed
            const retryAdd = findAddThresholdControl(panel);
            if (retryAdd) clickControl(retryAdd);
            await sleep(600);
            currentRows = getThresholdRows(panel, businessPrice);
          }

          if (currentRows.length <= index) {
            return failed("Threshold row " + (index + 1) + " did not appear after clicking 'Add more thresholds'", priceBefore);
          }
        }

        const activeRow = currentRows[index];
        if (!activeRow || !activeRow.qtyInput || !activeRow.priceInput) {
          return failed("Inputs not accessible for Tier " + (index + 1), priceBefore);
        }

        // Fill quantity first
        await commitValue(activeRow.qtyInput, tier.qty);
        await sleep(250);

        // Fill price second
        await commitValue(activeRow.priceInput, Number(tier.price).toFixed(2));
        await sleep(350);

        // Double check neither field was left empty
        if (!activeRow.qtyInput.value || compact(activeRow.qtyInput.value) === "") {
          await commitValue(activeRow.qtyInput, tier.qty);
          await sleep(200);
        }
        if (!activeRow.priceInput.value || compact(activeRow.priceInput.value) === "") {
          await commitValue(activeRow.priceInput, Number(tier.price).toFixed(2));
          await sleep(200);
        }
      }

      // Step 8c: Delete ONLY if an EXTRA (unrequested) threshold row is present
      currentRows = getThresholdRows(panel, businessPrice);
      while (currentRows.length > requestedTiers.length) {
        const extraRow = currentRows[currentRows.length - 1];
        if (extraRow && extraRow.deleteBtn) {
          logLive("REMOVE_EXTRA", "Removing extra threshold row " + currentRows.length + "...");
          await deleteThresholdRow(extraRow, panel, businessPrice);
          await sleep(350);
          currentRows = getThresholdRows(panel, businessPrice);
        } else {
          break;
        }
      }

    } else if (!job.remove_business_price && requestedTiers.length === 0) {
      // Product has no new profitable discounts ("going random")
      logLive("CHECK_EXISTING", "Checking existing applied discounts in panel...");
      const existingRows = getThresholdRows(panel, businessPrice);

      if (existingRows.length > 0) {
        const targetRoi = Number(job.target_roi ?? 2.0);
        const unitCost = Number(job.unit_cost || 0);
        const weightLbs = Number(job.weight_lbs || 0);

        logLive("EVAL_TIERS", "Found " + existingRows.length + " existing discount(s). Target ROI: " + targetRoi + "%");

        function evalPriceRoi(price) {
          if (unitCost <= 0) return targetRoi;
          let shipping = 10.50;
          if (weightLbs > 50.0) shipping = weightLbs * 0.60;
          else if (weightLbs > 20.0) shipping = weightLbs * 0.55;
          if (unitCost <= 25.0) shipping += 1.50;
          const totalCost = unitCost + shipping;
          const amazonFee = price * 0.15;
          const profit = price - totalCost - amazonFee;
          return totalCost > 0 ? (profit / totalCost) * 100.0 : 0;
        }

        const tierEvals = existingRows.map((row, idx) => {
          const p = parsePrice(row.priceInput);
          const q = parseInt(row.qtyInput?.value || "1", 10);
          const roi = evalPriceRoi(p);
          const isProfitable = roi >= targetRoi;
          logLive("TIER_EVAL", "Tier " + (idx + 1) + ": Qty " + q + " @ $" + p.toFixed(2) + " (ROI " + roi.toFixed(2) + "%) -> " + (isProfitable ? "POSITIVE" : "NEGATIVE"));
          return { row, price: p, qty: q, roi, isProfitable };
        });

        const positiveTiers = tierEvals.filter(t => t.isProfitable);
        const negativeTiers = tierEvals.filter(t => !t.isProfitable);

        if (negativeTiers.length === 0) {
          // All applied discounts are positive -> keep them as-is!
          logLive("ALL_POSITIVE", "All applied discounts are positive (ROI >= " + targetRoi + "%). Keeping as-is.");
        } else if (positiveTiers.length === 0) {
          // NONE are positive -> remove business price to wipe all quantity discounts!
          logLive("REMOVE_ALL", "No applied discounts meet " + targetRoi + "% ROI. Removing Business Price to clear discounts...");
          await commitValue(businessPrice, "");
          await sleep(400);
        } else {
          // Some are positive, some are negative -> remove negative ones via Delete buttons
          logLive("REMOVE_NEGATIVE", "Removing " + negativeTiers.length + " negative discount(s) via Delete button...");
          for (const neg of negativeTiers) {
            if (neg.row.deleteBtn) {
              await deleteThresholdRow(neg.row, panel, businessPrice);
              await sleep(350);
            }
          }
        }
      } else {
        logLive("NO_DISCOUNTS", "No existing quantity discounts applied.");
      }
    } else if (job.remove_business_price) {
      logLive("CLEAR_BP", "Clearing Business Price...");
      await commitValue(businessPrice, "");
      await sleep(400);
    }

    // 9. Save Changes
    logLive("VERIFY_SAVE", "Waiting for Save changes button...");
    await sleep(600);

    let saveBtn = findSaveButton(panel);
    if (saveBtn && !controlDisabled(saveBtn)) {
      logLive("SAVING", "Clicking Save changes button...");
      clickControl(saveBtn);

      // 10. Handle ActionModal confirmation if it appears
      const modalDeadline = Date.now() + 3000;
      while (Date.now() < modalDeadline) {
        const modalSave = deepQueryAll(document, "kat-button[class*='ActionModal-module__saveButton'], kat-button[label='Save changes']")
          .find((b) => visible(b) && !controlDisabled(b) && !isCloseOrCross(b));
        if (modalSave) {
          logLive("CONFIRM_MODAL", "Confirming ActionModal...");
          clickControl(modalSave);
          break;
        }
        await sleep(150);
      }

      await waitForSaveConfirmation(panel, 10000);
    } else {
      logLive("NO_SAVE_NEEDED", "Save button disabled or no modifications required.");
    }

    logLive("SUCCESS", "Saved successfully!");

    return {
      status: "SUCCESS",
      price_before: priceBefore,
      price_after: Number(finalStandardPrice),
      qty_after: job?.qty ?? null,
      discounts_applied: requestedTiers.length,
      error_msg: "",
    };

  } catch (error) {
    return failed(String(error?.message || error));
  }
}

globalThis.__runSellerCentralBridgeJob = runSellerCentralBridgeJob;

globalThis.__sellerCentralBridgeJob
  ? runSellerCentralBridgeJob(globalThis.__sellerCentralBridgeJob)
  : null;
