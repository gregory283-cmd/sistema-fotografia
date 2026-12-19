(() => {
  const heroBackgroundVideo = document.getElementById("hero-background-video");
  const heroSequenceData = document.getElementById("hero-video-sequence");
  if (heroBackgroundVideo && heroSequenceData) {
    try {
      const heroSequence = JSON.parse(heroSequenceData.textContent || "[]");
      let activeHeroVideo = 0;
      let activeRequest = 0;
      let failedVideos = 0;
      let loadTimer = null;

      function playVideo(index, failedCount = 0) {
        if (!heroSequence.length) return;
        window.clearTimeout(loadTimer);
        activeHeroVideo = index % heroSequence.length;
        failedVideos = failedCount;
        const requestId = ++activeRequest;
        const currentVideo = heroSequence[activeHeroVideo];
        const skipVideo = () => {
          if (requestId !== activeRequest) return;
          window.clearTimeout(loadTimer);
          if (failedVideos + 1 >= heroSequence.length) {
            heroBackgroundVideo.pause();
            heroBackgroundVideo.removeAttribute("poster");
            heroBackgroundVideo.removeAttribute("src");
            heroBackgroundVideo.querySelector("source")?.removeAttribute("src");
            heroBackgroundVideo.load();
            return;
          }
          playVideo(activeHeroVideo + 1, failedVideos + 1);
        };
        const resumeWhenVisible = () => {
          if (requestId !== activeRequest) return;
          if (document.hidden) {
            document.addEventListener("visibilitychange", resumeWhenVisible, { once: true });
            return;
          }
          loadTimer = window.setTimeout(() => {
            if (!document.hidden) skipVideo();
          }, 12000);
          heroBackgroundVideo.play().catch(error => {
            if (document.hidden || error.name === "AbortError" || error.name === "NotAllowedError") {
              window.clearTimeout(loadTimer);
              document.addEventListener("visibilitychange", resumeWhenVisible, { once: true });
              return;
            }
            skipVideo();
          });
        };

        heroBackgroundVideo.addEventListener("error", skipVideo, { once: true });
        heroBackgroundVideo.addEventListener("playing", () => window.clearTimeout(loadTimer), { once: true });
        heroBackgroundVideo.poster = currentVideo.poster_url || "";
        heroBackgroundVideo.removeAttribute("autoplay");
        heroBackgroundVideo.src = currentVideo.url;
        heroBackgroundVideo.load();
        resumeWhenVisible();
      }

      heroBackgroundVideo.loop = false;
      heroBackgroundVideo.addEventListener("ended", () => playVideo(activeHeroVideo + 1));
      playVideo(0);
    } catch {
      heroBackgroundVideo.loop = true;
      heroBackgroundVideo.play().catch(() => {});
    }
  } else if (heroBackgroundVideo) {
    heroBackgroundVideo.play().catch(() => {});
  }

  const portfolioItems = [...document.querySelectorAll(".portfolio-item")];
  document.querySelectorAll(".portfolio-filters button").forEach(button => {
    const filter = button.dataset.filter;
    if (filter !== "all" && !portfolioItems.some(item => item.dataset.category === filter)) {
      button.hidden = true;
      return;
    }
    button.addEventListener("click", () => {
      document.querySelectorAll(".portfolio-filters button").forEach(item => item.classList.remove("active"));
      button.classList.add("active");
      portfolioItems.forEach(item => {
        item.style.display = filter === "all" || item.dataset.category === filter ? "block" : "none";
      });
    });
  });

  const portfolioGrid = document.getElementById("portfolio-grid");
  const seasonArtwork = document.querySelectorAll(".lightbox-season-art [data-season-art]");
  function syncSeasonArtwork() {
    const activeSeason = document.documentElement.dataset.season || "classic";
    seasonArtwork.forEach(artwork => {
      artwork.hidden = artwork.dataset.seasonArt !== activeSeason;
    });
  }
  syncSeasonArtwork();
  new MutationObserver(syncSeasonArtwork).observe(document.documentElement, {
    attributes: true,
    attributeFilter: ["data-season"]
  });
  portfolioGrid?.addEventListener("error", event => {
    if (!(event.target instanceof HTMLImageElement)) return;
    event.target.closest(".portfolio-item")?.classList.add("is-image-unavailable");
  }, true);

  const lightbox = document.getElementById("lightbox");
  const lightboxImage = document.getElementById("lightbox-image");
  const lightboxVideo = document.getElementById("lightbox-video");
  const lightboxVideoPoster = document.getElementById("lightbox-video-poster");
  const lightboxVideoPlay = document.getElementById("lightbox-video-play");
  const lightboxCounter = document.getElementById("lightbox-counter");
  const lightboxFrame = document.querySelector(".lightbox-media-frame");
  const lightboxLoading = document.getElementById("lightbox-loading");
  const lightboxLoadingLabel = document.getElementById("lightbox-loading-label");
  let activeMediaItems = [];
  let activeMediaIndex = 0;
  let lightboxReturnFocus = null;
  let lightboxLoadId = 0;

  function enableSwipeNavigation(surface, navigate) {
    if (!surface) return;
    surface.style.touchAction = "pan-y";
    let start = null;
    surface.addEventListener("pointerdown", event => {
      const target = event.target instanceof Element ? event.target : null;
      if (event.pointerType !== "touch" || target?.closest("button, a, video, input")) {
        start = null;
        return;
      }
      start = { x: event.clientX, y: event.clientY, pointerId: event.pointerId };
    }, { passive: true });
    surface.addEventListener("pointerup", event => {
      if (!start || event.pointerId !== start.pointerId) return;
      const deltaX = event.clientX - start.x;
      const deltaY = event.clientY - start.y;
      start = null;
      if (Math.abs(deltaX) < 48 || Math.abs(deltaY) > 80 || Math.abs(deltaX) < Math.abs(deltaY) * 1.25) return;
      event.preventDefault();
      navigate(deltaX < 0 ? 1 : -1);
    });
    surface.addEventListener("pointercancel", () => { start = null; });
  }

  function renderLightboxMedia() {
    const media = activeMediaItems[activeMediaIndex];
    if (!media) return;
    const loadId = ++lightboxLoadId;
    lightboxFrame.classList.add("is-loading");
    lightboxFrame.classList.remove("is-media-error");
    lightboxLoading.hidden = false;
    lightboxLoadingLabel.textContent = "Cargando medio…";
    lightboxImage.hidden = true;
    lightboxVideo.hidden = true;
    lightboxVideoPoster.hidden = true;
    lightboxVideoPoster.removeAttribute("src");
    lightboxVideoPlay.hidden = true;
    lightboxImage.removeAttribute("src");
    lightboxVideo.pause();
    lightboxVideo.removeAttribute("src");
    lightboxVideo.removeAttribute("poster");
    lightboxVideo.load();
    const mediaLoaded = () => {
      if (loadId !== lightboxLoadId) return;
      lightboxFrame.classList.remove("is-loading", "is-media-error");
      lightboxLoading.hidden = true;
    };
    const mediaFailed = () => {
      if (loadId !== lightboxLoadId) return;
      lightboxFrame.classList.remove("is-loading");
      lightboxFrame.classList.add("is-media-error");
      lightboxLoading.hidden = false;
      lightboxLoadingLabel.textContent = "No se pudo cargar este medio";
    };
    if (media.type === "VIDEO") {
      lightboxVideo.hidden = false;
      lightboxVideo.controls = false;
      lightboxVideo.onloadeddata = mediaLoaded;
      lightboxVideo.onerror = mediaFailed;
      lightboxVideo.onplaying = () => {
        lightboxVideoPoster.hidden = true;
        lightboxVideoPlay.hidden = true;
        lightboxVideo.controls = true;
        mediaLoaded();
      };
      lightboxVideo.poster = media.thumbnail_url || "";
      if (media.thumbnail_url) {
        lightboxVideoPoster.src = media.thumbnail_url;
        lightboxVideoPoster.hidden = false;
      }
      lightboxVideo.src = media.url;
      lightboxVideoPlay.hidden = false;
      lightboxLoading.hidden = true;
    } else {
      lightboxImage.hidden = false;
      lightboxImage.onload = mediaLoaded;
      lightboxImage.onerror = mediaFailed;
      lightboxImage.src = media.url;
      lightboxImage.alt = document.getElementById("lightbox-title").textContent;
      if (lightboxImage.complete && lightboxImage.naturalWidth > 0) mediaLoaded();
    }
    const hasMultiple = activeMediaItems.length > 1;
    document.getElementById("lightbox-prev").hidden = !hasMultiple;
    document.getElementById("lightbox-next").hidden = !hasMultiple;
    lightbox.querySelector(".lightbox-viewer").classList.toggle("is-single-media", !hasMultiple);
    lightboxCounter.hidden = !hasMultiple;
    lightboxCounter.textContent = `${activeMediaIndex + 1} / ${activeMediaItems.length}`;
  }

  function moveLightboxMedia(offset) {
    if (activeMediaItems.length < 2) return;
    activeMediaIndex = (activeMediaIndex + offset + activeMediaItems.length) % activeMediaItems.length;
    setDescriptionOpen(false);
    renderLightboxMedia();
  }

  if (lightboxFrame && !lightboxFrame.dataset.swipeNavigationBound) {
    enableSwipeNavigation(lightboxFrame, moveLightboxMedia);
    lightboxFrame.dataset.swipeNavigationBound = "true";
  }

  const descriptionToggle = document.getElementById("lightbox-description-toggle");
  const descriptionBody = document.getElementById("lightbox-description-body");
  function setDescriptionOpen(open) {
    const isMobile = window.matchMedia("(max-width: 760px)").matches;
    lightbox.classList.toggle("description-open", isMobile && open);
    descriptionToggle?.setAttribute("aria-expanded", String(open));
    descriptionBody?.setAttribute("aria-hidden", String(isMobile && !open));
    const label = descriptionToggle?.querySelector("[data-description-toggle-label]");
    if (label) label.textContent = open ? "Ocultar descripción" : "Leer descripción";
    descriptionToggle?.querySelector("i")?.setAttribute("data-lucide", open ? "chevron-down" : "chevron-up");
    window.lucide?.createIcons();
  }

  let descriptionTouchStart = null;
  let suppressDescriptionClick = false;
  descriptionToggle?.addEventListener("pointerdown", event => {
    descriptionTouchStart = event.pointerType === "touch" ? event.clientY : null;
  });
  descriptionToggle?.addEventListener("pointerup", event => {
    if (descriptionTouchStart === null) return;
    const delta = descriptionTouchStart - event.clientY;
    descriptionTouchStart = null;
    if (Math.abs(delta) < 36) return;
    event.preventDefault();
    setDescriptionOpen(delta > 0);
    suppressDescriptionClick = true;
    window.setTimeout(() => { suppressDescriptionClick = false; }, 0);
  });
  descriptionToggle?.addEventListener("pointercancel", () => { descriptionTouchStart = null; });
  descriptionToggle?.addEventListener("click", () => {
    if (suppressDescriptionClick) return;
    setDescriptionOpen(!lightbox.classList.contains("description-open"));
  });

  function closeLightbox() {
    lightboxLoadId += 1;
    setDescriptionOpen(false);
    lightbox.classList.add("hidden");
    lightboxFrame.classList.remove("is-loading", "is-media-error");
    lightboxLoading.hidden = true;
    lightboxVideo.pause();
    lightboxVideo.removeAttribute("src");
    lightboxVideo.load();
    document.body.style.overflow = "";
    lightboxReturnFocus?.focus();
  }

  portfolioGrid?.addEventListener("click", event => {
    const item = event.target instanceof Element ? event.target.closest(".portfolio-item") : null;
    if (!item) return;
    const mediaElement = document.getElementById(item.dataset.mediaJson);
    try {
      activeMediaItems = JSON.parse(mediaElement?.textContent || "[]");
    } catch {
      activeMediaItems = [];
    }
    if (!activeMediaItems.length) {
      const image = item.querySelector("img");
      activeMediaItems = image ? [{ type: "IMAGE", url: image.src, thumbnail_url: image.src }] : [];
    }
    if (!activeMediaItems.length) return;
    activeMediaIndex = 0;
    lightboxReturnFocus = item;
    setDescriptionOpen(false);
    document.getElementById("lightbox-title").textContent = item.dataset.title;
    document.getElementById("lightbox-exif").textContent = item.dataset.exif;
    renderLightboxMedia();
    lightbox.classList.remove("hidden");
    document.getElementById("close-lightbox").focus();
  });
  document.getElementById("lightbox-prev").addEventListener("click", () => moveLightboxMedia(-1));
  document.getElementById("lightbox-next").addEventListener("click", () => moveLightboxMedia(1));
  lightboxVideoPlay.addEventListener("click", async () => {
    lightboxVideoPlay.hidden = true;
    lightboxVideo.controls = true;
    lightboxLoadingLabel.textContent = "Cargando video…";
    lightboxLoading.hidden = false;
    try {
      await lightboxVideo.play();
    } catch {
      lightboxVideo.controls = false;
      lightboxVideoPlay.hidden = false;
      lightboxLoading.hidden = true;
    }
  });
  document.getElementById("close-lightbox").addEventListener("click", closeLightbox);
  lightboxFrame.addEventListener("contextmenu", event => event.preventDefault());
  lightbox.addEventListener("click", event => { if (event.target === lightbox) closeLightbox(); });
  document.addEventListener("keydown", event => {
    if (!lightbox.classList.contains("hidden")) {
      if (event.key === "Escape") {
        if (lightbox.classList.contains("description-open")) setDescriptionOpen(false);
        else closeLightbox();
      }
      if (event.key === "ArrowLeft") moveLightboxMedia(-1);
      if (event.key === "ArrowRight") moveLightboxMedia(1);
      return;
    }
    const editingField = event.target instanceof HTMLElement && event.target.closest("input, textarea, select, [contenteditable='true']");
    if (!event.altKey || event.key.toLowerCase() !== "e" || event.repeat || editingField) return;
    event.preventDefault();
    const adminEntry = document.querySelector(".admin-mobile-entry-floating");
    if (adminEntry) adminEntry.click();
    else window.location.assign("/gestion/");
  });
})();