(() => {
  const appointmentSelect = document.getElementById("admin-albums-appointment");
  const searchInput = document.getElementById("admin-albums-search");
  const uploadForm = document.getElementById("admin-albums-upload-form");
  const galleryList = document.getElementById("admin-albums-gallery-list");
  const message = document.getElementById("admin-albums-message");
  const gallerySearch = document.getElementById("admin-gallery-search");
  const bookingFields = document.getElementById("admin-albums-booking-fields");
  const manualFields = document.getElementById("admin-albums-manual-fields");
  const galleryDetail = document.getElementById("admin-gallery-detail");
  const galleryDetailImages = document.getElementById("admin-gallery-detail-images");
  const galleryAddForm = document.getElementById("admin-gallery-add-form");
  const photoPreview = document.getElementById("admin-photo-preview");
  const csrf = document.querySelector("#admin-csrf-form [name=csrfmiddlewaretoken]")?.value || "";
  let appointments = [];
  let galleries = [];
  let activeGalleryId = null;
  let photoPreviewTrigger = null;
  let activePhotoGalleryId = null;
  let activePhotoIndex = 0;

  function api(path) {
    return window.apiUrl(path);
  }

  function selectedAppointment() {
    return appointments.find(item => item.id === appointmentSelect.value);
  }

  function addText(parent, tag, className, value) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    element.textContent = value;
    parent.append(element);
    return element;
  }

  function renderGalleryList() {
    galleryList.replaceChildren();
    const query = gallerySearch.value.trim().toLocaleLowerCase("es");
    const filtered = galleries.filter(gallery => [
      gallery.title,
      gallery.client.name,
      gallery.client.email,
      gallery.appointment?.service,
      gallery.appointment?.date
    ].filter(Boolean).join(" ").toLocaleLowerCase("es").includes(query));
    document.getElementById("admin-albums-gallery-count").textContent = `${galleries.length} ${galleries.length === 1 ? "álbum" : "álbumes"}`;
    if (!filtered.length) {
      addText(galleryList, "p", "admin-payment-empty", galleries.length ? "No hay álbumes que coincidan." : "Todavía no hay álbumes publicados.");
      return;
    }
    for (const gallery of filtered) {
      const card = document.createElement("article");
      card.className = "admin-albums-gallery-card";
      const front = document.createElement("button");
      front.type = "button";
      front.className = "admin-albums-gallery-front";
      front.dataset.openGallery = gallery.id;
      const cover = document.createElement("div");
      cover.className = "admin-albums-gallery-cover";
      if (gallery.images.length) {
        const coverImage = document.createElement("img");
        coverImage.src = gallery.images[0].thumbnailUrl;
        coverImage.alt = "";
        coverImage.loading = "lazy";
        cover.append(coverImage);
      } else {
        addText(cover, "span", "", "Sin fotos");
      }
      const info = document.createElement("div");
      info.className = "admin-albums-gallery-info";
      addText(info, "strong", "", gallery.title || "Álbum privado");
      addText(info, "span", "", gallery.client.name || gallery.client.email);
      addText(info, "small", "", gallery.appointment
        ? `${gallery.appointment.service} · ${gallery.appointment.date}`
        : "Entrega manual");
      const count = document.createElement("span");
      count.className = "admin-albums-gallery-photo-count";
      count.textContent = `${gallery.images.length} ${gallery.images.length === 1 ? "foto" : "fotos"}`;
      info.append(count);
      front.append(cover, info);
      const preview = document.createElement("div");
      preview.className = "admin-albums-thumbnails";
      for (const [index, photo] of gallery.images.entries()) {
        if (index >= 3) break;
        const button = document.createElement("button");
        button.type = "button";
        button.dataset.previewGallery = gallery.id;
        button.dataset.previewIndex = String(index);
        button.setAttribute("aria-label", `Vista previa ${index + 1}`);
        const image = document.createElement("img");
        image.src = photo.thumbnailUrl;
        image.alt = "";
        image.loading = "lazy";
        button.append(image);
        preview.append(button);
      }
      if (gallery.images.length > 3) addText(preview, "span", "admin-albums-preview-more", "…");
      const actions = document.createElement("div");
      actions.className = "admin-albums-gallery-actions";
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "admin-albums-gallery-delete";
      remove.dataset.deleteGallery = gallery.id;
      remove.setAttribute("aria-label", `Eliminar álbum ${gallery.title || "privado"}`);
      remove.innerHTML = '<i data-lucide="trash-2" aria-hidden="true"></i><span>Eliminar álbum</span>';
      actions.append(remove);
      card.append(front, preview, actions);
      galleryList.append(card);
    }
  }

  function renderGalleryDetail(gallery) {
    if (!gallery) return;
    document.getElementById("admin-gallery-detail-title").textContent = gallery.title || "Álbum privado";
    document.getElementById("admin-gallery-detail-client").textContent = [
      gallery.client.name,
      gallery.client.email,
      gallery.client.phone,
      gallery.appointment ? `${gallery.appointment.service} · ${gallery.appointment.date}` : "Entrega manual"
    ].filter(Boolean).join(" · ");
    const cover = document.getElementById("admin-gallery-detail-cover");
    cover.replaceChildren();
    if (gallery.images.length) {
      const coverImage = document.createElement("img");
      coverImage.src = gallery.images[0].thumbnailUrl;
      coverImage.alt = `Carátula de ${gallery.title}`;
      cover.append(coverImage);
    }
    galleryDetailImages.replaceChildren();
    if (!gallery.images.length) addText(galleryDetailImages, "p", "admin-payment-empty", "El álbum no tiene fotografías.");
    for (const [index, photo] of gallery.images.entries()) {
      const item = document.createElement("article");
      item.className = "admin-gallery-image-item";
      const preview = document.createElement("button");
      preview.type = "button";
      preview.className = "admin-gallery-image-preview";
      preview.dataset.previewGallery = gallery.id;
      preview.dataset.previewIndex = String(index);
      preview.setAttribute("aria-label", `Previsualizar fotografía ${index + 1}`);
      const image = document.createElement("img");
      image.src = photo.thumbnailUrl;
      image.alt = `Fotografía ${index + 1}`;
      image.loading = "lazy";
      preview.append(image);
      const actions = document.createElement("div");
      actions.className = "admin-gallery-image-actions";
      const replace = document.createElement("label");
      replace.className = "admin-gallery-image-replace";
      replace.append(document.createTextNode("Reemplazar"));
      const replaceInput = document.createElement("input");
      replaceInput.type = "file";
      replaceInput.accept = "image/jpeg,image/png,image/webp";
      replaceInput.dataset.replaceGallery = gallery.id;
      replaceInput.dataset.replaceImage = photo.id;
      replace.setAttribute("aria-label", `Reemplazar fotografía ${index + 1}`);
      replace.append(replaceInput);
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "admin-gallery-image-delete";
      remove.dataset.deleteGallery = gallery.id;
      remove.dataset.deleteImage = photo.id;
      remove.textContent = "Eliminar";
      actions.append(replace, remove);
      item.append(preview, actions);
      galleryDetailImages.append(item);
    }
    document.getElementById("admin-gallery-detail-message").textContent = "";
  }

  function openGalleryDetail(galleryId) {
    const gallery = galleries.find(item => item.id === galleryId);
    if (!gallery) return;
    activeGalleryId = galleryId;
    renderGalleryDetail(gallery);
    galleryDetail.hidden = false;
    document.getElementById("admin-gallery-detail-close").focus();
  }

  function closeGalleryDetail() {
    galleryDetail.hidden = true;
    activeGalleryId = null;
  }

  function openPhotoPreview(galleryId, photoIndex, trigger) {
    const gallery = galleries.find(item => item.id === galleryId);
    const photo = gallery?.images[photoIndex];
    if (!gallery || !photo) return;
    photoPreviewTrigger = trigger;
    activePhotoGalleryId = galleryId;
    activePhotoIndex = Number(photoIndex);
    renderAdminPhotoPreview();
    photoPreview.hidden = false;
    document.getElementById("admin-photo-preview-close").focus();
  }

  function renderAdminPhotoPreview() {
    const gallery = galleries.find(item => item.id === activePhotoGalleryId);
    const photo = gallery?.images[activePhotoIndex];
    if (!gallery || !photo) return;
    document.getElementById("admin-photo-preview-title").textContent = `${gallery.title} · ${activePhotoIndex + 1} de ${gallery.images.length}`;
    const image = document.getElementById("admin-photo-preview-image");
    image.src = photo.url;
    image.alt = `Fotografía original ${activePhotoIndex + 1} de ${gallery.title}`;
    const download = document.getElementById("admin-photo-preview-download");
    download.href = photo.downloadUrl;
  }

  function moveAdminPhoto(offset) {
    const gallery = galleries.find(item => item.id === activePhotoGalleryId);
    const photos = gallery?.images || [];
    if (photos.length < 2) return;
    activePhotoIndex = (activePhotoIndex + offset + photos.length) % photos.length;
    renderAdminPhotoPreview();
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

  enableSwipeNavigation(document.querySelector(".admin-photo-preview-stage"), moveAdminPhoto);

  function closePhotoPreview() {
    if (photoPreview.hidden) return;
    photoPreview.hidden = true;
    document.getElementById("admin-photo-preview-image").removeAttribute("src");
    activePhotoGalleryId = null;
    photoPreviewTrigger?.focus();
    photoPreviewTrigger = null;
  }

  async function loadGalleryCatalog() {
    const response = await fetch(api("/api/v1/admin/galleries"), { credentials: "same-origin" });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "No se pudieron cargar los álbumes.");
    galleries = result.items || [];
    renderGalleryList();
    if (activeGalleryId) renderGalleryDetail(galleries.find(item => item.id === activeGalleryId));
  }

  async function uploadMoreGalleryPhotos(files) {
    if (!activeGalleryId || !files.length) return;
    const message = document.getElementById("admin-gallery-detail-message");
    const submit = document.getElementById("admin-gallery-add-submit");
    submit.disabled = true;
    message.textContent = "Subiendo originales…";
    try {
      const formData = new FormData();
      for (const file of files) formData.append("images", file);
      const response = await fetch(api(`/api/v1/admin/galleries/${encodeURIComponent(activeGalleryId)}/images`), {
        method: "POST",
        credentials: "same-origin",
        headers: { "X-CSRFToken": csrf },
        body: formData
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "No se pudieron agregar las fotografías.");
      await loadGalleryCatalog();
      message.textContent = "Fotografías agregadas; ya están disponibles en Mis álbumes.";
      document.getElementById("admin-gallery-add-input").value = "";
    } catch (error) {
      message.textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  }

  async function replaceGalleryPhoto(galleryId, imageId, file) {
    const message = document.getElementById("admin-gallery-detail-message");
    const formData = new FormData();
    formData.append("image", file);
    message.textContent = "Reemplazando original…";
    try {
      const response = await fetch(api(`/api/v1/admin/galleries/${encodeURIComponent(galleryId)}/images/${encodeURIComponent(imageId)}/replace`), {
        method: "POST",
        credentials: "same-origin",
        headers: { "X-CSRFToken": csrf },
        body: formData
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "No se pudo reemplazar la fotografía.");
      await loadGalleryCatalog();
      message.textContent = "Original reemplazado; el cliente verá esta versión en su álbum.";
    } catch (error) {
      message.textContent = error.message;
    }
  }

  async function deleteGalleryPhoto(galleryId, imageId) {
    if (!window.confirm("¿Eliminar esta fotografía del álbum del cliente?")) return;
    const message = document.getElementById("admin-gallery-detail-message");
    message.textContent = "Eliminando fotografía…";
    try {
      const response = await fetch(api(`/api/v1/admin/galleries/${encodeURIComponent(galleryId)}/images/${encodeURIComponent(imageId)}`), {
        method: "DELETE",
        credentials: "same-origin",
        headers: { "X-CSRFToken": csrf }
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "No se pudo eliminar la fotografía.");
      await loadGalleryCatalog();
      message.textContent = "Fotografía eliminada del álbum del cliente.";
    } catch (error) {
      message.textContent = error.message;
    }
  }

  async function deleteGalleryAlbum(galleryId, button) {
    const gallery = galleries.find(item => item.id === galleryId);
    const title = gallery?.title || "Álbum privado";
    if (!window.confirm(`¿Eliminar completamente «${title}» y todas sus fotografías? Esta acción no se puede deshacer.`)) return;
    button.disabled = true;
    message.textContent = "Eliminando el álbum y sus originales…";
    try {
      const response = await fetch(api(`/api/v1/admin/galleries/${encodeURIComponent(galleryId)}`), {
        method: "DELETE",
        credentials: "same-origin",
        headers: { "X-CSRFToken": csrf }
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "No se pudo eliminar el álbum.");
      if (activeGalleryId === galleryId) closeGalleryDetail();
      await loadGalleryCatalog();
      message.textContent = `Se eliminó «${title}» junto con todas sus fotografías.`;
    } catch (error) {
      message.textContent = error.message;
      button.disabled = false;
    }
  }

  function renderAppointment() {
    const appointment = selectedAppointment();
    const summary = document.getElementById("admin-albums-appointment-summary");
    summary.replaceChildren();
    if (!appointment) {
      addText(summary, "p", "", "Selecciona una reserva para ver sus datos.");
      document.getElementById("admin-albums-email").value = "";
      document.getElementById("admin-albums-phone").value = "";
      return;
    }
    addText(summary, "h3", "", appointment.client.name);
    addText(summary, "p", "", `${appointment.serviceName} · ${appointment.date} · ${appointment.timeSlot}`);
    addText(summary, "p", "", `Estado: ${appointment.status}`);
    document.getElementById("admin-albums-email").value = appointment.client.email || "";
    document.getElementById("admin-albums-phone").value = appointment.client.phone || "";
    const title = document.getElementById("admin-albums-title");
    if (!title.dataset.edited) title.value = appointment.serviceName;
  }

  function renderOptions(keepId = appointmentSelect.value) {
    const query = searchInput.value.trim().toLocaleLowerCase("es");
    const filtered = appointments.filter(item => `${item.client.name} ${item.client.email} ${item.serviceName}`.toLocaleLowerCase("es").includes(query));
    appointmentSelect.replaceChildren(new Option(filtered.length ? "Selecciona una reserva" : "No hay reservas coincidentes", ""));
    for (const appointment of filtered) {
      appointmentSelect.add(new Option(`${appointment.date} · ${appointment.client.name} · ${appointment.serviceName}`, appointment.id));
    }
    appointmentSelect.value = filtered.some(item => item.id === keepId) ? keepId : "";
    renderAppointment();
  }

  async function loadAppointments(keepId = "") {
    message.textContent = "Cargando reservas…";
    const response = await fetch(api("/api/v1/admin/appointments"), { credentials: "same-origin" });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "No se pudieron cargar las reservas.");
    appointments = (result.items || []).filter(item => !["CANCELLED", "LIBERADO"].includes(item.status));
    document.getElementById("admin-albums-reservation-count").textContent = `${appointments.length} reservas disponibles`;
    renderOptions(keepId);
    message.textContent = appointments.length ? "" : "No hay reservas todavía; puedes usar Entrega manual.";
  }

  function setDestination(mode) {
    const manual = mode === "manual";
    bookingFields.hidden = manual;
    manualFields.hidden = !manual;
    for (const input of bookingFields.querySelectorAll("input, select")) input.disabled = manual;
    for (const input of manualFields.querySelectorAll("input, select")) input.disabled = !manual;
    document.getElementById("admin-albums-email").required = !manual;
    document.getElementById("admin-albums-phone").required = !manual;
    document.getElementById("admin-albums-manual-name").required = manual;
    document.getElementById("admin-albums-manual-title").required = manual;
    document.getElementById("admin-albums-manual-email").required = manual;
    document.getElementById("admin-albums-manual-phone").required = manual;
    const sharedTitle = document.getElementById("admin-albums-title");
    sharedTitle.closest("label").hidden = manual;
    sharedTitle.disabled = manual;
    message.textContent = manual
      ? "Indica los datos del cliente; no necesitas crear una reserva."
      : appointments.length ? "" : "No hay reservas todavía; puedes usar Entrega manual.";
  }

  appointmentSelect.addEventListener("change", renderAppointment);
  searchInput.addEventListener("input", () => renderOptions());
  gallerySearch.addEventListener("input", renderGalleryList);
  document.querySelectorAll('input[name="albumDestination"]').forEach(input => {
    input.addEventListener("change", () => setDestination(input.value));
  });
  document.getElementById("admin-albums-title").addEventListener("input", event => {
    event.currentTarget.dataset.edited = "true";
  });

  uploadForm.addEventListener("submit", async event => {
    event.preventDefault();
    const manual = document.querySelector('input[name="albumDestination"]:checked').value === "manual";
    const appointment = manual ? null : selectedAppointment();
    const files = document.getElementById("admin-albums-images").files;
    if ((!manual && !appointment) || !files.length) {
      message.textContent = manual
        ? "Completa los datos del cliente y selecciona al menos una fotografía."
        : "Selecciona una reserva y al menos una fotografía.";
      return;
    }
    const submit = document.getElementById("admin-albums-submit");
    submit.disabled = true;
    message.textContent = "Subiendo originales y preparando vistas previas…";
    try {
      const path = manual
        ? "/api/v1/admin/galleries/manual"
        : `/api/v1/admin/appointments/${encodeURIComponent(appointment.id)}/gallery`;
      const response = await fetch(api(path), {
        method: "POST",
        credentials: "same-origin",
        headers: { "X-CSRFToken": csrf },
        body: new FormData(uploadForm)
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "No se pudo publicar el álbum.");
      if (appointment) await loadAppointments(appointment.id);
      await loadGalleryCatalog();
      const channels = result.gallery.notificationChannels || [];
      message.textContent = manual
        ? `Álbum permanente creado. El cliente puede entrar a Mi cuenta con ${document.getElementById("admin-albums-manual-email").value}. No se envió un aviso sin consentimiento.`
        : channels.length
          ? `Álbum permanente disponible en Mis álbumes. Aviso en cola por: ${channels.join(" y ")}.`
          : "Álbum permanente disponible en Mis álbumes. No hay un canal de aviso con consentimiento vigente.";
      document.getElementById("admin-albums-images").value = "";
    } catch (error) {
      message.textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  });

  galleryList.addEventListener("click", event => {
    const remove = event.target.closest("[data-delete-gallery]");
    if (remove) {
      deleteGalleryAlbum(remove.dataset.deleteGallery, remove);
      return;
    }
    const preview = event.target.closest("[data-preview-gallery]");
    if (preview) {
      openPhotoPreview(preview.dataset.previewGallery, Number(preview.dataset.previewIndex), preview);
      return;
    }
    const open = event.target.closest("[data-open-gallery]");
    if (open) openGalleryDetail(open.dataset.openGallery);
  });
  galleryDetailImages.addEventListener("click", event => {
    const preview = event.target.closest("[data-preview-gallery]");
    const remove = event.target.closest("[data-delete-image]");
    if (preview) openPhotoPreview(preview.dataset.previewGallery, Number(preview.dataset.previewIndex), preview);
    else if (remove) deleteGalleryPhoto(remove.dataset.deleteGallery, remove.dataset.deleteImage);
  });
  galleryDetailImages.addEventListener("change", event => {
    const input = event.target.closest("[data-replace-image]");
    if (input?.files.length) replaceGalleryPhoto(input.dataset.replaceGallery, input.dataset.replaceImage, input.files[0]);
  });
  galleryAddForm.addEventListener("submit", event => {
    event.preventDefault();
    uploadMoreGalleryPhotos(document.getElementById("admin-gallery-add-input").files);
  });
  document.getElementById("admin-gallery-detail-close").addEventListener("click", closeGalleryDetail);
  galleryDetail.addEventListener("click", event => { if (event.target === galleryDetail) closeGalleryDetail(); });
  document.getElementById("admin-photo-preview-close").addEventListener("click", closePhotoPreview);
  photoPreview.addEventListener("click", event => { if (event.target === photoPreview) closePhotoPreview(); });
  document.getElementById("admin-photo-preview-print").addEventListener("click", () => {
    document.body.classList.add("printing-admin-photo");
    window.addEventListener("afterprint", () => document.body.classList.remove("printing-admin-photo"), { once: true });
    window.print();
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      closePhotoPreview();
      if (!galleryDetail.hidden) closeGalleryDetail();
    }
  });

  const requestedGalleryId = new URLSearchParams(window.location.search).get("gallery");
  setDestination("appointment");
  Promise.all([loadAppointments(), loadGalleryCatalog()]).then(() => {
    if (requestedGalleryId) openGalleryDetail(requestedGalleryId);
  }).catch(error => {
    message.textContent = error.message;
    document.getElementById("admin-albums-reservation-count").textContent = "No disponible";
  });
})();