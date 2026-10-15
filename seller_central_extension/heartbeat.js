// Wake the extension service worker safely. Never abort the interval on transient errors.
function wakeNativeBridge() {
  try {
    if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.id) {
      const res = chrome.runtime.sendMessage({type: "SELLER_BRIDGE_WAKE"});
      if (res && typeof res.catch === "function") {
        res.catch(() => {});
      }
    }
  } catch (_) {}
}

wakeNativeBridge();
if (!window.__SELLER_HEARTBEAT_ACTIVE) {
  window.__SELLER_HEARTBEAT_ACTIVE = true;
  setInterval(wakeNativeBridge, 3000);
}
