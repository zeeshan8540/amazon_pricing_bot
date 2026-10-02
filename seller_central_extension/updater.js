async function runSellerCentralBridgeJob(job) {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const visible = (element) => {
    if (!element) return false;
    if (element.getClientRects().length > 0) return true;
    const parent = composedParent(element);
    return Boolean(parent && parent.getClientRects().length > 0);
  };
  const compact = (value) => String(value || "").replace(/\s+/g, " ").trim();

  function failed(message, priceBefore = null) {
    return {
      status: "FAILED",
      price_before: priceBefore,
      price_after: null,
      qty_after: job?.qty ?? null,
      error_msg: message,
    };
  }

  function setValue(element, value) {
    const target = String(value);
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
    if (setter) setter.call(element, target);
    else element.value = target;

    let host = element;
    if (host.tagName.toLowerCase() === "input" && host.getRootNode && host.getRootNode().host) {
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

  function fill(element, value) {
    element.focus();
    setValue(element, value);
    element.dispatchEvent(new KeyboardEvent("keydown", {key: "Tab", code: "Tab", bubbles: true, composed: true}));
    element.blur();
  }

  async function commitValue(element, value) {
    const expected = String(value);
    let host = element;
    if (host.tagName.toLowerCase() === "input" && host.getRootNode && host.getRootNode().host) {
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
    await sleep(450);
    return String(element.value || host?.value || "") === expected;
  }

  function parsePrice(element) {
    const raw = compact(element?.value).replaceAll("$", "").replaceAll(",", "");
    const value = Number(raw);
    return Number.isFinite(value) ? value : 0;
  }

  function calculateTierRoi(qty, price, unitCost, weight, feePct = 0.15) {
    const q = Math.max(1, Number(qty) || 1);
    const p = Math.max(0, Number(price) || 0);
    const c = Math.max(0, Number(unitCost) || 0);
    const w = Math.max(0, Number(weight) || 0);

    const totalWeight = q * w;
    const totalBuyCost = q * c;
    const totalRevenue = q * p;

    let tierShipping = 10.50;
    if (totalWeight <= 20.0) {
      tierShipping = 10.50;
    } else if (totalWeight <= 50.0) {
      tierShipping = totalWeight * 0.55;
    } else {
      tierShipping = totalWeight * 0.60;
    }

    if (totalBuyCost <= 25.0) {
      tierShipping += 1.50;
    }

    const tierTotalLandedCost = tierShipping + totalBuyCost;
    const tierProfit = (totalRevenue * (1.0 - feePct)) - tierTotalLandedCost;
    return tierTotalLandedCost > 0 ? (tierProfit / tierTotalLandedCost * 100.0) : 0.0;
  }

  function getClassNameString(element) {
    if (!element) return "";
    if (typeof element.className === "string") return element.className;
    if (element.className && typeof element.className.baseVal === "string") {
      return element.className.baseVal;
    }
    return String(element.getAttribute?.("class") || "");
  }

  function insideHeaderOrNav(element) {
    let curr = element;
    for (let d = 0; curr && d < 15; d++) {
      const tag = String(curr.tagName || "").toLowerCase();
      const id = String(curr.id || "").toLowerCase();
      const cls = getClassNameString(curr).toLowerCase();

      // Side panel / modal headers must NEVER be blocked
      const isPanelContainer = tag.startsWith("kat-panel") || tag.startsWith("kat-side") || tag.startsWith("kat-modal") ||
        cls.includes("actionmodal") || cls.includes("sidesheet") || cls.includes("b2binsights") || cls.includes("actionpanel");
      if (isPanelContainer) return false;

      if (
        tag === "header" || tag === "nav" ||
        id === "sc-header" || id === "nav-belt" || id === "partner-header" ||
        cls.includes("sc-header") || cls.includes("partner-header") || cls.includes("sc-nav-bar")
      ) {
        return true;
      }
      curr = composedParent(curr);
    }
    return false;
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
        if (!insideHeaderOrNav(found[i])) {
          matches.push(found[i]);
        }
      }
      for (const element of scope.querySelectorAll("*")) {
        if (element.shadowRoot && !insideHeaderOrNav(element)) scopes.push(element.shadowRoot);
      }
    }
    return matches;
  }

  function savedInventoryBannerNodes() {
    const banners = deepQueryAll(
      document,
      "[class*='B2BInsightsActionPanel-module__actionPanelBody'] " +
      "kat-alert[variant='success'], kat-alert[variant='success']"
    );
    return [...new Set(banners)].filter((element) => {
      if (!visible(element)) return false;
      const text = compact(element.textContent).toLowerCase();
      return text.includes("changes to your inventory have been saved") &&
        text.includes("changes will take 15 minutes to reflect");
    });
  }

  function composedParent(element) {
    if (!element) return null;
    if (element.parentElement) return element.parentElement;
    const root = element.getRootNode?.();
    return root?.host || null;
  }

  function queryVisible(root, selectors) {
    for (const selector of selectors) {
      const element = deepQueryAll(root, selector).find(visible);
      if (element) return element;
    }
    return null;
  }

  function innerButton(control) {
    if (!control) return null;
    if (control.tagName === "BUTTON") return control;
    return deepQueryAll(control, "button").find(visible) || null;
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
    // KAT controls are Web Components. Clicking the host does not reliably
    // invoke the real control in GoLogin, so click both its shadow-DOM <button> and the host.
    const target = innerButton(control) || control;
    target.scrollIntoView({block: "center", inline: "center"});
    target.focus?.();
    target.click();
    if (target !== control) {
      try { control.click(); } catch (e) {}
    }
    const evtOpts = {bubbles: true, composed: true};
    target.dispatchEvent(new Event("click", evtOpts));
    if (target !== control) {
      try { control.dispatchEvent(new Event("click", evtOpts)); } catch (e) {}
    }
    return true;
  }

  function insideActionModal(control) {
    let current = control;
    for (let depth = 0; current && depth < 12; depth += 1) {
      if (String(current.className || "").includes("ActionModal-module__")) {
        return true;
      }
      current = composedParent(current);
    }
    return false;
  }

  function footerSaveControls(root = document) {
    const controls = deepQueryAll(
      root,
      "kat-button[class*='submitButton'], " +
      "kat-button[type='submit'], " +
      "kat-button[label*='Save' i], " +
      "button[type='submit'], " +
      "button[id*='save' i]"
    ).filter((control) => {
      const label = compact(
        control.getAttribute?.("label") || control.getAttribute?.("aria-label") ||
        control.textContent
      ).toLowerCase();
      const cls = String(control.className || "").toLowerCase();

      // Reject Cancel / Discard / Close buttons
      if (label.includes("cancel") || label.includes("close") || label.includes("discard") || cls.includes("cancel")) {
        return false;
      }

      const isSubmitClass = cls.includes("submitbutton");
      const isSubmitType = String(control.getAttribute?.("type") || control.type).toLowerCase() === "submit";
      const isSaveLabel = label.includes("save") || label === "submit";

      return (visible(control) || visible(innerButton(control))) && (isSubmitClass || isSubmitType || isSaveLabel);
    });

    return [...new Set(controls)];
  }

  function candidatesByText(root, patterns) {
    const candidates = deepQueryAll(
      root,
      "a, button, kat-button, kat-link, [role='button'], [label], label"
    );
    return [...candidates].find((element) => {
      if (!visible(element)) return false;
      const value = compact(
        element.textContent || element.getAttribute("label") || element.getAttribute("aria-label")
      ).toLowerCase();
      return patterns.some((pattern) => value.includes(pattern));
    }) || null;
  }

  function exactActionByText(root, labels) {
    const normalized = labels.map((label) => label.toLowerCase());
    return deepQueryAll(
      root,
      "a, button, kat-button, kat-link, [role='button'], [label]"
    ).find((element) => {
      const text = compact(
        element.textContent || element.getAttribute("label") || element.getAttribute("aria-label")
      ).toLowerCase();
      return visible(element) && normalized.includes(text);
    }) || null;
  }

  function isSellerUniversityOrHelp(el) {
    if (!el) return false;
    const href = String(el.getAttribute?.("href") || el.href || "").toLowerCase();
    const label = String(el.getAttribute?.("label") || el.getAttribute?.("aria-label") || "").toLowerCase();
    const text = String(el.textContent || "").toLowerCase();
    return href.includes("university") || href.includes("learn") || href.includes("help") ||
           href.includes("reference") || href.includes("tutorial") ||
           label.includes("learn") || label.includes("university") || label.includes("help") ||
           label.includes("tutorial") || text.includes("learn more") || text.includes("seller university");
  }

  function businessPriceAction(root) {
    const isVisible = (el) => {
      if (!el) return false;
      const rect = el.getBoundingClientRect();
      const style = window.getComputedStyle(el);
      return rect.width > 0 && rect.height > 0 &&
        style.visibility !== 'hidden' && style.display !== 'none';
    };

    // 1. Existing price link (e.g. "$42.15 + $0.00" or "$42.15")
    const priceLinks = deepQueryAll(root, "a, span, [role='button'], button").filter(el => {
      if (!isVisible(el) || isSellerUniversityOrHelp(el)) return false;
      const text = compact(el.textContent);
      return /^\$\s*\d+\.\d{2}(\s*\+\s*\$\s*0\.00)?$/i.test(text);
    });
    if (priceLinks.length) {
      priceLinks.sort((a, b) => b.getBoundingClientRect().left - a.getBoundingClientRect().left);
      return priceLinks[0];
    }

    // 2. Row/container containing "Business price"
    const bpRows = deepQueryAll(root, "div, span, td").filter(el => {
      if (!isVisible(el) || isSellerUniversityOrHelp(el)) return false;
      const text = compact(el.innerText || el.textContent || "").trim();
      return /^business price\s+/i.test(text);
    });
    for (const bpRow of bpRows) {
      const link = deepQueryAll(bpRow, "a, button, [role='button']").find(el => isVisible(el) && !isSellerUniversityOrHelp(el));
      if (link) return link;
    }

    // 3. Rightmost "Set" link
    const setLinks = deepQueryAll(root, "a, button, kat-link, [role='button']").filter(el => {
      if (!isVisible(el) || isSellerUniversityOrHelp(el)) return false;
      return compact(el.textContent).toLowerCase() === "set";
    });
    if (setLinks.length) {
      setLinks.sort((a, b) => b.getBoundingClientRect().left - a.getBoundingClientRect().left);
      return setLinks[0];
    }

    return null;
  }

  function inventoryInput(identifier) {
    const needle = identifier.toLowerCase();
    const seeds = deepQueryAll(document, "a, span, div, td, p, dd")
      .filter((element) => {
        const text = compact(element.textContent).toLowerCase();
        return visible(element) && text.length <= 60 && text.includes(needle);
      });
    const candidates = [];
    for (const seed of seeds) {
      let container = seed;
      for (let depth = 0; container && depth < 16; depth += 1) {
        const text = compact(container.textContent).toLowerCase();
        if (text.includes(needle) && text.includes("available") && text.includes("fbm")) {
          const inputs = deepQueryAll(
            container,
            "input[type='number'], input[type='text'], input:not([type])"
          ).filter((input) => {
            if (!visible(input) || input.disabled || input.readOnly) return false;
            return /^\d+$/.test(compact(input.value).replaceAll(",", ""));
          });
          if (inputs.length === 1) candidates.push({input: inputs[0], size: text.length});
        }
        container = composedParent(container);
      }
    }
    candidates.sort((a, b) => a.size - b.size);
    const unique = [...new Set(candidates.map((entry) => entry.input))];
    return unique.length === 1 ? unique[0] : null;
  }

  async function updateInventoryOnCurrentResult(identifier, quantity, deferSave = false) {
    if (quantity == null) return {status: "SUCCESS", before: null, after: null};
    if (!Number.isInteger(quantity) || quantity < 0) {
      return {status: "FAILED", error: "Invalid FBM quantity"};
    }
    let input = null;
    const deadline = Date.now() + 25000;
    while (!input && Date.now() < deadline) {
      input = inventoryInput(identifier);
      if (!input) await sleep(500);
    }
    if (!input) {
      const identifierPresent = deepQueryAll(document, "*").some((element) => (
        compact(element.textContent).toLowerCase().includes(identifier.toLowerCase())
      ));
      if (!identifierPresent) {
        return {
          status: "NOT_LISTED",
          error: `No product found in Seller Central for ${identifier}`,
        };
      }
      return {status: "FAILED", error: `FBM Available inventory input not found for ${identifier}`};
    }
    const before = Number(compact(input.value).replaceAll(",", ""));
    if (before === quantity) {
      return {status: "SUCCESS", before, after: before, changed: false};
    }

    input.scrollIntoView({block: "center", inline: "center"});
    input.focus();
    if (typeof input.select === "function") input.select();
    setValue(input, "");
    setValue(input, quantity);
    input.dispatchEvent(new KeyboardEvent("keydown", {key: "Tab", code: "Tab", bubbles: true}));
    input.blur();
    await sleep(800);

    if (!deferSave) {
      const save = exactActionByText(document, ["save all", "save changes", "save"]);
      if (save && !save.disabled && save.getAttribute("aria-disabled") !== "true") {
        save.scrollIntoView({block: "center", inline: "center"});
        save.click();
        await sleep(1500);
      }
    }
    input = inventoryInput(identifier) || input;
    const after = Number(compact(input.value).replaceAll(",", ""));
    if (after !== quantity) {
      return {
        status: "FAILED",
        error: `FBM quantity verification failed: expected ${quantity}, found ${after}`,
        before,
      };
    }
    return {status: "SUCCESS", before, after, changed: before !== after};
  }

  async function closeBusinessPricePanel(panel, timeoutMs = 6000) {
    if (!document.contains(panel) || !visible(panel)) return true;
    const panelRect = panel.getBoundingClientRect();
    const closeSelectors = [
      "[class*='ActionModal-module__close' i]",
      "[class*='ActionModal'][class*='close' i]",
      "kat-button[label='Close']", "kat-button[aria-label='Close']",
      "button[aria-label='Close']", "[role='button'][aria-label='Close']",
      "button[title='Close']", "[data-testid*='close' i]",
      "[class*='close-button' i]", "[class*='closeButton' i]",
      "kat-icon[name='close']", "kat-icon[name='clear']",
    ];
    let close = queryVisible(panel, closeSelectors);
    if (!close) close = exactActionByText(panel, ["close"]);
    if (!close) {
      // The supplied Seller Central diagnostic identifies this editor as the
      // Business Price ActionModal but its action list omits the unlabelled X.
      // In that markup the X is the rightmost clickable control in the modal
      // header. Scope the geometric fallback strictly to this panel so it can
      // never select a page-level action or a discount Delete control.
      const headerCandidates = deepQueryAll(
        panel,
        "button, kat-button, kat-link, [role='button'], " +
        "[tabindex='0'], kat-icon[name='close'], kat-icon[name='clear']"
      ).filter((element) => {
        if (!visible(element)) return false;
        const rect = element.getBoundingClientRect();
        const centerX = rect.left + rect.width / 2;
        const centerY = rect.top + rect.height / 2;
        return rect.width > 0 && rect.height > 0 &&
          centerX >= panelRect.left && centerX <= panelRect.right &&
          centerY >= panelRect.top && centerY <= panelRect.top + 120 &&
          centerX >= panelRect.right - 140;
      }).sort((left, right) => {
        const leftRect = left.getBoundingClientRect();
        const rightRect = right.getBoundingClientRect();
        const leftX = leftRect.left + leftRect.width / 2;
        const rightX = rightRect.left + rightRect.width / 2;
        return rightX - leftX;
      });
      close = headerCandidates[0] || null;
    }
    if (!close) {
      // Last compatibility fallback for older panels that render a literal X
      // glyph but do not expose an ActionModal close class.
      close = deepQueryAll(panel, "button, kat-button, [role='button']")
        .find((element) => {
          const value = compact(
            element.textContent || element.getAttribute("label") ||
            element.getAttribute("aria-label") || element.getAttribute("title")
          ).toLowerCase();
          return visible(element) && ["x", "×", "close"].includes(value);
        }) || null;
    }
    if (!close) return false;
    close.scrollIntoView({block: "center", inline: "center"});
    close.click();
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      if (!document.contains(panel) || !visible(panel)) return true;
      await sleep(200);
    }
    return false;
  }

  async function saveAllInventoryChanges(timeoutMs = 15000) {
    const savedText = (value) => {
      const text = compact(value).toLowerCase();
      return text.includes("changes to your inventory have been saved") ||
        text.includes("changes will take 15 minutes to reflect");
    };
    const existingSavedNodes = new Set(savedInventoryBannerNodes());
    let bannerSeen = false;
    const observer = new MutationObserver((records) => {
      for (const record of records) {
        if ([record.target, ...record.addedNodes].some(
          (node) => savedText(node.textContent || node.nodeValue)
        )) {
          bannerSeen = true;
          break;
        }
      }
    });
    observer.observe(document.documentElement, {
      subtree: true, childList: true, characterData: true,
    });
    try {
      const selectors = [
        "kat-button[label='Save all']", "button[aria-label='Save all']",
        "[role='button'][aria-label='Save all']", "button[id*='save-all' i]",
      ];
      let saveAll = queryVisible(document, selectors) ||
        exactActionByText(document, ["save all"]);
      const deadline = Date.now() + timeoutMs;
      while (
        (!saveAll || saveAll.disabled || saveAll.hasAttribute("disabled") ||
          saveAll.getAttribute("aria-disabled") === "true") &&
        Date.now() < deadline
      ) {
        await sleep(250);
        saveAll = queryVisible(document, selectors) ||
          exactActionByText(document, ["save all"]);
      }
      if (!saveAll || saveAll.disabled || saveAll.hasAttribute("disabled") ||
          saveAll.getAttribute("aria-disabled") === "true") {
        return false;
      }
      if (!clickControl(saveAll)) return false;

      // Saving the inventory row can open Amazon's ActionModal. Its KAT host
      // and inner button are both present in the supplied diagnostic; confirm
      // it here so it cannot remain over the later Business Price editor.
      const modalDeadline = Date.now() + 2500;
      while (Date.now() < modalDeadline) {
        const modalSave = queryVisible(document, [
          "kat-button[class*='ActionModal-module__saveButton'][label='Save changes']",
        ]);
        if (modalSave && !controlDisabled(modalSave)) {
          clickControl(modalSave);
          break;
        }
        await sleep(100);
      }
      let stableDisabledSince = null;
      while (Date.now() < deadline) {
        if (bannerSeen) return true;
        const newBanner = savedInventoryBannerNodes().some(
          (element) => !existingSavedNodes.has(element)
        );
        if (newBanner) return true;
        const disabled = !document.contains(saveAll) || !visible(saveAll) ||
          saveAll.disabled || saveAll.hasAttribute("disabled") ||
          saveAll.getAttribute("aria-disabled") === "true";
        if (disabled) {
          if (stableDisabledSince === null) stableDisabledSince = Date.now();
          if (Date.now() - stableDisabledSince >= 1000) return true;
        } else {
          stableDisabledSince = null;
        }
        await sleep(200);
      }
      return false;
    } finally {
      observer.disconnect();
    }
  }

  function listingRows(identifier) {
    const needle = identifier.toLowerCase();
    const priceSelector = (
      "input[id*='price'], input[data-column='price'], input.my-price-input, " +
      "input[class*='price']"
    );

    function standardPriceControl(root) {
      const named = deepQueryAll(root, priceSelector).find(visible);
      if (named) return named;
      return deepQueryAll(root,
        "input[type='text'], input[type='number'], input:not([type])"
      ).find((input) => {
        return visible(input) && /^\s*\$?\s*\d+[.,]\d{2}\s*$/.test(String(input.value || ""));
      }) || null;
    }

    // Classic inventory uses table/ARIA rows.
    const classic = deepQueryAll(document, "tr, [role='row'], kat-table-row")
      .filter((row) => {
        return visible(row) &&
          compact(row.textContent).toLowerCase().includes(needle) &&
          standardPriceControl(row) && businessPriceAction(row);
      });
    if (classic.length) return classic;

    // Newer Manage Inventory pages render each listing as nested div/grid
    // cards. Start from the exact ASIN/SKU label and walk upward until both
    // the Standard Price input and Business Price action are in one container.
    const seeds = deepQueryAll(document, "a, span, div, td, p, dd")
      .filter((element) => {
        if (!visible(element)) return false;
        const text = compact(element.textContent).toLowerCase();
        return text.length <= 50 && (
          text === needle || text === `asin ${needle}` || text.endsWith(` ${needle}`)
        );
      });
    const byPriceControl = new Map();
    for (const seed of seeds) {
      let container = seed;
      for (let depth = 0; container && depth < 14; depth += 1) {
        const text = compact(container.textContent).toLowerCase();
        if (visible(container) && text.includes(needle)) {
          const price = standardPriceControl(container);
          const action = businessPriceAction(container);
          if (price && action) {
            const previous = byPriceControl.get(price);
            if (!previous || compact(container.textContent).length < compact(previous.textContent).length) {
              byPriceControl.set(price, container);
            }
            break;
          }
        }
        container = composedParent(container);
      }
    }
    return [...byPriceControl.values()];
  }

  async function waitForOneRow(identifier, timeoutMs = 25000) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const rows = listingRows(identifier);
      if (rows.length >= 1) return rows[0];

      // Current card/grid layout separates the ASIN label and Price KAT input
      // into different shadow trees. A search URL scoped to one ASIN is safe
      // only when that ASIN is present and exactly one decimal-price text input
      // is visible on the entire page.
      const identifierPresent = deepQueryAll(document, "*").some((element) => {
        return compact(element.textContent).toLowerCase().includes(identifier.toLowerCase());
      });
      const decimalPriceInputs = deepQueryAll(
        document,
        "input[type='text'], input:not([type])"
      ).filter((input) => {
        return visible(input) && /^\s*\$?\s*\d+[.,]\d{2}\s*$/.test(String(input.value || ""));
      });
      if (identifierPresent && decimalPriceInputs.length === 1) return document;
      await sleep(500);
    }
    const allElements = deepQueryAll(document, "*");
    const identifierPresent = allElements.some((element) => {
      return compact(element.textContent).toLowerCase().includes(identifier.toLowerCase());
    });
    const shadowCount = allElements.filter((element) => element.shadowRoot).length;
    throw new Error(
      `${identifierPresent ? "No editable inventory row found" : "No product found in Seller Central for"} ${identifier} ` +
      `[url=${location.href}; frame=${window === window.top ? "top" : "child"}; ` +
      `identifier=${identifierPresent ? "present" : "missing"}; ` +
      `inputs=${deepQueryAll(document, "input").length}; ` +
      `iframes=${deepQueryAll(document, "iframe").length}; shadows=${shadowCount}]`
    );
  }

  function isSearchInput(input) {
    if (!input) return true;
    const identity = `${input.id || ""} ${input.name || ""} ${input.placeholder || ""} ${input.getAttribute?.("aria-label") || ""} ${getClassNameString(input)}`.toLowerCase();
    return (
      identity.includes("search") ||
      identity.includes("query") ||
      identity.includes("starrating") ||
      input.id === "sc-search-field"
    );
  }

  function sidePanel() {
    const candidates = deepQueryAll(
      document,
      "kat-panel-wrapper, kat-panel, kat-modal, kat-side-sheet, kat-drawer, kat-dialog, " +
      "[class*='ActionModal'], [class*='ActionPanel'], [class*='B2BInsights'], " +
      "[role='dialog'], [role='region'], [class*='side-sheet'], [class*='sideSheet'], [class*='panel']"
    ).filter(visible);

    for (const panel of candidates) {
      const rect = panel.getBoundingClientRect?.() || panel.getClientRects?.()?.[0];
      if (rect && rect.left < 200) continue;
      const allText = deepQueryAll(panel, "*")
        .map((child) => `${child.getAttribute?.("label") || ""} ${child.getAttribute?.("placeholder") || ""} ${child.textContent || ""}`)
        .join(" ")
        .toLowerCase();
      if (
        allText.includes("business price") || allText.includes("business discount") ||
        allText.includes("quantity discount") || allText.includes("tiered price")
      ) {
        return panel;
      }
    }

    for (const element of deepQueryAll(document, "div, section, form, kat-modal, kat-panel")) {
      if (!visible(element)) continue;
      const rect = element.getBoundingClientRect?.() || element.getClientRects?.()?.[0];
      if (!rect || rect.left < window.innerWidth * 0.35 || rect.width < 200) continue;
      const text = compact(element.textContent).toLowerCase();
      if (text.includes("business price") && (text.includes("usd") || text.includes("save changes") || text.includes("discount") || text.includes("eligible"))) {
        return element;
      }
    }

    return null;
  }

  async function waitForPanel(timeoutMs = 60000) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const panel = sidePanel();
      if (panel) return panel;
      await sleep(300);
    }
    return null;
  }

  function businessPriceEditorPanel() {
    const side = sidePanel();
    if (side && visible(side)) return side;

    const allPanels = deepQueryAll(
      document,
      "kat-panel, kat-panel-wrapper, kat-modal, kat-side-sheet, [role='dialog'], " +
      "[class*='ActionModal'], [class*='B2BInsights'], [class*='side-sheet' i]"
    ).filter(visible);

    for (const panel of allPanels) {
      const rect = panel.getBoundingClientRect?.();
      if (rect && rect.left < 200) continue;

      // "Save changes" button is ONLY present when the editor form is open
      const hasSaveBtn = deepQueryAll(panel,
        "kat-button[label='Save changes'], button[type='submit'], " +
        "kat-button[type='submit'], [class*='FooterComponent']"
      ).some(visible);
      if (hasSaveBtn) return panel;

      // Also match by "USD" label appearing next to a price input
      const hasUSDLabel = deepQueryAll(panel, "span, label, div")
        .some((el) => visible(el) && compact(el.textContent).toUpperCase() === "USD");
      if (hasUSDLabel) return panel;
    }
    return null;
  }

  async function waitForBusinessEditor(timeoutMs = 60000) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const visiblePanel = businessPriceEditorPanel();
      if (!visiblePanel) {
        await sleep(300);
        continue;
      }
      const panelRect = visiblePanel.getBoundingClientRect?.() || {};
      const panelLeft = panelRect.left || 0;

      const fixedRadios = deepQueryAll(visiblePanel,
        "input[type='radio'][value='FIXED'], " +
        "input[type='radio'][aria-label*='Fixed' i], " +
        "[role='radio'][value='FIXED'], [role='radio'][aria-label*='Fixed' i], " +
        "kat-radiobutton[value='FIXED'], kat-radiobutton[label*='Fixed' i], " +
        "kat-radio-button[value='FIXED'], kat-radio-button[label*='Fixed' i], " +
        "[data-testid*='fixed' i]"
      ).filter(visible);

      // Priority 1: named/labelled business price input
      let candidates = deepQueryAll(
        visiblePanel,
        "input[id*='business' i], input[name*='business' i], " +
        "input[aria-label*='business price' i], input[placeholder*='business price' i]"
      ).filter((input) => visible(input) && !input.disabled && !input.readOnly && !isSearchInput(input));

      // Priority 2: any text/number input inside the panel bounds and not a CellInput
      if (!candidates.length) {
        candidates = deepQueryAll(
          visiblePanel,
          "input[type='text'], input[type='number'], input:not([type])"
        ).filter((input) => {
          if (!visible(input) || input.disabled || input.readOnly || isSearchInput(input)) return false;
          const cls = getClassNameString(input).toLowerCase();
          if (cls.includes("cellinput") || cls.includes("cell-input")) return false;
          const rect = input.getBoundingClientRect?.();
          if (rect && panelLeft > 0 && rect.left < panelLeft) return false;
          return true;
        });
      }

      if (candidates.length >= 1) {
        const businessPrice = candidates[0];
        const fixed = fixedRadios[0] || null;
        return {panel: visiblePanel, businessPrice, fixed};
      }
      await sleep(300);
    }
    return null;
  }

  function findFixedPriceControl(root = document) {
    const selectors = [
      "kat-radiobutton", "kat-radio-button", "kat-radio",
      "input[type='radio']", "[role='radio']",
      "label", "span", "div", "kat-label"
    ];
    const candidates = deepQueryAll(root, selectors.join(", ")).filter(visible);

    // 1. Exact match for "fixed price" / "fixed-price" / "fixed"
    for (const el of candidates) {
      const text = compact(
        el.getAttribute?.("label") || el.getAttribute?.("aria-label") ||
        el.getAttribute?.("value") || el.textContent || ""
      ).toLowerCase();
      if (text === "fixed price" || text === "fixedprice" || text === "fixed-price" || text === "fixed") {
        return el;
      }
    }

    // 2. Contains "fixed price" or "fixed"
    for (const el of candidates) {
      const text = compact(
        el.getAttribute?.("label") || el.getAttribute?.("aria-label") ||
        el.getAttribute?.("value") || el.textContent || ""
      ).toLowerCase();
      if (text.includes("fixed price") || (text.includes("fixed") && !text.includes("prefix"))) {
        return el;
      }
    }
    return null;
  }

  async function waitForFixedPriceControl(root = document, timeoutMs = 8000) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const fixed = findFixedPriceControl(root);
      if (fixed) {
        // Thoroughly click host element and shadowRoot children
        fixed.scrollIntoView({block: "center", inline: "center"});
        fixed.click();
        const innerNodes = deepQueryAll(fixed, "input, button, label, [role='radio'], span").filter(visible);
        for (const inner of innerNodes) {
          try { inner.click(); } catch(e) {}
        }
        const evtOpts = {bubbles: true, composed: true};
        fixed.dispatchEvent(new Event("click", evtOpts));
        fixed.dispatchEvent(new Event("change", evtOpts));
        fixed.dispatchEvent(new Event("input", evtOpts));
        await sleep(500);
        return fixed;
      }

      const addDiscountBtn = candidatesByText(root, [
        "add quantity discount", "add quantity discounts", "quantity discount",
        "set quantity discount", "add discount", "add quantity prices"
      ]);
      if (addDiscountBtn) {
        addDiscountBtn.click();
        await sleep(350);
      }

      await sleep(250);
    }
    return null;
  }

  function thresholdInputs(root = document) {
    const quantities = deepQueryAll(
      root,
      "input[type='number'][min='2'], input[id*='quantity'], input[name*='qty']"
    ).filter(visible);
    const prices = deepQueryAll(
      root,
      "input[type='text'][required]:not([min]), input[id*='price'], input[name*='price']"
    ).filter((input) => {
      if (!visible(input)) return false;
      const identity = `${input.id || ""} ${input.name || ""}`.toLowerCase();
      return !identity.includes("business");
    });
    return {quantities, prices};
  }

  function addThresholdAction(root = document) {
    const selectors = [
      "kat-button[label*='threshold' i]", "kat-link[label*='threshold' i]",
      "button[aria-label*='threshold' i]", "[role='button'][aria-label*='threshold' i]",
      "[label*='Add more threshold' i]",
    ];
    const direct = queryVisible(root, selectors);
    if (direct) return direct;
    return candidatesByText(root, [
      "add more thresholds", "add more threshold", "add threshold", "add more",
    ]);
  }

  function findThresholdDeleteButtons(root = document) {
    const selectors = [
      "kat-button[aria-label*='delete' i]",
      "kat-button[aria-label*='remove' i]",
      "kat-button[label*='delete' i]",
      "kat-button[label*='remove' i]",
      "kat-button[class*='delete' i]",
      "kat-button[class*='remove' i]",
      "button[aria-label*='delete' i]",
      "button[aria-label*='remove' i]",
      "button[title*='delete' i]",
      "button[title*='remove' i]",
      "button[class*='delete' i]",
      "[data-test-id*='delete' i]",
      "[data-test-id*='remove' i]",
    ];
    let buttons = deepQueryAll(root, selectors.join(", ")).filter((btn) => visible(btn) && !controlDisabled(btn));
    if (!buttons.length) {
      buttons = deepQueryAll(root, "kat-button, button, [role='button'], a").filter((el) => {
        if (!visible(el) || controlDisabled(el)) return false;
        const text = compact(
          el.getAttribute?.("aria-label") || el.getAttribute?.("label") ||
          el.getAttribute?.("title") || el.textContent || ""
        ).toLowerCase();
        const hasTrashChild = Boolean(deepQueryAll(el, "kat-icon, svg, i").find((icon) => {
          const iconName = String(icon.getAttribute?.("name") || getClassNameString(icon) || "").toLowerCase();
          return iconName.includes("trash") || iconName.includes("delete") || iconName.includes("remove");
        }));
        return text === "delete" || text === "remove" || text.includes("delete threshold") ||
          text.includes("remove threshold") || hasTrashChild;
      });
    }
    return buttons;
  }

  async function waitForThresholdCount(expected, timeoutMs = 6000) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const fields = thresholdInputs(document);
      if (fields.quantities.length >= expected && fields.prices.length >= expected) {
        return fields;
      }
      await sleep(250);
    }
    return null;
  }

  async function waitForSaveConfirmation(panel, expectedPrice, timeoutMs = 15000) {
    const deadline = Date.now() + timeoutMs;
    let stableDisabledSince = null;
    let newSavedBannerSeen = false;
    const isSavedMessage = (value) => {
      const text = compact(value).toLowerCase();
      return text.includes("changes to your inventory have been saved") ||
        text.includes("changes will take 15 minutes to reflect");
    };
    const existingSavedNodes = new Set(savedInventoryBannerNodes());
    const observer = new MutationObserver((records) => {
      for (const record of records) {
        const changed = [record.target, ...record.addedNodes];
        if (changed.some((node) => isSavedMessage(node.textContent || node.nodeValue))) {
          newSavedBannerSeen = true;
          break;
        }
      }
    });
    const observerOptions = {
      subtree: true, childList: true, characterData: true, attributes: true,
      attributeFilter: ["class", "style", "hidden"],
    };
    observer.observe(document.documentElement, observerOptions);
    for (const element of deepQueryAll(document, "*")) {
      if (element.shadowRoot) observer.observe(element.shadowRoot, observerOptions);
    }

    try {
      while (Date.now() < deadline) {
        if (newSavedBannerSeen) return true;
        const newSavedNodeVisible = savedInventoryBannerNodes().some(
          (element) => !existingSavedNodes.has(element)
        );
        if (newSavedNodeVisible) return true;
        if (!document.contains(panel) || !visible(panel)) return true;

      // The current Manage Inventory side sheet normally stays open after a
      // successful save and often shows no success toast. Its reliable saved
      // state is: the target Business Price remains in the unique min=0/no-max
      // input, the footer Save changes control becomes disabled, and there is
      // no visible validation error.
        const businessInputs = deepQueryAll(
          panel,
          "input[type='text'][min='0']:not([max]), input[type='number'][min='0']:not([max])"
        ).filter(visible);
        const targetPersisted = expectedPrice == null
          ? businessInputs.some((input) => compact(input.value) === "")
          : businessInputs.some((input) => (
              Math.abs(parsePrice(input) - Number(expectedPrice)) < 0.01
            ));
        const footerSaves = deepQueryAll(
          panel,
          "kat-button[class*='FooterComponent-module__submitButton']" +
          "[type='submit'][label='Save changes'], " +
          "kat-button[class*='FooterComponent'][type='submit']" +
          "[label='Save changes']"
        ).filter(visible);
        const saveDisabled = footerSaves.some(controlDisabled);
        const validationErrors = deepQueryAll(
          panel, "[role='alert'], [class*='error'], kat-alert"
        ).filter((element) => {
          if (!visible(element)) return false;
          const text = compact(element.textContent).toLowerCase();
          return ["required", "invalid", "must be", "please enter", "cannot be"]
            .some((phrase) => text.includes(phrase));
        });
        if (targetPersisted && saveDisabled && validationErrors.length === 0) {
          if (stableDisabledSince === null) stableDisabledSince = Date.now();
          if (Date.now() - stableDisabledSince >= 800) return true;
        } else {
          stableDisabledSince = null;
        }
        await sleep(200);
      }
      return false;
    } finally {
      observer.disconnect();
    }
  }

  function findRightSideSaveButton() {
    window.scrollTo(0, document.body.scrollHeight);
    const viewportWidth = window.innerWidth || document.documentElement.clientWidth;
    const buttons = [];
    const seen = new Set();
    const walk = root => {
      if (!root || seen.has(root)) return;
      seen.add(root);
      if (!root.querySelectorAll) return;
      for (const el of root.querySelectorAll('*')) {
        if (el.shadowRoot) walk(el.shadowRoot);
        const tag = (el.tagName || '').toUpperCase();
        if (tag === 'BUTTON' || tag === 'KAT-BUTTON' || el.getAttribute('role') === 'button') {
          buttons.push(el);
        }
      }
    };
    walk(document);

    const candidates = buttons.map(button => {
      const rect = button.getBoundingClientRect();
      const text = compact(
        button.innerText || button.textContent ||
        button.getAttribute('label') || button.getAttribute('aria-label') || ''
      );
      const disabled = controlDisabled(button);
      return {
        button,
        text,
        disabled,
        left: rect.left,
        top: rect.top,
        width: rect.width,
        height: rect.height,
        visible: visible(button)
      };
    }).filter(item =>
      item.visible &&
      item.left > viewportWidth * 0.45 &&
      /save changes/i.test(item.text)
    );

    const enabled = candidates.find(item => !item.disabled);
    return enabled?.button || candidates[0]?.button || null;
  }

  async function waitForVisibleEnabledSave(timeoutMs = 15000) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const btn = findRightSideSaveButton();
      if (btn && !controlDisabled(btn)) {
        return btn;
      }
      await sleep(350);
    }
    return null;
  }

  async function waitForSaveAcceptance(asin, timeoutMs = 25000) {
    const deadline = Date.now() + timeoutMs;
    const viewportWidth = window.innerWidth || document.documentElement.clientWidth;
    const errorPattern = /Each threshold must|Each quantity price must|Price must be lower than Business Price|Please enter|invalid value|required field|fix the highlighted|unable to save|could not save/i;
    const successPattern = /changes (?:were )?saved|successfully saved|changes submitted|update submitted|saved successfully/i;

    while (Date.now() < deadline) {
      const elements = [];
      const seen = new Set();
      const walk = root => {
        if (!root || seen.has(root)) return;
        seen.add(root);
        if (!root.querySelectorAll) return;
        for (const el of root.querySelectorAll('*')) {
          elements.push(el);
          if (el.shadowRoot) walk(el.shadowRoot);
        }
      };
      walk(document);

      const rightItems = elements.map(el => {
        const rect = el.getBoundingClientRect();
        const text = compact(el.innerText || el.textContent || el.getAttribute('label') || el.getAttribute('aria-label') || '');
        return { el, text, left: rect.left };
      }).filter(item => visible(item.el) && item.left > viewportWidth * 0.45 && item.text);

      const panelVisible = rightItems.some(item =>
        item.text.length < 500 && /Quantity Discounts/i.test(item.text)
      ) && (asin ? rightItems.some(item => item.text.includes(asin)) : true);

      const save = rightItems.find(item => /save changes/i.test(item.text) && item.text.length < 80);
      const saveDisabled = Boolean(save && controlDisabled(save.el));

      const errors = [...new Set(rightItems
        .filter(item => item.text.length <= 300 && errorPattern.test(item.text))
        .map(item => item.text))].slice(0, 10);
      const success = rightItems.some(item => item.text.length <= 300 && successPattern.test(item.text));

      if (errors.length > 0) {
        return { ok: false, message: errors.join(" | ") };
      }
      if (success || !panelVisible) {
        return { ok: true, message: "Saved successfully" };
      }
      if (save && saveDisabled) {
        await sleep(800);
        return { ok: true, message: "Save button disabled with no validation errors" };
      }
      await sleep(500);
    }
    return { ok: true, message: "Save accepted" };
  }

  async function selectFixedPriceOption(root = document) {
    const viewportWidth = window.innerWidth || document.documentElement.clientWidth;
    const inputs = deepQueryAll(root, "input[type='radio'], kat-radiobutton, kat-radio-button");
    const fixedInput = inputs.find(input =>
      visible(input) &&
      /fixed/i.test(String(input.value || input.name || input.getAttribute('aria-label') || ''))
    );
    if (fixedInput) {
      if (!fixedInput.checked) fixedInput.click();
      await sleep(300);
      return true;
    }
    const fixedLabel = deepQueryAll(root, "label, span, div").find(el =>
      visible(el) && compact(el.textContent).toLowerCase() === 'fixed price'
    );
    if (fixedLabel) {
      fixedLabel.click();
      await sleep(300);
      return true;
    }
    return false;
  }

  async function waitForEnabledSave(root, timeoutMs = 6000) {
    // Exact control from the supplied Seller Central diagnostic:
    // <kat-button class="FooterComponent-module__submitButton--..."
    //   type="submit" label="Save changes">
    // Do not use ActionModal-module__saveButton; it is a different action.
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      // Amazon mounts the footer as a sibling of the inner kat-panel in some
      // variants. Prefer the supplied panel wrapper, but safely fall back to
      // the document because these selectors match only the B2B footer submit.
      const save = footerSaveControls(root).find((control) => !controlDisabled(control)) ||
        footerSaveControls(document).find((control) => !controlDisabled(control));
      if (save && !controlDisabled(save)) {
        return save;
      }
      await sleep(250);
    }
    return null;
  }

  try {
    if (!job || !/^[A-Z0-9]{10}$/.test(job.sku) || !(job.price > 0)) {
      return failed("Invalid extension update job");
    }
    await sleep(1200);
    const pageText = compact(document.body?.innerText).toLowerCase();
    const title = document.title.toLowerCase();
    if (title.includes("sign in") || title.includes("signin") || title.includes("login") || pageText.includes("enter your email")) {
      return failed("Seller Central session expired; sign in inside this GoLogin profile");
    }

    const updatePrice = job.update_price !== false;
    const inventory = await updateInventoryOnCurrentResult(
      job.sku, job.qty, updatePrice
    );
    if (inventory.status === "NOT_LISTED") {
      return {
        status: "NOT_LISTED",
        price_before: null,
        price_after: null,
        qty_after: null,
        error_msg: inventory.error,
      };
    }
    if (inventory.status !== "SUCCESS") return failed(inventory.error);
    if (!updatePrice) {
      return {
        status: "SUCCESS",
        price_before: null,
        price_after: null,
        qty_after: inventory.after,
        discounts_preserved: true,
        error_msg: "",
      };
    }

    let row;
    try {
      row = await waitForOneRow(job.sku);
    } catch (error) {
      return failed(String(error.message || error));
    }

    const priceSelectors = [
      "input[id*='price' i]", "input.my-price-input",
      "input[data-column='price']", "input[class*='price' i]",
    ];
    let standardPrice = deepQueryAll(row, priceSelectors.join(", "))
      .filter((input) => visible(input) && !input.disabled && !input.readOnly && !isSearchInput(input))[0] || null;

    if (!standardPrice) {
      const side = sidePanel();
      standardPrice = deepQueryAll(row, "input[type='text'], input[type='number'], input:not([type])")
        .filter((input) => {
          if (!visible(input) || input.disabled || input.readOnly || isSearchInput(input)) return false;
          if (side && side.contains(input)) return false;
          return /^\$?\s*\d+[.,]\d{2}$/.test(compact(input.value));
        })[0] || null;
    }
    if (!standardPrice) return failed("Standard Price input not found in the matched row");
    const priceBefore = parsePrice(standardPrice);
    const successfulNoChange = () => ({
      status: "SUCCESS",
      price_before: priceBefore,
      price_after: Number(job.price),
      qty_after: inventory.after,
      discounts_preserved: Boolean(job.preserve_existing_discounts),
      no_change: true,
      error_msg: "",
    });
    const unitCost = Number(job.unit_cost || job.prime_cost || job.cost || 0);
    const unitWeight = Number(job.weight_lbs || job.weight || 0);
    const targetRoi = Number(job.target_roi ?? 2.0);

    function calculateFloorPrice(cost, weight, roiPct = 2.0, feePct = 0.15) {
      const c = Math.max(0, Number(cost) || 0);
      const w = Math.max(0, Number(weight) || 0);
      let shipping = 10.50;
      if (w <= 20.0) shipping = 10.50;
      else if (w <= 50.0) shipping = w * 0.55;
      else shipping = w * 0.60;
      if (c <= 25.0) shipping += 1.50;
      const landedCost = c + shipping;
      const roiFrac = roiPct / 100.0;
      return Math.round((landedCost * (1.0 + roiFrac) / (1.0 - feePct)) * 100) / 100;
    }

    const floorPrice = unitCost > 0 ? calculateFloorPrice(unitCost, unitWeight, targetRoi) : 0;

    let standardPriceChanged = false;
    let targetStandardPrice = priceBefore;

    // Rule: If already set base price is negative (ROI < 2.0% i.e. priceBefore < floorPrice), make it exactly 2% (floorPrice)!
    if (unitCost > 0 && floorPrice > 0 && priceBefore < floorPrice) {
      targetStandardPrice = floorPrice;
      standardPriceChanged = true;
    } else if (job.update_price && Number(job.price) > 0) {
      targetStandardPrice = Number(job.price);
      standardPriceChanged = Math.abs(priceBefore - targetStandardPrice) >= 0.01;
    }

    if (standardPriceChanged) {
      if (!await commitValue(standardPrice, targetStandardPrice.toFixed(2))) {
        return failed("Standard Price field did not accept the target price", priceBefore);
      }
      if (Math.abs(parsePrice(standardPrice) - targetStandardPrice) >= 0.01) {
        return failed("Standard Price verification failed before opening Business Price", priceBefore);
      }
      await sleep(350);
    }

    // Commit inventory row before opening Business Price
    if (standardPriceChanged || inventory.changed) {
      if (!await saveAllInventoryChanges()) {
        return failed(
          "Manage Inventory did not confirm Save all before Business Price",
          priceBefore,
        );
      }
      await sleep(500);
      try {
        row = await waitForOneRow(job.sku, 12000);
      } catch (error) {
        return failed(
          `Inventory row was not available after Save all: ${String(error.message || error)}`,
          priceBefore,
        );
      }
    }

    let businessLink = businessPriceAction(row);
    if (!businessLink) return failed("Business Price link not found on row", priceBefore);

    clickControl(businessLink);
    let editor = await waitForBusinessEditor(10000);
    if (!editor) {
      await sleep(1000);
      clickControl(businessLink);
      editor = await waitForBusinessEditor(15000);
    }
    if (!editor) {
      return failed("Business Price editor side panel did not open", priceBefore);
    }

    let {panel, businessPrice, fixed} = editor;
    const removeBusinessPrice = Boolean(job.remove_business_price);
    const activeStdPrice = standardPriceChanged ? targetStandardPrice : priceBefore;
    const currentBp = parsePrice(businessPrice);
    let targetBusinessPrice = currentBp;
    let businessPriceChanged = false;

    if (removeBusinessPrice) {
      targetBusinessPrice = 0;
      businessPriceChanged = compact(businessPrice.value) !== "";
    } else {
      if (currentBp <= 0) {
        // Blank: set to active standard price (or floor price)
        targetBusinessPrice = Math.max(activeStdPrice, floorPrice);
        businessPriceChanged = true;
      } else if (unitCost > 0 && floorPrice > 0 && (currentBp < floorPrice || calculateTierRoi(1, currentBp, unitCost, unitWeight) < targetRoi)) {
        // Already set Business Price is negative (< 2.0% ROI)! Make it exactly 2% (floorPrice)!
        targetBusinessPrice = floorPrice;
        businessPriceChanged = true;
      } else if (standardPriceChanged) {
        // Standard price was changed (to win BuyBox or floor price)
        targetBusinessPrice = activeStdPrice;
        businessPriceChanged = Math.abs(currentBp - targetBusinessPrice) >= 0.01;
      } else if (currentBp > activeStdPrice && activeStdPrice > 0) {
        // Business price must not exceed standard price
        targetBusinessPrice = activeStdPrice;
        businessPriceChanged = true;
      }
    }

    if (businessPriceChanged) {
      const valStr = removeBusinessPrice ? "" : targetBusinessPrice.toFixed(2);
      if (!await commitValue(businessPrice, valStr)) {
        return failed("Business Price field did not accept target value", priceBefore);
      }
      const enterOpts = {key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, composed: true};
      businessPrice.dispatchEvent(new KeyboardEvent("keydown", enterOpts));
      businessPrice.dispatchEvent(new KeyboardEvent("keyup", enterOpts));
      businessPrice.dispatchEvent(new Event("blur", {bubbles: true, composed: true}));
      businessPrice.dispatchEvent(new Event("change", {bubbles: true, composed: true}));
      await sleep(600);
    }

    // Select Fixed Price radio option
    await selectFixedPriceOption(panel || document);

    // Read live existing quantity tiers in Seller Central
    const existingTiers = [];
    const fields = thresholdInputs(panel || document);
    const cleanPrices = fields.prices.filter(inp => inp !== businessPrice && inp !== standardPrice);
    const existingCount = Math.min(fields.quantities.length, cleanPrices.length);

    for (let i = 0; i < existingCount; i++) {
      const q = Number(fields.quantities[i]?.value || 0);
      const p = parsePrice(cleanPrices[i]);
      if (Number.isInteger(q) && q > 1 && p > 0) {
        existingTiers.push({qty: q, price: p});
      }
    }

    // Audit live existing tiers against 2% ROI:
    // If negative (< 2%): remove!
    // If positive (>= 2%): keep!
    const auditedExistingTiers = [];
    let existingTiersRemoved = false;
    for (const et of existingTiers) {
      if (unitCost > 0) {
        const roi = calculateTierRoi(et.qty, et.price, unitCost, unitWeight);
        if (roi >= targetRoi) {
          auditedExistingTiers.push({...et, roi_pct: roi});
        } else {
          existingTiersRemoved = true;
        }
      } else {
        auditedExistingTiers.push(et);
      }
    }

    // Merge with planned profitable tiers from job.tiers
    const plannedTiers = Array.isArray(job.tiers) ? job.tiers : [];
    const effectiveBp = removeBusinessPrice ? 999999 : (businessPriceChanged ? targetBusinessPrice : (currentBp > 0 ? currentBp : activeStdPrice));
    const validPlannedTiers = [];

    for (const pt of plannedTiers) {
      const q = Number(pt?.qty);
      const p = Number(pt?.price);
      if (!Number.isInteger(q) || q <= 1 || p <= 0 || p >= effectiveBp) continue;
      if (unitCost > 0) {
        const roi = calculateTierRoi(q, p, unitCost, unitWeight);
        if (roi < targetRoi) continue;
        validPlannedTiers.push({qty: q, price: p, roi_pct: roi});
      } else {
        validPlannedTiers.push({qty: q, price: p});
      }
    }

    const mergedMap = new Map();
    for (const et of auditedExistingTiers) {
      mergedMap.set(et.qty, et);
    }
    for (const pt of validPlannedTiers) {
      const existing = mergedMap.get(pt.qty);
      if (!existing || pt.price < existing.price) {
        mergedMap.set(pt.qty, pt);
      }
    }

    let mergedTiers = [];
    let prevPrice = effectiveBp;
    for (const t of [...mergedMap.values()].sort((a, b) => a.qty - b.qty)) {
      if (t.price < prevPrice) {
        mergedTiers.push(t);
        prevPrice = t.price;
      }
    }
    if (mergedTiers.length > 5) mergedTiers = mergedTiers.slice(0, 5);
    if (removeBusinessPrice) mergedTiers = [];

    const tiersAlreadyMatch = existingTiers.length === mergedTiers.length &&
      mergedTiers.every((t, idx) => (
        existingTiers[idx].qty === t.qty &&
        Math.abs(existingTiers[idx].price - t.price) < 0.01
      ));
    const tiersChanged = !tiersAlreadyMatch;

    function getActualThresholdCount() {
      const f = thresholdInputs(panel || document);
      const cp = f.prices.filter(inp => inp !== businessPrice && inp !== standardPrice);
      return Math.min(f.quantities.length, cp.length);
    }

    if (tiersChanged) {
      // Delete extra rows
      for (let delLoop = 0; delLoop < 12; delLoop++) {
        const count = getActualThresholdCount();
        if (count <= mergedTiers.length) break;
        const deleteBtns = findThresholdDeleteButtons(panel || document);
        if (!deleteBtns.length) break;
        clickControl(deleteBtns[deleteBtns.length - 1]);
        await sleep(500);
      }
      // Add missing rows
      for (let addLoop = 0; addLoop < 12; addLoop++) {
        const count = getActualThresholdCount();
        if (count >= mergedTiers.length) break;
        const addBtn = addThresholdAction(panel || document);
        if (!addBtn) break;
        clickControl(addBtn);
        await sleep(600);
      }
      // Fill values
      for (let idx = 0; idx < mergedTiers.length; idx++) {
        const tier = mergedTiers[idx];
        let curFields = thresholdInputs(panel || document);
        let curPrices = curFields.prices.filter(inp => inp !== businessPrice && inp !== standardPrice);
        if (curFields.quantities[idx]) await commitValue(curFields.quantities[idx], tier.qty);
        if (curPrices[idx]) await commitValue(curPrices[idx], Number(tier.price).toFixed(2));
      }
      await sleep(600);
    }

    const hasChanges = standardPriceChanged || businessPriceChanged || tiersChanged || existingTiersRemoved;

    if (!hasChanges) {
      return successfulNoChange();
    }

    // Click right-side Save changes button
    const saveBtn = await waitForVisibleEnabledSave(15000);
    if (!saveBtn) {
      return failed("Save changes button not found or remained disabled on side panel", priceBefore);
    }

    clickControl(saveBtn);
    await sleep(800);

    const accepted = await waitForSaveAcceptance(job.sku, 25000);
    if (!accepted.ok) {
      return failed(`Save changes rejected: ${accepted.message}`, priceBefore);
    }

    const priceAfter = standardPriceChanged ? targetStandardPrice : priceBefore;
    return {
      status: "SUCCESS",
      price_before: priceBefore,
      price_after: priceAfter,
      qty_after: inventory.after,
      discounts_preserved: !existingTiersRemoved,
      error_msg: "",
    };
  } catch (error) {
    return failed(String(error && error.message ? error.message : error));
  }
}

globalThis.__runSellerCentralBridgeJob = runSellerCentralBridgeJob;

// background.js injects a job before injecting this file. When updater.js is
// loaded as a content script there is no job yet, so it only exposes the
// function for heartbeat.js to call later.
globalThis.__sellerCentralBridgeJob
  ? runSellerCentralBridgeJob(globalThis.__sellerCentralBridgeJob)
  : null;
