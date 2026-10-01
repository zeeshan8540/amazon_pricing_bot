(() => {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const job = globalThis.__sprStockBridgeJob;
  const compact = (value) => String(value || "").replace(/\s+/g, " ").trim();
  const isDirect = Boolean(job?.direct_url || (job?.url && /^https?:\/\//i.test(job.url) && !job.item_number));
  const item = String(job?.item_number || job?.item_url || "").trim().toUpperCase();

  if (!job || job.type !== "SCRAPE_SPR_STOCK" || (!item && !isDirect)) {
    return {status: "FAILED", error_msg: "Invalid source stock job"};
  }
  if (/\/Login\//i.test(location.pathname)) {
    return {status: "FAILED", error_msg: "Source supplier session expired; sign in in this Chrome profile"};
  }

  const visible = (element) => Boolean(element && element.getClientRects().length);
  const searchInput = document.querySelector("#itemSearchBarInput");

  if (!isDirect && (!searchInput || !visible(searchInput))) {
    return {
      status: "FAILED",
      error_msg: "Source Item# Search input was not found; verify this Chrome profile is signed in",
    };
  }

  function setInputValue(element, value) {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
    if (setter) setter.call(element, String(value));
    else element.value = String(value);
    element.dispatchEvent(new Event("input", {bubbles: true}));
    element.dispatchEvent(new Event("change", {bubbles: true}));
  }

  function findSearchButton() {
    if (!searchInput) return null;
    let container = searchInput.parentElement;
    for (let depth = 0; container && depth < 5; depth += 1) {
      const buttons = Array.from(
        container.querySelectorAll("button, input[type='submit'], input[type='button']")
      ).filter((element) => {
        const label = compact(element.textContent || element.value).toLowerCase();
        return visible(element) && !element.disabled && label === "search";
      });
      if (buttons.length === 1) return buttons[0];
      container = container.parentElement;
    }
    const globalButtons = Array.from(
      document.querySelectorAll("button, input[type='submit'], input[type='button']")
    ).filter((element) => {
      const label = compact(element.textContent || element.value).toLowerCase();
      return visible(element) && !element.disabled && label === "search";
    });
    return globalButtons.length === 1 ? globalButtons[0] : null;
  }

  async function scrape() {
    if (!isDirect) {
      const searchButton = findSearchButton();
      if (!searchButton) {
        return {status: "FAILED", error_msg: "Source Item# Search button was not found"};
      }
      searchInput.focus();
      if (typeof searchInput.select === "function") searchInput.select();
      setInputValue(searchInput, item);
      searchButton.click();
    }

    const escaped = item.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const exactItemPattern = new RegExp(`Item\\s*Number\\s*:\\s*${escaped}(?:\\s|$)`, "i");
    const totalPattern = /Total\s*Qty\s*Available\s*:\s*([\d,]+)/i;
    const deadline = Date.now() + 25000;
    while (Date.now() < deadline) {
      const text = compact(document.body?.innerText);
      const exact = exactItemPattern.test(text);
      const total = text.match(totalPattern) || text.match(/(?:Total\s*Qty|Qty\s*Available|Quantity\s*Available|In\s*Stock|Available\s*Stock)\s*[:\-]?\s*([\d,]+)/i);
      const unitPriceMatch = text.match(
        /Unit\s*Price\s*:\s*\$?\s*([\d,]+(?:\.\d+)?)/i
      ) || text.match(/Price\s*:\s*\$?\s*([\d,]+(?:\.\d+)?)/i) || text.match(/\$\s*([\d,]+\.\d{2})/);
      const weightMatch = text.match(
        /Weight\s*:\s*([\d,]+(?:\.\d+)?)\s*LBS(?:\/|\s|$)/i
      ) || text.match(/Weight\s*:\s*([\d,]+(?:\.\d+)?)/i);

      if ((exact && total) || (isDirect && total && unitPriceMatch)) {
        const totalStock = total ? Number(total[1].replaceAll(",", "")) : 0;
        if (!Number.isSafeInteger(totalStock) || totalStock < 0) {
          return {status: "FAILED", error_msg: `Invalid source total quantity for ${item || "product"}`};
        }
        if (!unitPriceMatch) {
          return {
            status: "FAILED",
            error_msg: `Source Unit Price was not found for ${item || "product"}`,
          };
        }
        const unitPrice = Number(unitPriceMatch[1].replaceAll(",", ""));
        const weight = weightMatch ? Number(weightMatch[1].replaceAll(",", "")) : 0.0;
        if (!(unitPrice > 0)) {
          return {status: "FAILED", error_msg: `Invalid Source Unit Price for ${item || "product"}`};
        }
        return {
          status: "SUCCESS", item_number: item || "DIRECT_URL", exact_match: true,
          total_stock: totalStock, unit_price: unitPrice, weight_lbs: weight,
          error_msg: "",
        };
      }
      const lower = text.toLowerCase();
      if (
        lower.includes("no items found") || lower.includes("no results found") ||
        lower.includes("item not found") || lower.includes("page not found") || lower.includes("404")
      ) {
        return {
          status: "SUCCESS", item_number: item || "DIRECT_URL", exact_match: false,
          total_stock: 0, error_msg: "",
        };
      }
      await sleep(250);
    }
    return {
      status: "FAILED",
      error_msg: `Source did not return product details and Total Qty Available for ${item || "product URL"}`,
    };
  }

  return scrape();
})();
