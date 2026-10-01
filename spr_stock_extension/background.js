const BRIDGE = "http://127.0.0.1:8767";
let processing = false;
let loopTimer = null;

function schedulePoll(delay = 1500) {
  clearTimeout(loopTimer);
  loopTimer = setTimeout(poll, delay);
}

async function bridgeFetch(path, options = {}) {
  return fetch(`${BRIDGE}${path}`, {cache: "no-store", ...options});
}

function validJob(job) {
  try {
    if (!job || job.type !== "SCRAPE_SPR_STOCK") return false;
    const url = new URL(job.url);
    const isDirect = Boolean(job.direct_url);
    const validProto = url.protocol === "https:" || url.protocol === "http:";
    if (!validProto) return false;
    if (isDirect) return true;
    return /^[A-Z0-9._\-/:?&=%#]{2,100}$/i.test(String(job.item_number || ""));
  } catch (_error) {
    return false;
  }
}

async function getAutomationTab(url) {
  const stored = await chrome.storage.local.get("sprStockTabId");
  if (stored.sprStockTabId) {
    try {
      const tab = await chrome.tabs.get(stored.sprStockTabId);
      await chrome.tabs.update(tab.id, {url, active: true});
      return tab.id;
    } catch (_error) {
      await chrome.storage.local.remove("sprStockTabId");
    }
  }
  const tab = await chrome.tabs.create({url, active: true});
  await chrome.storage.local.set({sprStockTabId: tab.id});
  return tab.id;
}

function waitForTab(tabId, timeoutMs = 60000) {
  return new Promise((resolve, reject) => {
    let timer;
    const cleanup = () => {
      clearTimeout(timer);
      chrome.tabs.onUpdated.removeListener(listener);
    };
    const listener = (id, change) => {
      if (id === tabId && change.status === "complete") {
        cleanup();
        resolve();
      }
    };
    chrome.tabs.onUpdated.addListener(listener);
    timer = setTimeout(() => {
      cleanup();
      reject(new Error("SPR stock page did not finish loading"));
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
  if (!validJob(job)) throw new Error("Rejected invalid SPR stock job");
  const url = new URL(job.url);
  url.searchParams.set("sprBridgeRun", job.id);
  const tabId = await getAutomationTab(url.toString());
  await waitForTab(tabId);
  await chrome.scripting.executeScript({
    target: {tabId},
    func: (value) => { globalThis.__sprStockBridgeJob = value; },
    args: [job],
  });
  const executions = await chrome.scripting.executeScript({
    target: {tabId},
    files: ["scraper.js"],
  });
  if (!executions.length || !executions[0].result) {
    throw new Error("SPR stock scraper returned no result");
  }
  return executions[0].result;
}

async function poll() {
  if (processing) return schedulePoll();
  try {
    const response = await bridgeFetch("/job");
    if (response.status === 200) {
      processing = true;
      const job = await response.json();
      let result;
      try {
        result = await runJob(job);
      } catch (error) {
        result = {status: "FAILED", error_msg: String(error?.message || error)};
      }
      await bridgeFetch("/result", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({id: job.id, result}),
      });
    }
  } catch (_error) {
    // The local bot is normally offline between runs.
  } finally {
    processing = false;
    schedulePoll();
  }
}

chrome.alarms.create("sprBridgePoll", {periodInMinutes: 0.5});
chrome.alarms.onAlarm.addListener(poll);
chrome.runtime.onStartup.addListener(poll);
chrome.runtime.onInstalled.addListener(poll);
poll();
