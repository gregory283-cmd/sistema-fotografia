(() => {
  const root = document.documentElement;
  const themeColor = document.querySelector('meta[name="theme-color"]');
  const seasonLabels = {
    classic: ["aperture", "Temporada habitual"],
    halloween: ["moon-star", "Halloween"],
    christmas: ["tree-pine", "Navidad"],
    easter: ["church", "Semana Santa"],
    "amor-amistad": ["heart-handshake", "Amor y Amistad"],
  };

  function renderSeasonIndicator() {
    const [icon, label] = seasonLabels[root.dataset.season] || seasonLabels.classic;
    const indicator = document.querySelector("[data-season-indicator]");
    if (indicator) {
      const glyph = document.createElement("i");
      glyph.setAttribute("data-lucide", icon);
      const text = document.createElement("span");
      text.textContent = label;
      indicator.replaceChildren(glyph, text);
    }
    const siteIcon = document.querySelector("[data-site-season-icon]");
    if (siteIcon) {
      siteIcon.setAttribute("data-lucide", icon);
      siteIcon.setAttribute("aria-label", label);
    }
    document.querySelectorAll("[data-admin-season-icon]").forEach(adminIcon => {
      adminIcon.setAttribute("data-lucide", icon);
      adminIcon.setAttribute("aria-label", label);
    });
    if (window.lucide) {
      if (indicator) window.lucide.createIcons({ root: indicator });
      if (siteIcon) window.lucide.createIcons({ root: siteIcon.parentElement });
      document.querySelectorAll("[data-admin-season-icon]").forEach(adminIcon => {
        window.lucide.createIcons({ root: adminIcon.parentElement });
      });
    }
  }

  function applyTheme(theme) {
    const isLight = theme === "light";
    root.dataset.theme = isLight ? "light" : "dark";
    if (themeColor) themeColor.content = isLight ? "#f3f2ed" : "#09090b";
    try {
      localStorage.setItem("eusnolia-theme", root.dataset.theme);
    } catch {}
    document.querySelectorAll("img.brand-logo[data-light-src][data-dark-src]").forEach(image => {
      const source = isLight ? image.dataset.lightSrc : image.dataset.darkSrc;
      if (image.getAttribute("src") !== source) image.setAttribute("src", source);
    });
    document.querySelectorAll("[data-theme-toggle]").forEach(button => {
      button.setAttribute("aria-label", `Activar modo ${isLight ? "oscuro" : "claro"}`);
      button.setAttribute("title", `Activar modo ${isLight ? "oscuro" : "claro"}`);
      button.setAttribute("aria-pressed", String(isLight));
      const icon = document.createElement("i");
      icon.setAttribute("data-lucide", isLight ? "moon" : "sun");
      button.replaceChildren(icon);
      window.lucide?.createIcons({ root: button });
    });
  }

  const mobileNavToggle = document.querySelector("[data-mobile-nav-toggle]");
  const siteMainNav = document.getElementById("site-main-nav");
  const siteNavBackdrop = document.querySelector("[data-mobile-nav-backdrop]");
  const siteNavClose = document.querySelector("[data-mobile-nav-close]");
  const siteTopbar = document.querySelector(".topbar");
  function setMobileNavOpen(open) {
    if (!mobileNavToggle || !siteMainNav) return;
    if (open) siteTopbar?.classList.remove("is-scroll-hidden");
    siteMainNav.classList.toggle("is-open", open);
    siteNavBackdrop?.toggleAttribute("hidden", !open);
    document.body.classList.toggle("site-nav-open", open);
    mobileNavToggle.setAttribute("aria-expanded", String(open));
    mobileNavToggle.setAttribute("aria-label", `${open ? "Cerrar" : "Abrir"} menú de navegación`);
    mobileNavToggle.setAttribute("title", `${open ? "Cerrar" : "Abrir"} menú de navegación`);
    const icon = document.createElement("i");
    icon.setAttribute("data-lucide", open ? "x" : "menu");
    mobileNavToggle.replaceChildren(icon);
    window.lucide?.createIcons({ root: mobileNavToggle });
    if (open) siteNavClose?.focus();
  }
  mobileNavToggle?.addEventListener("click", event => {
    event.stopPropagation();
    setMobileNavOpen(mobileNavToggle.getAttribute("aria-expanded") !== "true");
  });
  siteMainNav?.addEventListener("click", event => {
    if (event.target.closest("a")) setMobileNavOpen(false);
  });
  siteNavBackdrop?.addEventListener("click", () => setMobileNavOpen(false));
  siteNavClose?.addEventListener("click", () => {
    setMobileNavOpen(false);
    mobileNavToggle?.focus();
  });
  document.addEventListener("click", event => {
    if (siteMainNav?.classList.contains("is-open") && !siteMainNav.contains(event.target) && !mobileNavToggle?.contains(event.target)) {
      setMobileNavOpen(false);
    }
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && siteMainNav?.classList.contains("is-open")) {
      setMobileNavOpen(false);
      mobileNavToggle?.focus();
    }
  });
  const navSeasonLabel = document.querySelector("[data-nav-season-label]");
  if (navSeasonLabel) navSeasonLabel.textContent = (seasonLabels[root.dataset.season] || seasonLabels.classic)[1];

  if (siteTopbar) {
    let previousScrollY = window.scrollY;
    let scrollFrame = 0;
    const updateTopbarVisibility = () => {
      const currentScrollY = window.scrollY;
      if (siteMainNav?.classList.contains("is-open") || currentScrollY < 96 || currentScrollY < previousScrollY - 5) {
        siteTopbar.classList.remove("is-scroll-hidden");
      } else if (currentScrollY > previousScrollY + 5) {
        siteTopbar.classList.add("is-scroll-hidden");
      }
      previousScrollY = currentScrollY;
      scrollFrame = 0;
    };
    window.addEventListener("scroll", () => {
      if (!scrollFrame) scrollFrame = window.requestAnimationFrame(updateTopbarVisibility);
    }, { passive: true });
  }

  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  let halloweenCanvas = null;
  let halloweenFrame = 0;
  let halloweenParticles = [];
  let halloweenContext = null;
  let halloweenResize = null;
  let halloweenVisibility = null;

  function startHalloweenAtmosphere() {
    if (halloweenCanvas || !document.body.matches(".home-page, .portfolio-page, .booking-page, .admin-module-page, .admin-agenda-page")) return;
    halloweenCanvas = document.createElement("canvas");
    halloweenCanvas.className = "halloween-atmosphere";
    halloweenCanvas.setAttribute("aria-hidden", "true");
    document.body.prepend(halloweenCanvas);
    halloweenContext = halloweenCanvas.getContext("2d", { alpha: true });
    if (!halloweenContext) {
      halloweenCanvas.remove();
      halloweenCanvas = null;
      return;
    }

    let width = 0;
    let height = 0;
    let pixelRatio = 1;
    const palette = ["255,107,0", "255,145,48", "244,166,83", "188,112,92", "111,75,126", "255,193,118"];
    const makeParticle = initial => ({
      x: Math.random() * width,
      y: initial ? Math.random() * height : height + Math.random() * 90,
      size: 1 + Math.random() * 1.7,
      speed: .2 + Math.random() * .46,
      drift: (Math.random() - .5) * .16,
      phase: Math.random() * Math.PI * 2,
      opacity: .28 + Math.random() * .56,
      color: palette[Math.floor(Math.random() * palette.length)],
    });

    function resize() {
      pixelRatio = Math.min(window.devicePixelRatio || 1, 1.5);
      width = window.innerWidth;
      height = window.innerHeight;
      halloweenCanvas.width = Math.round(width * pixelRatio);
      halloweenCanvas.height = Math.round(height * pixelRatio);
      halloweenCanvas.style.width = `${width}px`;
      halloweenCanvas.style.height = `${height}px`;
      halloweenContext.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);
      const particleCount = Math.min(900, Math.max(320, Math.round(width * height / 2400)));
      halloweenParticles = Array.from({ length: particleCount }, () => makeParticle(true));
    }

    function animate(time) {
      if (document.hidden || !halloweenContext) {
        halloweenFrame = 0;
        return;
      }
      halloweenContext.clearRect(0, 0, width, height);
      for (const particle of halloweenParticles) {
        particle.phase += .012;
        particle.x += particle.drift + Math.sin(particle.phase) * .16;
        particle.y -= particle.speed;
        if (particle.y < -4) Object.assign(particle, makeParticle(false));
        const flicker = .66 + (Math.sin(time * .0014 + particle.phase) + 1) * .17;
        halloweenContext.fillStyle = `rgba(${particle.color},${particle.opacity * flicker})`;
        halloweenContext.beginPath();
        halloweenContext.arc(particle.x, particle.y, particle.size, 0, Math.PI * 2);
        halloweenContext.fill();
      }
      halloweenFrame = window.requestAnimationFrame(animate);
    }

    halloweenResize = resize;
    halloweenVisibility = () => {
      if (document.hidden && halloweenFrame) {
        window.cancelAnimationFrame(halloweenFrame);
        halloweenFrame = 0;
      } else if (!document.hidden && !halloweenFrame) {
        halloweenFrame = window.requestAnimationFrame(animate);
      }
    };
    window.addEventListener("resize", halloweenResize, { passive: true });
    document.addEventListener("visibilitychange", halloweenVisibility);
    resize();
    halloweenFrame = window.requestAnimationFrame(animate);
  }

  function stopHalloweenAtmosphere() {
    if (halloweenFrame) window.cancelAnimationFrame(halloweenFrame);
    window.removeEventListener("resize", halloweenResize);
    document.removeEventListener("visibilitychange", halloweenVisibility);
    halloweenCanvas?.remove();
    halloweenCanvas = null;
    halloweenContext = null;
    halloweenParticles = [];
    halloweenFrame = 0;
  }

  function syncHalloweenTheme() {
    const enabled = root.dataset.season === "halloween";
    root.classList.toggle("theme-halloween", enabled);
    if (enabled && !reducedMotion.matches) startHalloweenAtmosphere();
    else stopHalloweenAtmosphere();
  }

  async function syncSiteSeason() {
    try {
      const response = await fetch("/api/v1/site-season", { cache: "no-store" });
      if (!response.ok) return;
      const payload = await response.json();
      if (!Object.hasOwn(seasonLabels, payload.season) || root.dataset.season === payload.season) return;
      root.dataset.season = payload.season;
      syncHalloweenTheme();
      renderSeasonIndicator();
    } catch {}
  }

  renderSeasonIndicator();
  applyTheme(root.dataset.theme === "light" ? "light" : "dark");
  syncHalloweenTheme();
  new MutationObserver(syncHalloweenTheme).observe(root, { attributes: true, attributeFilter: ["data-season"] });
  reducedMotion.addEventListener?.("change", syncHalloweenTheme);
  const seasonAwarePages = [
    "home-page", "portfolio-page", "booking-page", "account-page",
    "admin-module-page", "admin-entry-page", "admin-agenda-page",
  ];
  if (seasonAwarePages.some(page => document.body.classList.contains(page))) {
    if (!document.body.classList.contains("admin-module-page")) syncSiteSeason();
    window.setInterval(() => { if (!document.hidden) syncSiteSeason(); }, 60000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) syncSiteSeason(); });
  }
  document.addEventListener("click", event => {
    const button = event.target.closest("[data-theme-toggle]");
    if (button) applyTheme(root.dataset.theme === "light" ? "dark" : "light");
  });
  document.querySelectorAll("[data-social-dock]").forEach(dock => {
    const trigger = dock.querySelector("[data-social-toggle]");
    if (!trigger) return;
    dock.addEventListener("pointerenter", () => trigger.setAttribute("aria-expanded", "true"));
    dock.addEventListener("pointerleave", () => {
      if (!dock.classList.contains("is-open")) trigger.setAttribute("aria-expanded", "false");
    });
    dock.addEventListener("focusin", () => trigger.setAttribute("aria-expanded", "true"));
    dock.addEventListener("focusout", event => {
      if (!dock.contains(event.relatedTarget) && !dock.classList.contains("is-open")) {
        trigger.setAttribute("aria-expanded", "false");
      }
    });
  });
  document.addEventListener("click", event => {
    const trigger = event.target.closest("[data-social-toggle]");
    if (trigger) {
      const dock = trigger.closest("[data-social-dock]");
      const isOpen = dock.classList.toggle("is-open");
      trigger.setAttribute("aria-expanded", String(isOpen));
      return;
    }
    document.querySelectorAll("[data-social-dock].is-open").forEach(dock => {
      dock.classList.remove("is-open");
      dock.querySelector("[data-social-toggle]")?.setAttribute("aria-expanded", "false");
    });
  });
  document.addEventListener("keydown", event => {
    if (event.key !== "Escape") return;
    document.querySelectorAll("[data-social-dock].is-open").forEach(dock => {
      dock.classList.remove("is-open");
      const trigger = dock.querySelector("[data-social-toggle]");
      trigger?.setAttribute("aria-expanded", "false");
      trigger?.focus();
    });
  });
})();