const NATIVE_HOST = "com.mega.seller_bridge";
let nativePort = null;
let processing = false;
let reconnectTimer = null;

function validJob(job) {
  try {
    const url = new URL(job.url);
    const common = url.protocol === "https:" &&
      url.hostname === "sellercentral.amazon.com" &&
      /^[A-Z0-9]{10}$/.test(String(job.sku || ""));
    if (!common) return false;
    if (job.type === "UPDATE_SELLER_CENTRAL") {
      const validPrice = Number.isFinite(job.price) && job.price > 0;
      const validQty = job.qty == null || (
        Number.isInteger(job.qty) && job.qty >= 0 && job.qty <= 999999
      );
      return validPrice && validQty;
    }
    if (job.type === "UPDATE_SELLER_INVENTORY") {
      return Number.isInteger(job.quantity) && job.quantity >= 0 && job.quantity <= 999999;
    }
    return false;
  } catch (_error) {
    return false;
  }
}

async function getTab(url) {
  const stored = await chrome.storage.local.get("sellerCentralTabId");
  if (stored.sellerCentralTabId) {
    try {
      const tab = await chrome.tabs.get(stored.sellerCentralTabId);
      if (tab) {
        await chrome.tabs.update(tab.id, {url, active: true});
        return tab.id;
      }
    } catch (_error) {
      await chrome.storage.local.remove("sellerCentralTabId");
    }
  }
  const tabs = await chrome.tabs.query({url: "https://sellercentral.amazon.com/*"});
  if (tabs.length >= 1) {
    // Prefer any non-Seller-University tab
    const validTabs = tabs.filter(t => !String(t.url || "").includes("/learn/") && !String(t.url || "").includes("university"));
    const chosen = validTabs[0] || tabs[0];
    await chrome.storage.local.set({sellerCentralTabId: chosen.id});
    await chrome.tabs.update(chosen.id, {url, active: true});
    // Close any stray Seller University tabs to keep browser clean
    for (const t of tabs) {
      if (t.id !== chosen.id && (String(t.url || "").includes("/learn/") || String(t.url || "").includes("university"))) {
        try { await chrome.tabs.remove(t.id); } catch (_) {}
      }
    }
    return chosen.id;
  }
  const tab = await chrome.tabs.create({url, active: true});
  await chrome.storage.local.set({sellerCentralTabId: tab.id});
  return tab.id;
}

function waitForTab(tabId, expectedUrl = null, timeoutMs = 60000) {
  return new Promise((resolve, reject) => {
    let timeout;
    let navStarted = false;
    const cleanup = () => {
      clearTimeout(timeout);
      chrome.tabs.onUpdated.removeListener(listener);
    };
    const listener = (id, change, tab) => {
      if (id !== tabId) return;
      if (change.status === "loading") {
        navStarted = true;
      }
      if (change.status === "complete") {
        if (expectedUrl && tab?.url) {
          try {
            const currentUrl = new URL(tab.url);
            const targetUrl = new URL(expectedUrl);
            if (currentUrl.searchParams.get("sellerBridgeRun") === targetUrl.searchParams.get("sellerBridgeRun")) {
              cleanup();
              resolve();
              return;
            }
          } catch (_) {}
        }
        cleanup();
        resolve();
      }
    };
    chrome.tabs.onUpdated.addListener(listener);
    timeout = setTimeout(async () => {
      cleanup();
      // Before rejecting on timeout, check if document is actually ready
      try {
        const [res] = await chrome.scripting.executeScript({
          target: {tabId},
          func: () => document.readyState,
        });
        if (res && (res.result === "complete" || res.result === "interactive")) {
          resolve();
          return;
        }
      } catch (_) {}
      reject(new Error("Seller Central page did not finish loading"));
    }, timeoutMs);

    // Only fallback check after at least 1800ms to allow navigation to start
    setTimeout(() => {
      chrome.tabs.get(tabId).then((tab) => {
        if (tab.status === "complete" && (!expectedUrl || String(tab.url || "").includes("sellerBridgeRun"))) {
          cleanup();
          resolve();
        }
      }).catch(() => {});
    }, 1800);
  });
}

async function runJob(job) {
  if (!validJob(job)) throw new Error("Rejected invalid Seller Central update job");
  const navigationUrl = new URL(job.url);
  navigationUrl.searchParams.set("sellerBridgeRun", job.id);
  const tabId = await getTab(navigationUrl.toString());
  await waitForTab(tabId, navigationUrl.toString());
  await chrome.scripting.executeScript({
    target: {tabId, allFrames: true},
    func: (value) => { globalThis.__sellerCentralBridgeJob = value; },
    args: [job],
  });
  const executions = await chrome.scripting.executeScript({
    target: {tabId, allFrames: true},
    files: [job.type === "UPDATE_SELLER_INVENTORY" ? "inventory_updater.js" : "updater.js"],
  });
  const results = executions.map((execution) => execution.result).filter(Boolean);
  if (!results.length) {
    throw new Error("Seller Central updater returned no result");
  }
  const meaningfulResults = results.filter((r) => r && r.status !== "SKIPPED_FRAME");
  const candidates = meaningfulResults.length > 0 ? meaningfulResults : results;
  const successes = candidates.filter((result) => result.status === "SUCCESS");
  if (successes.length >= 1) return successes[0];
  return candidates[0];
}

let lastCompletedJobId = null;

async function handleNativeMessage(message) {
  if (!message || message.type !== "job" || processing) return;
  const job = message.job;
  if (!job || !job.id || job.id === lastCompletedJobId) return;
  processing = true;
  let result;
  try {
    result = await runJob(job);
    lastCompletedJobId = job.id;
  } catch (error) {
    result = {
      status: "FAILED",
      error_msg: String(error && error.message ? error.message : error),
    };
  }
  try {
    nativePort?.postMessage({type: "result", id: job?.id, result});
  } finally {
    processing = false;
  }
}

function connectNative() {
  if (nativePort) return;
  clearTimeout(reconnectTimer);
  try {
    const port = chrome.runtime.connectNative(NATIVE_HOST);
    nativePort = port;
    chrome.storage.local.set({nativeBridgeStatus: "connected", nativeBridgeError: ""});
    port.onMessage.addListener((message) => handleNativeMessage(message));
    port.onDisconnect.addListener(() => {
      const error = chrome.runtime.lastError?.message || "Native helper disconnected";
      if (nativePort === port) nativePort = null;
      processing = false;
      chrome.storage.local.set({nativeBridgeStatus: "offline", nativeBridgeError: error});
      reconnectTimer = setTimeout(connectNative, 3000);
    });
  } catch (error) {
    nativePort = null;
    processing = false;
    chrome.storage.local.set({
      nativeBridgeStatus: "offline",
      nativeBridgeError: String(error && error.message ? error.message : error),
    });
    reconnectTimer = setTimeout(connectNative, 3000);
  }
}

try {
  chrome.alarms.create("sellerNativeReconnect", {periodInMinutes: 0.5});
} catch (_) {}

chrome.alarms.onAlarm.addListener(() => connectNative());
chrome.runtime.onStartup.addListener(() => connectNative());
chrome.runtime.onInstalled.addListener(() => connectNative());

// Block and immediately close any Seller University / course / help tabs
try {
  const isBlockedUrl = (u) => {
    const s = String(u || "").toLowerCase();
    return s.includes("sellercentral.amazon.com/learn") || s.includes("/learn/") ||
           s.includes("university") || s.includes("/gp/help/") || s.includes("/help/customer");
  };
  chrome.tabs.onCreated.addListener((tab) => {
    const url = tab?.pendingUrl || tab?.url || "";
    if (isBlockedUrl(url)) {
      try { chrome.tabs.remove(tab.id); } catch (_) {}
    }
  });
  chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
    const url = changeInfo.url || tab?.url || "";
    if (isBlockedUrl(url)) {
      try { chrome.tabs.remove(tabId); } catch (_) {}
    }
  });
} catch (_) {}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message?.type === "SELLER_BRIDGE_WAKE") connectNative();
  if (message?.type === "GET_NATIVE_STATUS") {
    chrome.storage.local.get(["nativeBridgeStatus", "nativeBridgeError"]).then((value) => {
      sendResponse(value);
    }).catch(() => sendResponse({nativeBridgeStatus: "offline"}));
    return true;
  }
  return false;
});
connectNative();
