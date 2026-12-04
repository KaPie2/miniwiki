const editor = document.querySelector("[data-editor]");

if (editor) {
  const source = editor.elements.markdown;
  const preview = editor.querySelector("[data-preview]");
  const status = editor.querySelector("[data-preview-status]");
  let timer;
  let inFlight;

  async function updatePreview() {
    const controller = new AbortController();
    inFlight = controller;
    try {
      const response = await fetch("/preview", {
        method: "POST",
        headers: {"Content-Type": "application/json", "X-CSRF-Token": editor.elements.csrf.value},
        body: JSON.stringify({markdown: source.value}),
        signal: controller.signal,
      });
      if (!response.ok || response.redirected) throw new Error("preview unavailable");
      const rendered = await response.json();
      if (controller.signal.aborted) return;
      // The preview endpoint renders and sanitizes this HTML on the server.
      preview.innerHTML = rendered.html;
      status.textContent = "";
    } catch (error) {
      if (error.name !== "AbortError") status.textContent = "Предпросмотр недоступен. Проверьте вход и повторите ввод.";
    }
  }

  source.addEventListener("input", () => {
    clearTimeout(timer);
    inFlight?.abort();
    timer = setTimeout(updatePreview, 225);
  });
  if (source.value) updatePreview();
}
