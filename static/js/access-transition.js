(() => {
  const overlay = document.getElementById("access-transition");
  if (!overlay) return;

  const title = document.getElementById("access-transition-title");
  const description = document.getElementById("access-transition-description");
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  let navigating = false;

  document.addEventListener("click", event => {
    const anchor = event.target instanceof Element ? event.target.closest("a[href]") : null;
    if (!anchor || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const destination = new URL(anchor.href, window.location.href);
    if (destination.origin !== window.location.origin || navigating) return;
    if (destination.pathname === window.location.pathname) return;

    const isAdmin = destination.pathname === "/gestion/";
    const isClient = destination.pathname === "/mi-cuenta/";
    if (!isAdmin && !isClient) return;

    event.preventDefault();
    navigating = true;
    title.textContent = isAdmin ? "Acceso administrativo activado" : "Abriendo tu espacio de cliente";
    description.textContent = isAdmin
      ? "Preparando una entrada segura al estudio."
      : "Preparando tus sesiones y recuerdos.";
    overlay.hidden = false;
    overlay.setAttribute("aria-hidden", "false");
    requestAnimationFrame(() => overlay.classList.add("is-active"));
    window.setTimeout(() => window.location.assign(destination.href), reducedMotion ? 80 : 760);
  });
})();