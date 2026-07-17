async function runSellerCentralBridgeJob(job) {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const visible = (element) => Boolean(element && element.getClientRects().length);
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
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
    if (setter) setter.call(element, String(value));
    else element.value = String(value);
    element.dispatchEvent(new Event("input", {bubbles: true}));
    element.dispatchEvent(new Event("change", {bubbles: true}));
  }

  function fill(element, value) {
    element.focus();
    setValue(element, value);
    element.dispatchEvent(new KeyboardEvent("keydown", {key: "Tab", code: "Tab", bubbles: true}));
    element.blur();
  }

  async function commitValue(element, value) {
    const expected = String(value);
    element.scrollIntoView({block: "center", inline: "center"});
    element.focus();
    element.click();
    if (typeof element.select === "function") element.select();
    setValue(element, "");
    element.dispatchEvent(new InputEvent("beforeinput", {
      bubbles: true, inputType: "insertText", data: expected,
    }));
    setValue(element, expected);
    element.dispatchEvent(new InputEvent("input", {
      bubbles: true, inputType: "insertText", data: expected,
    }));
    element.dispatchEvent(new KeyboardEvent("keyup", {
      key: "Tab", code: "Tab", bubbles: true,
    }));
    element.blur();
    element.dispatchEvent(new Event("blur", {bubbles: true}));
    await sleep(450);
    return String(element.value || "") === expected;
  }

  function parsePrice(element) {
    const raw = compact(element?.value).replaceAll("$", "").replaceAll(",", "");
    const value = Number(raw);
    return Number.isFinite(value) ? value : 0;
  }

  function deepQueryAll(root, selector) {
    const matches = [];
    const scopes = [root];
    const visited = new Set();
    while (scopes.length) {
      const scope = scopes.shift();
      if (!scope || visited.has(scope) || typeof scope.querySelectorAll !== "function") continue;
      visited.add(scope);
      matches.push(...scope.querySelectorAll(selector));
      for (const element of scope.querySelectorAll("*")) {
        if (element.shadowRoot) scopes.push(element.shadowRoot);
      }
    }
    return matches;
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

    function businessAction(root) {
      let action = root.querySelector(
        "a[id*='businessPrice'], a[id*='business-price'], " +
        "[class*='businessPrice'] a, [class*='business-price'] a"
      );
      if (!action && compact(root.textContent).toLowerCase().includes("business price")) {
        action = exactActionByText(root, ["set"]);
      }
      return action;
    }

    // Classic inventory uses table/ARIA rows.
    const classic = deepQueryAll(document, "tr, [role='row'], kat-table-row")
      .filter((row) => {
        return visible(row) &&
          compact(row.textContent).toLowerCase().includes(needle) &&
          standardPriceControl(row) && businessAction(row);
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
          const action = businessAction(container);
          if (price && action) {
            const previous = byPriceControl.get(price);
            if (!previous || compact(container.textContent).length < compact(previous.textContent).length) {
              byPriceControl.set(price, container);
            }
            break;
          }
        }
        container = container.parentElement;
      }
    }
    return [...byPriceControl.values()];
  }

  async function waitForOneRow(identifier, timeoutMs = 25000) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const rows = listingRows(identifier);
      if (rows.length > 1) throw new Error(`Multiple editable rows matched ${identifier}`);
      if (rows.length === 1) return rows[0];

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
      `No editable inventory row found for ${identifier} ` +
      `[url=${location.href}; frame=${window === window.top ? "top" : "child"}; ` +
      `identifier=${identifierPresent ? "present" : "missing"}; ` +
      `inputs=${deepQueryAll(document, "input").length}; ` +
      `iframes=${deepQueryAll(document, "iframe").length}; shadows=${shadowCount}]`
    );
  }

  function sidePanel() {
    const candidates = [];
    for (const selector of [
      "kat-side-sheet", "[role='dialog']",
      "[class*='side-sheet']", "[class*='sideSheet']",
    ]) {
      candidates.push(...deepQueryAll(document, selector));
    }
    const unique = [...new Set(candidates)].filter(visible);
    return unique.find((panel) => {
      const text = compact(panel.textContent).toLowerCase();
      const label = compact(
        panel.getAttribute?.("label") || panel.getAttribute?.("aria-label")
      ).toLowerCase();
      return `${label} ${text}`.includes("business price");
    }) || null;
  }

  async function waitForPanel(timeoutMs = 12000) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const panel = sidePanel();
      if (panel) return panel;
      await sleep(300);
    }
    return null;
  }

  async function waitForBusinessEditor(timeoutMs = 12000) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const fixedRadios = deepQueryAll(
        document,
        "input[type='radio'][value='FIXED'], input[type='radio'][aria-label='Fixed Price']"
      ).filter(visible);
      const candidates = deepQueryAll(
        document,
        "input[type='text'][min='0']:not([max]), input[type='number'][min='0']:not([max])"
      ).filter((input) => visible(input) && !input.disabled && !input.readOnly);
      if (fixedRadios.length === 1 && candidates.length === 1) {
        const businessPrice = candidates[0];
        const fixed = fixedRadios[0];
        let panel = businessPrice;
        for (let depth = 0; panel && depth < 20; depth += 1) {
          const descendants = deepQueryAll(panel, "*");
          if (descendants.includes(fixed)) {
            return {panel, businessPrice, fixed};
          }
          panel = composedParent(panel);
        }
        return {panel: document, businessPrice, fixed};
      }
      await sleep(300);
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

  async function waitForSaveConfirmation(panel, timeoutMs = 15000) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      if (!document.contains(panel) || !visible(panel)) return true;
      const notices = deepQueryAll(document, "[class*='success'], [role='status'], [role='alert']");
      for (const notice of notices) {
        const text = compact(notice.textContent).toLowerCase();
        if (visible(notice) && ["saved", "success", "updated"].some((word) => text.includes(word))) {
          return true;
        }
      }
      await sleep(300);
    }
    return false;
  }

  async function waitForEnabledSave(timeoutMs = 6000) {
    const selectors = [
      "kat-button[class*='FooterComponent'][type='submit'][label='Save changes']",
      "kat-button[type='submit'][label='Save changes']",
      "kat-button[label='Save all']", "kat-button[label='Save']",
      "kat-button[label='Submit']", "button[id*='save']",
      "button[id*='Save']", "input[type='submit']",
      "input[value*='Save']", "input[value*='save']",
    ];
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const save = queryVisible(document, selectors);
      if (save && !save.disabled && !save.hasAttribute("disabled") && save.getAttribute("aria-disabled") !== "true") {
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

    let row;
    try {
      row = await waitForOneRow(job.sku);
    } catch (error) {
      return failed(String(error.message || error));
    }

    const priceSelectors = [
      "input[id*='price']", "input.my-price-input",
      "input[data-column='price']", "input[class*='price']",
    ];
    let standardPrice = queryVisible(row, priceSelectors);
    if (!standardPrice) {
      standardPrice = deepQueryAll(row,
        "input[type='text'], input[type='number'], input:not([type])"
      ).find((input) => visible(input) && /^\d+[.,]\d{2}$/.test(compact(input.value))) || null;
    }
    if (!standardPrice) return failed("Standard Price input not found in the matched row");
    const priceBefore = parsePrice(standardPrice);
    if (Math.abs(priceBefore - Number(job.price)) >= 0.01) {
      standardPrice.scrollIntoView({block: "center", inline: "center"});
      fill(standardPrice, Number(job.price).toFixed(2));
      await sleep(800);
    }

    let businessLink = queryVisible(row, [
      "a[id*='businessPrice']", "a[id*='business-price']",
      "kat-link[label*='Business']", "kat-link[label*='business']",
      "kat-link[label='Set']", "[label='Set']",
      "td[data-column='business_price'] a", "td[data-column='businessPrice'] a",
      "[class*='businessPrice'] a", "[class*='business-price'] a",
    ]);
    if (!businessLink) businessLink = exactActionByText(row, ["set"]);
    if (!businessLink) {
      businessLink = candidatesByText(row, ["add business price", "business price"]);
    }
    if (!businessLink) {
      // In some inventory layouts the current Business Price itself is the
      // side-panel link (for example "$39.90 + $0.00") instead of "Set".
      businessLink = deepQueryAll(
        row,
        "a, button, kat-button, kat-link, [role='button'], [label]"
      ).find((element) => {
        const text = compact(element.textContent);
        return visible(element) && /^\$\s*\d/.test(text);
      }) || null;
    }
    if (!businessLink) return failed("Business Price link not found", priceBefore);
    businessLink.scrollIntoView({block: "center", inline: "center"});
    businessLink.click();
    const editor = await waitForBusinessEditor();
    if (!editor) {
      const panelInputs = deepQueryAll(document, "input").filter(visible).map((input) => ({
        id: input.id || "",
        type: input.type || "",
        value: input.value || "",
        min: input.getAttribute("min") || "",
        max: input.getAttribute("max") || "",
        label: input.getAttribute("aria-label") || input.getAttribute("placeholder") || "",
      }));
      return failed(
        `Business Price editor did not open [inputs=${JSON.stringify(panelInputs).slice(0, 1600)}]`,
        priceBefore,
      );
    }
    let {panel, businessPrice, fixed} = editor;
    if (!await commitValue(businessPrice, Number(job.price).toFixed(2))) {
      return failed("Blank Business Price field did not accept the target price", priceBefore);
    }

    if (fixed) {
      fixed.click();
      await sleep(500);
    }

    // Selecting Fixed Price can rerender a brand-new editor. Reacquire the
    // blank/new Business Price field and verify the target survived.
    const refreshedEditor = await waitForBusinessEditor(6000);
    if (!refreshedEditor) {
      return failed("Business Price editor disappeared after selecting Fixed Price", priceBefore);
    }
    panel = refreshedEditor.panel;
    businessPrice = refreshedEditor.businessPrice;
    fixed = refreshedEditor.fixed;
    if (!fixed.checked) {
      fixed.click();
      await sleep(400);
    }
    if (Math.abs(parsePrice(businessPrice) - Number(job.price)) >= 0.01) {
      if (!await commitValue(businessPrice, Number(job.price).toFixed(2))) {
        return failed("Business Price was lost after selecting Fixed Price", priceBefore);
      }
    }

    const preserveExistingDiscounts = Boolean(job.preserve_existing_discounts);
    if (!preserveExistingDiscounts) {
      for (let deleteCount = 0; deleteCount < 10; deleteCount += 1) {
        const button = exactActionByText(panel, ["delete"]);
        if (!button) break;
        button.click();
        await sleep(400);
      }
    }

    // When our own account owns any observed run, leave every existing
    // discount row untouched. This is deliberately conservative: changing or
    // rebuilding neighboring rows could delete the winning Mega tier.
    const tiers = preserveExistingDiscounts
      ? []
      : (Array.isArray(job.tiers) ? job.tiers.slice(0, 5) : []);
    for (let index = 0; index < tiers.length; index += 1) {
      const tier = tiers[index];
      if (!(Number.isInteger(tier.qty) && tier.qty > 1 && tier.price > 0)) {
        return failed(`Invalid quantity tier at position ${index + 1}`, priceBefore);
      }
      if (index === 0) {
        const existingQtyInputs = thresholdInputs(document).quantities;
        if (!existingQtyInputs.length) {
          const add = addThresholdAction(document);
          if (!add) return failed("Add Tier button not found for first discount", priceBefore);
          add.click();
          if (!await waitForThresholdCount(1)) {
            return failed("First threshold row did not appear after clicking Add more thresholds", priceBefore);
          }
        }
      } else {
        const add = addThresholdAction(document);
        if (!add) return failed(`Add more thresholds control not found for tier ${index + 1}`, priceBefore);
        add.click();
        if (!await waitForThresholdCount(index + 1)) {
          return failed(
            `Threshold row ${index + 1} did not appear after clicking Add more thresholds`,
            priceBefore,
          );
        }
        // Amazon mounts the new KAT inputs before their React validation
        // handlers have completely initialized.
        await sleep(500);
      }

      let {quantities: qtyInputs, prices: priceInputs} = thresholdInputs(document);
      priceInputs = priceInputs.filter((input) => {
        return input !== businessPrice && input !== standardPrice;
      });
      if (!qtyInputs.length || !priceInputs.length) {
        // The classic side panel uses unlabelled alternating inputs:
        // Business Price, then quantity/discount-price pairs.
        const editable = deepQueryAll(panel,
          "input[type='text'], input[type='number'], input:not([type])"
        ).filter((input) => visible(input) && input !== businessPrice);
        qtyInputs = editable.filter((_input, inputIndex) => inputIndex % 2 === 0);
        priceInputs = editable.filter((_input, inputIndex) => inputIndex % 2 === 1);
      }
      if (!qtyInputs[index] || !priceInputs[index]) {
        return failed(`Tier input fields not found for tier ${index + 1}`, priceBefore);
      }
      if (!await commitValue(qtyInputs[index], tier.qty)) {
        return failed(`Quantity field did not accept tier ${index + 1}`, priceBefore);
      }

      // Quantity blur can rerender the threshold row, so reacquire the price
      // input instead of retaining a possibly stale element reference.
      let refreshedPrices = thresholdInputs(document).prices.filter((input) => {
        return input !== businessPrice && input !== standardPrice;
      });
      if (!refreshedPrices[index]) refreshedPrices = priceInputs;
      if (!await commitValue(refreshedPrices[index], Number(tier.price).toFixed(2))) {
        return failed(`Discount price field did not accept tier ${index + 1}`, priceBefore);
      }
    }

    // Give Seller Central validation time to consume the final blur event.
    await sleep(750);

    const completedFields = thresholdInputs(document);
    const completedPrices = completedFields.prices.filter((input) => {
      return input !== businessPrice && input !== standardPrice;
    });
    for (let index = 0; index < tiers.length; index += 1) {
      const expectedQty = String(tiers[index].qty);
      const expectedPrice = Number(tiers[index].price).toFixed(2);
      if (
        String(completedFields.quantities[index]?.value || "") !== expectedQty ||
        Number(completedPrices[index]?.value).toFixed(2) !== expectedPrice
      ) {
        return failed(`Threshold ${index + 1} failed verification before Save changes`, priceBefore);
      }
    }

    let save = await waitForEnabledSave();
    if (!save && tiers.length) {
      // A newly mounted KAT row can occasionally miss its first synthetic
      // change. Recommit the visible values once, then wait for validation.
      for (let index = 0; index < tiers.length; index += 1) {
        const fields = thresholdInputs(document);
        const prices = fields.prices.filter((input) => {
          return input !== businessPrice && input !== standardPrice;
        });
        if (fields.quantities[index]) await commitValue(fields.quantities[index], tiers[index].qty);
        if (prices[index]) await commitValue(prices[index], Number(tiers[index].price).toFixed(2));
      }
      save = await waitForEnabledSave(6000);
    }
    if (!save) save = candidatesByText(document, ["save all", "save business price", "submit", "save"]);
    if (!save) return failed("Save button not found", priceBefore);
    if (save.disabled || save.hasAttribute("disabled") || save.getAttribute("aria-disabled") === "true") {
      const validation = deepQueryAll(document, "[role='alert'], [class*='error'], kat-alert")
        .filter(visible)
        .map((element) => compact(element.textContent))
        .filter(Boolean)
        .slice(0, 5)
        .join(" | ");
      return failed(
        `Save changes button remained disabled after filling all thresholds${validation ? `: ${validation}` : ""}`,
        priceBefore,
      );
    }
    save.scrollIntoView({block: "center", inline: "center"});
    save.click();
    if (!await waitForSaveConfirmation(panel)) {
      return failed("Seller Central did not confirm the save", priceBefore);
    }

    await sleep(1000);
    row = await waitForOneRow(job.sku, 12000);
    let refreshedInput = queryVisible(row, priceSelectors);
    if (!refreshedInput) {
      const decimalInputs = deepQueryAll(
        row,
        "input[type='text'], input:not([type])"
      ).filter((input) => {
        return visible(input) && /^\d+[.,]\d{2}$/.test(compact(input.value));
      });
      if (decimalInputs.length === 1) refreshedInput = decimalInputs[0];
    }
    const priceAfter = refreshedInput ? parsePrice(refreshedInput) : 0;
    if (Math.abs(priceAfter - job.price) >= 0.01) {
      return failed(
        `Price verification failed after save: expected ${job.price.toFixed(2)}, found ${priceAfter || "none"}`,
        priceBefore,
      );
    }
    return {
      status: "SUCCESS",
      price_before: priceBefore,
      price_after: priceAfter,
      qty_after: job.qty ?? null,
      discounts_preserved: preserveExistingDiscounts,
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
