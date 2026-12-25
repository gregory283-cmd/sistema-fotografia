(() => {
  const STORAGE_KEY = "eusnolia_reservations_v2";
  const adminPinModal = document.getElementById("admin-pin-modal");
  const appointmentModal = document.getElementById("appointment-detail-modal");
  const assistedBookingModal = document.getElementById("assisted-booking-modal");
  const assistedBookingForm = document.getElementById("assisted-booking-form");

  const seedReservations = [];

  function loadReservations() {
    try {
      const stored = JSON.parse(localStorage.getItem(STORAGE_KEY));
      return Array.isArray(stored) ? stored : seedReservations;
    } catch (_) {
      return seedReservations;
    }
  }

  function saveReservations(reservations) {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(reservations));
  }

  async function readApiResponse(response, fallbackMessage) {
    const body = await response.text();
    if (response.status >= 500) {
      throw new Error("El servidor tuvo un error interno. Confirma que las migraciones estén aplicadas y revisa los registros del servidor.");
    }
    let result = {};
    if (body.trim()) {
      try {
        result = JSON.parse(body);
      } catch (_) {
        throw new Error(`El servidor respondió con un formato inesperado (HTTP ${response.status}).`);
      }
    } else if (response.ok) {
      throw new Error("El servidor respondió vacío. Comprueba que la API de Eusnolia esté activa y vuelve a intentarlo.");
    }
    if (!response.ok) throw new Error(result.error || `${fallbackMessage} (HTTP ${response.status}).`);
    return result;
  }

  function csrfHeaders(headers = {}) {
    const token = document.querySelector('#admin-login-form [name="csrfmiddlewaretoken"]')?.value || "";
    return { ...headers, "X-CSRFToken": token };
  }

  function updateCsrfToken(token) {
    const field = document.querySelector('#admin-login-form [name="csrfmiddlewaretoken"]');
    if (field && token) field.value = token;
  }

  if (!localStorage.getItem(STORAGE_KEY)) saveReservations(seedReservations);

  let reservations = loadReservations();
  let calendarDate = new Date();
  let calendarFilter = "ALL";
  let agendaDisplay = "month";
  let activeAppointmentId = null;
  let activeEvidenceUrl = null;
  let draggedPaymentId = null;
  let pendingRejectPaymentId = null;
  let appointmentSearchTimer = null;

  const adminView = document.getElementById("admin-view");

  function scheduleAppointmentRefresh(delay = 0) {
    clearTimeout(appointmentSearchTimer);
    appointmentSearchTimer = setTimeout(() => {
      loadAdminData().catch(error => {
        const notice = document.getElementById("admin-agenda-notice");
        if (!notice) return;
        notice.textContent = error.message;
        notice.hidden = false;
      });
    }, delay);
  }

  document.getElementById("appointment-search").addEventListener("input", () => scheduleAppointmentRefresh(250));
  document.getElementById("calendar-status-filter").addEventListener("change", () => scheduleAppointmentRefresh());

  function closeAdminPin() {
    adminPinModal.classList.add("hidden");
    adminPinModal.classList.remove("flex");
  }

  document.getElementById("admin-login-form").addEventListener("submit", event => {
    event.preventDefault();
    unlockAdmin();
  });

  document.addEventListener("keydown", event => {
    const editingField = event.target instanceof HTMLElement && event.target.closest("input, textarea, select, [contenteditable='true']");
    if (event.altKey && event.key.toLowerCase() === "e" && !event.repeat && !editingField) {
      event.preventDefault();
      window.location.assign("/gestion/");
    }
    if (event.key === "Escape") {
      if (!appointmentModal.classList.contains("hidden")) closeAppointmentDetail();
      closePaymentRejectDialog();
    }
  });

  document.querySelectorAll("[data-admin-scroll]").forEach(button => {
    button.addEventListener("click", () => {
      document.querySelectorAll("[data-admin-scroll]").forEach(item => item.classList.remove("active"));
      button.classList.add("active");
      document.getElementById(button.dataset.adminScroll)?.scrollIntoView({ behavior:"smooth", block:"start" });
    });
  });

  const chartRangeButton = document.querySelector(".chart-panel .panel-heading button");
  if (chartRangeButton) {
    const rangeLabel = document.createElement("span");
    rangeLabel.className = "chart-range-label";
    rangeLabel.textContent = "Últimos 6 meses";
    chartRangeButton.replaceWith(rangeLabel);
  }

  async function unlockAdmin() {
    const form = document.getElementById("admin-login-form");
    const formData = new FormData(form);
    const error = document.getElementById("admin-pin-error");
    try {
      const submit = document.getElementById("admin-pin-submit");
      submit.disabled = true;
      submit.textContent = "Validando…";
      const response = await fetch(window.apiUrl("/api/v1/admin/login"), {
        method:"POST",
        headers:csrfHeaders({ "Content-Type":"application/json" }),
        body:JSON.stringify({ username:formData.get("username"), password:formData.get("password") })
      });
      const result = await readApiResponse(response, "No se pudo validar el PIN");
      if (!result.success) throw new Error("No se pudo iniciar la sesión administrativa.");
      updateCsrfToken(result.csrfToken);
      await loadAdminData();
      closeAdminPin();
      adminView.classList.remove("hidden");
      form.reset();
      window.scrollTo({ top: 0, behavior: "smooth" });
    } catch (loginError) {
      error.textContent = loginError instanceof TypeError
        ? "No se pudo conectar con el servidor. Comprueba que Eusnolia esté ejecutándose."
        : loginError.message;
      document.getElementById("admin-password").value = "";
    } finally {
      const submit = document.getElementById("admin-pin-submit");
      submit.disabled = false;
      submit.textContent = "Ingresar";
    }
  }

  let assistedBodyOverflow = null;
  let assistedReturnFocus = null;

  function closeAssistedBooking() {
    assistedBookingModal.classList.add("hidden");
    assistedBookingModal.classList.remove("flex");
    if (assistedBodyOverflow !== null) document.body.style.overflow = assistedBodyOverflow;
    assistedBodyOverflow = null;
    if (assistedReturnFocus?.isConnected) assistedReturnFocus.focus();
    assistedReturnFocus = null;
  }

  async function loadAssistedCatalog() {
    const response = await fetch(window.apiUrl("/api/v1/catalog"));
    const catalog = await readApiResponse(response, "No se pudo cargar el catálogo");
    const serviceSelect = document.getElementById("assisted-service");
    serviceSelect.replaceChildren();
    for (const service of catalog.services) {
      const option = document.createElement("option");
      option.value = service.id;
      option.textContent = service.title;
      option.dataset.baseHours = service.baseHours;
      serviceSelect.append(option);
    }

    const addonList = document.getElementById("assisted-addon-list");
    addonList.replaceChildren();
    for (const addon of catalog.addons) {
      const label = document.createElement("label");
      const input = document.createElement("input");
      const text = document.createElement("span");
      input.type = "checkbox";
      input.value = addon.id;
      input.dataset.addon = addon.id;
      text.textContent = `${addon.name} · $${addon.price}`;
      input.addEventListener("change", updateAssistedQuote);
      label.append(input, text);
      addonList.append(label);
    }
    await updateAssistedQuote();
  }

  async function updateAssistedSlots() {
    const date = document.getElementById("assisted-date").value;
    const hours = document.getElementById("assisted-hours").value;
    const select = document.getElementById("assisted-time");
    select.replaceChildren(new Option(date ? "Cargando horarios…" : "Elige primero una fecha", ""));
    select.disabled = true;
    if (!date) return;
    try {
      const response = await fetch(window.apiUrl(`/api/v1/slots?date=${encodeURIComponent(date)}&hours=${encodeURIComponent(hours)}`));
      const result = await readApiResponse(response, "No se pudieron cargar los horarios");
      select.replaceChildren(new Option("Selecciona un horario disponible", ""));
      for (const slot of result.slots.filter(item => item.available)) {
        select.add(new Option(slot.timeSlot, slot.timeSlot));
      }
      if (select.options.length === 1) select.options[0].textContent = "No hay horarios disponibles";
      else select.disabled = false;
    } catch (error) {
      select.replaceChildren(new Option(error.message, ""));
    }
  }

  async function updateAssistedQuote() {
    const selectedService = document.getElementById("assisted-service").value;
    if (!selectedService) return;
    const payload = {
      serviceId: selectedService,
      selectedHours: Number(document.getElementById("assisted-hours").value),
      addonIds: [...document.querySelectorAll("#assisted-addon-list [data-addon]:checked")].map(input => input.dataset.addon)
    };
    try {
      const response = await fetch(window.apiUrl("/api/v1/quote"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      const quote = await readApiResponse(response, "No se pudo calcular el precio");
      document.getElementById("assisted-total").textContent = `$${quote.total} USD`;
      document.getElementById("assisted-deposit").textContent = `$${quote.deposit} USD`;
      document.getElementById("assisted-balance").textContent = `$${quote.remainingBalance} USD`;
    } catch (error) {
      document.getElementById("assisted-total").textContent = error.message;
    }
  }

  async function openAssistedBooking() {
    if (assistedBookingModal.classList.contains("hidden")) {
      assistedBodyOverflow = document.body.style.overflow;
      assistedReturnFocus = document.activeElement;
    }
    document.body.style.overflow = "hidden";
    assistedBookingForm.reset();
    document.getElementById("assisted-booking-error").textContent = "";
    const localTomorrow = new Date();
    localTomorrow.setDate(localTomorrow.getDate() + 1);
    const localDate = `${localTomorrow.getFullYear()}-${String(localTomorrow.getMonth() + 1).padStart(2, "0")}-${String(localTomorrow.getDate()).padStart(2, "0")}`;
    const dateInput = document.getElementById("assisted-date");
    dateInput.min = localDate;
    dateInput.value = localDate;
    assistedBookingModal.classList.remove("hidden");
    assistedBookingModal.classList.add("flex");
    try {
      await loadAssistedCatalog();
      await updateAssistedSlots();
      if (!assistedBookingModal.classList.contains("hidden")) document.getElementById("assisted-name").focus();
    } catch (error) {
      document.getElementById("assisted-booking-error").textContent = error.message;
    }
  }

  document.getElementById("open-assisted-booking").addEventListener("click", openAssistedBooking);
  document.getElementById("close-assisted-booking").addEventListener("click", closeAssistedBooking);
  document.getElementById("cancel-assisted-booking").addEventListener("click", closeAssistedBooking);
  assistedBookingModal.addEventListener("click", event => {
    if (event.target === assistedBookingModal) closeAssistedBooking();
  });
  assistedBookingModal.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      event.preventDefault();
      closeAssistedBooking();
      return;
    }
    if (event.key !== "Tab") return;
    const fields = [...assistedBookingModal.querySelectorAll('button:not(:disabled), input:not([type="hidden"]):not(:disabled), select:not(:disabled), textarea:not(:disabled)')]
      .filter(field => field.getClientRects().length);
    const first = fields[0];
    const last = fields.at(-1);
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last?.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first?.focus();
    }
  });
  document.getElementById("assisted-date").addEventListener("change", updateAssistedSlots);
  document.getElementById("assisted-hours").addEventListener("change", () => {
    updateAssistedSlots();
    updateAssistedQuote();
  });
  document.getElementById("assisted-service").addEventListener("change", updateAssistedQuote);
  assistedBookingForm.addEventListener("submit", async event => {
    event.preventDefault();
    const submit = document.getElementById("submit-assisted-booking");
    const error = document.getElementById("assisted-booking-error");
    error.textContent = "";
    submit.disabled = true;
    submit.textContent = "Guardando cita…";
    const formData = new FormData(assistedBookingForm);
    const payload = {
      client: {
        name: formData.get("name"),
        email: formData.get("email"),
        phone: formData.get("phone"),
        notificationConsent: {
          email: formData.get("emailConsent") === "on",
          whatsapp: formData.get("whatsappConsent") === "on"
        }
      },
      date: formData.get("date"),
      timeSlot: formData.get("timeSlot"),
      location: formData.get("location"),
      pricing: {
        serviceId: formData.get("serviceId"),
        selectedHours: Number(formData.get("selectedHours")),
        addonIds: [...document.querySelectorAll("#assisted-addon-list [data-addon]:checked")].map(input => input.dataset.addon)
      },
      internalNotes: formData.get("internalNotes")
    };
    try {
      const response = await fetch(window.apiUrl("/api/v1/admin/appointments/create"), {
        method: "POST",
        credentials: "same-origin",
        headers: csrfHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify(payload)
      });
      const result = await readApiResponse(response, "No se pudo agendar la cita");
      closeAssistedBooking();
      await loadAdminData();
      const notice = document.getElementById("admin-agenda-notice");
      notice.replaceChildren();
      const confirmation = document.createElement("span");
      confirmation.textContent = `Cita agendada para ${result.appointment.client.name} el ${result.appointment.date} a las ${result.appointment.timeSlot}. `;
      notice.append(confirmation);
      const number = whatsappNumber(result.appointment.client.phone);
      if (number && formData.get("whatsappConsent") === "on") {
        const link = document.createElement("a");
        const text = `Hola ${result.appointment.client.name}, tu sesión de ${result.appointment.serviceName} está agendada para el ${result.appointment.date} a las ${result.appointment.timeSlot}.`;
        link.href = `https://wa.me/${number}?text=${encodeURIComponent(text)}`;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = "Abrir WhatsApp para avisar";
        notice.append(link);
      }
      notice.hidden = false;
    } catch (submitError) {
      error.textContent = submitError.message;
    } finally {
      submit.disabled = false;
      submit.textContent = "Confirmar cita";
    }
  });

  document.getElementById("admin-logout").addEventListener("click", async () => {
    const response = await fetch(window.apiUrl("/api/v1/admin/logout"), {
      method: "POST",
      headers: csrfHeaders({ "Content-Type": "application/json" }),
      body: "{}"
    });
    if (response.ok) window.location.assign("/");
  });

  const availabilityBlockModal = document.getElementById("availability-block-modal");
  const availabilityBlockForm = document.getElementById("availability-block-form");

  function closeAvailabilityBlock() {
    availabilityBlockModal.classList.add("hidden");
    availabilityBlockModal.classList.remove("flex");
  }

  async function loadBlockableTimes() {
    const date = document.getElementById("availability-block-date").value;
    const select = document.getElementById("availability-block-time");
    if (!date) return;
    if (document.getElementById("availability-block-hours").value === "all_day") {
      select.replaceChildren(new Option("Todo el día", "00:00"));
      select.value = "00:00";
      select.disabled = true;
      return;
    }
    select.disabled = true;
    const response = await fetch(window.apiUrl(`/api/v1/slots?date=${encodeURIComponent(date)}&hours=1`));
    const result = await readApiResponse(response, "No se pudieron cargar los horarios");
    select.replaceChildren();
    for (const slot of result.slots) {
      const option = new Option(slot.available ? slot.timeSlot : `${slot.timeSlot} · Ocupado`, slot.timeSlot);
      option.disabled = !slot.available;
      select.add(option);
    }
    select.value = result.slots.find(slot => slot.available)?.timeSlot || "";
  }

  async function loadAvailabilityBlocks() {
    const month = document.getElementById("availability-block-date").value.slice(0, 7);
    const list = document.getElementById("availability-block-list");
    if (!month) return;
    const response = await fetch(window.apiUrl(`/api/v1/admin/availability-blocks?month=${encodeURIComponent(month)}`), {
      credentials: "same-origin"
    });
    const result = await readApiResponse(response, "No se pudieron cargar los bloqueos");
    list.replaceChildren();
    if (!result.items.length) {
      const empty = document.createElement("p");
      empty.className = "availability-block-empty";
      empty.textContent = "No hay horarios bloqueados este mes.";
      list.append(empty);
      return;
    }
    for (const block of result.items) {
      const item = document.createElement("article");
      item.className = "availability-block-item";
      const details = document.createElement("div");
      const title = document.createElement("strong");
      const reason = document.createElement("span");
      const date = new Date(`${block.date}T12:00:00`).toLocaleDateString("es-VE", { dateStyle: "medium" });
      title.textContent = block.allDay ? `${date} · Todo el día` : `${date} · ${block.timeSlot} · ${block.durationHours} h`;
      reason.textContent = block.reason || "No disponible";
      details.append(title, reason);
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "icon-button";
      remove.dataset.removeBlock = block.id;
      remove.setAttribute("aria-label", "Liberar horario bloqueado");
      remove.title = "Liberar horario";
      remove.innerHTML = '<i data-lucide="calendar-check"></i>';
      item.append(details, remove);
      list.append(item);
    }
    lucide.createIcons({ nodes: list.querySelectorAll("[data-lucide]") });
  }

  document.getElementById("open-availability-block").addEventListener("click", async () => {
    availabilityBlockForm.reset();
    document.getElementById("availability-block-error").textContent = "";
    const tomorrow = new Date();
    tomorrow.setDate(tomorrow.getDate() + 1);
    const date = `${tomorrow.getFullYear()}-${String(tomorrow.getMonth() + 1).padStart(2, "0")}-${String(tomorrow.getDate()).padStart(2, "0")}`;
    document.getElementById("availability-block-date").min = date;
    document.getElementById("availability-block-date").value = date;
    availabilityBlockModal.classList.remove("hidden");
    availabilityBlockModal.classList.add("flex");
    try {
      await Promise.all([loadBlockableTimes(), loadAvailabilityBlocks()]);
    } catch (error) {
      document.getElementById("availability-block-error").textContent = error.message;
    }
  });
  document.getElementById("close-availability-block").addEventListener("click", closeAvailabilityBlock);
  document.getElementById("cancel-availability-block").addEventListener("click", closeAvailabilityBlock);
  availabilityBlockModal.addEventListener("click", event => {
    if (event.target === availabilityBlockModal) closeAvailabilityBlock();
  });
  document.getElementById("availability-block-date").addEventListener("change", async () => {
    try {
      await Promise.all([loadBlockableTimes(), loadAvailabilityBlocks()]);
    } catch (error) {
      document.getElementById("availability-block-error").textContent = error.message;
    }
  });
  document.getElementById("availability-block-hours").addEventListener("change", async () => {
    try {
      await loadBlockableTimes();
    } catch (error) {
      document.getElementById("availability-block-error").textContent = error.message;
    }
  });
  document.getElementById("availability-block-list").addEventListener("click", async event => {
    const remove = event.target.closest("[data-remove-block]");
    if (!remove) return;
    remove.disabled = true;
    try {
      const response = await fetch(window.apiUrl(`/api/v1/admin/availability-blocks/${encodeURIComponent(remove.dataset.removeBlock)}`), {
        method: "DELETE",
        credentials: "same-origin",
        headers: csrfHeaders()
      });
      await readApiResponse(response, "No se pudo liberar el horario");
      await Promise.all([loadAvailabilityBlocks(), loadBlockableTimes()]);
    } catch (error) {
      document.getElementById("availability-block-error").textContent = error.message;
      remove.disabled = false;
    }
  });
  availabilityBlockForm.addEventListener("submit", async event => {
    event.preventDefault();
    const button = document.getElementById("submit-availability-block");
    const error = document.getElementById("availability-block-error");
    error.textContent = "";
    button.disabled = true;
    const formData = new FormData(availabilityBlockForm);
    try {
      const response = await fetch(window.apiUrl("/api/v1/admin/availability-blocks/create"), {
        method: "POST",
        credentials: "same-origin",
        headers: csrfHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({
          date: formData.get("date"),
          timeSlot: formData.get("timeSlot"),
          durationHours: formData.get("durationHours") === "all_day" ? 24 : Number(formData.get("durationHours")),
          allDay: formData.get("durationHours") === "all_day",
          reason: formData.get("reason")
        })
      });
      await readApiResponse(response, "No se pudo bloquear el horario");
      await Promise.all([loadAvailabilityBlocks(), loadBlockableTimes()]);
    } catch (blockError) {
      error.textContent = blockError.message;
    } finally {
      button.disabled = false;
    }
  });

  document.querySelectorAll("#calendar-filters [data-filter]").forEach(button => {
    button.addEventListener("click", () => {
      document.querySelectorAll("#calendar-filters [data-filter]").forEach(item => item.classList.remove("active"));
      button.classList.add("active");
      calendarFilter = button.dataset.filter;
      renderCalendar();
    });
  });

  document.getElementById("calendar-prev").addEventListener("click", () => {
    calendarDate = new Date(calendarDate.getFullYear(), calendarDate.getMonth() - 1, 1);
    renderCalendar();
  });
  document.getElementById("calendar-next").addEventListener("click", () => {
    calendarDate = new Date(calendarDate.getFullYear(), calendarDate.getMonth() + 1, 1);
    renderCalendar();
  });
  document.getElementById("calendar-today").addEventListener("click", () => {
    calendarDate = new Date();
    renderCalendar();
  });

  document.querySelectorAll("[data-agenda-view]").forEach(button => button.addEventListener("click", () => {
    agendaDisplay = button.dataset.agendaView;
    document.querySelectorAll("[data-agenda-view]").forEach(control => control.setAttribute("aria-pressed", String(control === button)));
    renderCalendar();
  }));

  function parseLocalDate(dateString) {
    const [year, month, day] = dateString.split("-").map(Number);
    return new Date(year, month - 1, day);
  }

  function startOfWeek(date) {
    const copy = new Date(date.getFullYear(), date.getMonth(), date.getDate());
    const day = copy.getDay();
    copy.setDate(copy.getDate() - ((day + 6) % 7));
    copy.setHours(0, 0, 0, 0);
    return copy;
  }

  function filterReservationsForCalendar(item) {
    if (calendarFilter === "ALL") return true;
    const now = new Date();
    const date = parseLocalDate(item.date);
    const hoursUntil = (date - now) / 36e5;
    if (calendarFilter === "EXPIRING") {
      const expiry = Number(item.expiresAt) * 1000;
      const hoursUntilExpiry = (expiry - now.getTime()) / 36e5;
      return item.status === "PENDIENTE_APROBACION" && hoursUntilExpiry >= 0 && hoursUntilExpiry < 24;
    }
    if (calendarFilter === "48H") return hoursUntil >= 0 && hoursUntil < 48;
    if (calendarFilter === "WEEK") {
      const start = startOfWeek(now);
      const end = new Date(start); end.setDate(end.getDate() + 7);
      return date >= start && date < end;
    }
    if (calendarFilter === "NEXT_WEEK") {
      const start = startOfWeek(now); start.setDate(start.getDate() + 7);
      const end = new Date(start); end.setDate(end.getDate() + 7);
      return date >= start && date < end;
    }
    if (calendarFilter === "ARCHIVE") return ["ENTREGADO", "COMPLETED"].includes(item.status);
    return true;
  }

  function renderCalendar() {
    const calendar = document.getElementById("master-calendar");
    const title = document.getElementById("calendar-title");
    const year = calendarDate.getFullYear();
    const month = calendarDate.getMonth();
    const monthName = calendarDate.toLocaleDateString("es-ES", { month:"long", year:"numeric" });
    title.textContent = monthName.charAt(0).toUpperCase() + monthName.slice(1);

    const first = new Date(year, month, 1);
    const mondayOffset = (first.getDay() + 6) % 7;
    const gridStart = new Date(year, month, 1 - mondayOffset);
    const filtered = reservations.filter(filterReservationsForCalendar);
    calendar.classList.toggle("is-list", agendaDisplay === "list");
    document.querySelector(".calendar-weekdays").hidden = agendaDisplay === "list";
    const dayCount = new Date(year, month + 1, 0).getDate();
    const visibleDays = Math.ceil((mondayOffset + dayCount) / 7) * 7;
    let html = "";

    for (let index = 0; index < visibleDays; index++) {
      const date = new Date(gridStart);
      date.setDate(gridStart.getDate() + index);
      const dateKey = `${date.getFullYear()}-${String(date.getMonth()+1).padStart(2,"0")}-${String(date.getDate()).padStart(2,"0")}`;
      const isToday = date.toDateString() === new Date().toDateString();
      const otherMonth = date.getMonth() !== month;
      const events = filtered.filter(item => item.date === dateKey);
      if (agendaDisplay === "list" && (!events.length || otherMonth)) continue;
      const label = agendaDisplay === "list" ? date.toLocaleDateString("es-VE", {weekday: "short", day: "numeric", month: "short"}) : date.getDate();
      html += `<div class="calendar-day${otherMonth ? " other-month" : ""}${isToday ? " today" : ""}"><span class="day-number">${label}</span>`;
      html += events.map(item => {
        const paymentState = item.payments?.some(payment => payment.status === "PENDIENTE_EFECTIVO")
          ? { label:"Efectivo pendiente", className:"payment-review" }
          : item.payments?.some(payment => payment.status === "PAGADO_EFECTIVO")
            ? { label:"Efectivo recibido", className:"payment-approved" }
            : item.payments?.some(payment => payment.status === "review")
          ? { label:"Pago por revisar", className:"payment-review" }
          : item.payments?.some(payment => payment.status === "succeeded")
            ? { label:"Abono aprobado", className:"payment-approved" }
            : item.payments?.some(payment => payment.status === "failed")
              ? { label:"Pago rechazado", className:"payment-rejected" }
              : { label:"", className:item.status.toLowerCase() };
        const paymentLabel = paymentState.label ? ` · ${paymentState.label}` : "";
        const demoLabel = item.isDemo ? " · DEMO" : "";
        const reviewLabel = item.status === "PENDIENTE_APROBACION" ? " · En revisión" : "";
        const usd = Number(item.totalAmount) || 0;
        const safe = value => String(value ?? "").replace(/[&<>"']/g, character => ({ "&":"&amp;", "<":"&lt;", ">":"&gt;", "\"":"&quot;", "'":"&#39;" }[character]));
        const identity = `Cédula ${item.cedula || "sin registrar"} · ${item.whatsappVerified ? "WhatsApp verificado" : "WhatsApp sin verificar"}`;
        const description = `${item.time} · ${item.name} · ${item.service} · $${usd} USD${paymentLabel} · ${identity}`;
        return `<button class="calendar-event ${paymentState.className}" data-appointment="${safe(item.id)}" title="${safe(description)}" aria-label="${safe(description)}"><b>${safe(item.time)} · ${safe(item.name)}${demoLabel}</b><span>${safe(item.service)}${safe(reviewLabel)} · $${usd} USD${safe(paymentLabel)}</span></button>`;
      }).join("");
      html += "</div>";
    }
    calendar.innerHTML = html || '<p class="workspace-empty">No hay citas para los filtros de este mes.</p>';

    calendar.querySelectorAll(".calendar-event").forEach(button => {
      button.addEventListener("click", () => openAppointmentDetail(button.dataset.appointment));
    });
  }

  document.getElementById("detail-edit-toggle")?.addEventListener("click", event => {
    const button = event.currentTarget;
    const editing = button.getAttribute("aria-pressed") !== "true";
    button.setAttribute("aria-pressed", String(editing));
    button.querySelector("span").textContent = editing ? "Cerrar edición" : "Editar";
    const modal = document.getElementById("appointment-detail-modal");
    modal.classList.toggle("is-editing", editing);
    if (editing) {
      document.getElementById("detail-status")?.focus();
    }
  });

  function openAppointmentDetail(id) {
    const item = reservations.find(reservation => reservation.id === id);
    if (!item) return;
    activeAppointmentId = id;
    document.getElementById("detail-status-error").textContent = "";
    document.getElementById("detail-title").textContent = item.isDemo ? "Reserva DEMO" : `Reserva ${item.id.startsWith("demo") ? "#" + item.id.slice(-1) : "privada"}`;
    const avatarImage = document.getElementById("detail-avatar-image");
    const avatarInitial = document.getElementById("detail-avatar-initial");
    avatarInitial.textContent = item.name.charAt(0).toUpperCase() || "E";
    avatarInitial.hidden = false;
    avatarImage.hidden = true;
    avatarImage.removeAttribute("src");
    avatarImage.onerror = null;
    if (item.pictureUrl) {
      avatarImage.onerror = () => {
        avatarImage.hidden = true;
        avatarInitial.hidden = false;
      };
      avatarImage.src = item.pictureUrl;
      avatarImage.hidden = false;
      avatarInitial.hidden = true;
    }
    document.getElementById("detail-name").textContent = item.name;
    document.getElementById("detail-email").textContent = item.email;
    document.getElementById("detail-phone").textContent = item.phone || "Sin teléfono";
    document.getElementById("detail-cedula").textContent = item.cedula || "Sin registrar";
    const whatsappStatus = document.getElementById("detail-whatsapp-status");
    whatsappStatus.textContent = item.whatsappVerified ? "WhatsApp Verificado" : "WhatsApp sin verificar";
    whatsappStatus.classList.toggle("is-verified", item.whatsappVerified);
    document.getElementById("detail-strikes").textContent = `${item.strikes}${item.bookingBlocked ? " · Bloqueado" : ""}`;
    document.getElementById("detail-service").textContent = item.service;
    document.getElementById("detail-location").textContent = item.location === "exterior" ? "Exterior / locación privada" : "Estudio Eusnolia";
    document.getElementById("detail-source").textContent = item.bookingSource === "admin" ? "Agendada por el estudio" : "Reserva pública";
    document.getElementById("detail-created-by").textContent = item.createdBy || "Cliente";
    document.getElementById("detail-internal-notes").value = item.internalNotes || "";
    document.getElementById("detail-photographer").value = item.assignedStaff?.photographer || "";
    document.getElementById("detail-assistant").value = item.assignedStaff?.assistant || "";
    document.getElementById("detail-editor").value = item.assignedStaff?.editor || "";
    document.getElementById("team-assignment-error").textContent = "";
    document.getElementById("internal-notes-error").textContent = "";
    renderAppointmentHistory(item.history || []);
    renderAdminGalleries(item.galleries || []);
    document.getElementById("detail-gallery-message").textContent = "";
    document.getElementById("detail-datetime").textContent = `${item.date} · ${item.time}`;
    document.getElementById("detail-hours").textContent = `${item.hours} horas`;
    document.getElementById("detail-addons").textContent = item.addons?.length ? item.addons.join(", ") : "Ninguno";
    document.getElementById("detail-total").textContent = `$${Number(item.totalAmount || 0).toLocaleString("es-VE", {minimumFractionDigits: 2, maximumFractionDigits: 2})} USD`;
    document.getElementById("detail-deposit-label").textContent = item.cashDueAtSession ? "Abono" : "Abono 30%";
    document.getElementById("detail-deposit").textContent = item.cashDueAtSession ? "No aplica" : `$${Number(item.depositAmount || 0).toLocaleString("es-VE", {minimumFractionDigits: 2, maximumFractionDigits: 2})}`;
    document.getElementById("detail-balance-label").textContent = item.cashDueAtSession ? "Pago total en efectivo" : "Saldo pendiente";
    document.getElementById("detail-balance").textContent = `$${Number(item.balanceDue || 0).toLocaleString("es-VE", {minimumFractionDigits: 2, maximumFractionDigits: 2})}`;
    renderPaymentReviews(item);

    const statusSelect = document.getElementById("detail-status");
    for (const [value, label] of [
      ["PENDIENTE_APROBACION", "Pendiente de aprobación"],
      ["RECHAZADA", "Rechazada"],
      ["EXPIRADA", "Expirada"],
      ["NO_SHOW", "No-Show"],
    ]) {
      if (![...statusSelect.options].some(option => option.value === value)) statusSelect.add(new Option(label, value));
    }
    statusSelect.value = item.status === "PENDING_DEPOSIT" ? "PENDIENTE" : item.status;
    const statusChip = document.getElementById("detail-status-chip");
    if (statusChip) {
      statusChip.textContent = statusSelect.options[statusSelect.selectedIndex]?.text || item.status;
      statusChip.dataset.status = item.status;
    }
    const statusLabels = {PENDIENTE:"Pendiente de depósito", PENDIENTE_APROBACION:"Pendiente de aprobación", CONFIRMED:"Abono verificado", CONFIRMADA:"Confirmada", EN_SESION:"En sesión", EN_EDICION:"En edición", ENTREGADO:"Entregado", COMPLETED:"Completada", CANCELLED:"Cancelada", NO_SHOW:"No asistió", RECHAZADA:"Rechazada", EXPIRADA:"Expirada", LIBERADO:"Liberado"};
    if (statusChip) statusChip.textContent = statusLabels[item.status] || item.status;

    const quickActions = document.getElementById("detail-quick-actions");
    const isPendingApproval = item.status === "PENDIENTE_APROBACION";
    const sessionEnd = new Date(`${item.date}T${item.time}:00`);
    sessionEnd.setHours(sessionEnd.getHours() + item.hours);
    const canMarkNoShow = ["CONFIRMED", "CONFIRMADA", "EN_SESION"].includes(item.status) && sessionEnd < new Date();
    quickActions.querySelector('[data-quick-status="CONFIRMED"]').hidden = !isPendingApproval;
    quickActions.querySelector('[data-quick-status="RECHAZADA"]').hidden = !isPendingApproval;
    quickActions.querySelector('[data-quick-status="NO_SHOW"]').hidden = !canMarkNoShow;
    quickActions.hidden = !isPendingApproval && !canMarkNoShow;
    document.getElementById("quick-action-error").textContent = "";

    const phone = (item.whatsappPhone || item.phone || "").replace(/[^0-9]/g, "");
    const message = `Hola ${item.name}, recibí tu solicitud de sesión en Estudio Eusnolia para el ${item.date} a las ${item.time}. Servicio: ${item.service}. Total: $${item.totalAmount} USD. Te confirmaré la disponibilidad por este medio.`;
    document.getElementById("detail-whatsapp").href = `https://wa.me/${phone}?text=${encodeURIComponent(message)}`;

    const editButton = document.getElementById("detail-edit-toggle");
    editButton?.setAttribute("aria-pressed", "false");
    editButton?.querySelector("span")?.replaceChildren("Editar");
    document.getElementById("appointment-detail-modal")?.classList.remove("is-editing");
    appointmentModal.classList.remove("hidden");
    appointmentModal.classList.add("flex");
  }

  function renderAdminGalleries(galleries) {
    const container = document.getElementById("detail-gallery-list");
    container.replaceChildren();
    if (!galleries.length) {
      const empty = document.createElement("p");
      empty.className = "gallery-admin-empty";
      empty.textContent = "Todavía no hay galerías publicadas para esta cita.";
      container.append(empty);
      return;
    }
    for (const gallery of galleries) {
      const section = document.createElement("section");
      section.className = "gallery-admin-item admin-albums-gallery-card";
      const heading = document.createElement("div");
      heading.className = "gallery-admin-heading";
      const identity = document.createElement("b");
      identity.textContent = gallery.title || `Galería ${gallery.id.slice(0, 8)}`;
      const expiration = document.createElement("span");
      expiration.textContent = `${gallery.status} · ${gallery.expiresAt
        ? `vence ${new Intl.DateTimeFormat("es-VE", { dateStyle:"medium" }).format(new Date(gallery.expiresAt))}`
        : "acceso permanente"}`;
      heading.append(identity, expiration);
      section.append(heading);

      const manageUrl = `/gestion/albumes/?gallery=${encodeURIComponent(gallery.id)}`;
      const cover = document.createElement("a");
      cover.className = "admin-albums-gallery-cover gallery-admin-cover";
      cover.href = manageUrl;
      if (gallery.images.length) {
        const thumbnail = document.createElement("img");
        thumbnail.src = gallery.images[0].thumbnailUrl;
        thumbnail.alt = `Carátula de ${gallery.title || "álbum privado"}`;
        thumbnail.loading = "lazy";
        cover.append(thumbnail);
      } else {
        cover.textContent = "Sin fotografías";
      }
      section.append(cover);

      const previews = document.createElement("div");
      previews.className = "admin-albums-thumbnails gallery-admin-preview";
      for (const photo of gallery.images.slice(0, 3)) {
        const preview = document.createElement("a");
        preview.href = manageUrl;
        preview.setAttribute("aria-label", "Abrir y administrar álbum");
        const thumbnail = document.createElement("img");
        thumbnail.src = photo.thumbnailUrl;
        thumbnail.alt = "";
        thumbnail.loading = "lazy";
        preview.append(thumbnail);
        previews.append(preview);
      }
      if (gallery.images.length > 3) {
        const more = document.createElement("span");
        more.className = "admin-albums-preview-more";
        more.textContent = "…";
        previews.append(more);
      }
      section.append(previews);

      const manage = document.createElement("a");
      manage.className = "gallery-admin-manage";
      manage.href = manageUrl;
      manage.textContent = "Administrar álbum";
      section.append(manage);
      container.append(section);
    }
  }

  function renderAppointmentHistory(history) {
    const container = document.getElementById("appointment-history-list");
    container.replaceChildren();
    if (!history.length) {
      const empty = document.createElement("p");
      empty.className = "calendar-day-message";
      empty.textContent = "Todavía no hay cambios registrados.";
      container.append(empty);
      return;
    }
    for (const event of history) {
      const row = document.createElement("article");
      row.className = "appointment-history-item";
      const content = document.createElement("div");
      const summary = document.createElement("p");
      const metadata = document.createElement("small");
      summary.textContent = event.summary;
      metadata.textContent = `${event.actor} · ${new Intl.DateTimeFormat("es-VE", { dateStyle: "medium", timeStyle: "short" }).format(new Date(event.createdAt))}`;
      content.append(summary, metadata);
      row.append(content);
      container.append(row);
    }
  }

  function renderPaymentReviews(item) {
    const panel = document.getElementById("detail-payment-review");
    const container = document.getElementById("detail-payment-items");
    const payments = item.payments || [];
    panel.hidden = payments.length === 0;
    container.replaceChildren();
    for (const [kind, url] of Object.entries(item.whatsappLinks || {})) {
      if (!/^https:\/\/wa\.me\/[1-9]\d{6,14}\?text=/.test(url)) continue;
      const contact = document.createElement("a");
      contact.href = url;
      contact.target = "_blank";
      contact.rel = "noopener noreferrer";
      contact.className = "today-button";
      contact.textContent = kind === "confirmation" ? "Confirmacion por WhatsApp" : "Recordatorio por WhatsApp";
      container.append(contact);
    }
    document.getElementById("detail-payment-error").textContent = "";
    if (activeEvidenceUrl) {
      URL.revokeObjectURL(activeEvidenceUrl);
      activeEvidenceUrl = null;
    }

    for (const payment of payments) {
      const article = document.createElement("article");
      article.className = "payment-review-item";
      const summary = document.createElement("p");
      const stateLabels = { review:"Pendiente de revisión", succeeded:"Aprobado", failed:"Rechazado", pending:"Pendiente" };
      const report = payment.reportedAmount ? (window.formatBsAmount?.(payment.reportedAmount) || `${payment.reportedAmount} Bs`) : "Monto no reportado";
      summary.textContent = `Referencia ${payment.transactionRef || "sin referencia"} · ${report} · ${payment.senderBank || "banco no indicado"} · ${payment.senderPhone || "teléfono no indicado"} · ${stateLabels[payment.status] || payment.status}`;
      const deposit = document.createElement("p");
      const expectedVes = payment.expectedAmountVes
        ? ` · Esperado: Bs. ${window.formatBsAmount?.(payment.expectedAmountVes) || payment.expectedAmountVes}`
        : "";
      deposit.textContent = `${payment.status === "review" ? "Abono por validar" : "Abono registrado"}: $${payment.amount} USD${expectedVes}`;
      const preview = document.createElement("div");
      preview.className = "payment-proof-preview";
      const actions = document.createElement("div");
      actions.className = "payment-review-actions";
      if (payment.evidenceAvailable) {
        const evidenceButton = document.createElement("button");
        evidenceButton.type = "button";
        evidenceButton.className = "today-button";
        evidenceButton.dataset.evidenceId = payment.id;
        evidenceButton.textContent = "Ver capture";
        actions.append(evidenceButton);
      }
      article.append(summary, deposit);
      if (payment.reviewNote) {
        const note = document.createElement("p");
        note.textContent = `Nota de revisión: ${payment.reviewNote}`;
        article.append(note);
      }
      if (payment.status === "review") {
        const approveButton = document.createElement("button");
        approveButton.type = "button";
        approveButton.className = "primary-button";
        approveButton.dataset.reviewId = payment.id;
        approveButton.dataset.decision = "approve";
        approveButton.textContent = "Aprobar abono";
        const rejectButton = document.createElement("button");
        rejectButton.type = "button";
        rejectButton.className = "today-button";
        rejectButton.dataset.reviewId = payment.id;
        rejectButton.dataset.decision = "reject";
        rejectButton.textContent = "Rechazar";
        actions.append(approveButton, rejectButton);
      }
      article.append(actions, preview);
      container.append(article);
    }
  }

  document.getElementById("detail-payment-items").addEventListener("click", async event => {
    const evidenceButton = event.target.closest("[data-evidence-id]");
    const reviewButton = event.target.closest("[data-review-id]");
    const error = document.getElementById("detail-payment-error");
    error.textContent = "";
    try {
      if (evidenceButton) {
        const response = await fetch(window.apiUrl(`/api/v1/admin/payments/${encodeURIComponent(evidenceButton.dataset.evidenceId)}/evidence`), {
          credentials: "same-origin"
        });
        if (!response.ok) throw new Error("No se pudo cargar el comprobante.");
        if (activeEvidenceUrl) URL.revokeObjectURL(activeEvidenceUrl);
        activeEvidenceUrl = URL.createObjectURL(await response.blob());
        const image = document.createElement("img");
        image.src = activeEvidenceUrl;
        image.alt = "Capture del pago móvil";
        evidenceButton.closest(".payment-review-item").querySelector(".payment-proof-preview").replaceChildren(image);
      } else if (reviewButton) {
        reviewButton.disabled = true;
        if (reviewButton.dataset.decision === "reject") {
          reviewButton.disabled = false;
          openPaymentRejectDialog(reviewButton.dataset.reviewId);
        } else {
          await applyPaymentReview(reviewButton.dataset.reviewId, "approve");
        }
      }
    } catch (reviewError) {
      error.textContent = reviewError.message;
      if (reviewButton) reviewButton.disabled = false;
    }
  });

  document.getElementById("close-appointment-detail").addEventListener("click", () => {
    closeAppointmentDetail();
  });
  appointmentModal.addEventListener("click", event => {
    if (event.target === appointmentModal) closeAppointmentDetail();
  });

  document.getElementById("detail-gallery-upload-form").addEventListener("submit", async event => {
    event.preventDefault();
    if (!activeAppointmentId) return;
    const form = event.currentTarget;
    const submit = document.getElementById("detail-gallery-upload-submit");
    const message = document.getElementById("detail-gallery-message");
    if (!form.elements.images.files.length) {
      message.textContent = "Selecciona al menos una imagen.";
      return;
    }
    submit.disabled = true;
    message.textContent = "Subiendo imágenes y generando miniaturas…";
    try {
      const response = await fetch(window.apiUrl(`/api/v1/admin/appointments/${encodeURIComponent(activeAppointmentId)}/gallery`), {
        method: "POST",
        credentials: "same-origin",
        headers: csrfHeaders(),
        body: new FormData(form)
      });
      const result = await readApiResponse(response, "No se pudo publicar la galería");
      await loadAdminData();
      openAppointmentDetail(activeAppointmentId);
      document.getElementById("detail-gallery-message").textContent = `Galería publicada. PIN alternativo de acceso: ${result.gallery.pin}.`;
      form.reset();
    } catch (error) {
      message.textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  });

  function closeAppointmentDetail() {
    appointmentModal.classList.add("hidden");
    appointmentModal.classList.remove("flex");
  }

  document.getElementById("save-team-assignment").addEventListener("click", async event => {
    const button = event.currentTarget;
    const error = document.getElementById("team-assignment-error");
    error.textContent = "";
    button.disabled = true;
    try {
      const response = await fetch(window.apiUrl(`/api/v1/admin/appointments/${encodeURIComponent(activeAppointmentId)}/assign`), {
        method: "POST",
        credentials: "same-origin",
        headers: csrfHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({
          photographer: document.getElementById("detail-photographer").value,
          assistant: document.getElementById("detail-assistant").value,
          editor: document.getElementById("detail-editor").value
        })
      });
      await readApiResponse(response, "No se pudo guardar el equipo");
      await loadAdminData();
      openAppointmentDetail(activeAppointmentId);
    } catch (saveError) {
      error.textContent = saveError.message;
    } finally {
      button.disabled = false;
    }
  });

  document.getElementById("save-internal-notes").addEventListener("click", async event => {
    const button = event.currentTarget;
    const error = document.getElementById("internal-notes-error");
    error.textContent = "";
    button.disabled = true;
    try {
      const response = await fetch(window.apiUrl(`/api/v1/admin/appointments/${encodeURIComponent(activeAppointmentId)}/notes`), {
        method: "PATCH",
        credentials: "same-origin",
        headers: csrfHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ notes: document.getElementById("detail-internal-notes").value })
      });
      await readApiResponse(response, "No se pudo guardar la nota interna");
      await loadAdminData();
      openAppointmentDetail(activeAppointmentId);
    } catch (saveError) {
      error.textContent = saveError.message;
    } finally {
      button.disabled = false;
    }
  });

  document.getElementById("detail-quick-actions").addEventListener("click", async event => {
    const button = event.target.closest("[data-quick-status]");
    if (!button || !activeAppointmentId) return;
    const error = document.getElementById("quick-action-error");
    error.textContent = "";
    button.disabled = true;
    try {
      const response = await fetch(window.apiUrl(`/api/v1/admin/appointments/${encodeURIComponent(activeAppointmentId)}/status`), {
        method: "PATCH",
        credentials: "same-origin",
        headers: csrfHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ status: button.dataset.quickStatus })
      });
      await readApiResponse(response, "No se pudo actualizar la cita");
      await loadAdminData();
      openAppointmentDetail(activeAppointmentId);
    } catch (actionError) {
      error.textContent = actionError.message;
    } finally {
      button.disabled = false;
    }
  });

  document.getElementById("detail-status").addEventListener("change", async event => {
    const index = reservations.findIndex(item => item.id === activeAppointmentId);
    if (index < 0) return;
    const requestedStatus = event.target.value;
    const backendStatus = requestedStatus === "PENDIENTE" ? "PENDING_DEPOSIT" : requestedStatus;
    try {
      const response = await fetch(window.apiUrl(`/api/v1/admin/appointments/${encodeURIComponent(activeAppointmentId)}/status`), {
        method:"PATCH",
        headers:csrfHeaders({ "Content-Type":"application/json" }),
        body:JSON.stringify({status:backendStatus})
      });
      await readApiResponse(response, "No se pudo guardar el estado");
    } catch (error) {
      document.getElementById("detail-status-error").textContent = error.message;
      event.target.value = reservations[index].status;
      return;
    }
    await loadAdminData();
    openAppointmentDetail(activeAppointmentId);
  });

  const timeSlots = document.querySelector(".time-slots");
  if (timeSlots) {
    const publicState = document.createElement("div");
    publicState.className = "public-slot-state";
    timeSlots.after(publicState);
  }

  async function loadAdminData() {
    const params = new URLSearchParams();
    const search = document.getElementById("appointment-search").value.trim();
    const status = document.getElementById("calendar-status-filter").value;
    params.set("include_demo", "1");
    if (search) params.set("search", search);
    if (status) params.set("status", status);
    const query = params.size ? `?${params}` : "";
    const [appointmentResponse, kpiResponse] = await Promise.all([
      fetch(window.apiUrl(`/api/v1/admin/appointments${query}`), { credentials: "same-origin" }),
      fetch(window.apiUrl("/api/v1/admin/kpis"), { credentials: "same-origin" })
    ]);
    const [result, metrics] = await Promise.all([
      readApiResponse(appointmentResponse, "No se pudieron cargar las reservas"),
      readApiResponse(kpiResponse, "No se pudieron cargar las métricas")
    ]);
    if (!Array.isArray(result.items)) throw new Error("La API devolvió una lista de reservas inválida.");
    const metricValues = [
      new Intl.NumberFormat("es-VE", { style:"currency", currency:"VES", maximumFractionDigits:0 }).format(metrics.monthlyIncome),
      String(metrics.activeAppointments),
      String(metrics.pendingAppointments),
      `${metrics.conversion}%`
    ];
    document.querySelectorAll(".kpi strong").forEach((element, index) => {
      if (metricValues[index] !== undefined) element.textContent = metricValues[index];
    });
    ["Pagos recibidos este mes", "Reservas vigentes", "Esperan abono", "Confirmadas / solicitadas"].forEach((note, index) => {
      const element = document.querySelectorAll(".kpi small")[index];
      if (element) element.textContent = note;
    });
    const series = metrics.monthlySeries || [];
    const chart = document.querySelector(".chart-panel .chart-wrap svg");
    const bookingChart = document.getElementById("admin-booking-chart");
    const chartTitle = document.querySelector(".chart-panel h2");
    const legend = document.querySelector(".chart-legend");
    const chartSubtitle = document.querySelector(".chart-panel .panel-heading p");
    if (chart && series.length) {
      const maxIncome = Math.max(...series.map(item => item.income), 1);
      const points = series.map((item, index) => ({
        x: 60 + index * 156,
        y: 218 - (item.income / maxIncome) * 168,
        ...item
      }));
      const linePath = points.map((point, index) => `${index ? "L" : "M"}${point.x} ${point.y}`).join(" ");
      const areaPath = `${linePath} L${points.at(-1).x} 220 L${points[0].x} 220 Z`;
      const grid = [50, 92, 134, 176, 220].map(y => `<line x1="40" y1="${y}" x2="860" y2="${y}"/>`).join("");
      chart.innerHTML = `<defs><linearGradient id="chartFill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#d1b58d" stop-opacity=".2"/><stop offset="1" stop-color="#d1b58d" stop-opacity="0"/></linearGradient></defs><g class="grid-lines">${grid}</g><path d="${areaPath}" fill="url(#chartFill)"/><path d="${linePath}" fill="none" stroke="#d1b58d" stroke-width="3"/><g fill="#d1b58d">${points.map(point => `<circle cx="${point.x}" cy="${point.y}" r="4"/>`).join("")}</g><g fill="#77746f" font-size="10" text-anchor="middle">${points.map(point => `<text x="${point.x}" y="250">${point.month}</text>`).join("")}</g>`;
      chart.setAttribute("viewBox", "0 0 900 260");
      if (chartTitle) chartTitle.textContent = "Ingresos confirmados";
      if (legend) legend.innerHTML = '<span><i class="revenue-dot"></i>Pagos recibidos</span>';
      if (chartSubtitle) chartSubtitle.textContent = "Pagos recibidos por mes";
    }
    if (bookingChart && series.length) {
      const maxAppointments = Math.max(...series.map(item => item.appointments || 0), 1);
      const bars = series.map((item, index) => {
        const x = 60 + index * 156;
        const height = ((item.appointments || 0) / maxAppointments) * 168;
        return { ...item, x, y: 220 - height, height };
      });
      const grid = [50, 92, 134, 176, 220].map(y => `<line x1="40" y1="${y}" x2="860" y2="${y}"/>`).join("");
      bookingChart.innerHTML = `<g class="grid-lines">${grid}</g><g fill="#8fb8aa">${bars.map(bar => `<rect x="${bar.x - 26}" y="${bar.y}" width="52" height="${bar.height}" rx="2"/><text x="${bar.x}" y="${Math.max(14, bar.y - 7)}" text-anchor="middle" fill="#77746f" font-size="10">${bar.appointments || 0}</text>`).join("")}</g><g fill="#77746f" font-size="10" text-anchor="middle">${bars.map(bar => `<text x="${bar.x}" y="250">${bar.month}</text>`).join("")}</g>`;
    }
    const merged = result.items.map(item => ({
      id:item.id,
      name:item.client?.name || "Cliente",
      email:item.client?.email || "Sin correo",
      phone:item.client?.phone || "",
      cedula:item.client?.cedula || "",
      whatsappVerified:Boolean(item.client?.whatsappVerified),
      whatsappPhone:item.client?.whatsappPhone || "",
      strikes:Number(item.client?.strikes) || 0,
      bookingBlocked:Boolean(item.client?.bookingBlocked),
      pictureUrl:item.client?.pictureUrl || "",
      service:item.serviceName || item.serviceId,
      date:item.date,
      time:item.timeSlot,
      hours:item.selectedHours || 1,
      location:item.location || "studio",
      bookingSource:item.bookingSource || "public",
      cashDueAtSession:Boolean(item.cashDueAtSession),
      isDemo:Boolean(item.isDemo),
      createdBy:item.createdBy || "",
      internalNotes:item.internalNotes || "",
      assignedStaff:item.assignedStaff || {},
      galleries:item.galleries || [],
      history:item.history || [],
      addons:(item.addonIds || []).map(id => ({makeup:"Maquillaje profesional",drone:"Drone 4K",express:"Entrega express",raw:"Licencia RAW"}[id] || id)),
      totalAmount:item.totalAmount,
      totalAmountVes:item.totalAmountVes,
      depositAmount:item.depositAmount,
      balanceDue:item.balanceDue,
      status:item.status === "PENDING_DEPOSIT" ? "PENDIENTE" : item.status,
      expiresAt:item.expiresAt,
      payments:item.payments || []
    }));
    reservations = merged;
    saveReservations(reservations);
    renderPaymentBoard();
    renderCalendar();
  }

  function paymentRecords() {
    return reservations.flatMap(appointment => (appointment.payments || []).map(payment => ({
      ...payment,
      appointment
    })));
  }

  function renderPaymentBoard() {
    if (!document.querySelector(".payment-kanban-grid")) return;
    const lanes = {
      review: document.getElementById("payment-list-review"),
      rejected: document.getElementById("payment-list-rejected"),
      approved: document.getElementById("payment-list-approved")
    };
    const grouped = { review: [], rejected: [], approved: [] };
    for (const payment of paymentRecords()) {
      const lane = payment.status === "review" || payment.status === "pending" ? "review"
        : payment.status === "failed" ? "rejected"
          : payment.status === "succeeded" ? "approved" : null;
      if (lane) grouped[lane].push(payment);
    }

    for (const [lane, container] of Object.entries(lanes)) {
      container.replaceChildren();
      document.getElementById(`payment-count-${lane}`).textContent = String(grouped[lane].length);
      if (!grouped[lane].length) {
        const empty = document.createElement("p");
        empty.className = "payment-lane-empty";
        empty.textContent = lane === "review" ? "No hay comprobantes pendientes." : "Sin pagos en esta columna.";
        container.append(empty);
      }
      for (const payment of grouped[lane]) {
        const card = document.createElement("article");
        card.className = "payment-kanban-card";
        card.draggable = lane === "review";
        card.dataset.paymentId = payment.id;
        card.dataset.appointmentId = payment.appointment.id;
        const client = document.createElement("b");
        client.textContent = payment.appointment.name;
        const service = document.createElement("span");
        service.textContent = `${payment.appointment.service} · ${payment.appointment.date} · ${payment.appointment.time}`;
        const reference = document.createElement("span");
        reference.textContent = `Ref. ${payment.transactionRef || "sin referencia"} · ${payment.reportedAmount ? window.formatBsAmount?.(payment.reportedAmount) || `${payment.reportedAmount} Bs` : "monto no reportado"}`;
        const bank = document.createElement("span");
        bank.textContent = `${payment.senderBank || "Banco no indicado"} · ${payment.senderPhone || "Teléfono no indicado"}`;
        const bookingButton = document.createElement("button");
        bookingButton.type = "button";
        bookingButton.dataset.openAppointment = payment.appointment.id;
        bookingButton.textContent = "Abrir reserva y capture";
        card.append(client, service, reference, bank, bookingButton);
        container.append(card);
      }
    }
  }

  function whatsappNumber(phone) {
    let digits = (phone || "").replace(/\D/g, "");
    if (digits.startsWith("0")) digits = `58${digits.slice(1)}`;
    else if (digits.length === 10 && digits.startsWith("4")) digits = `58${digits}`;
    return digits;
  }

  function paymentDecisionMessage(payment, decision, note) {
    const appointment = payment.appointment;
    const client = appointment.name;
    const date = new Date(`${appointment.date}T12:00:00`).toLocaleDateString("es-VE", {
      weekday: "long", day: "numeric", month: "long", year: "numeric"
    });
    const amount = payment.reportedAmount ? window.formatBsAmount?.(payment.reportedAmount) || `${payment.reportedAmount} Bs` : "el monto reportado";
    if (decision === "approve") {
      return `Hola ${client}, confirmamos tu abono de ${amount} (referencia ${payment.transactionRef}). Tu cita quedó aprobada para ${date} a las ${appointment.time}. Servicio: ${appointment.service}, duración: ${appointment.hours} h. Total: $${appointment.totalAmount} USD; abono registrado: $${payment.amount} USD; saldo pendiente: $${appointment.balanceDue} USD. ¡Gracias por reservar con Eusnolia Fotografía!`;
    }
    const rejectionReason = note.trim().replace(/[.!?]+$/, "");
    return `Hola ${client}, revisamos tu comprobante de Pago Móvil (referencia ${payment.transactionRef}) por ${amount}, pero no pudimos aprobarlo. Motivo: ${rejectionReason}. Tu reserva para ${date} a las ${appointment.time} (${appointment.service}) sigue pendiente. Por favor, contáctanos para corregirlo o coordinar otro pago.`;
  }

  function setPaymentBoardNotice(message, payment, decision, note = "") {
    const notice = document.getElementById("admin-agenda-notice");
    if (!notice) return;
    notice.replaceChildren();
    const text = document.createElement("span");
    text.textContent = message;
    notice.append(text);
    const number = whatsappNumber(payment.appointment.phone);
    if (number) {
      const link = document.createElement("a");
      link.href = `https://wa.me/${number}?text=${encodeURIComponent(paymentDecisionMessage(payment, decision, note))}`;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = "Abrir WhatsApp con mensaje";
      notice.append(link);
    }
    notice.hidden = false;
  }

  async function applyPaymentReview(paymentId, decision, note = "") {
    const payment = paymentRecords().find(item => item.id === paymentId);
    if (!payment) throw new Error("No encontramos el comprobante seleccionado.");
    const response = await fetch(window.apiUrl(`/api/v1/admin/payments/${encodeURIComponent(paymentId)}/review`), {
      method: "POST",
      headers: csrfHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ decision, note })
    });
    await readApiResponse(response, "No se pudo revisar el comprobante");
    await loadAdminData();
    const updatedPayment = paymentRecords().find(item => item.id === paymentId) || payment;
    const decisionLabel = decision === "approve" ? "Pago aprobado." : "Pago rechazado y justificación registrada.";
    setPaymentBoardNotice(decisionLabel, updatedPayment, decision, note);
    if (activeAppointmentId === payment.appointment.id && !appointmentModal.classList.contains("hidden")) {
      openAppointmentDetail(activeAppointmentId);
    }
  }

  function openPaymentRejectDialog(paymentId) {
    pendingRejectPaymentId = paymentId;
    document.getElementById("payment-reject-note").value = "";
    document.getElementById("payment-reject-error").textContent = "";
    const modal = document.getElementById("payment-reject-modal");
    modal.classList.remove("hidden");
    modal.classList.add("flex");
    document.getElementById("payment-reject-note").focus();
  }

  function closePaymentRejectDialog() {
    const modal = document.getElementById("payment-reject-modal");
    if (!modal || modal.classList.contains("hidden")) return;
    modal.classList.add("hidden");
    modal.classList.remove("flex");
    pendingRejectPaymentId = null;
  }

  document.getElementById("close-payment-reject").addEventListener("click", closePaymentRejectDialog);
  document.getElementById("cancel-payment-reject").addEventListener("click", closePaymentRejectDialog);
  document.getElementById("payment-reject-modal").addEventListener("click", event => {
    if (event.target === event.currentTarget) closePaymentRejectDialog();
  });
  document.getElementById("confirm-payment-reject").addEventListener("click", async event => {
    const submitButton = event.currentTarget;
    const note = document.getElementById("payment-reject-note").value.trim();
    const error = document.getElementById("payment-reject-error");
    if (!note) {
      error.textContent = "Escribe el motivo antes de confirmar el rechazo.";
      document.getElementById("payment-reject-note").focus();
      return;
    }
    submitButton.disabled = true;
    try {
      await applyPaymentReview(pendingRejectPaymentId, "reject", note);
      closePaymentRejectDialog();
    } catch (reviewError) {
      error.textContent = reviewError.message;
    } finally {
      submitButton.disabled = false;
    }
  });

  const paymentBoard = document.querySelector(".payment-kanban-grid");
  if (paymentBoard) {
  paymentBoard.addEventListener("click", event => {
    const button = event.target.closest("[data-open-appointment]");
    if (button) openAppointmentDetail(button.dataset.openAppointment);
  });
  paymentBoard.addEventListener("dragstart", event => {
    const card = event.target.closest(".payment-kanban-card[draggable='true']");
    if (!card) return;
    draggedPaymentId = card.dataset.paymentId;
    event.dataTransfer.setData("text/plain", draggedPaymentId);
    event.dataTransfer.effectAllowed = "move";
  });
  paymentBoard.addEventListener("dragover", event => {
    const lane = event.target.closest(".payment-lane");
    if (!lane) return;
    event.preventDefault();
    lane.classList.add("is-drop-target");
  });
  paymentBoard.addEventListener("dragleave", event => {
    const lane = event.target.closest(".payment-lane");
    if (lane && !lane.contains(event.relatedTarget)) lane.classList.remove("is-drop-target");
  });
  paymentBoard.addEventListener("drop", async event => {
    const lane = event.target.closest(".payment-lane");
    if (!lane) return;
    event.preventDefault();
    paymentBoard.querySelectorAll(".payment-lane").forEach(item => item.classList.remove("is-drop-target"));
    const paymentId = event.dataTransfer.getData("text/plain") || draggedPaymentId;
    draggedPaymentId = null;
    if (lane.dataset.paymentLane === "review") return;
    const decision = lane.dataset.paymentLane === "approved" ? "approve" : "reject";
    if (decision === "approve") {
      try {
        await applyPaymentReview(paymentId, decision);
      } catch (error) {
        const notice = document.getElementById("admin-agenda-notice");
        notice.textContent = error.message;
        notice.hidden = false;
      }
    } else {
      openPaymentRejectDialog(paymentId);
    }
  });
  }

  window.addEventListener("eusnolia:reservation-created", event => {
    reservations = [...reservations.filter(item => item.id !== event.detail.id), event.detail];
    saveReservations(reservations);
    if (!adminView.classList.contains("hidden")) renderCalendar();
  });

  if (window.ADMIN_AUTHENTICATED) {
    if (new URLSearchParams(window.location.search).get("new") === "1") {
      openAssistedBooking().catch(error => {document.getElementById("assisted-booking-error").textContent = error.message;});
      const url = new URL(window.location.href);
      url.searchParams.delete("new");
      history.replaceState(history.state, "", url);
    }
    loadAdminData().then(() => {
      const url = new URL(window.location.href);
      const appointment = url.searchParams.get("appointment") || "";
      if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(appointment)) return;
      if (reservations.some(item => item.id === appointment)) {
        openAppointmentDetail(appointment);
      } else {
        const notice = document.getElementById("admin-agenda-notice");
        if (notice) {
          notice.textContent = "No se encontró la reserva solicitada.";
          notice.hidden = false;
        }
      }
      url.searchParams.delete("appointment");
      history.replaceState(history.state, "", url);
    }).catch(error => {
      const notice = document.getElementById("admin-agenda-notice");
      if (!notice) return;
      notice.textContent = error.message;
      notice.hidden = false;
    });
  }
})();
