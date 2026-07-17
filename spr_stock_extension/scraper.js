(() => {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const job = globalThis.__sprStockBridgeJob;
  const compact = (value) => String(value || "").replace(/\s+/g, " ").trim();
  const item = String(job?.item_number || "").trim().toUpperCase();

  if (!job || job.type !== "SCRAPE_SPR_STOCK" || !item) {
    return {status: "FAILED", error_msg: "Invalid SPR stock job"};
  }
  if (/\/Login\//i.test(location.pathname)) {
    return {status: "FAILED", error_msg: "SPR Advantage session expired; sign in in this Chrome profile"};
  }
  if (location.hostname !== "www.spradvantage.com") {
    return {status: "FAILED", error_msg: `Unexpected SPR host: ${location.hostname}`};
  }
  const visible = (element) => Boolean(element && element.getClientRects().length);
  const searchInput = document.querySelector("#itemSearchBarInput");
  if (!searchInput || !visible(searchInput)) {
    return {
      status: "FAILED",
      error_msg: "SPR Item# Search input was not found; verify this Chrome profile is signed in",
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
    const searchButton = findSearchButton();
    if (!searchButton) {
      return {status: "FAILED", error_msg: "SPR Item# Search button was not found"};
    }
    searchInput.focus();
    if (typeof searchInput.select === "function") searchInput.select();
    setInputValue(searchInput, item);
    searchButton.click();

    const escaped = item.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const exactItemPattern = new RegExp(`Item\\s*Number\\s*:\\s*${escaped}(?:\\s|$)`, "i");
    const totalPattern = /Total\s*Qty\s*Available\s*:\s*([\d,]+)/i;
    const deadline = Date.now() + 25000;
    while (Date.now() < deadline) {
      const text = compact(document.body?.innerText);
      const exact = exactItemPattern.test(text);
      const total = text.match(totalPattern);
      if (exact && total) {
        const totalStock = Number(total[1].replaceAll(",", ""));
        const unitPriceMatch = text.match(
          /Unit\s*Price\s*:\s*\$?\s*([\d,]+(?:\.\d+)?)/i
        );
        const weightMatch = text.match(
          /Weight\s*:\s*([\d,]+(?:\.\d+)?)\s*LBS(?:\/|\s|$)/i
        );
        if (!Number.isSafeInteger(totalStock) || totalStock < 0) {
          return {status: "FAILED", error_msg: `Invalid SPR total quantity for ${item}`};
        }
        if (!unitPriceMatch || !weightMatch) {
          return {
            status: "FAILED",
            error_msg: `SPR Unit Price or Weight was not found for ${item}`,
          };
        }
        const unitPrice = Number(unitPriceMatch[1].replaceAll(",", ""));
        const weight = Number(weightMatch[1].replaceAll(",", ""));
        if (!(unitPrice > 0) || !(weight >= 0)) {
          return {status: "FAILED", error_msg: `Invalid SPR Unit Price or Weight for ${item}`};
        }
        return {
          status: "SUCCESS", item_number: item, exact_match: true,
          total_stock: totalStock, unit_price: unitPrice, weight_lbs: weight,
          error_msg: "",
        };
      }
      const lower = text.toLowerCase();
      if (
        lower.includes("no items found") || lower.includes("no results found") ||
        lower.includes("item not found")
      ) {
        return {
          status: "SUCCESS", item_number: item, exact_match: false,
          total_stock: 0, error_msg: "",
        };
      }
      await sleep(250);
    }
    return {
      status: "FAILED",
      error_msg: `SPR did not return an exact item and Total Qty Available for ${item}`,
    };
  }

  return scrape();
})();
