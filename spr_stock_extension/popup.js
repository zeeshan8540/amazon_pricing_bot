fetch("http://127.0.0.1:8767/health", {cache: "no-store"})
  .then((response) => {
    const element = document.getElementById("status");
    element.textContent = response.ok ? "Bot is online." : "Bot is offline.";
    element.className = response.ok ? "ok" : "off";
  })
  .catch(() => {
    const element = document.getElementById("status");
    element.textContent = "Bot is offline. Start main.py, then check again.";
    element.className = "off";
  });
