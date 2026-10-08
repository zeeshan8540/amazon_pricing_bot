async function runSellerInventoryJob(job) {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const visible = (element) => Boolean(element && element.getClientRects().length);
  const compact = (value) => String(value || "").replace(/\s+/g, " ").trim();
  const failed = (message, before = null) => ({
    status: "FAILED", qty_before: before, qty_after: null, error_msg: message,
  });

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
    return element.getRootNode?.()?.host || null;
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
            const value = compact(input.value).replaceAll(",", "");
            return /^\d+$/.test(value);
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

  function setValue(element, value) {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
    if (setter) setter.call(element, String(value));
    else element.value = String(value);
    element.dispatchEvent(new Event("input", {bubbles: true}));
    element.dispatchEvent(new Event("change", {bubbles: true}));
  }

  function actionByText(labels) {
    const wanted = labels.map((label) => label.toLowerCase());
    return deepQueryAll(document, "button, kat-button, input[type='submit'], [role='button']")
      .find((element) => {
        if (!visible(element) || element.disabled || element.hasAttribute("disabled")) return false;
        const label = compact(
          element.textContent || element.getAttribute("label") || element.value
        ).toLowerCase();
        return wanted.includes(label);
      }) || null;
  }

  if (!job || job.type !== "UPDATE_SELLER_INVENTORY") return failed("Invalid inventory job");
  if (!Number.isInteger(job.quantity) || job.quantity < 0) return failed("Invalid FBM quantity");
  await sleep(1200);
  const pageText = compact(document.body?.innerText).toLowerCase();
  if (document.title.toLowerCase().includes("sign in") || pageText.includes("enter your email")) {
    return failed("Seller Central session expired; sign in inside this GoLogin profile");
  }

  let input = null;
  const deadline = Date.now() + 25000;
  while (!input && Date.now() < deadline) {
    input = inventoryInput(job.sku);
    if (!input) await sleep(500);
  }
  if (!input) {
    const identifierPresent = deepQueryAll(document, "*").some((element) => (
      compact(element.textContent).toLowerCase().includes(job.sku.toLowerCase())
    ));
    if (!identifierPresent) {
      return {
        status: "NOT_LISTED",
        qty_before: null,
        qty_after: null,
        error_msg: `No product found in Seller Central for ${job.sku}`,
      };
    }
    return failed(
      `FBM Available inventory input not found for ${job.sku} ` +
      `[url=${location.href}; inputs=${deepQueryAll(document, "input").length}]`
    );
  }

  const before = Number(compact(input.value).replaceAll(",", ""));
  if (before === job.quantity) {
    return {status: "SUCCESS", qty_before: before, qty_after: before, error_msg: ""};
  }

  input.scrollIntoView({block: "center", inline: "center"});
  input.focus();
  if (typeof input.select === "function") input.select();
  setValue(input, "");
  setValue(input, job.quantity);
  input.dispatchEvent(new KeyboardEvent("keydown", {key: "Tab", code: "Tab", bubbles: true}));
  input.blur();
  await sleep(800);

  const save = actionByText(["save all", "save changes", "save"]);
  if (save) {
    const inner = save.shadowRoot?.querySelector("button, input[type='button'], input[type='submit']") || save.querySelector?.("button") || save;
    inner.scrollIntoView?.({block: "center", inline: "center"});
    inner.focus?.();
    const evtOpts = {bubbles: true, composed: true};
    try { inner.dispatchEvent(new MouseEvent("mousedown", evtOpts)); } catch (_) {}
    try { inner.dispatchEvent(new MouseEvent("mouseup", evtOpts)); } catch (_) {}
    inner.click();
    if (inner !== save) {
      try { save.click(); } catch (_) {}
    }
    inner.dispatchEvent(new MouseEvent("click", evtOpts));
    await sleep(1500);
  }

  input = inventoryInput(job.sku) || input;
  const after = Number(compact(input.value).replaceAll(",", ""));
  if (after !== job.quantity) {
    return failed(`FBM quantity verification failed: expected ${job.quantity}, found ${after}`, before);
  }
  return {status: "SUCCESS", qty_before: before, qty_after: after, error_msg: ""};
}

globalThis.__sellerCentralBridgeJob
  ? runSellerInventoryJob(globalThis.__sellerCentralBridgeJob)
  : null;
