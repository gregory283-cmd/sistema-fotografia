(() => {
  function goToPage(pagination) {
    const input = pagination.querySelector("[data-page-input]");
    if (!input || !input.reportValidity()) return;
    const page = input.valueAsNumber;
    if (!Number.isSafeInteger(page)) return;

    const destination = new URL(window.location.href);
    destination.searchParams.set(pagination.dataset.pageParameter, String(page));
    destination.hash = pagination.dataset.pageAnchor || "";
    window.location.assign(destination.href);
  }

  document.addEventListener("click", event => {
    const button = event.target instanceof Element ? event.target.closest("[data-pagination-jump]") : null;
    const pagination = button?.closest("[data-pagination]");
    if (pagination) goToPage(pagination);
  });

  document.addEventListener("keydown", event => {
    if (event.key !== "Enter" || !(event.target instanceof HTMLInputElement)) return;
    if (!event.target.matches("[data-page-input]")) return;
    event.preventDefault();
    const pagination = event.target.closest("[data-pagination]");
    if (pagination) goToPage(pagination);
  });
})();