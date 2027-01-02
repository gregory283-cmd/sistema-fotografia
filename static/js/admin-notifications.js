(() => {
  const root = document.getElementById("admin-notifications-module");
  if (!root) return;

  const csrf = document.querySelector("#admin-csrf-form [name=csrfmiddlewaretoken]")?.value || "";
  const api = path => window.apiUrl(path);
  const form = document.getElementById("admin-notification-settings-form");
  const emailInput = document.getElementById("notif-alert-email");
  const whatsappInput = document.getElementById("notif-alert-whatsapp");
  const emailEnabledInput = document.getElementById("notif-email-enabled");
  const whatsappEnabledInput = document.getElementById("notif-whatsapp-enabled");
  const whatsappModeInput = document.getElementById("notif-whatsapp-mode");
  const publicBookingInput = document.getElementById("notif-public-booking");
  const adminBookingInput = document.getElementById("notif-admin-booking");
  const suggestedEmailButton = document.getElementById("notif-use-suggested-email");
  const suggestedWhatsappButton = document.getElementById("notif-use-suggested-whatsapp");
  const emailSourceHint = document.getElementById("notif-email-source-hint");
  const whatsappSourceHint = document.getElementById("notif-whatsapp-source-hint");
  const settingsMessage = document.getElementById("notif-settings-message");
  const settingsError = document.getElementById("notif-settings-error");
  const testResultsBox = document.getElementById("notif-test-results");
  const searchFilter = document.getElementById("notif-filter-search");
  const audienceFilter = document.getElementById("notif-filter-audience");
  const channelFilter = document.getElementById("notif-filter-channel");
  const statusFilter = document.getElementById("notif-filter-status");
  const historyMessage = document.getElementById("notif-history-message");
  const historyError = document.getElementById("notif-history-error");
  const deliveryList = document.getElementById("notif-delivery-list");
  let searchDebounce;

  const initialParams = new URLSearchParams(window.location.search);
  if (initialParams.get("status")) statusFilter.value = initialParams.get("status");
  if (initialParams.get("channel")) channelFilter.value = initialParams.get("channel");
  if (initialParams.get("audience")) audienceFilter.value = initialParams.get("audience");
  if (initialParams.get("search")) searchFilter.value = initialParams.get("search");

  async function requestJson(path, options = {}) {
    const response = await fetch(api(path), {
      credentials: "same-origin",
      ...options,
      headers: { "X-CSRFToken": csrf, ...(options.body ? { "Content-Type": "application/json" } : {}), ...(options.headers || {}) },
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "No se pudo completar la operación.");
    return payload;
  }

  function formatDateTime(iso) {
    if (!iso) return "";
    const parsed = new Date(iso);
    return Number.isNaN(parsed.getTime()) ? iso : new Intl.DateTimeFormat("es-VE", { dateStyle: "short", timeStyle: "short" }).format(parsed);
  }

  function setStat(key, value) {
    document.querySelectorAll(`[data-notif-stat="${key}"]`).forEach(el => { el.textContent = value; });
  }

  function updateSidebarBadge(attention) {
    const count = Number(attention) || 0;
    document.querySelectorAll('[data-summary-badge="notifications"]').forEach(badge => {
      badge.textContent = String(count);
      badge.hidden = count <= 0;
    });
  }

  function renderSettings(settings, health) {
    if (!settings) return;
    emailEnabledInput.checked = Boolean(settings.emailEnabled);
    whatsappEnabledInput.checked = Boolean(settings.whatsappEnabled);
    if (document.activeElement !== emailInput) emailInput.value = settings.configuredEmail || settings.resolvedEmail || "";
    if (document.activeElement !== whatsappInput) whatsappInput.value = settings.configuredWhatsapp || settings.resolvedWhatsapp || "";
    whatsappModeInput.value = settings.whatsappDeliveryMode || "";
    publicBookingInput.checked = Boolean(settings.notifyOnPublicBooking);
    adminBookingInput.checked = Boolean(settings.notifyOnAdminBooking);

    emailSourceHint.replaceChildren();
    if (settings.email) {
      emailSourceHint.append(document.createTextNode("Destino activo: "));
      const strong = document.createElement("strong");
      strong.textContent = settings.email;
      emailSourceHint.append(strong);
    } else emailSourceHint.textContent = settings.emailEnabled ? "Ingresa el correo que recibirá los avisos." : "Las alertas por correo están desactivadas.";

    whatsappSourceHint.replaceChildren();
    if (settings.whatsapp) {
      whatsappSourceHint.append(document.createTextNode("Destino activo: "));
      const strong = document.createElement("strong");
      strong.textContent = settings.whatsapp;
      whatsappSourceHint.append(strong);
    } else whatsappSourceHint.textContent = settings.whatsappEnabled ? "Ingresa el número internacional del estudio." : "Las alertas por WhatsApp están desactivadas.";

    const suggestedEmail = settings.suggestedEmail || settings.accountEmail || "";
    suggestedEmailButton.hidden = !suggestedEmail || suggestedEmail === emailInput.value.trim();
    if (!suggestedEmailButton.hidden) {
      suggestedEmailButton.textContent = `Usar registrado (${suggestedEmail})`;
      suggestedEmailButton.dataset.suggested = suggestedEmail;
    }
    const suggestedWhatsapp = settings.suggestedWhatsapp || "";
    suggestedWhatsappButton.hidden = !suggestedWhatsapp || suggestedWhatsapp === whatsappInput.value.trim();
    if (!suggestedWhatsappButton.hidden) {
      suggestedWhatsappButton.textContent = `Usar registrado (${suggestedWhatsapp})`;
      suggestedWhatsappButton.dataset.suggested = suggestedWhatsapp;
    }

    setStat("channels", settings.email && settings.whatsapp ? "Correo + WhatsApp" : settings.email ? "Solo correo" : settings.whatsapp ? "Solo WhatsApp" : "Sin destino");
    setStat("channelsDetail", settings.email && settings.whatsapp ? "Ambos canales activos para nuevas reservas" : "Revisa los canales activos del estudio");
    if (health) {
      for (const [id, key, label] of [["notif-health-email", "email", "Correo"], ["notif-health-whatsapp", "whatsapp", "WhatsApp"]]) {
        const pill = document.getElementById(id);
        if (!pill || !health[key]) continue;
        pill.classList.toggle("is-ready", Boolean(health[key].ready));
        pill.classList.toggle("is-warn", !health[key].ready);
        const span = pill.querySelector("span");
        if (span) span.textContent = `${label}: ${health[key].provider}`;
      }
    }
  }

  function icon(name) {
    const element = document.createElement("i");
    element.dataset.lucide = name;
    element.setAttribute("aria-hidden", "true");
    return element;
  }

  function renderDelivery(item) {
    const card = document.createElement("article");
    card.className = "notif-delivery-card";
    card.dataset.status = item.status;
    if (item.manualActionRequired) card.dataset.manual = "true";
    const main = document.createElement("div");
    main.className = "notif-delivery-main";
    const badges = document.createElement("div");
    badges.className = "notif-delivery-badges";
    const audience = document.createElement("span");
    audience.className = `notif-badge ${item.audience === "studio" ? "notif-badge-studio" : ""}`.trim();
    audience.append(icon(item.audience === "studio" ? "building-2" : "user"), document.createTextNode(item.audienceLabel));
    const channel = document.createElement("span");
    channel.className = "notif-badge";
    channel.append(icon(item.channel === "whatsapp" ? "message-circle" : "mail"), document.createTextNode(item.channelLabel));
    const status = document.createElement("span");
    status.className = `notif-badge ${item.manualActionRequired ? "notif-badge-manual" : item.status === "sent" ? "notif-badge-sent" : item.status === "failed" ? "notif-badge-failed" : ["queued", "sending"].includes(item.status) ? "notif-badge-queued" : ""}`.trim();
    status.textContent = item.statusLabel;
    badges.append(audience, channel, status);
    const title = document.createElement("p");
    title.className = "notif-delivery-title";
    title.textContent = `${item.eventLabel} · ${item.clientName}`;
    const meta = document.createElement("p");
    meta.className = "notif-delivery-meta";
    const time = item.sentAt ? `Enviado ${formatDateTime(item.sentAt)}` : item.status === "queued" && item.nextAttemptAt ? `Programado ${formatDateTime(item.nextAttemptAt)}` : `Creado ${formatDateTime(item.createdAt)}`;
    meta.textContent = `Destino: ${item.recipient} · Sesión: ${item.serviceName} (${item.appointmentDate} · ${item.appointmentTime}) · ${time}`;
    main.append(badges, title, meta);
    if (item.lastError && item.status !== "sent") {
      const error = document.createElement("p");
      error.className = "notif-delivery-error";
      error.textContent = item.lastError;
      main.append(error);
    }
    const actions = document.createElement("div");
    actions.className = "notif-delivery-actions";
    if (item.whatsappUrl && /^https:\/\/wa\.me\/[1-9]\d{6,14}\?text=/.test(item.whatsappUrl)) {
      const link = document.createElement("a");
      link.className = item.manualActionRequired ? "primary-button" : "today-button";
      link.href = item.whatsappUrl;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.append(icon("message-circle"), document.createTextNode("Abrir WhatsApp"));
      actions.append(link);
    }
    if (["failed", "queued"].includes(item.status)) {
      const retry = document.createElement("button");
      retry.type = "button";
      retry.className = "today-button";
      retry.dataset.retryDelivery = String(item.id);
      retry.append(icon("rotate-ccw"), document.createTextNode("Reintentar"));
      actions.append(retry);
    }
    if (item.agendaUrl) {
      const agenda = document.createElement("a");
      agenda.className = "today-button";
      agenda.href = item.agendaUrl;
      agenda.append(icon("calendar-days"), document.createTextNode("Ver cita"));
      actions.append(agenda);
    }
    card.append(main, actions);
    return card;
  }

  async function loadNotifications() {
    historyError.textContent = "";
    const params = new URLSearchParams();
    if (statusFilter.value) params.set("status", statusFilter.value);
    if (channelFilter.value) params.set("channel", channelFilter.value);
    if (audienceFilter.value) params.set("audience", audienceFilter.value);
    if (searchFilter.value.trim()) params.set("search", searchFilter.value.trim());
    const query = params.toString();
    try {
      const result = await requestJson(`/api/v1/admin/notifications${query ? `?${query}` : ""}`);
      renderSettings(result.settings, result.health);
      if (result.counts) {
        setStat("sent", String(result.counts.sent ?? 0));
        setStat("queued", String(result.counts.queued ?? 0));
        setStat("attention", String(result.counts.attention ?? 0));
        setStat("overdueHint", result.counts.overdue > 0 ? `${result.counts.overdue} con retraso mayor a 10 min` : "Recordatorios y avisos pendientes");
        updateSidebarBadge(result.counts.attention ?? 0);
      }
      const items = result.items || [];
      if (!items.length) {
        const empty = document.createElement("p");
        empty.className = "workspace-empty";
        empty.textContent = query ? "No hay notificaciones que coincidan con los filtros." : "Todavía no hay notificaciones registradas.";
        deliveryList.replaceChildren(empty);
      } else deliveryList.replaceChildren(...items.map(renderDelivery));
      window.lucide?.createIcons();
    } catch (error) { historyError.textContent = error.message; }
  }

  suggestedEmailButton.addEventListener("click", () => {
    emailInput.value = suggestedEmailButton.dataset.suggested || "";
    emailEnabledInput.checked = true;
    suggestedEmailButton.hidden = true;
  });
  suggestedWhatsappButton.addEventListener("click", () => {
    whatsappInput.value = suggestedWhatsappButton.dataset.suggested || "";
    whatsappEnabledInput.checked = true;
    suggestedWhatsappButton.hidden = true;
  });

  form.addEventListener("submit", async event => {
    event.preventDefault();
    settingsMessage.textContent = "";
    settingsError.textContent = "";
    const button = document.getElementById("notif-save-settings");
    button.disabled = true;
    try {
      const result = await requestJson("/api/v1/admin/notifications/settings", {
        method: "POST",
        body: JSON.stringify({
          bookingAlertEmail: emailInput.value.trim(),
          bookingAlertWhatsapp: whatsappInput.value.trim(),
          emailAlertsEnabled: emailEnabledInput.checked,
          whatsappAlertsEnabled: whatsappEnabledInput.checked,
          whatsappDeliveryMode: whatsappModeInput.value,
          notifyOnPublicBooking: publicBookingInput.checked,
          notifyOnAdminBooking: adminBookingInput.checked,
        }),
      });
      renderSettings(result.settings, result.health);
      settingsMessage.textContent = "Configuración de notificaciones guardada correctamente.";
      window.lucide?.createIcons();
    } catch (error) { settingsError.textContent = error.message; }
    finally { button.disabled = false; }
  });

  function renderTestResults(results) {
    testResultsBox.replaceChildren();
    for (const [key, label] of [["email", "Correo"], ["whatsapp", "WhatsApp"]]) {
      const info = results?.[key];
      if (!info) continue;
      const row = document.createElement("div");
      row.className = "notif-test-result-item";
      const text = document.createElement("span");
      text.className = info.ok ? "is-ok" : "is-fail";
      text.textContent = `${label}: ${info.detail || (info.ok ? "Enviado" : "No enviado")}`;
      row.append(text);
      if (info.whatsappUrl && /^https:\/\/wa\.me\/[1-9]\d{6,14}\?text=/.test(info.whatsappUrl)) {
        const link = document.createElement("a");
        link.className = "today-button";
        link.href = info.whatsappUrl;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.append(icon("external-link"), document.createTextNode("Abrir mensaje en WhatsApp"));
        row.append(link);
      }
      testResultsBox.append(row);
    }
    testResultsBox.hidden = !testResultsBox.childElementCount;
    window.lucide?.createIcons();
  }

  async function testChannel(channel, button) {
    settingsMessage.textContent = "";
    settingsError.textContent = "";
    testResultsBox.hidden = true;
    button.disabled = true;
    try {
      const result = await requestJson("/api/v1/admin/notifications/test", {
        method: "POST",
        body: JSON.stringify({ channel, email: emailInput.value.trim(), whatsapp: whatsappInput.value.trim() }),
      });
      renderTestResults(result.results);
    } catch (error) { settingsError.textContent = error.message; }
    finally { button.disabled = false; }
  }
  for (const [id, channel] of [["notif-test-both", "both"], ["notif-test-email", "email"], ["notif-test-whatsapp", "whatsapp"]]) {
    document.getElementById(id).addEventListener("click", event => testChannel(channel, event.currentTarget));
  }

  document.getElementById("admin-notifications-refresh").addEventListener("click", () => { historyMessage.textContent = ""; loadNotifications(); });
  document.getElementById("admin-notifications-process").addEventListener("click", async event => {
    const button = event.currentTarget;
    button.disabled = true;
    historyMessage.textContent = "";
    historyError.textContent = "";
    try {
      const result = await requestJson("/api/v1/admin/notifications/process", { method: "POST" });
      historyMessage.textContent = result.processed ? `Se procesaron ${result.processed} notificaciones.` : "No había notificaciones vencidas.";
      await loadNotifications();
    } catch (error) { historyError.textContent = error.message; }
    finally { button.disabled = false; }
  });
  document.getElementById("admin-notifications-retry-failed").addEventListener("click", async event => {
    const button = event.currentTarget;
    button.disabled = true;
    historyMessage.textContent = "";
    historyError.textContent = "";
    try {
      const result = await requestJson("/api/v1/admin/notifications/retry-failed", { method: "POST" });
      historyMessage.textContent = result.requeued ? `Reintentos: ${result.requeued}; procesadas: ${result.processed}.` : "No hay notificaciones fallidas.";
      await loadNotifications();
    } catch (error) { historyError.textContent = error.message; }
    finally { button.disabled = false; }
  });
  deliveryList.addEventListener("click", async event => {
    const button = event.target.closest("[data-retry-delivery]");
    if (!button) return;
    button.disabled = true;
    historyMessage.textContent = "";
    historyError.textContent = "";
    try {
      const result = await requestJson(`/api/v1/admin/notifications/${encodeURIComponent(button.dataset.retryDelivery)}/retry`, { method: "POST" });
      historyMessage.textContent = result.success ? "Notificación enviada correctamente." : "Se intentó el envío; revisa el detalle.";
      await loadNotifications();
    } catch (error) { historyError.textContent = error.message; button.disabled = false; }
  });
  for (const control of [audienceFilter, channelFilter, statusFilter]) control.addEventListener("change", loadNotifications);
  searchFilter.addEventListener("input", () => { clearTimeout(searchDebounce); searchDebounce = setTimeout(loadNotifications, 240); });
  loadNotifications();
})();
