// Wake the extension service worker. The worker uses Native Messaging, so this
// does not make any network request and never interacts with the proxy.
let heartbeatTimer = null;

function wakeNativeBridge() {
  if (!chrome.runtime || !chrome.runtime.id) {
    if (heartbeatTimer !== null) clearInterval(heartbeatTimer);
    heartbeatTimer = null;
    return;
  }
  try {
    chrome.runtime.sendMessage({type: "SELLER_BRIDGE_WAKE"});
  } catch (_error) {
    if (heartbeatTimer !== null) clearInterval(heartbeatTimer);
    heartbeatTimer = null;
  }
}

wakeNativeBridge();
heartbeatTimer = setInterval(wakeNativeBridge, 3000);
