(() => {
  const sidebar = document.querySelector("#admin-view .admin-sidebar");
  const toggle = document.getElementById("admin-menu-toggle");
  const backdrop = document.getElementById("admin-menu-backdrop");
  if (!sidebar || !toggle) return;
  let previousBodyOverflow = "";
  const prefetchedPages = new Set();

  function prefetchPage(link) {
    if (
      !link
      || link.origin !== window.location.origin
      || link.href === window.location.href
      || navigator.connection?.saveData
      || prefetchedPages.has(link.href)
    ) return;
    const hint = document.createElement("link");
    hint.rel = "prefetch";
    hint.as = "document";
    hint.href = link.href;
    hint.referrerPolicy = "same-origin";
    document.head.append(hint);
    prefetchedPages.add(link.href);
  }

  const moduleNav = sidebar.querySelector("nav");
  moduleNav?.addEventListener("pointerover", event => prefetchPage(event.target.closest("a")));
  moduleNav?.addEventListener("focusin", event => prefetchPage(event.target.closest("a")));
  moduleNav?.addEventListener("pointerdown", event => prefetchPage(event.target.closest("a")));

  function setMenuOpen(open) {
    const isOpen = document.body.classList.contains("admin-menu-open");
    if (open === isOpen) return;
    if (open) {
      previousBodyOverflow = document.body.style.overflow;
      document.body.style.overflow = "hidden";
    }
    else {
      document.body.style.overflow = previousBodyOverflow;
      previousBodyOverflow = "";
    }
    document.body.classList.toggle("admin-menu-open", open);
    document.body.classList.remove("admin-nav-hidden");
    if (backdrop) backdrop.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    toggle.setAttribute("aria-label", open ? "Cerrar menú de administración" : "Abrir menú de administración");
    toggle.setAttribute("title", open ? "Cerrar menú de administración" : "Abrir menú de administración");
    const icon = toggle.querySelector("svg") || toggle.querySelector("[data-lucide]");
    if (icon) {
      icon.setAttribute("data-lucide", open ? "x" : "menu");
      window.lucide?.createIcons({ root: toggle });
    }
    if (open) sidebar.querySelector("nav a")?.focus();
    else toggle.focus();
  }

  toggle.addEventListener("click", () => {
    setMenuOpen(!document.body.classList.contains("admin-menu-open"));
  });
  backdrop?.addEventListener("click", () => setMenuOpen(false));

  moduleNav?.addEventListener("click", event => {
    if (event.target.closest("a")) setMenuOpen(false);
  });

  document.addEventListener("click", event => {
    const eventPath = event.composedPath();
    if (
      document.body.classList.contains("admin-menu-open")
      && !eventPath.includes(sidebar)
      && !eventPath.includes(toggle)
    ) {
      setMenuOpen(false);
    }
  });

  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && document.body.classList.contains("admin-menu-open")) setMenuOpen(false);
  });
})();