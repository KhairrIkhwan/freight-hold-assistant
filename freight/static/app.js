const badge = document.querySelector("#pending-badge");
const count = document.querySelector("#pending-count");

async function refreshPending() {
  if (!badge) return;
  try {
    const response = await fetch("/counts", { credentials: "same-origin" });
    if (!response.ok || response.redirected) return;
    const result = await response.json();
    badge.textContent = result.pending;
    badge.hidden = !result.pending;
    if (count) count.textContent = result.pending;
  } catch {
    // The last count remains visible until connectivity returns.
  }
}

if (badge) {
  refreshPending();
  setInterval(refreshPending, 15000);
}
