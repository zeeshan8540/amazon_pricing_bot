const statusElement = document.querySelector("#status");
fetch("http://127.0.0.1:8765/health", {cache: "no-store"})
  .then((response) => response.json())
  .then((data) => {
    statusElement.className = "ok";
    statusElement.textContent = data.job_waiting
      ? "Connected — the bot has a scrape waiting."
      : "Connected — the local bot is ready.";
  })
  .catch(() => {
    statusElement.className = "off";
    statusElement.textContent = "Bot is offline. Start main.py, then check again.";
  });
