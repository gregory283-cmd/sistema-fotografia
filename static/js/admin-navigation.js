(() => {
  const sidebar = document.querySelector("#admin-view .admin-sidebar");
  const toggle = document.getElementById("admin-menu-toggle");
  const backdrop = document.getElementById("admin-menu-backdrop");
  if (!sidebar || !toggle) return;
  let previousBodyOverflow = "";

  function setMenuOpen(open) {
    if (open) previousBodyOverflow = document.body.style.overflow;
    document.body.classList.toggle("admin-menu-open", open);
    document.body.classList.remove("admin-nav-hidden");
    if (backdrop) backdrop.hidden = !open;
    document.body.style.overflow = open ? "hidden" : previousBodyOverflow;
    toggle.setAttribute("aria-expanded", String(open));
    toggle.setAttribute("aria-label", open ? "Cerrar menú de administración" : "Abrir menú de administración");
    toggle.setAttribute("title", open ? "Cerrar menú de administración" : "Abrir menú de administración");
    const icon = toggle.querySelector("[data-lucide]");
    if (icon) icon.dataset.lucide = open ? "x" : "menu";
    window.lucide?.createIcons({ root: toggle });
    if (open) sidebar.querySelector("nav a")?.focus();
    else toggle.focus();
  }

  toggle.addEventListener("click", () => {
    setMenuOpen(toggle.getAttribute("aria-expanded") !== "true");
  });
  backdrop?.addEventListener("click", () => setMenuOpen(false));

  sidebar.querySelector("nav")?.addEventListener("click", event => {
    if (event.target.closest("a")) setMenuOpen(false);
  });

  document.addEventListener("click", event => {
    if (
      document.body.classList.contains("admin-menu-open")
      && !sidebar.contains(event.target)
      && !toggle.contains(event.target)
    ) {
      setMenuOpen(false);
    }
  });

  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && document.body.classList.contains("admin-menu-open")) setMenuOpen(false);
  });
})();