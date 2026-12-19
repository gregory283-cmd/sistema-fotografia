(() => {
  const preview = document.getElementById("admin-instagram-preview");
  if (!preview) return;
  document.body.append(preview);

  const image = document.getElementById("admin-instagram-preview-image");
  const video = document.getElementById("admin-instagram-preview-video");
  const counter = document.getElementById("admin-instagram-preview-counter");
  const previous = document.getElementById("admin-instagram-preview-prev");
  const next = document.getElementById("admin-instagram-preview-next");
  const title = document.getElementById("admin-instagram-preview-title");
  const date = document.getElementById("admin-instagram-preview-date");
  const stage = document.querySelector(".admin-instagram-preview-stage");
  const loading = document.getElementById("admin-instagram-preview-loading");
  let mediaItems = [];
  let mediaIndex = 0;
  let returnFocus = null;
  let previousOverflow = "";
  let loadId = 0;
  let activeHeroMediaId = "";
  let heroPickerPreviousOverflow = "";
  let heroPickerReturnFocus = null;
  const heroPicker = document.getElementById("admin-hero-picker");
  const heroMediaSelect = document.querySelector("[data-hero-media-select]");
  const heroMediaIndex = document.querySelector("[data-hero-media-index]");

  function fitPreviewMedia() {
    const bounds = stage.getBoundingClientRect();
    if (!bounds.width || !bounds.height) return;
    for (const media of [image, video]) {
      media.style.maxWidth = `${bounds.width}px`;
      media.style.maxHeight = `${bounds.height}px`;
    }
  }

  function renderMedia() {
    const media = mediaItems[mediaIndex];
    if (!media) return;

    const activeLoadId = ++loadId;
    stage.classList.add("is-loading");
    stage.classList.remove("is-media-error");
    loading.hidden = false;
    image.hidden = true;
    video.hidden = true;
    image.removeAttribute("src");
    video.pause();
    video.removeAttribute("src");
    video.removeAttribute("poster");
    video.load();
    fitPreviewMedia();
    const loaded = () => {
      if (activeLoadId !== loadId) return;
      fitPreviewMedia();
      stage.classList.remove("is-loading", "is-media-error");
      loading.hidden = true;
    };
    const failed = () => {
      if (activeLoadId !== loadId) return;
      stage.classList.remove("is-loading");
      stage.classList.add("is-media-error");
      loading.hidden = false;
      loading.querySelector("b").textContent = "No se pudo cargar este medio";
    };
    if (media.type === "VIDEO") {
      video.hidden = false;
      video.onloadeddata = loaded;
      video.onerror = failed;
      video.poster = media.thumbnail_url || "";
      video.src = media.url;
      video.load();
    } else {
      image.hidden = false;
      image.onload = loaded;
      image.onerror = failed;
      image.src = media.url;
      image.alt = title.textContent;
      if (image.complete && image.naturalWidth > 0) loaded();
    }

    const hasMultiple = mediaItems.length > 1;
    previous.hidden = !hasMultiple;
    next.hidden = !hasMultiple;
    preview.querySelector(".admin-instagram-preview-viewer").classList.toggle("is-single-media", !hasMultiple);
    counter.hidden = !hasMultiple;
    counter.textContent = `${mediaIndex + 1} / ${mediaItems.length}`;
  }

  function moveMedia(offset) {
    if (mediaItems.length < 2) return;
    mediaIndex = (mediaIndex + offset + mediaItems.length) % mediaItems.length;
    renderMedia();
  }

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

  enableSwipeNavigation(stage, moveMedia);

  function closePreview() {
    loadId += 1;
    preview.hidden = true;
    stage.classList.remove("is-loading", "is-media-error");
    loading.hidden = true;
    video.pause();
    video.removeAttribute("src");
    video.load();
    document.body.style.overflow = previousOverflow;
    returnFocus?.focus();
  }

  document.querySelectorAll("[data-preview-instagram]").forEach(button => {
    button.addEventListener("click", () => {
      const data = document.getElementById(button.dataset.mediaJson);
      try {
        mediaItems = JSON.parse(data?.textContent || "[]");
      } catch {
        mediaItems = [];
      }
      if (!mediaItems.length) {
        const thumbnail = button.querySelector("img");
        if (thumbnail) mediaItems = [{ type: "IMAGE", url: thumbnail.src }];
      }
      if (!mediaItems.length) return;

      mediaIndex = 0;
      returnFocus = button;
      activeHeroMediaId = button.dataset.heroMediaId || "";
      previousOverflow = document.body.style.overflow;
      document.body.style.overflow = "hidden";
      title.textContent = button.dataset.title || "Publicación de Instagram";
      date.textContent = button.dataset.published || "";
      preview.hidden = false;
      renderMedia();
      document.getElementById("admin-instagram-preview-close").focus();
    });
  });

  document.querySelectorAll("[data-delete-category]").forEach(button => {
    button.addEventListener("click", event => {
      const categoryName = button.dataset.categoryName || "esta categoría";
      if (!window.confirm(`¿Eliminar ${categoryName}? Sus publicaciones pasarán a Sin asignar.`)) {
        event.preventDefault();
      }
    });
  });

  document.getElementById("admin-add-category")?.addEventListener("click", () => {
    const newCategoryName = document.querySelector(".admin-category-row:last-child input[name$='-name']");
    newCategoryName?.focus();
    newCategoryName?.scrollIntoView({ behavior: "smooth", block: "center" });
  });

  function updateHeroMediaOptions() {
    if (!heroMediaSelect || !heroMediaIndex) return;
    const option = heroMediaSelect.selectedOptions[0];
    let mediaTypes = [];
    try {
      mediaTypes = JSON.parse(option?.dataset.mediaTypes || heroMediaSelect.dataset.mediaTypes || "[]");
    } catch {
      mediaTypes = [];
    }
    const previousValue = heroMediaIndex.value;
    heroMediaIndex.replaceChildren();
    if (!mediaTypes.length) {
      heroMediaIndex.add(new Option("Selecciona una publicación primero", "0"));
      heroMediaIndex.disabled = true;
      return;
    }
    mediaTypes.forEach((type, index) => {
      heroMediaIndex.add(new Option(`Medio ${index + 1} · ${type === "VIDEO" ? "Video" : "Foto"}`, String(index)));
    });
    heroMediaIndex.disabled = false;
    heroMediaIndex.value = mediaTypes[Number(previousValue)] ? previousValue : "0";
  }
  heroMediaSelect?.addEventListener("change", updateHeroMediaOptions);
  updateHeroMediaOptions();

  previous.addEventListener("click", () => moveMedia(-1));
  next.addEventListener("click", () => moveMedia(1));
  document.querySelector("[data-open-hero-picker]")?.addEventListener("click", event => {
    if (!heroPicker) return;
    heroPickerReturnFocus = event.currentTarget;
    heroPickerPreviousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    heroPicker.hidden = false;
    heroPicker.querySelector("[data-close-hero-picker]")?.focus();
  });
  const closeHeroPicker = () => {
    if (!heroPicker) return;
    heroPicker.hidden = true;
    document.body.style.overflow = heroPickerPreviousOverflow;
    heroPickerReturnFocus?.focus();
  };
  document.querySelector("[data-close-hero-picker]")?.addEventListener("click", closeHeroPicker);
  if (heroPicker && !heroPicker.hidden) {
    heroPickerPreviousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    heroPicker.querySelector("[data-close-hero-picker]")?.focus();
  }
  heroPicker?.addEventListener("click", event => {
    if (event.target === heroPicker) closeHeroPicker();
  });
  document.getElementById("admin-instagram-preview-close").addEventListener("click", closePreview);
  document.getElementById("admin-instagram-preview-select-hero")?.addEventListener("click", () => {
    const media = mediaItems[mediaIndex];
    if (!media || !activeHeroMediaId || !heroMediaSelect || !heroMediaIndex) return;
    let option = [...heroMediaSelect.options].find(item => item.value === activeHeroMediaId);
    if (!option) {
      const label = title.textContent.slice(0, 65) || "Publicación de Instagram";
      option = new Option(`${label} · ${date.textContent}`, activeHeroMediaId);
      heroMediaSelect.add(option);
    }
    option.dataset.mediaTypes = JSON.stringify(mediaItems.map(item => item.type || "IMAGE"));
    heroMediaSelect.dataset.mediaTypes = option.dataset.mediaTypes;
    heroMediaSelect.value = activeHeroMediaId;
    heroMediaSelect.dispatchEvent(new Event("change", { bubbles: true }));
    heroMediaIndex.value = String(mediaIndex);
    const videoSequence = document.querySelector("[name='settings-hero_video_sequence']");
    if (videoSequence) videoSequence.checked = false;
    const heroPreview = document.querySelector("[data-admin-hero-preview]");
    const previewStatus = document.querySelector("[data-hero-selection-status]");
    if (heroPreview?.tagName === "VIDEO") {
      heroPreview.pause();
      heroPreview.poster = media.thumbnail_url || "";
      heroPreview.src = media.url;
      heroPreview.load();
    } else if (media.type === "VIDEO" && heroPreview) {
      const selectedVideo = document.createElement("video");
      selectedVideo.className = "admin-hero-preview";
      selectedVideo.dataset.adminHeroPreview = "";
      selectedVideo.controls = true;
      selectedVideo.muted = true;
      selectedVideo.playsInline = true;
      selectedVideo.preload = "metadata";
      selectedVideo.poster = media.thumbnail_url || "";
      selectedVideo.src = media.url;
      heroPreview.replaceWith(selectedVideo);
    } else if (heroPreview) {
      const selectedImage = document.createElement("img");
      selectedImage.className = "admin-hero-preview";
      selectedImage.dataset.adminHeroPreview = "";
      selectedImage.src = media.url;
      selectedImage.alt = title.textContent;
      selectedImage.loading = "lazy";
      heroPreview.replaceWith(selectedImage);
    }
    if (previewStatus) previewStatus.textContent = `Medio ${mediaIndex + 1} seleccionado`;
    closePreview();
    closeHeroPicker();
  });
  window.addEventListener("resize", fitPreviewMedia);
  preview.addEventListener("click", event => {
    if (event.target === preview) closePreview();
  });
  document.addEventListener("keydown", event => {
    if (!preview.hidden) {
      if (event.key === "Escape") closePreview();
      if (event.key === "ArrowLeft") moveMedia(-1);
      if (event.key === "ArrowRight") moveMedia(1);
      return;
    }
    if (heroPicker && !heroPicker.hidden && event.key === "Escape") closeHeroPicker();
  });
})();