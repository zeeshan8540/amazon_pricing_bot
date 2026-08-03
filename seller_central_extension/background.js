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
      await chrome.tabs.update(tab.id, {url, active: true});
      return tab.id;
    } catch (_error) {
      await chrome.storage.local.remove("sellerCentralTabId");
    }
  }
  const tabs = await chrome.tabs.query({url: "https://sellercentral.amazon.com/*"});
  if (tabs.length === 1) {
    await chrome.storage.local.set({sellerCentralTabId: tabs[0].id});
    await chrome.tabs.update(tabs[0].id, {url, active: true});
    return tabs[0].id;
  }
  const tab = await chrome.tabs.create({url, active: true});
  await chrome.storage.local.set({sellerCentralTabId: tab.id});
  return tab.id;
}

function waitForTab(tabId, timeoutMs = 60000) {
  return new Promise((resolve, reject) => {
    let timeout;
    const cleanup = () => {
      clearTimeout(timeout);
      chrome.tabs.onUpdated.removeListener(listener);
    };
    const listener = (id, change) => {
      if (id === tabId && change.status === "complete") {
        cleanup();
        resolve();
      }
    };
    chrome.tabs.onUpdated.addListener(listener);
    timeout = setTimeout(() => {
      cleanup();
      reject(new Error("Seller Central page did not finish loading"));
    }, timeoutMs);
    chrome.tabs.get(tabId).then((tab) => {
      if (tab.status === "complete") {
        cleanup();
        resolve();
      }
    }).catch(() => {});
  });
}

async function runJob(job) {
  if (!validJob(job)) throw new Error("Rejected invalid Seller Central update job");
  const navigationUrl = new URL(job.url);
  navigationUrl.searchParams.set("sellerBridgeRun", job.id);
  const tabId = await getTab(navigationUrl.toString());
  await waitForTab(tabId);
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
  const successes = results.filter((result) => result.status === "SUCCESS");
  if (successes.length > 1) {
    throw new Error("Multiple Seller Central frames reported a successful update");
  }
  if (successes.length === 1) return successes[0];
  return results.find((result) => String(result.error_msg || "").includes("identifier=present"))
    || results[0];
}

async function handleNativeMessage(message) {
  if (!message || message.type !== "job" || processing) return;
  const job = message.job;
  processing = true;
  let result;
  try {
    result = await runJob(job);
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
      chrome.storage.local.set({nativeBridgeStatus: "offline", nativeBridgeError: error});
      reconnectTimer = setTimeout(connectNative, 3000);
    });
  } catch (error) {
    nativePort = null;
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
