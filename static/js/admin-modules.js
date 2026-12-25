(() => {
  const csrf = document.querySelector("#admin-csrf-form [name=csrfmiddlewaretoken]")?.value || "";
  const api = path => window.apiUrl(path);

  async function getJson(path) {
    const response = await fetch(api(path), { credentials: "same-origin" });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "No se pudieron cargar los datos.");
    return result;
  }

  function reportError(id, error) {
    const target = document.getElementById(id);
    if (target) target.textContent = error.message;
  }

  function createSvgElement(tag, attributes = {}) {
    const element = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, String(value));
    return element;
  }

  function drawChart(svg, series, key, kind) {
    if (!svg) return;
    const baseline = 208;
    const left = 54;
    const right = 614;
    const step = series.length > 1 ? (right - left) / (series.length - 1) : 0;
    const top = 32;
    const rawMax = Math.max(...series.map(item => Number(item[key]) || 0), 4);
    const magnitude = 10 ** Math.floor(Math.log10(rawMax / 4));
    const ratio = rawMax / 4 / magnitude;
    const tick = (ratio <= 1 ? 1 : ratio <= 2 ? 2 : ratio <= 5 ? 5 : 10) * magnitude;
    const max = (kind === "bar" ? Math.max(1, Math.ceil(tick)) : tick) * 4;
    hideChartDetail(svg);
    svg.replaceChildren();
    svg.setAttribute("role", "group");
    const defs = createSvgElement("defs");
    const gradient = createSvgElement("linearGradient", {id: `${svg.id}-fill`, x1: "0", y1: "0", x2: "0", y2: "1"});
    gradient.append(createSvgElement("stop", {offset: "0%", "stop-color": "#e8c885", "stop-opacity": kind === "bar" ? "1" : ".28"}));
    gradient.append(createSvgElement("stop", {offset: "100%", "stop-color": "#a27c35", "stop-opacity": kind === "bar" ? ".6" : ".02"}));
    defs.append(gradient);
    svg.append(defs);
    for (let index = 0; index <= 4; index++) {
      const y = baseline - index / 4 * (baseline - top);
      svg.append(createSvgElement("line", { x1: left, y1: y, x2: right, y2: y, class: "admin-gridline" }));
      const label = createSvgElement("text", {x: left - 9, y: y + 4, "text-anchor": "end", class: "admin-chart-label"});
      const value = max * index / 4;
      label.textContent = kind === "line" ? compactMoney(value) : new Intl.NumberFormat("es-VE", {maximumFractionDigits: 1}).format(value);
      svg.append(label);
    }
    const points = series.map((item, index) => {
      const value = Number(item[key]) || 0;
      const x = left + index * step;
      const y = baseline - value / max * (baseline - top);
      if (kind === "bar") {
        const bar = createSvgElement("rect", {x: x - 18, y, width: 36, height: Math.max(1, baseline - y), rx: 4, fill: `url(#${svg.id}-fill)`, class: "admin-chart-bar"});
        svg.append(bar);
        const valueLabel = createSvgElement("text", { x, y: Math.max(15, y - 7), class: "admin-chart-value" });
        valueLabel.textContent = String(value);
        svg.append(valueLabel);
      }
      const month = createSvgElement("text", { x, y: 238, "text-anchor": "middle", class: "admin-chart-label" });
      month.textContent = item.month;
      svg.append(month);
      return {x, y, item, value};
    });
    if (kind === "line" && points.length) {
      const line = points.map((point, index) => `${index ? "L" : "M"}${point.x} ${point.y}`).join(" ");
      const area = createSvgElement("path", {d: `${line} L${points.at(-1).x} ${baseline} L${points[0].x} ${baseline} Z`, fill: `url(#${svg.id}-fill)`});
      svg.append(area, createSvgElement("path", {d: line, class: "admin-chart-income"}));
      points.forEach(point => {
        svg.append(createSvgElement("circle", {cx: point.x, cy: point.y, r: 4.5, class: "admin-chart-point"}));
        const valueLabel = createSvgElement("text", {x: point.x, y: Math.max(15, point.y - 12), class: "admin-chart-value"});
        valueLabel.textContent = compactMoney(point.value);
        svg.append(valueLabel);
      });
    }
    const controls = points.map((point, index) => {
      const target = createSvgElement("circle", {cx: point.x, cy: point.y, r: 13, fill: "transparent", tabindex: "0",
        class: "summary-chart-target", "aria-label": `${point.item.month}: ${kind === "line" ? formatMoney(point.value, "USD") : `${point.value} sesiones`}`});
      const show = () => showChartDetail(svg, point, kind);
      target.addEventListener("pointerenter", show);
      target.addEventListener("focus", show);
      target.addEventListener("pointerleave", () => hideChartDetail(svg));
      target.addEventListener("blur", () => hideChartDetail(svg));
      target.addEventListener("keydown", event => {
        if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
        event.preventDefault();
        controls[(index + (event.key === "ArrowRight" ? 1 : -1) + controls.length) % controls.length].focus();
      });
      svg.append(target);
      return target;
    });
  }

  function compactMoney(value) {
    return `$${new Intl.NumberFormat("es-VE", {maximumFractionDigits: value >= 1000 ? 1 : 0}).format(value >= 1000 ? value / 1000 : value)}${value >= 1000 ? "k" : ""}`;
  }

  function showChartDetail(svg, point, kind) {
    const surface = svg.closest(".summary-chart-surface");
    const tooltip = surface?.querySelector(".summary-chart-tooltip");
    if (!tooltip) return;
    tooltip.textContent = `${point.item.month}\n${kind === "line" ? formatMoney(point.value, "USD") : `${point.value} sesiones`}`;
    tooltip.hidden = false;
    tooltip.style.left = `${Math.max(0, Math.min(point.x / 640 * surface.clientWidth - tooltip.offsetWidth / 2, surface.clientWidth - tooltip.offsetWidth))}px`;
    tooltip.style.top = `${Math.max(0, point.y / 250 * surface.clientHeight - tooltip.offsetHeight - 12)}px`;
  }

  function hideChartDetail(svg) {
    const tooltip = svg.closest(".summary-chart-surface")?.querySelector(".summary-chart-tooltip");
    if (tooltip) tooltip.hidden = true;
  }

  function setSummaryValue(key, value) {
    document.querySelectorAll(`[data-summary="${key}"]`).forEach(element => {element.textContent = value;});
  }

  async function loadSummary() {
    const panel = document.getElementById("admin-income-chart");
    if (!panel) return;
    const home = document.querySelector(".admin-home");
    const refresh = document.getElementById("admin-summary-refresh");
    if (refresh?.disabled) return;
    if (refresh) refresh.disabled = true;
    home?.setAttribute("aria-busy", "true");
    reportError("admin-summary-error", {message: ""});
    try {
      const metrics = await getJson("/api/v1/admin/kpis");
      if (metrics.operations) {
        for (const [key, field] of [["paymentsToReview", "payments_to_review"], ["sessionsEditing", "sessions_editing"],
          ["notificationsSent", "notifications_sent"], ["notificationsFailed", "notifications_failed"], ["notificationsOverdue", "notifications_overdue"]]) {
          setSummaryValue(key, String(metrics.operations[field]));
        }
        document.querySelectorAll('[data-summary-badge="payments"]').forEach(badge => {badge.hidden = Number(metrics.operations.payments_to_review) <= 0;});
        const queue = document.querySelector(".summary-queue-state");
        if (queue) {
          const delayed = Number(metrics.operations.notifications_overdue) > 0;
          const icon = document.createElement("i");
          icon.dataset.lucide = delayed ? "circle-alert" : "circle-check";
          icon.setAttribute("aria-hidden", "true");
          queue.classList.toggle("has-delays", delayed);
          queue.replaceChildren(icon, document.createTextNode(delayed ? "Más de 10 minutos en cola" : "Todo al día"));
          window.lucide?.createIcons();
        }
      }
      const money = value => `$${new Intl.NumberFormat("es-VE", {minimumFractionDigits: Number(value) % 1 ? 2 : 0, maximumFractionDigits: 2}).format(value)} USD`;
      document.querySelector('[data-kpi="monthlyIncome"]').textContent = money(metrics.monthlyIncome);
      document.querySelector('[data-kpi="activeAppointments"]').textContent = String(metrics.activeAppointments);
      document.querySelector('[data-kpi="pendingAppointments"]').textContent = String(metrics.pendingAppointments);
      const conversion = document.querySelector('[data-kpi="conversion"]');
      if (conversion) conversion.textContent = `${metrics.conversion}%`;
      const series = Array.isArray(metrics.monthlySeries) ? metrics.monthlySeries : [];
      const income = series.reduce((sum, item) => sum + Number(item.income || 0), 0);
      const bookings = series.reduce((sum, item) => sum + Number(item.appointments || 0), 0);
      setSummaryValue("incomePeriod", `${money(income)} recibidos`);
      setSummaryValue("bookingPeriod", `${bookings} sesiones en el período`);
      setSummaryValue("incomeState", income ? "Pagos aprobados registrados por mes" : "Sin pagos aprobados en este período");
      setSummaryValue("bookingState", bookings ? "Reservas registradas por mes" : "Sin reservas registradas en este período");
      const previous = Number(series.at(-2)?.income || 0);
      const current = Number(metrics.monthlyIncome || 0);
      const change = previous > 0 ? (current - previous) / previous * 100 : null;
      setSummaryValue("incomeChange", change !== null ? `${change > 0 ? "+" : ""}${change.toLocaleString("es-VE", {maximumFractionDigits: 1})}% vs. mes anterior` : current ? "Sin ingresos el mes anterior" : "Sin movimientos recientes");
      document.querySelector('[data-summary="incomeChange"]')?.classList.toggle("is-negative", change !== null && change < 0);
      const rate = Number(metrics.bcv?.rate);
      setSummaryValue("bcvRate", Number.isFinite(rate) && rate > 0 ? `${new Intl.NumberFormat("es-VE", {minimumFractionDigits: 2, maximumFractionDigits: 4}).format(rate)} Bs.` : "Sin tasa");
      setSummaryValue("bcvDate", metrics.bcv?.valueDate ? `Publicada para ${new Date(`${metrics.bcv.valueDate}T12:00:00`).toLocaleDateString("es-VE", {day: "2-digit", month: "short", year: "numeric"})}` : "Configurar tasa BCV");
      setSummaryValue("incomeVes", Number.isFinite(rate) && rate > 0 ? `${new Intl.NumberFormat("es-VE", {minimumFractionDigits: 2, maximumFractionDigits: 2}).format(current * rate)} Bs. VES · referencial` : "Pagos aprobados en USD");
      drawChart(panel, series, "income", "line");
      drawChart(document.getElementById("admin-booking-chart"), series, "appointments", "bar");
      const sparkline = document.getElementById("admin-income-sparkline");
      if (sparkline) {
        sparkline.replaceChildren();
        const max = Math.max(...series.map(item => Number(item.income || 0)), 1);
        sparkline.append(createSvgElement("path", {d: series.map((item, index) => `${index ? "L" : "M"}${index * 120 / Math.max(1, series.length - 1)} ${32 - Number(item.income || 0) / max * 28}`).join(" "), class: "admin-chart-income"}));
      }
      setSummaryValue("updatedAt", `Indicadores actualizados a las ${new Date().toLocaleTimeString("es-VE", {hour: "2-digit", minute: "2-digit"})}`);
    } catch (error) {
      reportError("admin-summary-error", error);
      setSummaryValue("updatedAt", "No se pudieron actualizar los indicadores");
      setSummaryValue("incomeState", "Gráfico no disponible. Reintenta la actualización.");
      setSummaryValue("bookingState", "Gráfico no disponible. Reintenta la actualización.");
    } finally {
      home?.setAttribute("aria-busy", "false");
      if (refresh) refresh.disabled = false;
    }
  }

  document.getElementById("admin-summary-refresh")?.addEventListener("click", loadSummary);
  window.addEventListener("resize", () => {
    document.querySelectorAll(".summary-chart-tooltip").forEach(tooltip => {tooltip.hidden = true;});
  });

  function formatMoney(amount, currency) {
    const numeric = Number(amount);
    if (!Number.isFinite(numeric)) return "Monto no disponible";
    try {
      return new Intl.NumberFormat("es-VE", { style: "currency", currency: currency || "VES", maximumFractionDigits: 2 }).format(numeric);
    } catch (_) {
      return `${numeric} ${currency || "VES"}`;
    }
  }

  function paymentCard(payment, appointment) {
    const card = document.createElement("article");
    card.className = "admin-payment-card";
    card.dataset.paymentState = payment.status;
    const heading = document.createElement("header");
    const avatar = document.createElement("span");
    avatar.className = "workspace-client-avatar";
    avatar.textContent = (appointment.client?.name || "Cliente").split(/\s+/).map(word => word[0]).slice(0, 2).join("").toUpperCase();
    if (appointment.client?.pictureUrl) {
      const image = document.createElement("img");
      image.src = appointment.client.pictureUrl;
      image.alt = "";
      image.referrerPolicy = "no-referrer";
      image.addEventListener("error", () => image.remove(), {once: true});
      avatar.append(image);
    }
    const title = document.createElement("strong");
    title.textContent = appointment.client?.name || "Cliente";
    const amountTitle = document.createElement("b");
    amountTitle.className = "workspace-payment-amount";
    amountTitle.textContent = formatMoney(payment.amountUsd || payment.amount, "USD");
    const detail = document.createElement("p");
    detail.textContent = `${appointment.serviceName || appointment.serviceId} · ${appointment.date} · ${appointment.timeSlot}`;
    heading.append(avatar, title, amountTitle);
    card.append(heading, detail);
    const cashPending = payment.status === "PENDIENTE_EFECTIVO";
    const cashPaid = payment.status === "PAGADO_EFECTIVO";
    if (cashPending) {
      const amount = document.createElement("p");
      amount.textContent = `Por cobrar: ${formatMoney(payment.amountUsd || payment.amount, "USD")}`;
      const currency = document.createElement("select");
      currency.className = "client-field";
      currency.dataset.cashCurrency = payment.id;
      currency.setAttribute("aria-label", "Moneda recibida en efectivo");
      currency.add(new Option("Pagó en USD", "USD"));
      const receive = document.createElement("button");
      receive.type = "button";
      receive.className = "primary-button";
      receive.dataset.cashReceive = payment.id;
      receive.textContent = "Registrar efectivo recibido";
      card.append(amount, currency, receive);
    } else if (cashPaid) {
      const received = document.createElement("p");
      received.textContent = `Recibido: ${formatMoney(payment.receivedAmount, payment.receivedCurrency)}`;
      card.append(received);
    } else {
      const reference = document.createElement("p");
      reference.textContent = `Referencia ${payment.transactionRef || "sin referencia"} · ${formatMoney(payment.reportedAmount, payment.currency)}`;
      const bank = document.createElement("p");
      bank.textContent = `${payment.senderBank || "Banco no indicado"} · ${payment.senderPhone || "Teléfono no indicado"}`;
      card.append(reference, bank);
    }
    const view = document.createElement("button");
    view.type = "button";
    view.className = "today-button payment-view";
    view.dataset.paymentView = payment.id;
    view.title = "Ver detalle del pago";
    const viewIcon = document.createElement("i");
    viewIcon.dataset.lucide = "eye";
    viewIcon.setAttribute("aria-hidden", "true");
    view.append(viewIcon, document.createTextNode("Ver detalle"));
    card.append(view);
    if (payment.status === "review") {
      const actions = document.createElement("div");
      actions.className = "admin-payment-actions";
      for (const [decision, label] of [["approve", "Aprobar"], ["reject", "Rechazar"]]) {
        const button = document.createElement("button");
        button.type = "button";
        button.dataset.review = decision;
        button.dataset.paymentId = payment.id;
        button.textContent = label;
        actions.append(button);
      }
      card.append(actions);
    }
    return card;
  }

  let paymentRecords = [];
  let paymentMetrics = null;

  function openPaymentDetail(paymentId) {
    const record = paymentRecords.find(item => item.payment.id === paymentId);
    const dialog = document.getElementById("admin-payment-detail");
    if (!record || !dialog) return;
    const {payment, appointment} = record;
    dialog.dataset.paymentId = payment.id;
    document.getElementById("payment-detail-error").textContent = "";
    document.getElementById("payment-detail-approve").hidden = payment.status !== "review";
    document.getElementById("payment-detail-reject").hidden = payment.status !== "review";
    const fields = document.getElementById("payment-detail-fields");
    fields.replaceChildren();
    const values = [
      ["Cliente", appointment.client?.name], ["Correo", appointment.client?.email],
      ["Teléfono", appointment.client?.phone], ["Cédula", appointment.client?.cedula],
      ["Sesión", appointment.serviceName || appointment.serviceId],
      ["Fecha y hora", `${appointment.date} · ${appointment.timeSlot}`], ["Duración", `${appointment.selectedHours || 1} h`],
      ["Lugar", appointment.location === "exterior" ? "Exterior" : "Estudio"],
      ["Detalle del lugar", appointment.locationDetail], ["Personas", appointment.peopleCount],
      ["Cambios de vestuario", appointment.wardrobeChanges], ["Notas del cliente", appointment.creativeNote],
      ["Adicionales", (appointment.addonNames || appointment.addonIds || []).join(", ") || "Sin adicionales"],
      ["Total de la reserva", appointment.totalAmount != null ? formatMoney(appointment.totalAmount, "USD") : null],
      ["Saldo pendiente", appointment.balanceDue != null ? formatMoney(appointment.balanceDue, "USD") : null],
      ["Método", payment.paymentMethod],
      ["Referencia", payment.transactionRef], ["Banco emisor", payment.senderBank],
      ["Teléfono emisor", payment.senderPhone], ["Monto enviado", payment.reportedAmount ? formatMoney(payment.reportedAmount, payment.currency) : "No indicado"],
      ["Abono esperado", payment.expectedAmountVes ? formatMoney(payment.expectedAmountVes, "VES") : "No indicado"],
      ["Tasa aplicada", payment.vesRateApplied ? `${payment.vesRateApplied} Bs. por USD` : null],
      ["Motivo de rechazo", payment.reviewNote]
    ];
    for (const [label, value] of values) {
      const term = document.createElement("dt");
      const description = document.createElement("dd");
      term.textContent = label;
      description.textContent = value == null || value === "" ? "No indicado" : String(value);
      fields.append(term, description);
    }
    const image = document.getElementById("payment-detail-image");
    const status = document.getElementById("payment-detail-image-status");
    image.hidden = true;
    image.removeAttribute("src");
    status.hidden = false;
    status.textContent = payment.evidenceAvailable ? "Cargando comprobante…" : "Sin comprobante disponible.";
    image.onload = () => { image.hidden = false; status.hidden = true; };
    image.onerror = () => { image.hidden = true; status.hidden = false; status.textContent = "No se pudo cargar el comprobante."; };
    if (payment.evidenceAvailable) image.src = api(`/api/v1/admin/payments/${encodeURIComponent(payment.id)}/evidence`);
    dialog.showModal();
  }

  document.querySelectorAll(".payment-detail-close").forEach(button => button.addEventListener("click", () => {
    document.getElementById("admin-payment-detail")?.close();
  }));
  document.getElementById("admin-payment-detail")?.addEventListener("close", () => {
    document.getElementById("payment-detail-image").removeAttribute("src");
  });

  function filteredPayments() {
    const query = (document.getElementById("admin-payments-search")?.value || "").trim().toLocaleLowerCase();
    return paymentRecords.filter(({payment, appointment}) => !query || [appointment.client?.name, appointment.client?.email,
      appointment.serviceName, payment.transactionRef, payment.senderBank].some(value => String(value || "").toLocaleLowerCase().includes(query)));
  }

  function renderPaymentColumns() {
    const records = filteredPayments();
    const paid = payment => ["succeeded", "PAGADO_EFECTIVO"].includes(payment.status);
    const groups = {
      review: records.filter(item => ["pending", "review", "PENDIENTE_EFECTIVO"].includes(item.payment.status)),
      approved: records.filter(item => paid(item.payment)),
      rejected: records.filter(item => paid(item.payment) || item.payment.status === "failed").slice(0, 25)
    };
    for (const [lane, items] of Object.entries(groups)) {
      const list = document.getElementById(`payment-list-${lane}`);
      document.getElementById(`payment-count-${lane}`).textContent = String(items.length);
      list.replaceChildren(...items.map(({payment, appointment}) => paymentCard(payment, appointment)));
      if (!items.length) {
        const empty = document.createElement("p");
        empty.className = "workspace-empty";
        empty.textContent = document.getElementById("admin-payments-search")?.value ? "Sin resultados para esta búsqueda." : lane === "review" ? "No hay pagos pendientes." : "No hay registros en esta columna.";
        list.append(empty);
      }
    }
    const values = {income: formatMoney(paymentMetrics?.monthlyIncome || 0, "USD"), pending: `${paymentRecords.filter(item => item.payment.status === "review").length} pagos`,
      verified: `${paymentRecords.filter(item => paid(item.payment)).length} aprobados`,
      cash: formatMoney(paymentRecords.filter(item => item.payment.status === "PENDIENTE_EFECTIVO").reduce((sum, item) => sum + Number(item.payment.amountUsd || item.payment.amount || 0), 0), "USD")};
    for (const [key, value] of Object.entries(values)) document.querySelector(`[data-payment-stat="${key}"]`).textContent = value;
    window.lucide?.createIcons();
  }

  async function loadPayments() {
    const reviewList = document.getElementById("payment-list-review");
    if (!reviewList) return;
    const message = document.getElementById("admin-payments-message");
    message.textContent = "Cargando pagos…";
    try {
      const [result, metrics] = await Promise.all([getJson("/api/v1/admin/appointments"), getJson("/api/v1/admin/kpis")]);
      paymentMetrics = metrics;
      paymentRecords = (result.items || []).flatMap(appointment => (appointment.payments || []).map(payment => ({payment, appointment})))
        .sort((first, second) => Date.parse(second.payment.reviewedAt || second.payment.createdAt) - Date.parse(first.payment.reviewedAt || first.payment.createdAt));
      renderPaymentColumns();
      const exportButton = document.getElementById("admin-payments-export");
      if (exportButton) exportButton.disabled = !paymentRecords.length;
      message.textContent = "Pagos actualizados.";
    } catch (error) {
      message.textContent = error.message;
    }
  }

  async function reviewPayment(paymentId, decision, note = "") {
    const response = await fetch(api(`/api/v1/admin/payments/${encodeURIComponent(paymentId)}/review`), {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
      body: JSON.stringify({ decision, note })
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "No se pudo actualizar el pago.");
    await loadPayments();
    if (decision === "approve") showPaymentToast();
    if (result.whatsappUrl && /^https:\/\/wa\.me\/[1-9]\d{6,14}\?text=/.test(result.whatsappUrl)) {
      const link = document.createElement("a");
      link.href = result.whatsappUrl;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = "Enviar confirmacion por WhatsApp";
      document.getElementById("admin-payments-message")?.append(link);
    }
  }

  let paymentToastTimer;
  function showPaymentToast() {
    const toast = document.getElementById("payment-success-toast");
    if (!toast) return;
    clearTimeout(paymentToastTimer);
    toast.hidden = false;
    paymentToastTimer = setTimeout(() => { toast.hidden = true; }, 5500);
  }

  document.getElementById("payment-detail-approve")?.addEventListener("click", async event => {
    const button = event.currentTarget;
    const dialog = document.getElementById("admin-payment-detail");
    const error = document.getElementById("payment-detail-error");
    button.disabled = true;
    error.textContent = "";
    try {
      await reviewPayment(dialog.dataset.paymentId, "approve");
      dialog.close();
    } catch (reviewError) {
      error.textContent = reviewError.message;
    } finally {
      button.disabled = false;
    }
  });
  document.getElementById("payment-detail-reject")?.addEventListener("click", () => {
    const detail = document.getElementById("admin-payment-detail");
    const dialog = document.getElementById("admin-reject-dialog");
    dialog.dataset.paymentId = detail.dataset.paymentId;
    document.getElementById("admin-reject-note").value = "";
    document.getElementById("admin-reject-error").textContent = "";
    detail.close();
    dialog.showModal();
  });

  const paymentLists = document.querySelector(".admin-payment-columns");
  document.getElementById("admin-payments-search")?.addEventListener("input", renderPaymentColumns);
  document.getElementById("admin-payments-export")?.addEventListener("click", () => {
    const rows = [["Fecha", "Cliente", "Servicio", "Referencia", "USD", "VES reportados", "Método", "Estado"],
      ...filteredPayments().map(({payment, appointment}) => [payment.createdAt, appointment.client?.name, appointment.serviceName,
        payment.transactionRef, payment.amountUsd || payment.amount, payment.reportedAmount, payment.paymentMethod, payment.status])];
    const escape = value => {let text = String(value ?? ""); if (/^\s*[=+@-]|^[\t\r\n]/.test(text)) text = `'${text}`; return `"${text.replace(/"/g, '""')}"`;};
    const url = URL.createObjectURL(new Blob(["\uFEFF", rows.map(row => row.map(escape).join(",")).join("\r\n")], {type: "text/csv;charset=utf-8"}));
    const link = document.createElement("a");
    link.href = url; link.download = `pagos-${new Date().toISOString().slice(0, 10)}.csv`; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  if (paymentLists) {
    paymentLists.addEventListener("click", async event => {
      const viewButton = event.target.closest("[data-payment-view]");
      if (viewButton) {
        openPaymentDetail(viewButton.dataset.paymentView);
        return;
      }
      const cashButton = event.target.closest("[data-cash-receive]");
      if (cashButton) {
        const currency = paymentLists.querySelector(`[data-cash-currency="${CSS.escape(cashButton.dataset.cashReceive)}"]`)?.value;
        cashButton.disabled = true;
        try {
          const response = await fetch(api(`/api/v1/admin/payments/${encodeURIComponent(cashButton.dataset.cashReceive)}/cash-received`), {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
            body: JSON.stringify({ currency })
          });
          const result = await response.json();
          if (!response.ok) throw new Error(result.error || "No se pudo registrar el efectivo.");
          await loadPayments();
        } catch (error) {
          document.getElementById("admin-payments-message").textContent = error.message;
          cashButton.disabled = false;
        }
        return;
      }
      const button = event.target.closest("[data-review]");
      if (!button) return;
      if (button.dataset.review === "reject") {
        const dialog = document.getElementById("admin-reject-dialog");
        dialog.dataset.paymentId = button.dataset.paymentId;
        document.getElementById("admin-reject-note").value = "";
        document.getElementById("admin-reject-error").textContent = "";
        dialog.showModal();
        return;
      }
      button.disabled = true;
      try {
        await reviewPayment(button.dataset.paymentId, "approve");
      } catch (error) {
        document.getElementById("admin-payments-message").textContent = error.message;
      } finally {
        button.disabled = false;
      }
    });
  }

  const rejectForm = document.getElementById("admin-reject-form");
  if (rejectForm) {
    rejectForm.addEventListener("submit", async event => {
      if (event.submitter?.value !== "confirm") return;
      event.preventDefault();
      const dialog = document.getElementById("admin-reject-dialog");
      const note = document.getElementById("admin-reject-note").value.trim();
      const error = document.getElementById("admin-reject-error");
      if (!note) {
        error.textContent = "Escribe el motivo del rechazo.";
        return;
      }
      const confirm = document.getElementById("admin-reject-confirm");
      confirm.disabled = true;
      try {
        await reviewPayment(dialog.dataset.paymentId, "reject", note);
        dialog.close();
      } catch (reviewError) {
        error.textContent = reviewError.message;
      } finally {
        confirm.disabled = false;
      }
    });
  }

  document.getElementById("admin-payments-refresh")?.addEventListener("click", loadPayments);
  document.getElementById("admin-logout")?.addEventListener("click", async () => {
    const response = await fetch(api("/api/v1/admin/logout"), {
      method: "POST",
      credentials: "same-origin",
      headers: { "X-CSRFToken": csrf }
    });
    if (response.ok) window.location.assign("/gestion/");
  });
  document.addEventListener("keydown", event => {
    const editingField = event.target instanceof HTMLElement && event.target.closest("input, textarea, select, [contenteditable='true']");
    if (event.altKey && event.key.toLowerCase() === "e" && !event.repeat && !editingField) {
      event.preventDefault();
      window.location.assign("/gestion/");
    }
  });

  loadSummary();
  loadPayments();
})();
