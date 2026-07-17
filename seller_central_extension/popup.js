const statusElement = document.querySelector("#status");

chrome.runtime.sendMessage({type: "GET_NATIVE_STATUS"}, (status) => {
  if (chrome.runtime.lastError) {
    statusElement.className = "off";
    statusElement.textContent = "Native helper is unavailable. Reload the extension.";
    return;
  }
  if (status?.nativeBridgeStatus === "connected") {
    statusElement.className = "ok";
    statusElement.textContent = "Connected securely through Native Messaging.";
  } else {
    statusElement.className = "off";
    statusElement.textContent = status?.nativeBridgeError
      ? `Native helper offline: ${status.nativeBridgeError}`
      : "Native helper is starting. Keep Seller Central open and check again.";
  }
});
