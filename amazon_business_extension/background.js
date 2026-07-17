const BRIDGE = "http://127.0.0.1:8765";
let processing = false;
let loopTimer = null;
let activeDebuggee = null;

async function enterQuantityOnAutomationTab(qty) {
  if (!activeDebuggee) {
    throw new Error("Amazon automation tab is not attached");
  }
  const quantity = String(qty);
  await chrome.debugger.sendCommand(activeDebuggee, "Input.dispatchKeyEvent", {
    type: "keyDown",
    key: "Control",
    code: "ControlLeft",
    windowsVirtualKeyCode: 17,
    nativeVirtualKeyCode: 17,
    modifiers: 2,
  });
  await chrome.debugger.sendCommand(activeDebuggee, "Input.dispatchKeyEvent", {
    type: "keyDown",
    key: "a",
    code: "KeyA",
    windowsVirtualKeyCode: 65,
    nativeVirtualKeyCode: 65,
    modifiers: 2,
  });
  await chrome.debugger.sendCommand(activeDebuggee, "Input.dispatchKeyEvent", {
    type: "keyUp",
    key: "a",
    code: "KeyA",
    windowsVirtualKeyCode: 65,
    nativeVirtualKeyCode: 65,
    modifiers: 2,
  });
  await chrome.debugger.sendCommand(activeDebuggee, "Input.dispatchKeyEvent", {
    type: "keyUp",
    key: "Control",
    code: "ControlLeft",
    windowsVirtualKeyCode: 17,
    nativeVirtualKeyCode: 17,
  });
  await chrome.debugger.sendCommand(activeDebuggee, "Input.dispatchKeyEvent", {
    type: "keyDown",
    key: "Backspace",
    code: "Backspace",
    windowsVirtualKeyCode: 8,
    nativeVirtualKeyCode: 8,
  });
  await chrome.debugger.sendCommand(activeDebuggee, "Input.dispatchKeyEvent", {
    type: "keyUp",
    key: "Backspace",
    code: "Backspace",
    windowsVirtualKeyCode: 8,
    nativeVirtualKeyCode: 8,
  });
  await chrome.debugger.sendCommand(activeDebuggee, "Input.insertText", {
    text: quantity,
  });
  await chrome.debugger.sendCommand(activeDebuggee, "Input.dispatchKeyEvent", {
    type: "keyDown",
    key: "Enter",
    code: "Enter",
    windowsVirtualKeyCode: 13,
    nativeVirtualKeyCode: 13,
  });
  await chrome.debugger.sendCommand(activeDebuggee, "Input.dispatchKeyEvent", {
    type: "keyUp",
    key: "Enter",
    code: "Enter",
    windowsVirtualKeyCode: 13,
    nativeVirtualKeyCode: 13,
  });
}

async function runKeyboardPump(debuggee, pumpState) {
  const requestExpression = `(() => {
    const root = document.documentElement;
    if (!root) return "";
    const quantity = root.getAttribute("data-amazon-quantity-enter") || "";
    if (quantity) root.removeAttribute("data-amazon-quantity-enter");
    return quantity;
  })()`;
  while (pumpState.active) {
    try {
      const response = await chrome.debugger.sendCommand(
        debuggee,
        "Runtime.evaluate",
        {expression: requestExpression, returnByValue: true}
      );
      const quantity = Number(response?.result?.value);
      if (Number.isInteger(quantity) && quantity >= 1 && quantity <= 30) {
        await enterQuantityOnAutomationTab(quantity);
      }
    } catch (_error) {
      // Navigation can briefly replace the execution context. Keep polling
      // until the scraper finishes or a new document is available.
    }
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
}

function schedulePoll(delay = 1500) {
  clearTimeout(loopTimer);
  loopTimer = setTimeout(poll, delay);
}

async function bridgeFetch(path, options = {}) {
  const response = await fetch(`${BRIDGE}${path}`, {
    cache: "no-store",
    ...options,
  });
  return response;
}

function isAllowedAmazonUrl(rawUrl) {
  try {
    const url = new URL(rawUrl);
    const host = url.hostname.toLowerCase();
    return url.protocol === "https:" &&
      (host === "amazon.com" || host.endsWith(".amazon.com"));
  } catch (_error) {
    return false;
  }
}

async function getAutomationTab(url) {
  const stored = await chrome.storage.local.get("automationTabId");
  if (stored.automationTabId) {
    try {
      const tab = await chrome.tabs.get(stored.automationTabId);
      await chrome.tabs.update(tab.id, {url, active: true});
      return tab.id;
    } catch (_error) {
      await chrome.storage.local.remove("automationTabId");
    }
  }
  const tab = await chrome.tabs.create({url, active: true});
  await chrome.storage.local.set({automationTabId: tab.id});
  return tab.id;
}

function waitForTab(tabId, timeoutMs = 60000) {
  return new Promise((resolve, reject) => {
    let timer;
    const cleanup = () => {
      clearTimeout(timer);
      chrome.tabs.onUpdated.removeListener(listener);
    };
    const listener = (changedId, changeInfo) => {
      if (changedId === tabId && changeInfo.status === "complete") {
        cleanup();
        resolve();
      }
    };
    chrome.tabs.onUpdated.addListener(listener);
    timer = setTimeout(() => {
      cleanup();
      reject(new Error("Amazon page did not finish loading"));
    }, timeoutMs);
    chrome.tabs.get(tabId).then((tab) => {
      if (tab.status === "complete") {
        cleanup();
        resolve();
      }
    }).catch(() => {});
  });
}

async function injectScraper(tabId, job) {
  await chrome.scripting.executeScript({
    target: {tabId},
    func: (value) => { globalThis.__amazonBusinessBridgeJob = value; },
    args: [job],
  });
  const executions = await chrome.scripting.executeScript({
    target: {tabId},
    files: ["scraper.js"],
  });
  if (!executions.length || !executions[0].result) {
    throw new Error("Amazon scraper returned no result");
  }
  return executions[0].result;
}

async function runJob(job) {
  if (job.type !== "SCRAPE_AMAZON_BUSINESS" || !isAllowedAmazonUrl(job.url)) {
    throw new Error("Rejected invalid Amazon scrape job");
  }
  const tabId = await getAutomationTab(job.url);
  await waitForTab(tabId);
  const debuggee = {tabId};
  await chrome.debugger.attach(debuggee, "1.3");
  activeDebuggee = debuggee;
  const pumpState = {active: true};
  const keyboardPump = runKeyboardPump(debuggee, pumpState);
  try {
    return await injectScraper(tabId, job);
  } catch (error) {
    // Updating Amazon's delivery location can reload the page and destroy the
    // first script context. Wait for that reload and retry exactly once.
    await new Promise((resolve) => setTimeout(resolve, 1000));
    await waitForTab(tabId);
    return injectScraper(tabId, job);
  } finally {
    pumpState.active = false;
    await keyboardPump;
    activeDebuggee = null;
    try {
      await chrome.debugger.detach(debuggee);
    } catch (_error) {
      // Chrome may already detach when a tab navigates or closes.
    }
  }
}

async function submitResult(id, result) {
  await bridgeFetch("/result", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({id, result}),
  });
}

async function poll() {
  if (processing) {
    schedulePoll();
    return;
  }
  try {
    const response = await bridgeFetch("/job");
    if (response.status === 200) {
      processing = true;
      const job = await response.json();
      let result;
      try {
        result = await runJob(job);
      } catch (error) {
        result = {
          status: "FAILED",
          error_msg: String(error && error.message ? error.message : error),
        };
      }
      await submitResult(job.id, result);
      processing = false;
    }
  } catch (_error) {
    processing = false;
  }
  schedulePoll();
}

chrome.alarms.create("bridgePoll", {periodInMinutes: 0.5});
chrome.alarms.onAlarm.addListener(() => poll());
chrome.runtime.onStartup.addListener(() => poll());
chrome.runtime.onInstalled.addListener(() => poll());
poll();
