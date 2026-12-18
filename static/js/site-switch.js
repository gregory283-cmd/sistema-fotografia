(() => {
  const switchTag = document.querySelector("[data-site-switch]");
  if (!switchTag) return;

  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const supportsHover = window.matchMedia("(hover: hover) and (pointer: fine)").matches;

  switchTag.addEventListener("click", event => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    if (!supportsHover && event.detail !== 0 && !switchTag.classList.contains("is-open")) {
      event.preventDefault();
      switchTag.classList.add("is-open");
      switchTag.setAttribute("aria-expanded", "true");
      return;
    }
    event.preventDefault();
    switchTag.classList.add("is-leaving");
    window.setTimeout(() => window.location.assign(switchTag.href), reducedMotion ? 0 : 300);
  });

  switchTag.addEventListener("pointerenter", () => switchTag.setAttribute("aria-expanded", "true"));
  switchTag.addEventListener("pointerleave", () => {
    if (!switchTag.classList.contains("is-open")) switchTag.setAttribute("aria-expanded", "false");
  });
  switchTag.addEventListener("focusin", () => switchTag.setAttribute("aria-expanded", "true"));
  switchTag.addEventListener("focusout", () => switchTag.setAttribute("aria-expanded", "false"));
  document.addEventListener("click", event => {
    if (!supportsHover && !switchTag.contains(event.target)) {
      switchTag.classList.remove("is-open");
      switchTag.setAttribute("aria-expanded", "false");
    }
  });

  if (window.lucide) window.lucide.createIcons();
})();