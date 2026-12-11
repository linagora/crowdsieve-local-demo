// Run the pipeline from the page: start, show its progress every few seconds, stop, reload at the end.
(function () {
  const form = document.getElementById("run-form");
  if (!form) return;
  const startButton = document.getElementById("run-start");
  const stopButton = document.getElementById("run-stop");
  const statusText = document.getElementById("run-status");
  const progressList = document.getElementById("run-progress");

  function show(text) { statusText.textContent = text; }

  function showProgress(lines) {
    progressList.replaceChildren(...lines.map(function (line) {
      const item = document.createElement("li");
      item.textContent = line;  // text only: never inserted as HTML
      return item;
    }));
  }

  function running(isRunning) {
    startButton.disabled = isRunning;
    stopButton.hidden = !isRunning;
  }

  async function poll() {
    try {
      const response = await fetch("/api/runs/current");
      const run = await response.json();
      showProgress(run.progress || []);
      if (run.state === "running") {
        show(`Running since ${run.started_at} (last ${run.days} days)...`);
        setTimeout(poll, 3000);
      } else {
        location.reload();  // done, failed or stopped: show the new results and state
      }
    } catch (error) {
      setTimeout(poll, 5000);
    }
  }

  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    running(true);
    showProgress([]);
    const days = Number(form.elements.days.value);
    const response = await fetch("/api/runs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ days: days }),
    });
    if (response.status === 409) {
      show("A run is already going on.");
    } else if (!response.ok) {
      show(`Could not start the run (HTTP ${response.status}).`);
      running(false);
      return;
    }
    poll();
  });

  stopButton.addEventListener("click", async function () {
    if (!confirm("Stop the pipeline? Nothing of this run is kept: the next run judges the same alerts.")) return;
    stopButton.disabled = true;
    show("Stopping...");
    await fetch("/api/runs/current/stop", { method: "POST" });
  });

  if (statusText.dataset.state === "running") poll();
})();
