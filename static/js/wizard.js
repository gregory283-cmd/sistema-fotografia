(() => {
  const stepTitles = ["Elige tu sesión", "Fecha y horario", "Detalles y confirmación"];
  const timeSlots = ["09:00", "10:00", "11:00", "12:30", "14:00", "15:00", "16:30", "18:00"];
  const cache = new Map();
  const pendingMonths = new Map();
  let currentStep = 1;
  let wizardMonth = new Date(new Date().getFullYear(), new Date().getMonth(), 1);
  let publicMonth = new Date(new Date().getFullYear(), new Date().getMonth(), 1);
  let selectedCalendarDay = null;
  let selectedCalendarTime = "";
  let publicSelectedDay = null;
  const publicCalendarModal = document.getElementById("public-calendar-modal");

  function monthKey(date) {
    return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}`;
  }

  function dateKey(date) {
    return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
  }

  function parseDate(value) {
    const [year, month, day] = value.split("-").map(Number);
    return new Date(year, month - 1, day);
  }

  function monthLabel(date) {
    const value = date.toLocaleDateString("es-ES", { month: "long", year: "numeric" });
    return value.charAt(0).toUpperCase() + value.slice(1);
  }

  async function getMonthData(date) {
    const key = `${monthKey(date)}-${state.hours}`;
    if (cache.has(key)) return cache.get(key);
    if (pendingMonths.has(key)) return pendingMonths.get(key);
    const request = (async () => {
    const storageKey = `eusnolia_public_calendar_${key}`;
    let cached = null;
    try {
      const value = JSON.parse(localStorage.getItem(storageKey) || "null");
      if (Array.isArray(value?.days)) cached = value;
    } catch (_) {}

    let lastError;
    for (let attempt = 0; attempt < 3; attempt++) {
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 8000);
      try {
        const response = await fetch(window.apiUrl(`/api/v1/calendar?month=${monthKey(date)}&hours=${state.hours}`), { cache:"no-store", signal:controller.signal });
        const body = await response.text();
        let result;
        try {
          result = JSON.parse(body);
        } catch (_) {
          throw new Error(response.status === 503
            ? "El servicio de agenda no está disponible. Inténtalo de nuevo en unos segundos."
            : `Respuesta de calendario no válida (HTTP ${response.status}).`);
        }
        if (!response.ok) throw new Error(result.error || `Calendario no disponible (HTTP ${response.status}).`);
        if (!Array.isArray(result.days)) throw new Error("La respuesta de calendario no contiene los días del mes.");
        cache.set(key, result);
        try { localStorage.setItem(storageKey, JSON.stringify(result)); } catch (_) {}
        return result;
      } catch (error) {
        lastError = error.name === "AbortError" ? new Error("La agenda tardó demasiado en responder.") : error;
        if (attempt < 2) await new Promise(resolve => setTimeout(resolve, 180 * (attempt + 1)));
      } finally {
        clearTimeout(timeout);
      }
    }
    if (cached) return { ...cached, stale:true };
    const dayCount = new Date(date.getFullYear(), date.getMonth() + 1, 0).getDate();
    const unavailable = Array.from({ length:dayCount }, (_, index) => ({
      date:dateKey(new Date(date.getFullYear(), date.getMonth(), index + 1)),
      status:"Sin conexión", availableCount:0, occupiedRanges:[], slots:[]
    }));
    return { month:monthKey(date), days:unavailable, unavailable:true, error:lastError?.message || "No se pudo conectar con el calendario." };
    })();
    pendingMonths.set(key, request);
    try {
      return await request;
    } finally {
      pendingMonths.delete(key);
    }
  }

  function statusClass(status) {
    if (status === "Disponible") return "available";
    if (status === "Limitado") return "limited";
    if (status === "Cerrado") return "closed";
    return "full";
  }

  function dayCell(day, date, isCurrentMonth, onPick, selectedDate = state.selectedDate) {
    const status = isCurrentMonth ? day?.status || "Cerrado" : "Cerrado";
    const classes = ["calendar-date", statusClass(status)];
    if (!isCurrentMonth) classes.push("other-month");
    if (selectedDate === dateKey(date)) classes.push("selected");
    const disabled = !isCurrentMonth || !["Disponible", "Limitado"].includes(status) || date < new Date(new Date().setHours(0, 0, 0, 0));
    const stateLabel = status === "Disponible" ? `${day?.availableCount || 0} libres` : status === "Limitado" ? `${day?.availableCount || 0} horarios` : status;
    return `<button type="button" class="${classes.join(" ")}" data-date="${dateKey(date)}" ${disabled ? "disabled" : ""} aria-label="${dateKey(date)}: ${status}"><i class="day-glow"></i><span class="date-number">${date.getDate()}</span><span class="date-state">${stateLabel}</span></button>`;
  }

  async function renderCalendarGrid(date, gridId, titleId, onPick, selectedDate = state.selectedDate) {
    const grid = document.getElementById(gridId);
    const title = document.getElementById(titleId);
    if (!grid || !title) return;
    title.textContent = monthLabel(date);
    grid.innerHTML = '<div class="calendar-loading">Cargando disponibilidad…</div>';
    try {
      const calendar = await getMonthData(date);
      const byDate = new Map(calendar.days.map(day => [day.date, day]));
      const firstDay = new Date(date.getFullYear(), date.getMonth(), 1);
      const mondayOffset = (firstDay.getDay() + 6) % 7;
      const start = new Date(date.getFullYear(), date.getMonth(), 1 - mondayOffset);
      const cells = [];
      for (let index = 0; index < 42; index++) {
        const dayDate = new Date(start);
        dayDate.setDate(start.getDate() + index);
        const isCurrentMonth = dayDate.getMonth() === date.getMonth();
        cells.push(dayCell(byDate.get(dateKey(dayDate)), dayDate, isCurrentMonth, onPick, selectedDate));
      }
      grid.innerHTML = cells.join("");
      const statusId = `${gridId}-status`;
      let statusMessage = document.getElementById(statusId);
      if (!statusMessage) {
        statusMessage = document.createElement("p");
        statusMessage.id = statusId;
        statusMessage.className = "calendar-error";
        statusMessage.setAttribute("role", "status");
        grid.before(statusMessage);
      }
      if (calendar.unavailable) {
        statusMessage.textContent = "";
        statusMessage.append(document.createTextNode(`${calendar.error || "Sin conexión con la agenda."} `));
        const retry = document.createElement("button");
        retry.type = "button";
        retry.className = "calendar-retry";
        retry.textContent = "Reintentar";
        statusMessage.append(retry);
        statusMessage.classList.remove("hidden");
        retry.addEventListener("click", () => {
          cache.delete(`${monthKey(date)}-${state.hours}`);
          renderCalendarGrid(date, gridId, titleId, onPick);
        });
      } else {
        statusMessage.textContent = calendar.stale ? "Mostrando disponibilidad guardada. No se pudo actualizar en este momento." : "";
        statusMessage.classList.toggle("hidden", !calendar.stale);
      }
      grid.querySelectorAll(".calendar-date:not(:disabled)").forEach(button => {
        button.addEventListener("click", () => onPick(button.dataset.date, byDate.get(button.dataset.date)));
      });
    } catch (error) {
      const statusId = `${gridId}-status`;
      let statusMessage = document.getElementById(statusId);
      if (!statusMessage) {
        statusMessage = document.createElement("p");
        statusMessage.id = statusId;
        statusMessage.className = "calendar-error";
        statusMessage.setAttribute("role", "alert");
        grid.before(statusMessage);
      }
      statusMessage.textContent = error.message || "No se pudo cargar el calendario.";
    }
  }

  function formatTime(value) {
    const [hours, minutes] = value.split(":").map(Number);
    const period = hours >= 12 ? "PM" : "AM";
    const hour12 = hours % 12 || 12;
    return `${String(hour12).padStart(2, "0")}:${String(minutes).padStart(2, "0")} ${period}`;
  }

  function intervalLabel(start, end) {
    return `${formatTime(start)} - ${formatTime(end)}`;
  }

  function updateSummarySelection() {
    const dateSummary = document.getElementById("wizard-selected-date-summary");
    const timeSummary = document.getElementById("wizard-selected-time");
    if (!state.selectedDate) {
      dateSummary.textContent = "Sin seleccionar";
      timeSummary.textContent = "Elige un día disponible";
      return;
    }
    const dateLabel = parseDate(state.selectedDate).toLocaleDateString("es-ES", {
      weekday:"short", day:"numeric", month:"short", year:"numeric",
    });
    if (!state.selectedTime) {
      dateSummary.textContent = dateLabel;
      timeSummary.textContent = "Falta elegir horario";
      return;
    }
    dateSummary.textContent = `${dateLabel} · ${intervalLabel(state.selectedTime, addHours(state.selectedTime, state.hours))}`;
  }

  function updateSummaryContinue() {
    const button = document.getElementById("summary-continue");
    const help = document.getElementById("summary-continue-help");
    const ready = Boolean(state.selectedDate && state.selectedTime);
    if (button) button.disabled = !ready;
    if (help) help.textContent = ready ? "Listo para continuar" : "Elige fecha y horario";
  }

  function dayDataForSelected(date, data) {
    selectedCalendarDay = date;
    state.selectedDate = date;
    if (!data?.slots.some(slot => slot.timeSlot === selectedCalendarTime && slot.available)) {
      selectedCalendarTime = "";
      state.selectedTime = "";
    }
    document.getElementById("event-date").value = date;
    document.getElementById("wizard-selected-date-summary").textContent = new Date(`${date}T12:00:00`).toLocaleDateString("es-ES", { day:"numeric", month:"long", year:"numeric" });
    updateSummarySelection();
    updateSummaryContinue();
    const picked = parseDate(date);
    if (picked.getMonth() !== wizardMonth.getMonth() || picked.getFullYear() !== wizardMonth.getFullYear()) {
      wizardMonth = new Date(picked.getFullYear(), picked.getMonth(), 1);
    }
    renderCalendarGrid(wizardMonth, "wizard-calendar-grid", "wizard-month-title", chooseWizardDay);
    showWizardDay(date, data);
    window.loadDailySlots(date).catch(error => showBookingError(error.message));
  }

  function selectTime(slot) {
    if (!slot?.available) return;
    selectedCalendarTime = slot.timeSlot;
    state.selectedTime = slot.timeSlot;
    const select = document.getElementById("quick-time");
    select.value = slot.timeSlot;
    document.getElementById("wizard-selected-time").textContent = intervalLabel(slot.timeSlot, slot.endTime || addHours(slot.timeSlot, state.hours));
    document.querySelectorAll("#wizard-time-slots .wizard-time-slot").forEach(button => button.classList.toggle("selected", button.dataset.time === slot.timeSlot));
    updateSummarySelection();
    calculateQuote();
    updateSummaryContinue();
  }

  function addHours(value, hours) {
    const [hour, minute] = value.split(":").map(Number);
    const total = hour * 60 + minute + hours * 60;
    return `${String(Math.floor(total / 60) % 24).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
  }

  function renderSlotOptions(containerId, day) {
    const container = document.getElementById(containerId);
    if (!container) return;
    container.innerHTML = "";
    if (!day) return;
    day.slots.forEach(slot => {
      const occupied = !slot.available;
      const label = intervalLabel(slot.timeSlot, slot.endTime || addHours(slot.timeSlot, state.hours));
      const button = document.createElement("button");
      button.type = "button";
      button.className = `wizard-time-slot${occupied ? (slot.status === "Bloqueado" ? " occupied" : " closed") : ""}`;
      button.dataset.time = slot.timeSlot;
      button.textContent = occupied ? `${label} · ${slot.status === "Bloqueado" ? "BLOQUEADO" : "RESERVADO"}` : label;
      button.disabled = occupied;
      if (!occupied) button.addEventListener("click", () => selectTime(slot));
      container.append(button);
    });
  }

  function renderReadOnlySlots(containerId, day) {
    const container = document.getElementById(containerId);
    if (!container) return;
    container.replaceChildren();
    if (!day?.slots?.length) {
      const empty = document.createElement("span");
      empty.className = "calendar-no-events";
      empty.textContent = "Selecciona un día para consultar sus horarios.";
      container.append(empty);
      return;
    }
    day.slots.forEach(slot => {
      const item = document.createElement("span");
      item.className = `readonly-time-slot${slot.available ? " is-available" : " is-occupied"}`;
      item.textContent = `${intervalLabel(slot.timeSlot, slot.endTime || addHours(slot.timeSlot, state.hours))} · ${slot.available ? "Disponible" : slot.status === "Bloqueado" ? "Bloqueado" : "Reservado"}`;
      container.append(item);
    });
  }

  function renderOccupiedRanges(containerId, day) {
    const container = document.getElementById(containerId);
    if (!container) return;
    container.innerHTML = (day?.occupiedRanges || []).map(range => `<div class="occupied-range${range.status === "Bloqueado" ? " blocked" : ""}">${intervalLabel(range.from, range.to)} · ${range.status.toUpperCase()}</div>`).join("");
    if (!container.innerHTML) container.innerHTML = '<span class="calendar-no-events">Aún no hay horas reservadas para este día.</span>';
  }

  function showWizardDay(date, day) {
    document.getElementById("wizard-selected-date").textContent = new Date(`${date}T12:00:00`).toLocaleDateString("es-ES", { weekday:"long", day:"numeric", month:"long" });
    document.getElementById("wizard-day-status").textContent = `${day?.availableCount || 0} horarios disponibles`;
    renderOccupiedRanges("wizard-occupied-ranges", day);
    renderSlotOptions("wizard-time-slots", day);
  }

  function showPublicDay(date, day) {
    document.getElementById("public-selected-date").textContent = new Date(`${date}T12:00:00`).toLocaleDateString("es-ES", { weekday:"long", day:"numeric", month:"long", year:"numeric" });
    renderOccupiedRanges("public-occupied-ranges", day);
    renderReadOnlySlots("public-calendar-slots", day);
  }

  function chooseWizardDay(date, day) { dayDataForSelected(date, day); }
  function choosePublicDay(date, day) {
    publicSelectedDay = date;
    showPublicDay(date, day);
    renderCalendarGrid(publicMonth, "public-calendar-grid", "public-month-title", choosePublicDay, publicSelectedDay);
  }

  function showBookingError(message) {
    document.getElementById("booking-error").textContent = message;
  }

  window.loadDailySlots = async function(date) {
    if (!date) return;
    const response = await fetch(window.apiUrl(`/api/v1/slots?date=${encodeURIComponent(date)}&hours=${state.hours}`));
    const body = await response.text();
    let result;
    try { result = JSON.parse(body); } catch (_) { throw new Error("No se pudo leer la disponibilidad del servidor."); }
    if (!response.ok) throw new Error(result.error || "No se pudo consultar la agenda.");
    const select = document.getElementById("quick-time");
    const previous = select.value || state.selectedTime;
    select.innerHTML = '<option value="">Elige un horario disponible</option>';
    for (const slot of result.slots) {
      const option = document.createElement("option");
      option.value = slot.timeSlot;
      const label = intervalLabel(slot.timeSlot, slot.endTime || addHours(slot.timeSlot, state.hours));
      option.textContent = slot.available ? label : `${label} · ${slot.status === "Bloqueado" ? "BLOQUEADO" : "RESERVADO"}`;
      option.disabled = !slot.available;
      select.append(option);
    }
    select.value = result.slots.some(slot => slot.timeSlot === previous && slot.available) ? previous : "";
    selectedCalendarTime = select.value;
    state.selectedTime = select.value;
    document.getElementById("wizard-selected-time").textContent = select.value
      ? intervalLabel(select.value, addHours(select.value, state.hours))
      : state.selectedDate
        ? "Falta elegir horario"
        : "Fecha y horario: Sin seleccionar";
    updateSummarySelection();
    updateSummaryContinue();
    document.querySelectorAll("#wizard-time-slots .wizard-time-slot").forEach(button => button.classList.toggle("selected", button.dataset.time === select.value));
    calculateQuote();
  };

  document.getElementById("hours-slider").addEventListener("change", () => {
    cache.clear();
    if (state.selectedDate) window.loadDailySlots(state.selectedDate).catch(error => showBookingError(error.message));
    renderAllCalendarGrids();
  });

  document.getElementById("event-date").addEventListener("change", event => {
    if (!event.target.value) return;
    selectedCalendarDay = event.target.value;
    state.selectedDate = event.target.value;
    const picked = parseDate(event.target.value);
    wizardMonth = new Date(picked.getFullYear(), picked.getMonth(), 1);
    publicMonth = new Date(picked.getFullYear(), picked.getMonth(), 1);
    renderAllCalendarGrids().then(() => window.loadDailySlots(state.selectedDate)).catch(error => showBookingError(error.message));
  });

  window.addEventListener("eusnolia:time-selected", event => {
    selectedCalendarTime = event.detail.time;
    document.querySelectorAll("#wizard-time-slots .wizard-time-slot").forEach(button => button.classList.toggle("selected", button.dataset.time === selectedCalendarTime));
  });

  window.addEventListener("eusnolia:reservation-created", () => {
    cache.clear();
    if (!publicCalendarModal.classList.contains("hidden")) renderAllCalendarGrids();
  });

  async function renderAllCalendarGrids() {
    const grids = [renderCalendarGrid(wizardMonth, "wizard-calendar-grid", "wizard-month-title", chooseWizardDay)];
    if (!publicCalendarModal.classList.contains("hidden")) {
      grids.push(renderCalendarGrid(publicMonth, "public-calendar-grid", "public-month-title", choosePublicDay, publicSelectedDay));
    }
    await Promise.all(grids);
    if (state.selectedDate) {
      const data = await getMonthData(parseDate(state.selectedDate));
      const day = data.days.find(item => item.date === state.selectedDate);
      if (day) showWizardDay(state.selectedDate, day);
    }
  }

  async function openCalendar() {
    const date = state.selectedDate || dateKey(new Date());
    const selectedMonth = parseDate(date);
    publicMonth = new Date(selectedMonth.getFullYear(), selectedMonth.getMonth(), 1);
    publicSelectedDay = state.selectedDate || null;
    publicCalendarModal.classList.remove("hidden");
    publicCalendarModal.classList.add("flex");
    document.body.style.overflow = "hidden";
    await renderAllCalendarGrids();
    const data = await getMonthData(publicMonth);
    const day = data.days.find(item => item.date === date);
    if (publicSelectedDay && day) showPublicDay(date, day);
    document.getElementById("close-public-calendar").focus();
  }

  function closeCalendar() {
    publicCalendarModal.classList.add("hidden");
    publicCalendarModal.classList.remove("flex");
    document.body.style.overflow = "";
  }

  document.getElementById("open-public-calendar").addEventListener("click", () => openCalendar());
  document.getElementById("availability-jump").addEventListener("click", () => openCalendar());
  document.getElementById("close-public-calendar").addEventListener("click", closeCalendar);
  publicCalendarModal.addEventListener("click", event => { if (event.target === publicCalendarModal) closeCalendar(); });
  document.addEventListener("keydown", event => { if (event.key === "Escape" && !publicCalendarModal.classList.contains("hidden")) closeCalendar(); });

  document.getElementById("public-month-prev").addEventListener("click", () => { publicMonth = new Date(publicMonth.getFullYear(), publicMonth.getMonth() - 1, 1); renderCalendarGrid(publicMonth, "public-calendar-grid", "public-month-title", choosePublicDay, publicSelectedDay); });
  document.getElementById("public-month-next").addEventListener("click", () => { publicMonth = new Date(publicMonth.getFullYear(), publicMonth.getMonth() + 1, 1); renderCalendarGrid(publicMonth, "public-calendar-grid", "public-month-title", choosePublicDay, publicSelectedDay); });
  document.getElementById("wizard-month-prev").addEventListener("click", () => { wizardMonth = new Date(wizardMonth.getFullYear(), wizardMonth.getMonth() - 1, 1); renderAllCalendarGrids(); });
  document.getElementById("wizard-month-next").addEventListener("click", () => { wizardMonth = new Date(wizardMonth.getFullYear(), wizardMonth.getMonth() + 1, 1); renderAllCalendarGrids(); });

  function updateProgress() {
    document.querySelectorAll(".wizard-panel").forEach(panel => panel.classList.toggle("active", Number(panel.dataset.wizardStep) === currentStep));
    const bookingSection = document.querySelector(".booking-section");
    if (bookingSection) bookingSection.dataset.currentStep = String(currentStep);
    document.getElementById("wizard-progress-fill").style.width = `${currentStep * (100 / 3)}%`;
    document.getElementById("wizard-step-caption").textContent = `PASO ${currentStep} DE 3`;
    document.getElementById("wizard-step-title").textContent = stepTitles[currentStep - 1];
    document.querySelectorAll("[data-step-jump]").forEach(button => {
      const step = Number(button.dataset.stepJump);
      button.classList.toggle("active", step === currentStep);
      button.classList.toggle("complete", step < currentStep);
      button.disabled = step > currentStep;
    });
    document.getElementById("wizard-back").disabled = currentStep === 1;
    const next = document.getElementById("wizard-next");
    const hasAddons = [...document.querySelectorAll(".addon-checkbox")].some(input => input.checked);
    next.innerHTML = currentStep === 3
      ? 'Confirmar reserva <i data-lucide="arrow-right"></i>'
      : 'Continuar <i data-lucide="arrow-right"></i>';
    if (window.lucide) lucide.createIcons();
    if (currentStep === 2) renderAllCalendarGrids();
  }

  window.goToWizardStep = function(step) {
    const target = Math.max(1, Math.min(3, step));
    if (target > currentStep + 1) return;
    currentStep = target;
    updateProgress();
    if (window.matchMedia("(max-width: 760px)").matches) {
      document.querySelector(`.wizard-panel[data-wizard-step="${currentStep}"]`)?.scrollIntoView({ behavior:"smooth", block:"start" });
    } else {
      document.querySelector(".booking-section").scrollIntoView({ behavior:"smooth", block:"start" });
    }
  };

  window.resetBookingWizard = function() {
    currentStep = 1;
    selectedCalendarDay = null;
    selectedCalendarTime = null;
    publicSelectedDay = null;
    state.selectedDate = "";
    state.selectedTime = "";
    document.getElementById("event-date").value = "";
    document.getElementById("quick-time").replaceChildren(new Option("Elige un horario disponible", ""));
    document.getElementById("wizard-selected-date").textContent = "Selecciona un día disponible";
    document.getElementById("wizard-selected-time").textContent = "Selecciona ambos en el calendario";
    document.getElementById("wizard-selected-date-summary").textContent = "Sin seleccionar";
    document.getElementById("wizard-day-status").textContent = "Verde: disponible · Ámbar: horarios limitados · Gris: cerrado";
    document.getElementById("booking-error").textContent = "";
    updateProgress();
    renderAllCalendarGrids();
  };

  function validateCurrentStep() {
    const error = document.getElementById("booking-error");
    error.textContent = "";
    if (currentStep === 2 && (!state.selectedDate || !state.selectedTime)) {
      error.textContent = "Selecciona una fecha y una franja disponible para continuar.";
      return false;
    }
    if (currentStep === 3) {
      const signedInClient = document.getElementById("authenticated-client-context");
      if (signedInClient) {
        const phone = signedInClient.dataset.phone || "";
        if (signedInClient.dataset.phoneRequired === "true" || !/^\+?[0-9][0-9 ()-]{5,18}$/.test(phone)) {
          error.textContent = "Completa tu WhatsApp en Mi cuenta para continuar con la reserva.";
          return false;
        }
      } else {
        const required = ["client-name", "client-email", "client-phone"].map(id => document.getElementById(id));
        const invalid = required.find(field => !field?.checkValidity());
        const phone = document.getElementById("client-phone");
        const phoneValid = /^\+?[0-9][0-9 ()-]{5,18}$/.test(phone?.value.trim() || "");
        if (invalid || !phoneValid) {
          const field = invalid || phone;
          error.textContent = invalid?.validationMessage || "Ingresa un teléfono válido con código de país.";
          field?.classList.add("invalid-field");
          field?.focus();
          return false;
        }
      }
      if (!state.selectedDate || !state.selectedTime) {
        error.textContent = "Selecciona fecha y hora en el calendario para continuar.";
        goToWizardStep(2);
        return false;
      }
      if (!document.getElementById("booking-policy-accepted")?.checked) {
        error.textContent = "Acepta la política de reserva y reagendamiento para continuar.";
        document.getElementById("booking-policy-accepted")?.focus();
        return false;
      }
    }
    return true;
  }

  function advanceWizardStep() {
    if (!validateCurrentStep() || currentStep === 3) return;
    goToWizardStep(currentStep + 1);
  }

  document.getElementById("wizard-back").addEventListener("click", () => goToWizardStep(currentStep - 1));
  document.querySelectorAll(".addon-checkbox").forEach(input => input.addEventListener("change", updateProgress));
  document.getElementById("wizard-next").addEventListener("click", async event => {
    if (currentStep < 3) {
      advanceWizardStep();
      return;
    }
    if (!validateCurrentStep()) return;
    await window.submitBooking(event.currentTarget);
  });
  document.getElementById("summary-continue")?.addEventListener("click", () => {
    if (state.selectedDate && state.selectedTime) goToWizardStep(3);
  });
  document.querySelectorAll("[data-step-jump]").forEach(button => button.addEventListener("click", () => {
    const target = Number(button.dataset.stepJump);
    if (target <= currentStep) goToWizardStep(target);
  }));
  document.getElementById("event-date").min = dateKey(new Date());
  updateProgress();
  renderAllCalendarGrids();
})();
