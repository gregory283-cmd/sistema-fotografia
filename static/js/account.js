(() => {
  const emailForm = document.getElementById("client-login-email-form");
  const registerForm = document.getElementById("client-register-form");
  const codeForm = document.getElementById("client-login-code-form");
  const authOptions = document.getElementById("client-auth-options");
  const googleSigninSection = document.getElementById("client-google-signin-section");
  const loginModeButton = document.getElementById("client-login-mode");
  const registerModeButton = document.getElementById("client-register-mode");
  const registerNote = document.getElementById("client-register-note");
  const changeEmailButton = document.getElementById("client-login-change-email");
  const logoutForm = document.getElementById("client-logout-form");
  const preferencesForm = document.getElementById("client-notification-preferences-form");
  const phoneSetupForm = document.getElementById("client-phone-setup-form");
  const clientSectionButtons = document.querySelectorAll("[data-client-section]");
  const clientSidebarButtons = document.querySelectorAll(".client-sidebar [data-client-section]");
  const message = document.getElementById("client-login-message");
  const appointmentList = document.getElementById("client-appointment-list");
  const dashboardMessage = document.getElementById("client-dashboard-message");
  const galleryList = document.getElementById("client-gallery-list");
  const albumsMessage = document.getElementById("client-albums-message");
  const albumBrowser = document.getElementById("client-album-browser");
  const albumDetail = document.getElementById("client-album-detail");
  const albumDetailHeader = document.getElementById("client-album-detail-header");
  const albumDetailPhotos = document.getElementById("client-album-detail-photos");
  const photoPreview = document.getElementById("client-photo-preview");
  const demoDeleteTrigger = document.getElementById("client-demo-delete-open");
  const demoDeleteDialog = document.getElementById("client-demo-delete-dialog");
  const demoDeleteConfirm = document.getElementById("client-demo-delete-confirm");
  const demoDeleteCancel = document.getElementById("client-demo-delete-cancel");
  let loginEmail = "";
  let registrationName = "";
  let isRegistration = false;
  let clientAlbums = [];
  let photoPreviewTrigger = null;
  let activePhotoGalleryId = null;
  let activePhotoIndex = 0;

  function setClientAuthMode(mode) {
    isRegistration = mode === "register";
    if (!emailForm || !registerForm) return;
    emailForm.hidden = isRegistration;
    registerForm.hidden = !isRegistration;
    if (googleSigninSection) googleSigninSection.hidden = isRegistration;
    if (registerNote) registerNote.hidden = !isRegistration;
    loginModeButton?.setAttribute("aria-pressed", String(!isRegistration));
    registerModeButton?.setAttribute("aria-pressed", String(isRegistration));
    message.textContent = "";
    message.classList.remove("is-error");
  }

  function showClientSection(sectionName) {
    for (const button of clientSidebarButtons) {
      button.classList.toggle("active", button.dataset.clientSection === sectionName);
    }
    for (const section of document.querySelectorAll(".client-account-section")) {
      section.hidden = section.id !== `client-${sectionName}-section`;
    }
  }

  clientSectionButtons.forEach(button => {
    button.addEventListener("click", () => showClientSection(button.dataset.clientSection));
  });

  function showSectionFromHash() {
    const section = document.getElementById(window.location.hash.slice(1));
    if (!section?.classList.contains("client-account-section")) return;
    showClientSection(section.id.replace(/^client-/, "").replace(/-section$/, ""));
  }

  showSectionFromHash();
  window.addEventListener("hashchange", showSectionFromHash);

  document.querySelectorAll("[data-profile-avatar] [data-avatar-image]").forEach(image => {
    const useInitials = () => {
      image.hidden = true;
      image.closest("[data-profile-avatar]")?.classList.add("is-fallback");
    };
    image.addEventListener("error", useInitials, { once: true });
    if (image.complete && !image.naturalWidth) useInitials();
  });

  function csrfToken(form) {
    return form?.querySelector('[name="csrfmiddlewaretoken"]')?.value || "";
  }

  async function postJson(url, payload, form, action) {
    const response = await fetch(window.apiUrl(url), {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": csrfToken(form)
      },
      body: JSON.stringify(payload)
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || `No se pudo ${action}.`);
    return result;
  }

  function formatDate(date, time) {
    const parsedDate = new Date(`${date}T${time || "00:00"}:00`);
    if (Number.isNaN(parsedDate.getTime())) return `${date} ${time || ""}`.trim();
    return new Intl.DateTimeFormat("es-VE", {
      weekday: "long", day: "numeric", month: "long", year: "numeric", hour: time ? "2-digit" : undefined,
      minute: time ? "2-digit" : undefined
    }).format(parsedDate);
  }

  function formatUsd(amount) {
    return new Intl.NumberFormat("es-VE", { style: "currency", currency: "USD", maximumFractionDigits: 2 }).format(amount);
  }

  function addDetail(container, label, value) {
    const item = document.createElement("div");
    const term = document.createElement("span");
    const description = document.createElement("b");
    term.textContent = label;
    description.textContent = value;
    item.append(term, description);
    container.append(item);
  }

  function renderPayment(payment) {
    const row = document.createElement("div");
    row.className = "session-payment";
    row.dataset.status = payment.status;
    const status = document.createElement("span");
    status.className = "session-payment-state";
    status.textContent = payment.statusLabel;
    const detail = document.createElement("small");
    const amount = payment.reportedAmount
      ? new Intl.NumberFormat("es-VE", { style: "currency", currency: payment.currency || "VES" }).format(Number(payment.reportedAmount))
      : "Monto por confirmar";
    const expectedAmount = payment.expectedAmountVes
      ? new Intl.NumberFormat("es-VE", { style: "currency", currency: "VES" }).format(Number(payment.expectedAmountVes))
      : "";
    detail.textContent = [amount, expectedAmount ? `Abono esperado ${expectedAmount}` : "", payment.transactionRef ? `Ref. ${payment.transactionRef}` : ""]
      .filter(Boolean).join(" · ");
    row.append(status, detail);
    if (payment.reviewNote) {
      const note = document.createElement("small");
      note.textContent = payment.reviewNote;
      row.append(note);
    }
    return row;
  }

  function renderGallery(gallery, appointment) {
    const card = document.createElement("article");
    card.className = "client-album-card";
    card.dataset.galleryId = gallery.id;
    const front = document.createElement("button");
    front.type = "button";
    front.className = "client-album-front";
    front.dataset.openAlbum = gallery.id;
    front.setAttribute("aria-label", `Abrir álbum ${gallery.title || appointment.service}`);
    const cover = document.createElement("div");
    cover.className = "client-album-cover";
    if (gallery.photos.length) {
      const coverImage = document.createElement("img");
      coverImage.src = gallery.photos[0].thumbnailUrl || gallery.photos[0].url;
      coverImage.alt = `Portada del álbum ${appointment.service}`;
      coverImage.loading = "lazy";
      cover.append(coverImage);
    } else {
      const coverIcon = document.createElement("i");
      coverIcon.dataset.lucide = gallery.statusLabel === "Expirada" ? "archive" : "image-plus";
      cover.append(coverIcon);
    }
    const info = document.createElement("div");
    info.className = "client-album-info";
    const heading = document.createElement("div");
    heading.className = "client-album-heading";
    const title = document.createElement("div");
    const label = document.createElement("h4");
    label.textContent = gallery.title || appointment.service;
    const date = document.createElement("p");
    date.className = "client-album-date";
    date.textContent = formatDate(appointment.date);
    title.append(label, date);
    const state = document.createElement("span");
    state.className = `client-album-status${gallery.statusLabel === "Disponible" ? " is-available" : ""}`;
    state.textContent = gallery.statusLabel;
    heading.append(title, state);
    if (appointment.isDemo) {
      const demoBadge = document.createElement("span");
      demoBadge.className = "client-demo-badge";
      demoBadge.textContent = "Muestra";
      heading.append(demoBadge);
    }
    info.append(heading);
    const albumMeta = document.createElement("p");
    albumMeta.className = "client-album-meta";
    albumMeta.textContent = gallery.photos.length
      ? `${gallery.photos.length} ${gallery.photos.length === 1 ? "fotografía" : "fotografías"} · Originales en alta calidad`
      : gallery.statusLabel === "Expirada" ? "Álbum no disponible" : "Las fotografías aún no se han publicado";
    info.append(albumMeta);
    if (gallery.statusLabel === "Disponible") {
      const expiry = document.createElement("p");
      expiry.className = "client-album-expiry";
      const expiryIcon = document.createElement("i");
      expiryIcon.dataset.lucide = gallery.expiresAt ? "clock-3" : "infinity";
      expiry.append(expiryIcon, document.createTextNode(gallery.expiresAt
        ? ` Acceso hasta ${new Intl.DateTimeFormat("es-VE", { dateStyle: "medium" }).format(new Date(gallery.expiresAt))}`
        : " Acceso permanente"));
      info.append(expiry);
    }

    front.append(cover, info);
    const preview = document.createElement("div");
    preview.className = "client-album-preview";
    for (const [index, photo] of gallery.photos.slice(0, 3).entries()) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "client-album-preview-photo";
      button.dataset.clientPhoto = "true";
      button.dataset.galleryId = gallery.id;
      button.dataset.photoIndex = String(index);
      button.setAttribute("aria-label", `Vista previa ${index + 1} de ${gallery.title || appointment.service}`);
      const image = document.createElement("img");
      image.src = photo.thumbnailUrl || photo.url;
      image.alt = "";
      image.loading = "lazy";
      button.append(image);
      preview.append(button);
    }
    if (gallery.photos.length > 3) {
      const more = document.createElement("span");
      more.className = "client-album-preview-more";
      more.textContent = "…";
      more.setAttribute("aria-label", `${gallery.photos.length - 3} fotos más`);
      preview.append(more);
    }
    card.append(front, preview);
    return card;
  }

  function findClientAlbum(galleryId) {
    return clientAlbums.find(item => item.gallery.id === galleryId);
  }

  function openClientAlbum(galleryId) {
    const entry = findClientAlbum(galleryId);
    if (!entry || !albumBrowser || !albumDetail) return;
    const { gallery, appointment } = entry;
    albumDetailHeader.replaceChildren();
    albumDetailHeader.dataset.galleryId = gallery.id;
    const cover = document.createElement("div");
    cover.className = "client-album-detail-cover";
    if (gallery.photos.length) {
      const image = document.createElement("img");
      image.src = gallery.photos[0].thumbnailUrl || gallery.photos[0].url;
      image.alt = `Carátula del álbum ${gallery.title || appointment.service}`;
      cover.append(image);
    }
    const copy = document.createElement("div");
    copy.className = "client-album-detail-copy";
    const title = document.createElement("h2");
    title.id = "client-album-detail-title";
    title.textContent = gallery.title || appointment.service;
    const subtitle = document.createElement("p");
    subtitle.textContent = `${formatDate(appointment.date)} · ${gallery.photos.length} ${gallery.photos.length === 1 ? "fotografía" : "fotografías"}`;
    const access = document.createElement("span");
    access.className = "client-album-detail-access";
    access.textContent = gallery.expiresAt
      ? `Acceso hasta ${new Intl.DateTimeFormat("es-VE", { dateStyle: "medium" }).format(new Date(gallery.expiresAt))}`
      : "Acceso permanente";
    copy.append(title, subtitle, access);
    albumDetailHeader.append(cover, copy);

    albumDetailPhotos.replaceChildren();
    if (!gallery.photos.length) {
      const empty = document.createElement("p");
      empty.className = "client-dashboard-message";
      empty.textContent = "Este álbum todavía no tiene fotografías disponibles.";
      albumDetailPhotos.append(empty);
    }
    gallery.photos.forEach((photo, index) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "client-album-detail-photo";
      button.dataset.clientPhoto = "true";
      button.dataset.galleryId = gallery.id;
      button.dataset.photoIndex = String(index);
      button.setAttribute("aria-label", `Abrir fotografía ${index + 1}`);
      const image = document.createElement("img");
      image.src = photo.thumbnailUrl || photo.url;
      image.alt = `Fotografía ${index + 1} del álbum ${gallery.title || appointment.service}`;
      image.loading = "lazy";
      button.append(image);
      albumDetailPhotos.append(button);
    });
    albumBrowser.hidden = true;
    albumDetail.hidden = false;
    albumDetail.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function openClientPhoto(galleryId, photoIndex, trigger) {
    const entry = findClientAlbum(galleryId);
    const photo = entry?.gallery.photos[photoIndex];
    if (!photo || !photoPreview) return;
    photoPreviewTrigger = trigger;
    activePhotoGalleryId = galleryId;
    activePhotoIndex = Number(photoIndex);
    renderClientPhotoPreview();
    photoPreview.hidden = false;
    document.getElementById("client-photo-preview-close").focus();
  }

  function renderClientPhotoPreview() {
    const entry = findClientAlbum(activePhotoGalleryId);
    const photo = entry?.gallery.photos[activePhotoIndex];
    if (!entry || !photo) return;
    const title = entry.gallery.title || entry.appointment.service;
    document.getElementById("client-photo-preview-title").textContent = title;
    document.getElementById("client-photo-preview-count").textContent = `${activePhotoIndex + 1} de ${entry.gallery.photos.length}`;
    const image = document.getElementById("client-photo-preview-image");
    image.src = photo.url;
    image.alt = `Fotografía original ${activePhotoIndex + 1} de ${title}`;
    const download = document.getElementById("client-photo-preview-download");
    download.href = photo.downloadUrl || `${photo.url}?download=1`;
  }

  function moveClientPhoto(offset) {
    const entry = findClientAlbum(activePhotoGalleryId);
    const photos = entry?.gallery.photos || [];
    if (photos.length < 2) return;
    activePhotoIndex = (activePhotoIndex + offset + photos.length) % photos.length;
    renderClientPhotoPreview();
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

  enableSwipeNavigation(document.querySelector(".client-photo-preview-stage"), moveClientPhoto);

  function closeClientPhoto() {
    if (!photoPreview || photoPreview.hidden) return;
    photoPreview.hidden = true;
    document.getElementById("client-photo-preview-image").removeAttribute("src");
    activePhotoGalleryId = null;
    photoPreviewTrigger?.focus();
    photoPreviewTrigger = null;
  }

  galleryList?.addEventListener("click", event => {
    const photoButton = event.target.closest("[data-client-photo]");
    if (photoButton) {
      openClientPhoto(photoButton.dataset.galleryId, Number(photoButton.dataset.photoIndex), photoButton);
      return;
    }
    const openButton = event.target.closest("[data-open-album]");
    if (openButton) openClientAlbum(openButton.dataset.openAlbum);
  });

  albumDetailPhotos?.addEventListener("click", event => {
    const photoButton = event.target.closest("[data-client-photo]");
    if (photoButton) openClientPhoto(photoButton.dataset.galleryId, Number(photoButton.dataset.photoIndex), photoButton);
  });
  document.getElementById("client-album-back")?.addEventListener("click", () => {
    albumDetail.hidden = true;
    albumBrowser.hidden = false;
    galleryList.querySelector(`[data-open-album="${albumDetailHeader.dataset.galleryId}"]`)?.focus();
  });
  document.getElementById("client-photo-preview-close")?.addEventListener("click", closeClientPhoto);
  photoPreview?.addEventListener("click", event => {
    if (event.target === photoPreview) closeClientPhoto();
  });
  document.getElementById("client-photo-preview-print")?.addEventListener("click", () => {
    document.body.classList.add("printing-client-photo");
    window.addEventListener("afterprint", () => document.body.classList.remove("printing-client-photo"), { once: true });
    window.print();
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape") closeClientPhoto();
  });

  function renderAppointment(appointment) {
    const card = document.createElement("article");
    card.className = "session-card";
    const heading = document.createElement("header");
    heading.className = "session-heading";
    const dateMarker = document.createElement("div");
    dateMarker.className = "session-date-marker";
    const parsedDate = new Date(`${appointment.date}T12:00:00`);
    const day = document.createElement("b");
    day.textContent = new Intl.DateTimeFormat("es-VE", { day: "2-digit" }).format(parsedDate);
    const month = document.createElement("span");
    month.textContent = new Intl.DateTimeFormat("es-VE", { month: "short" }).format(parsedDate).replace(".", "").toUpperCase();
    dateMarker.append(day, month);
    const title = document.createElement("div");
    title.className = "session-heading-copy";
    const service = document.createElement("h4");
    const date = document.createElement("p");
    service.textContent = appointment.service;
    date.className = "session-date";
    date.textContent = formatDate(appointment.date, appointment.timeSlot);
    title.append(service, date);
    const status = document.createElement("span");
    status.className = "session-status";
    status.textContent = appointment.statusLabel;
    heading.append(dateMarker, title, status);
    if (appointment.isDemo) {
      const demoBadge = document.createElement("span");
      demoBadge.className = "client-demo-badge";
      demoBadge.textContent = "Datos de prueba";
      heading.append(demoBadge);
    }
    card.append(heading);

    const details = document.createElement("div");
    details.className = "session-details";
    addDetail(details, "Lugar", appointment.location);
    addDetail(details, "Duración", `${appointment.durationHours} horas`);
    addDetail(details, "Total", formatUsd(appointment.totalAmount));
    addDetail(details, "Abono", formatUsd(appointment.depositAmount));
    addDetail(details, "Saldo pendiente", formatUsd(appointment.balanceDue));
    card.append(details);

    if (appointment.payments.length) {
      const payments = document.createElement("section");
      payments.className = "session-payments";
      const title = document.createElement("h5");
      title.textContent = "Pagos";
      payments.append(title, ...appointment.payments.map(renderPayment));
      card.append(payments);
    }

    return card;
  }

  function renderOverviewAppointment(appointment) {
    const card = document.createElement("article");
    card.className = "client-upcoming-card";
    const date = document.createElement("div");
    date.className = "client-upcoming-date";
    const parsedDate = new Date(`${appointment.date}T12:00:00`);
    const day = document.createElement("b");
    day.textContent = new Intl.DateTimeFormat("es-VE", { day: "2-digit" }).format(parsedDate);
    const month = document.createElement("span");
    month.textContent = new Intl.DateTimeFormat("es-VE", { month: "short" }).format(parsedDate).replace(".", "");
    date.append(day, month);
    const details = document.createElement("div");
    details.className = "client-upcoming-details";
    const service = document.createElement("h5");
    service.textContent = appointment.service;
    const when = document.createElement("p");
    when.textContent = `${formatDate(appointment.date, appointment.timeSlot)} · ${appointment.location}`;
    details.append(service, when);
    const status = document.createElement("span");
    status.className = "session-status";
    status.textContent = appointment.statusLabel;
    card.append(date, details, status);
    return card;
  }

  function renderEmptyState(iconName, text, href, actionLabel) {
    const empty = document.createElement("article");
    empty.className = "client-empty-state";
    const icon = document.createElement("i");
    icon.dataset.lucide = iconName;
    icon.setAttribute("aria-hidden", "true");
    const copy = document.createElement("p");
    copy.textContent = text;
    const action = document.createElement("a");
    action.href = href;
    action.textContent = actionLabel;
    empty.append(icon, copy, action);
    return empty;
  }

  function renderOverviewAlbum(gallery, appointment) {
    const item = document.createElement("article");
    item.className = "client-overview-album";
    if (gallery.photos.length) {
      const cover = document.createElement("img");
      cover.src = gallery.photos[0].thumbnailUrl || gallery.photos[0].url;
      cover.alt = "";
      cover.loading = "lazy";
      item.append(cover);
    } else {
      const placeholder = document.createElement("span");
      placeholder.className = "client-overview-album-placeholder";
      const icon = document.createElement("i");
      icon.dataset.lucide = "image";
      icon.setAttribute("aria-hidden", "true");
      placeholder.append(icon);
      item.append(placeholder);
    }
    const detail = document.createElement("div");
    const title = document.createElement("b");
    title.textContent = gallery.title || appointment.service;
    const caption = document.createElement("span");
    caption.textContent = gallery.photos.length
      ? `${gallery.photos.length} ${gallery.photos.length === 1 ? "foto" : "fotos"}`
      : gallery.statusLabel;
    detail.append(title, caption);
    item.append(detail);
    return item;
  }

  async function loadClientDashboard() {
    if (!appointmentList || !dashboardMessage) return;
    try {
      const response = await fetch(window.apiUrl("/api/v1/client/dashboard"), { credentials: "same-origin" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "No se pudieron cargar tus sesiones.");
      if (data.notificationPreferences) {
        document.getElementById("client-email-notifications").checked = data.notificationPreferences.email;
        document.getElementById("client-whatsapp-notifications").checked = data.notificationPreferences.whatsapp;
      }
      const phoneInput = document.getElementById("client-settings-phone");
      if (phoneInput && data.client?.phone) phoneInput.value = data.client.phone;
      const appointments = data.appointments || [];
      const sessionTimestamp = appointment => new Date(`${appointment.date}T${appointment.timeSlot || "00:00"}:00`).getTime();
      const isUpcoming = appointment => !["CANCELADO", "LIBERADO"].includes(appointment.status)
        && sessionTimestamp(appointment) >= Date.now();
      appointments.sort((first, second) => Number(isUpcoming(second)) - Number(isUpcoming(first))
        || sessionTimestamp(first) - sessionTimestamp(second));
      const demoAppointments = appointments.filter(appointment => appointment.isDemo);
      const galleries = [
        ...appointments.flatMap(appointment => appointment.galleries.map(gallery => ({ gallery, appointment }))),
        ...(data.manualGalleries || []).map(gallery => ({
          gallery,
          appointment: { service: gallery.title || gallery.service, date: gallery.date, isDemo: false }
        }))
      ].sort((first, second) => new Date(second.gallery.createdAt || 0) - new Date(first.gallery.createdAt || 0));
      clientAlbums = galleries;
      const demoGalleries = galleries.filter(item => item.appointment.isDemo);
      const demoPhotoCount = demoGalleries.reduce((count, item) => count + item.gallery.photos.length, 0);
      if (demoDeleteTrigger) demoDeleteTrigger.hidden = demoAppointments.length === 0;
      const demoSummary = document.getElementById("client-demo-delete-summary");
      if (demoSummary) {
        demoSummary.textContent = `Se eliminarán ${demoAppointments.length} ${demoAppointments.length === 1 ? "cita" : "citas"}, ${demoGalleries.length} ${demoGalleries.length === 1 ? "álbum" : "álbumes"} y ${demoPhotoCount} ${demoPhotoCount === 1 ? "foto" : "fotos"} de muestra. Tus reservas reales y sus galerías no se modificarán.`;
      }
      const availableGalleries = galleries.filter(item => item.gallery.statusLabel === "Disponible");
      const photoCount = availableGalleries.reduce((count, item) => count + item.gallery.photos.length, 0);
      document.getElementById("client-metric-sessions").textContent = appointments.length;
      document.getElementById("client-metric-albums").textContent = galleries.length;
      document.getElementById("client-metric-photos").textContent = photoCount;
      document.getElementById("client-session-count").textContent = `${appointments.length} ${appointments.length === 1 ? "sesión" : "sesiones"}`;
      document.getElementById("client-album-count").textContent = `${galleries.length} ${galleries.length === 1 ? "álbum" : "álbumes"}`;
      appointmentList.replaceChildren(...appointments.map(renderAppointment));
      galleryList.replaceChildren(...galleries.map(item => renderGallery(item.gallery, item.appointment)));
      const overviewAlbums = document.getElementById("client-overview-albums-list");
      overviewAlbums.replaceChildren(...galleries.slice(0, 3).map(item => renderOverviewAlbum(item.gallery, item.appointment)));
      if (!galleries.length) {
        overviewAlbums.append(renderEmptyState(
          "images",
          "Tus álbumes aparecerán aquí cuando estén listos.",
          "/portafolio/",
          "Explorar portafolio"
        ));
      }
      const upcomingAppointment = appointments.find(appointment =>
        !["CANCELADO", "LIBERADO"].includes(appointment.status)
        && new Date(`${appointment.date}T${appointment.timeSlot}:00`) >= new Date()
      );
      const upcomingContainer = document.getElementById("client-overview-appointment");
      upcomingContainer.replaceChildren();
      if (upcomingAppointment) upcomingContainer.append(renderOverviewAppointment(upcomingAppointment));
      else {
        upcomingContainer.append(renderEmptyState(
          "calendar-plus",
          "Aún no tienes sesiones próximas.",
          "/reservar/",
          "Reservar sesión"
        ));
      }
      if (!appointments.length) {
        dashboardMessage.textContent = "Todavía no hay sesiones asociadas a esta cuenta.";
      } else {
        dashboardMessage.textContent = `${appointments.length} ${appointments.length === 1 ? "sesión" : "sesiones"}`;
      }
      albumsMessage.textContent = galleries.length
        ? `${availableGalleries.length} ${availableGalleries.length === 1 ? "álbum disponible" : "álbumes disponibles"} · ${photoCount} fotografías en alta calidad`
        : "Tus álbumes aparecerán aquí cuando estén listos.";
      lucide.createIcons();
    } catch (error) {
      dashboardMessage.textContent = error.message;
      dashboardMessage.classList.add("is-error");
    }
  }

  if (emailForm) {
    emailForm.addEventListener("submit", async event => {
      event.preventDefault();
      const submit = document.getElementById("client-login-send");
      loginEmail = document.getElementById("client-login-email").value.trim().toLowerCase();
      submit.disabled = true;
      message.classList.remove("is-error");
      message.textContent = "Solicitando código…";
      try {
        await postJson("/api/v1/client/login/send", {
          email: loginEmail,
          website: emailForm.querySelector('[name="website"]')?.value || ""
        }, emailForm, "enviar el código");
        isRegistration = false;
        authOptions.hidden = true;
        codeForm.hidden = false;
        message.textContent = "Si existe una cuenta con ese correo, recibirás un código válido por 10 minutos.";
        document.getElementById("client-login-code").focus();
      } catch (error) {
        message.textContent = error.message;
        message.classList.add("is-error");
      } finally {
        submit.disabled = false;
      }
    });

    loginModeButton?.addEventListener("click", () => setClientAuthMode("login"));
    registerModeButton?.addEventListener("click", () => setClientAuthMode("register"));

    registerForm?.addEventListener("submit", async event => {
      event.preventDefault();
      const submit = document.getElementById("client-register-send");
      const fields = new FormData(registerForm);
      registrationName = String(fields.get("name") || "").trim();
      loginEmail = String(fields.get("email") || "").trim().toLowerCase();
      submit.disabled = true;
      message.classList.remove("is-error");
      message.textContent = "Enviando código de verificación…";
      try {
        await postJson("/api/v1/client/login/send", {
          email: loginEmail,
          name: registrationName,
          register: true,
          website: fields.get("website") || ""
        }, registerForm, "enviar el código");
        authOptions.hidden = true;
        codeForm.hidden = false;
        message.textContent = "Revisa tu correo. El código vence en 10 minutos.";
        document.getElementById("client-login-code").focus();
      } catch (error) {
        message.textContent = error.message;
        message.classList.add("is-error");
      } finally {
        submit.disabled = false;
      }
    });

    codeForm.addEventListener("submit", async event => {
      event.preventDefault();
      const submit = document.getElementById("client-login-verify");
      submit.disabled = true;
      message.classList.remove("is-error");
      message.textContent = "Verificando código…";
      try {
        const payload = {
          email: loginEmail,
          code: document.getElementById("client-login-code").value.trim(),
          website: (isRegistration ? registerForm : emailForm).querySelector('[name="website"]')?.value || ""
        };
        if (isRegistration) Object.assign(payload, { name: registrationName, register: true });
        await postJson("/api/v1/client/login/verify", payload, isRegistration ? registerForm : emailForm, "verificar el código");
        window.location.reload();
      } catch (error) {
        message.textContent = error.message;
        message.classList.add("is-error");
      } finally {
        submit.disabled = false;
      }
    });

    changeEmailButton?.addEventListener("click", () => {
      codeForm.hidden = true;
      authOptions.hidden = false;
      setClientAuthMode(isRegistration ? "register" : "login");
    });
  }

  if (preferencesForm) {
    preferencesForm.addEventListener("submit", async event => {
      event.preventDefault();
      const submit = document.getElementById("client-notification-preferences-save");
      const status = document.getElementById("client-notification-preferences-message");
      submit.disabled = true;
      status.textContent = "Guardando…";
      try {
        const response = await fetch(window.apiUrl("/api/v1/client/notifications"), {
          method: "PATCH",
          credentials: "same-origin",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": csrfToken(logoutForm)
          },
          body: JSON.stringify({
            phone: document.getElementById("client-settings-phone").value.trim(),
            email: document.getElementById("client-email-notifications").checked,
            whatsapp: document.getElementById("client-whatsapp-notifications").checked
          })
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || "No se pudieron guardar tus preferencias.");
        status.textContent = "Preferencias actualizadas.";
      } catch (error) {
        status.textContent = error.message;
      } finally {
        submit.disabled = false;
      }
    });
  }

  if (phoneSetupForm) {
    phoneSetupForm.addEventListener("submit", async event => {
      event.preventDefault();
      const submit = document.getElementById("client-phone-setup-submit");
      const status = document.getElementById("client-phone-setup-error");
      submit.disabled = true;
      status.textContent = "Guardando tu número…";
      try {
        const response = await fetch(window.apiUrl("/api/v1/client/phone"), {
          method: "POST",
          credentials: "same-origin",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": csrfToken(phoneSetupForm)
          },
          body: JSON.stringify({
            phone: phoneSetupForm.elements.phone.value.trim(),
            emailConsent: document.getElementById("client-email-consent").checked,
            whatsappConsent: document.getElementById("client-whatsapp-consent").checked
          })
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || "No se pudo guardar tu número.");
        window.location.reload();
      } catch (error) {
        status.textContent = error.message;
      } finally {
        submit.disabled = false;
      }
    });
  }

  function closeDemoDeleteDialog() {
    if (!demoDeleteDialog) return;
    demoDeleteDialog.hidden = true;
    document.getElementById("client-demo-delete-status").textContent = "";
    demoDeleteTrigger?.focus();
  }

  if (demoDeleteTrigger && demoDeleteDialog) {
    demoDeleteTrigger.addEventListener("click", () => {
      demoDeleteDialog.hidden = false;
      demoDeleteCancel.focus();
    });
    demoDeleteCancel.addEventListener("click", closeDemoDeleteDialog);
    demoDeleteDialog.addEventListener("click", event => {
      if (event.target === demoDeleteDialog) closeDemoDeleteDialog();
    });
    document.addEventListener("keydown", event => {
      if (event.key === "Escape" && !demoDeleteDialog.hidden) closeDemoDeleteDialog();
    });
    demoDeleteConfirm.addEventListener("click", async () => {
      const status = document.getElementById("client-demo-delete-status");
      demoDeleteConfirm.disabled = true;
      demoDeleteCancel.disabled = true;
      status.textContent = "Eliminando muestras…";
      try {
        const response = await fetch(window.apiUrl("/api/v1/client/demo-data"), {
          method: "DELETE",
          credentials: "same-origin",
          headers: { "X-CSRFToken": csrfToken(logoutForm) }
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || "No se pudieron eliminar las muestras.");
        closeDemoDeleteDialog();
        await loadClientDashboard();
      } catch (error) {
        status.textContent = error.message;
      } finally {
        demoDeleteConfirm.disabled = false;
        demoDeleteCancel.disabled = false;
      }
    });
  }

  loadClientDashboard();
})();