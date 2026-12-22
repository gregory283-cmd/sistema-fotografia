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
    const baseline = 208;
    const left = 42;
    const step = 104;
    const top = 24;
    const max = Math.max(...series.map(item => Number(item[key]) || 0), 1);
    svg.replaceChildren();
    for (const y of [42, 84, 126, 168, baseline]) {
      svg.append(createSvgElement("line", { x1: 30, y1: y, x2: 620, y2: y, class: "admin-gridline" }));
    }
    const points = series.map((item, index) => {
      const value = Number(item[key]) || 0;
      const x = left + index * step;
      const y = baseline - value / max * (baseline - top);
      if (kind === "bar") {
        svg.append(createSvgElement("rect", { x: x - 20, y, width: 40, height: baseline - y, rx: 2, class: "admin-chart-bar" }));
        const valueLabel = createSvgElement("text", { x, y: Math.max(15, y - 7), class: "admin-chart-value" });
        valueLabel.textContent = String(value);
        svg.append(valueLabel);
      }
      const month = createSvgElement("text", { x, y: 238, "text-anchor": "middle", class: "admin-chart-label" });
      month.textContent = item.month;
      svg.append(month);
      return { x, y };
    });
    if (kind === "line") {
      const path = createSvgElement("path", { d: points.map((point, index) => `${index ? "L" : "M"}${point.x} ${point.y}`).join(" "), class: "admin-chart-income" });
      svg.prepend(path);
      points.forEach(point => svg.append(createSvgElement("circle", { cx: point.x, cy: point.y, r: 3.5, class: "admin-chart-point" })));
    }
  }

  async function loadSummary() {
    const panel = document.getElementById("admin-income-chart");
    if (!panel) return;
    try {
      const metrics = await getJson("/api/v1/admin/kpis");
      const money = new Intl.NumberFormat("es-VE", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
      document.querySelector('[data-kpi="monthlyIncome"]').textContent = money.format(metrics.monthlyIncome);
      document.querySelector('[data-kpi="activeAppointments"]').textContent = String(metrics.activeAppointments);
      document.querySelector('[data-kpi="pendingAppointments"]').textContent = String(metrics.pendingAppointments);
      document.querySelector('[data-kpi="conversion"]').textContent = `${metrics.conversion}%`;
      drawChart(panel, metrics.monthlySeries || [], "income", "line");
      drawChart(document.getElementById("admin-booking-chart"), metrics.monthlySeries || [], "appointments", "bar");
    } catch (error) {
      reportError("admin-summary-error", error);
    }
  }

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
    const title = document.createElement("strong");
    title.textContent = appointment.client?.name || "Cliente";
    const detail = document.createElement("p");
    detail.textContent = `${appointment.serviceName || appointment.serviceId} · ${appointment.date} · ${appointment.timeSlot}`;
    card.append(title, detail);
    const cashPending = payment.status === "PENDIENTE_EFECTIVO";
    const cashPaid = payment.status === "PAGADO_EFECTIVO";
    if (cashPending) {
      const amount = document.createElement("p");
      amount.textContent = `Por cobrar: ${formatMoney(payment.amount, "USD")} · ${formatMoney(payment.amountCop, "COP")}`;
      const currency = document.createElement("select");
      currency.className = "client-field";
      currency.dataset.cashCurrency = payment.id;
      currency.setAttribute("aria-label", "Moneda recibida en efectivo");
      currency.add(new Option("Pagó en USD", "USD"));
      currency.add(new Option("Pagó en COP", "COP"));
      const receive = document.createElement("button");
      receive.type = "button";
      receive.className = "primary-button";
      receive.dataset.cashReceive = payment.id;
      receive.textContent = "Registrar efectivo recibido";
      card.append(amount, currency, receive);
    } else if (cashPaid) {
      const received = document.createElement("p");
      received.textContent = `Recibido: ${formatMoney(payment.receivedAmount, payment.receivedCurrency)} · Equivalente: ${formatMoney(payment.amountCop, "COP")} · Tasa aplicada: ${payment.copRateApplied}`;
      card.append(received);
    } else {
      const reference = document.createElement("p");
      const expectedVes = payment.expectedAmountVes
        ? ` · esperado ${formatMoney(payment.expectedAmountVes, "VES")}`
        : "";
      const appliedRate = payment.vesRateApplied
        ? ` · tasa aplicada ${formatMoney(payment.vesRateApplied, "VES")}/USD`
        : "";
      reference.textContent = `Referencia ${payment.transactionRef || "sin referencia"} · enviado ${formatMoney(payment.reportedAmount, payment.currency)}${expectedVes}${appliedRate}`;
      const bank = document.createElement("p");
      bank.textContent = `${payment.senderBank || "Banco no indicado"} · ${payment.senderPhone || "Teléfono no indicado"}`;
      card.append(reference, bank);
    }
    if (payment.evidenceAvailable) {
      const evidence = document.createElement("a");
      evidence.href = api(`/api/v1/admin/payments/${encodeURIComponent(payment.id)}/evidence`);
      evidence.target = "_blank";
      evidence.rel = "noopener noreferrer";
      evidence.textContent = "Ver comprobante";
      card.append(evidence);
    }
    if (payment.status === "pending" || payment.status === "review") {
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

  async function loadPayments() {
    const reviewList = document.getElementById("payment-list-review");
    if (!reviewList) return;
    const message = document.getElementById("admin-payments-message");
    message.textContent = "Cargando pagos…";
    try {
      const result = await getJson("/api/v1/admin/appointments");
      const groups = { review: [], approved: [], rejected: [] };
      for (const appointment of result.items || []) {
        for (const payment of appointment.payments || []) {
          const lane = payment.status === "succeeded" || payment.status === "PAGADO_EFECTIVO" ? "approved"
            : payment.status === "failed" ? "rejected"
              : ["pending", "review", "PENDIENTE_EFECTIVO"].includes(payment.status) ? "review" : null;
          if (lane) groups[lane].push({ payment, appointment });
        }
      }
      for (const lane of Object.keys(groups)) {
        const list = document.getElementById(`payment-list-${lane}`);
        const count = document.getElementById(`payment-count-${lane}`);
        count.textContent = String(groups[lane].length);
        list.replaceChildren();
        if (!groups[lane].length) {
          const empty = document.createElement("p");
          empty.className = "admin-payment-empty";
          empty.textContent = lane === "review" ? "No hay comprobantes por revisar." : "No hay pagos en esta columna.";
          list.append(empty);
        }
        groups[lane].forEach(({ payment, appointment }) => list.append(paymentCard(payment, appointment)));
      }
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
  }

  const paymentLists = document.querySelector(".admin-payment-columns");
  if (paymentLists) {
    paymentLists.addEventListener("click", async event => {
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
