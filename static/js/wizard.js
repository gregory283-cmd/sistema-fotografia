(() => {
  let dailyRequest = 0;
  const cache = new Map();
  const pendingMonths = new Map();
  let currentStep = 1;
  let wizardMonth = new Date(new Date().getFullYear(), new Date().getMonth(), 1);
  let publicMonth = new Date(new Date().getFullYear(), new Date().getMonth(), 1);
  let publicSelectedDay = null;
  const publicCalendarModal = document.getElementById("public-calendar-modal");
  let summaryTimer;
  let summaryVersion = 0;

  async function refreshBookingAmounts(version) {
    const params = new URLSearchParams({serviceId: state.serviceId, selectedHours: String(state.hours)});
    document.querySelectorAll(".addon-checkbox:checked").forEach(input => params.append("addonIds", input.value));
    const rateLabel = document.getElementById("booking-bcv-rate");
    if (!rateLabel) return;
    try {
      const reservation = state.pendingReservation;
      const hold = state.bookingHold;
      const selectedAddons = [...document.querySelectorAll(".addon-checkbox:checked")].map(input => input.dataset.addon).sort();
      const heldSummary = hold?.summary && reservation
        && reservation.date === state.selectedDate && reservation.timeSlot === state.selectedTime
        && reservation.pricing.serviceId === state.serviceId && reservation.pricing.selectedHours === state.hours
        && JSON.stringify(selectedAddons) === JSON.stringify([...reservation.pricing.addonIds].sort())
        && (!hold.expiresAt || Date.parse(hold.expiresAt) > Date.now()) ? hold.summary : null;
      const response = heldSummary ? null : await fetch(window.apiUrl(`/api/v1/bookings/summary?${params}`), {cache: "no-store"});
      const amounts = heldSummary || await readJsonResponse(response, "consultar la tasa de cambio");
      if (version !== summaryVersion) return;
      const ves = value => new Intl.NumberFormat("es-VE", {minimumFractionDigits: 2, maximumFractionDigits: 2}).format(Number(value));
      const cop = value => new Intl.NumberFormat("es-CO", {maximumFractionDigits: 0}).format(Number(value));
      const usd = value => new Intl.NumberFormat("es-VE", {minimumFractionDigits: 2, maximumFractionDigits: 2}).format(Number(value));
      const formatIsoDate = value => {
        if (!/^\d{4}-\d{2}-\d{2}$/.test(value || "")) return value || "sin fecha oficial";
        const [year, month, day] = value.split("-");
        return `${day}/${month}/${year}`;
      };
      const displayedRate = new Intl.NumberFormat("es-VE", {minimumFractionDigits: 2, maximumFractionDigits: 4}).format(Number(amounts.bcv_rate));
      const label = `1 USD = ${displayedRate} Bs. VES`;
      rateLabel.textContent = label;
      document.getElementById("booking-rate-freshness").textContent = `${amounts.rate_is_manual ? "Tasa manual" : amounts.rate_source.includes("bcv.org.ve") ? "Última tasa publicada" : amounts.rate_source === "configured" ? "DEMO / tasa configurada" : "Fuente alternativa"} · ${formatIsoDate(amounts.rate_date)}`;
      document.getElementById("total-price").textContent = `$${new Intl.NumberFormat("es-VE", {maximumFractionDigits: 2}).format(Number(amounts.total_usd))} USD`;
      document.getElementById("summary-deposit-ves").textContent = `${ves(amounts.deposit_30_ves)} Bs`;
      document.getElementById("summary-balance-cop").textContent = `${cop(amounts.balance_70_cop)} COP`;
      const cashUsd = amounts.balance_70_cash_usd == null ? "No disponible" : `$${usd(amounts.balance_70_cash_usd)}`;
      document.getElementById("summary-balance-usd").textContent = cashUsd;
      document.getElementById("modal-deposit").textContent = `${ves(amounts.deposit_30_ves)} Bs`;
      document.getElementById("modal-balance").textContent = `${cop(amounts.balance_70_cop)} COP · ${cashUsd} USD en efectivo`;
      const depositVes = document.getElementById("modal-deposit-ves");
      if (depositVes) depositVes.textContent = `${ves(amounts.deposit_30_ves)} VES`;
      let modalRate = document.getElementById("modal-bcv-rate");
      if (!modalRate) {
        modalRate = document.createElement("p");
        modalRate.id = "modal-bcv-rate";
        modalRate.className = "booking-bcv-rate";
        modalRate.setAttribute("role", "status");
        document.querySelector("#booking-modal .checkout-total").before(modalRate);
      }
      modalRate.textContent = label;
    } catch (error) {
      if (version === summaryVersion) {
        rateLabel.textContent = error instanceof TypeError ? "No se pudo conectar para consultar la tasa de cambio." : error.message || "No se pudo consultar la tasa de cambio.";
        document.getElementById("booking-rate-freshness").textContent = "";
        ["summary-deposit-ves", "summary-balance-cop", "summary-balance-usd"].forEach(id => {
          document.getElementById(id).textContent = "—";
        });
        ["modal-bcv-rate", "modal-deposit-ves", "modal-balance"].forEach(id => {
          const element = document.getElementById(id);
          if (element) element.textContent = "—";
        });
      }
    }
  }

  window.addEventListener("eusnolia:quote-updated", event => {
    clearTimeout(summaryTimer);
    const rateLabel = document.getElementById("booking-bcv-rate");
    if (rateLabel) rateLabel.textContent = "Actualizando tasa y desglose...";
    const balanceVes = document.getElementById("summary-balance-ves");
    if (balanceVes) balanceVes.textContent = "";
    const version = ++summaryVersion;
    if (event.detail?.held) refreshBookingAmounts(version);
    else summaryTimer = setTimeout(() => refreshBookingAmounts(version), 200);
  });
  refreshBookingAmounts(++summaryVersion);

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
    const hours = state.hours;
    const key = `${monthKey(date)}-${hours}-booking`;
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
        const response = await fetch(window.apiUrl(`/api/v1/calendar?month=${monthKey(date)}&hours=${hours}&schedule=booking`), { cache:"no-store", signal:controller.signal });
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
    const label = `${dateKey(date)}: ${status}${disabled ? "" : `, ${stateLabel}`}`;
    return `<button type="button" class="${classes.join(" ")}" data-date="${dateKey(date)}" ${disabled ? "disabled" : ""} aria-pressed="${selectedDate === dateKey(date)}" title="${label}" aria-label="${label}">${date.getDate()}<i aria-hidden="true"></i></button>`;
  }

  async function renderCalendarGrid(date, gridId, titleId, onPick, selectedDate = state.selectedDate) {
    const grid = document.getElementById(gridId);
    const title = document.getElementById(titleId);
    if (!grid || !title) return;
    title.textContent = monthLabel(date);
    document.getElementById(titleId.replace("title", "prev")).disabled = monthKey(date) <= monthKey(new Date());
    const version = String(Number(grid.dataset.version || 0) + 1);
    grid.dataset.version = version;
    grid.innerHTML = '<div class="calendar-loading">Cargando disponibilidad…</div>';
    try {
      const calendar = await getMonthData(date);
      if (grid.dataset.version !== version) return;
      const byDate = new Map(calendar.days.map(day => [day.date, day]));
      const firstDay = new Date(date.getFullYear(), date.getMonth(), 1);
      const mondayOffset = (firstDay.getDay() + 6) % 7;
      const start = new Date(date.getFullYear(), date.getMonth(), 1 - mondayOffset);
      const cells = [];
      const weeks = Math.ceil((mondayOffset + calendar.days.length) / 7);
      for (let index = 0; index < weeks * 7; index++) {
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
    return `${formatTime(start)} – ${formatTime(end)}`;
  }

  function updateSummarySelection() {
    const dateSummary = document.getElementById("wizard-selected-date-summary");
    const timeSummary = document.getElementById("wizard-selected-time");
    if (!state.selectedDate) {
      dateSummary.textContent = "Sin seleccionar";
      timeSummary.textContent = "Elige un día disponible";
      return;
    }
    const dateLabel = (() => {
      const date = parseDate(state.selectedDate);
      const day = String(date.getDate()).padStart(2, "0");
      const month = String(date.getMonth() + 1).padStart(2, "0");
      return `${day}/${month}/${date.getFullYear()}`;
    })();
    if (!state.selectedTime) {
      dateSummary.textContent = dateLabel;
      timeSummary.textContent = "Falta elegir horario";
      return;
    }
    dateSummary.textContent = dateLabel;
    timeSummary.textContent = formatTime(state.selectedTime);
  }

  function updateSummaryContinue() {
    const ready = Boolean(state.selectedDate && state.selectedTime);
    document.getElementById("booking-status").textContent = ready ? "Fecha y hora seleccionada" : state.selectedDate ? "Falta horario" : "Falta fecha";
    document.getElementById("wizard-next").disabled = !ready;
  }

  async function chooseWizardDay(date) {
    if (date !== state.selectedDate) state.selectedTime = "";
    state.selectedDate = date;
    document.getElementById("event-date").value = date;
    updateSummarySelection();
    updateSummaryContinue();
    const picked = parseDate(date);
    if (picked.getMonth() !== wizardMonth.getMonth() || picked.getFullYear() !== wizardMonth.getFullYear()) {
      wizardMonth = new Date(picked.getFullYear(), picked.getMonth(), 1);
    }
    renderCalendarGrid(wizardMonth, "wizard-calendar-grid", "wizard-month-title", chooseWizardDay);
    await refreshSlots();
    if (state.selectedDate === date && currentStep === 2 && matchMedia("(max-width: 1023px)").matches) {
      document.querySelector(".agenda-slots").scrollIntoView({behavior:matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth"});
    }
  }

  function selectTime(slot) {
    if (!slot?.available) return;
    state.selectedTime = slot.timeSlot;
    const select = document.getElementById("quick-time");
    select.value = slot.timeSlot;
    document.getElementById("wizard-selected-time").textContent = intervalLabel(slot.timeSlot, slot.endTime || addHours(slot.timeSlot, state.hours));
    document.querySelectorAll("#wizard-time-slots button").forEach(button => button.setAttribute("aria-pressed", button.dataset.time === slot.timeSlot));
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
    let previousGroup;
    day.slots.filter(slot => slot.available).forEach(slot => {
      const hour = Number(slot.timeSlot.split(":")[0]);
      const group = hour < 13 ? "Mañana" : "Tarde";
      if (group !== previousGroup) {
        const heading = document.createElement("h3");
        heading.textContent = group;
        container.append(heading);
        previousGroup = group;
      }
      const label = intervalLabel(slot.timeSlot, slot.endTime || addHours(slot.timeSlot, state.hours));
      const button = document.createElement("button");
      button.type = "button";
      button.setAttribute("aria-pressed", slot.timeSlot === state.selectedTime);
      button.setAttribute("aria-label", `Horario ${label}`);
      button.dataset.time = slot.timeSlot;
      button.textContent = formatTime(slot.timeSlot);
      button.addEventListener("click", () => selectTime(slot));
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
    const count = day.slots.filter(slot => slot.available).length;
    const picked = parseDate(date);
    document.getElementById("wizard-selected-date").textContent = `${String(picked.getDate()).padStart(2, "0")}/${String(picked.getMonth() + 1).padStart(2, "0")}/${picked.getFullYear()}`;
    document.getElementById("wizard-day-status").textContent = count === 1 ? "1 horario disponible" : `${count} horarios disponibles`;
    renderSlotOptions("wizard-time-slots", day);
  }

  function showPublicDay(date, day) {
    const selected = new Date(`${date}T12:00:00`);
    document.getElementById("public-selected-date").textContent = `${String(selected.getDate()).padStart(2, "0")}/${String(selected.getMonth() + 1).padStart(2, "0")}/${selected.getFullYear()}`;
    renderOccupiedRanges("public-occupied-ranges", day);
    renderReadOnlySlots("public-calendar-slots", day);
  }

  function choosePublicDay(date, day) {
    publicSelectedDay = date;
    showPublicDay(date, day);
    renderCalendarGrid(publicMonth, "public-calendar-grid", "public-month-title", choosePublicDay, publicSelectedDay);
  }

  function showBookingError(message) {
    document.getElementById("booking-error").textContent = message;
  }

  window.loadDailySlots = async function(date) {
    const request = ++dailyRequest;
    const previous = state.selectedTime;
    state.selectedTime = "";
    document.getElementById("quick-time").value = "";
    document.getElementById("wizard-time-slots").replaceChildren();
    document.getElementById("wizard-selected-date").textContent = "Elige una fecha";
    document.getElementById("wizard-day-status").textContent = date ? "Consultando disponibilidad…" : "Elige un día disponible en el calendario para ver los horarios.";
    updateSummarySelection();
    updateSummaryContinue();
    if (!date) return;
    const response = await fetch(window.apiUrl(`/api/v1/slots?date=${encodeURIComponent(date)}&hours=${state.hours}&schedule=booking`), {cache:"no-store"});
    const body = await response.text();
    if (request !== dailyRequest) return;
    let result;
    try { result = JSON.parse(body); } catch (_) { throw new Error("No se pudo leer la disponibilidad del servidor."); }
    if (!response.ok) throw new Error(result.error || "No se pudo consultar la agenda.");
    const select = document.getElementById("quick-time");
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
    state.selectedTime = select.value;
    showWizardDay(date, result);
    updateSummarySelection();
    updateSummaryContinue();
    calculateQuote();
  };

  function refreshSlots() {
    const loading = window.loadDailySlots(state.selectedDate);
    const request = dailyRequest;
    return loading.catch(error => {
      if (request === dailyRequest) document.getElementById("wizard-day-status").textContent = error.message;
    });
  }

  function changeDuration(delta) {
    state.hours = Math.max(state.baseHours, Math.min(8, state.hours + delta));
    calculateQuote();
    refreshSlots();
    renderAllCalendarGrids();
  }
  document.getElementById("hours-less").addEventListener("click", () => changeDuration(-1));
  document.getElementById("hours-more").addEventListener("click", () => changeDuration(1));
  document.querySelectorAll(".location-option").forEach(button => button.addEventListener("click", refreshSlots));

  document.getElementById("event-date").addEventListener("change", event => {
    if (!event.target.value) return;
    state.selectedDate = event.target.value;
    const picked = parseDate(event.target.value);
    wizardMonth = new Date(picked.getFullYear(), picked.getMonth(), 1);
    publicMonth = new Date(picked.getFullYear(), picked.getMonth(), 1);
    renderAllCalendarGrids().then(() => window.loadDailySlots(state.selectedDate)).catch(error => showBookingError(error.message));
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
    document.querySelectorAll("[data-step-jump]").forEach(button => {
      const step = Number(button.dataset.stepJump);
      button.classList.toggle("active", step === currentStep);
      button.setAttribute("aria-current", step === currentStep ? "step" : "false");
      button.classList.toggle("complete", step < currentStep);
      button.disabled = step > currentStep;
    });
    document.getElementById("wizard-back").textContent = currentStep === 4 ? "← Volver a adicionales" : currentStep === 3 ? "← Volver a fecha y hora" : "← Volver a servicios";
    const next = document.getElementById("wizard-next");
    next.textContent = currentStep === 4 ? "Confirmar reserva →" : "Continuar →";
    if (currentStep === 2) {
      refreshSlots();
      renderAllCalendarGrids();
    }
  }

  window.goToWizardStep = function(step) {
    const target = Math.max(1, Math.min(4, step));
    if (target > currentStep + 1) return;
    currentStep = target;
    updateProgress();
    document.querySelector(".booking-section").scrollIntoView({ behavior:"smooth", block:"start" });
  };

  window.resetBookingWizard = function() {
    currentStep = 1;
    publicSelectedDay = null;
    state.selectedDate = "";
    state.selectedTime = "";
    document.getElementById("event-date").value = "";
    document.getElementById("quick-time").replaceChildren(new Option("Elige un horario disponible", ""));
    refreshSlots();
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
    if (currentStep === 4) {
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
    if (!validateCurrentStep() || currentStep === 4) return;
    goToWizardStep(currentStep + 1);
  }

  document.getElementById("wizard-back").addEventListener("click", () => goToWizardStep(currentStep - 1));
  document.getElementById("wizard-next").addEventListener("click", async event => {
    if (currentStep < 4) {
      advanceWizardStep();
      return;
    }
    if (!validateCurrentStep()) return;
    await window.submitBooking(event.currentTarget);
  });
  document.querySelectorAll("[data-step-jump]").forEach(button => button.addEventListener("click", () => {
    const target = Number(button.dataset.stepJump);
    if (target <= currentStep) goToWizardStep(target);
  }));
  document.getElementById("event-date").min = dateKey(new Date());
  updateProgress();
  renderAllCalendarGrids();
})();
