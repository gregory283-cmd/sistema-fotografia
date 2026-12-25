window.lucide?.createIcons();

const state = {
  base: 150,
  category: "Retrato Personal",
  serviceId: "portrait",
  appointmentId: null,
  hours: 1,
  paymentMode: null,
  baseHours: 1,
  hourlyRate: 50,
  seasonalFactor: 0,
  discount: 0,
  vesPerUsdRaw: "",
  location: "studio",
  selectedDate: "",
  selectedTime: "",
  total: 200,
  pendingReservation: null,
  emailVerificationToken: null,
  verifiedEmail: "",
  verificationEmail: "",
  whatsappVerificationToken: null,
  whatsappPhone: "",
  cedula: "",
  pendingBookingButton: null
};

const bookingSection = document.querySelector(".booking-section");
const bookingCover = document.querySelector(".booking-summary-cover img");
if (bookingCover) {
  const useFallbackCover = () => { bookingCover.src = bookingCover.dataset.fallbackSrc; };
  bookingCover.addEventListener("error", useFallbackCover, {once:true});
  if (bookingCover.complete && !bookingCover.naturalWidth) useFallbackCover();
}


function formatVesDeposit(depositUsd, rate) {
  if (!/^\d+(?:\.\d+)?$/.test(rate)) return "";
  const [whole, fraction = ""] = rate.split(".");
  const scale = 10n ** BigInt(fraction.length);
  const usdCents = BigInt(Math.round(Number(depositUsd) * 100));
  const scaledCents = usdCents * BigInt(whole + fraction);
  let cents = scaledCents / scale;
  const remainder = scaledCents % scale;
  if (remainder * 2n >= scale) cents += 1n;
  return `${new Intl.NumberFormat("es-VE").format(cents / 100n)},${String(cents % 100n).padStart(2, "0")}`;
}


const initialServiceCard = document.querySelector(".service-card.active");
if (initialServiceCard) {
  state.base = Number(initialServiceCard.dataset.base);
  state.baseHours = Number(initialServiceCard.dataset.baseHours || 1);
  state.hours = state.baseHours;
  state.hourlyRate = Number(initialServiceCard.dataset.hourlyRate || 0);
  state.category = initialServiceCard.dataset.name;
  state.serviceId = initialServiceCard.dataset.service;
}

const authenticatedClientContext = document.getElementById("authenticated-client-context");

function clientProfileValue(fieldId, profileKey) {
  return document.getElementById(fieldId)?.value.trim()
    || (profileKey === "phone" ? state.whatsappPhone : "")
    || authenticatedClientContext?.dataset[profileKey]
    || "";
}

function hasNotificationConsent(channel, checkboxId) {
  if (authenticatedClientContext) return authenticatedClientContext.dataset[`${channel}Consent`] === "true";
  return document.getElementById(checkboxId)?.checked || false;
}

function parseBsAmount(value) {
  let normalized = String(value).trim().replace(/\s|bs/gi, "");
  if (normalized.includes(".") && normalized.includes(",")) {
    normalized = normalized.replace(/\./g, "").replace(",", ".");
  } else if (normalized.includes(",")) {
    normalized = normalized.replace(",", ".");
  } else if ((normalized.match(/\./g) || []).length > 1 || /^\d{1,3}\.\d{3}$/.test(normalized)) {
    normalized = normalized.replace(/\./g, "");
  }
  const amount = Number(normalized);
  return Number.isFinite(amount) && amount > 0 ? amount : null;
}

function parseBsInput(value) {
  const raw = String(value).trim().replace(/\s|bs/gi, "").replace(/[^\d.,]/g, "");
  if (!raw) return "";
  const commaIndex = raw.lastIndexOf(",");
  if (commaIndex >= 0) {
    const integer = raw.slice(0, commaIndex).replace(/\D/g, "");
    const fraction = raw.slice(commaIndex + 1).replace(/\D/g, "").slice(0, 2);
    return `${integer}${integer || raw.slice(0, commaIndex) ? "," : "0,"}${fraction}`;
  }
  const dotIndex = raw.lastIndexOf(".");
  if (dotIndex >= 0 && !/^\d{1,3}(?:\.\d{3})+$/.test(raw)) {
    const integer = raw.slice(0, dotIndex).replace(/\D/g, "");
    const fraction = raw.slice(dotIndex + 1).replace(/\D/g, "").slice(0, 2);
    return `${integer || "0"},${fraction}`;
  }
  return raw.replace(/\D/g, "");
}

function formatBsRaw(raw) {
  if (!raw) return "";
  const commaIndex = raw.indexOf(",");
  const integerDigits = (commaIndex >= 0 ? raw.slice(0, commaIndex) : raw).replace(/\D/g, "");
  const fraction = commaIndex >= 0 ? raw.slice(commaIndex + 1).replace(/\D/g, "").slice(0, 2) : "";
  const integer = integerDigits
    ? new Intl.NumberFormat("es-VE", { maximumFractionDigits: 0 }).format(Number(integerDigits))
    : "";
  return integer + (commaIndex >= 0 ? `,${fraction}` : "");
}

function displayIndexToRaw(value, displayIndex) {
  return [...value.slice(0, displayIndex)].filter(character => /[\d,]/.test(character)).length;
}

function bindBsAmountInput(input) {
  let rawValue = "";
  const render = rawCaret => {
    input.value = formatBsRaw(rawValue);
    const caret = formatBsRaw(rawValue.slice(0, rawCaret)).length;
    input.setSelectionRange(caret, caret);
  };

  input.addEventListener("beforeinput", event => {
    if (!event.cancelable || event.isComposing) return;
    const inputType = event.inputType || "";
    const displayStart = input.selectionStart ?? input.value.length;
    const displayEnd = input.selectionEnd ?? displayStart;
    let start = displayIndexToRaw(input.value, displayStart);
    let end = displayIndexToRaw(input.value, displayEnd);

    if (inputType === "insertText" && event.data !== null) {
      event.preventDefault();
      if (/^\d$/.test(event.data)) {
        rawValue = rawValue.slice(0, start) + event.data + rawValue.slice(end);
        render(start + 1);
      } else if (/^[.,]$/.test(event.data) && !rawValue.includes(",")) {
        const decimal = start === 0 ? "0," : ",";
        rawValue = rawValue.slice(0, start) + decimal + rawValue.slice(end);
        render(start + decimal.length);
      }
      return;
    }

    if (inputType === "deleteContentBackward" || inputType === "deleteContentForward") {
      event.preventDefault();
      if (start === end) {
        if (inputType === "deleteContentBackward") start = Math.max(0, start - 1);
        else end = Math.min(rawValue.length, end + 1);
      }
      rawValue = rawValue.slice(0, start) + rawValue.slice(end);
      render(start);
    }
  });

  input.addEventListener("input", () => {
    rawValue = parseBsInput(input.value);
    render(displayIndexToRaw(input.value, input.selectionStart ?? input.value.length));
  });

  input.addEventListener("paste", event => {
    event.preventDefault();
    const pasted = parseBsInput(event.clipboardData?.getData("text") || "");
    if (!pasted) return;
    const start = displayIndexToRaw(input.value, input.selectionStart ?? input.value.length);
    const end = displayIndexToRaw(input.value, input.selectionEnd ?? start);
    rawValue = rawValue.slice(0, start) + pasted + rawValue.slice(end);
    render(start + pasted.length);
  });

  input.addEventListener("focus", () => {
    if (rawValue.endsWith(",00")) {
      rawValue = rawValue.slice(0, -3);
      render(rawValue.length);
    }
  });

  input.addEventListener("blur", () => {
    const amount = parseBsAmount(formatBsRaw(rawValue));
    if (amount !== null) {
      rawValue = amount.toFixed(2).replace(".", ",");
      render(rawValue.length);
    }
  });

  input.form.addEventListener("reset", () => {
    rawValue = "";
    requestAnimationFrame(() => render(0));
  });
}

function formatVenezuelanPhone(value) {
  const raw = String(value);
  const hasPlus = raw.trimStart().startsWith("+");
  let digits = raw.replace(/\D/g, "");
  const international = digits.startsWith("58") && (hasPlus || digits.length > 11);
  if (international) {
    let national = digits.slice(2);
    if (national.startsWith("0")) national = national.slice(1);
    national = national.slice(0, 10);
    const prefix = national.slice(0, 3);
    const line = national.slice(3);
    return `+58${prefix ? ` ${prefix}` : ""}${line ? `-${line}` : ""}`;
  }
  digits = digits.slice(0, 11);
  if (digits.length <= 4) return digits;
  return `${digits.slice(0, 4)}-${digits.slice(4)}`;
}

function formatWhileTyping(input, formatter, tokenPattern) {
  input.addEventListener("input", () => {
    const caret = input.selectionStart ?? input.value.length;
    const tokensBeforeCaret = [...input.value.slice(0, caret)].filter(character => tokenPattern.test(character)).length;
    const formatted = formatter(input.value);
    input.value = formatted;
    let position = 0;
    let tokensSeen = 0;
    while (position < formatted.length && tokensSeen < tokensBeforeCaret) {
      if (tokenPattern.test(formatted[position])) tokensSeen += 1;
      position += 1;
    }
    input.setSelectionRange(position, position);
  });
}

window.formatBsAmount = value => {
  const amount = Number(value);
  return Number.isFinite(amount)
    ? new Intl.NumberFormat("es-VE", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(amount) + " Bs"
    : "";
};

async function readJsonResponse(response, actionLabel) {
  const body = await response.text();
  if (!body.trim()) {
    throw new Error(response.ok
      ? `El servidor respondió vacío al ${actionLabel}. Comprueba que la API esté activa.`
      : `${actionLabel} no disponible (HTTP ${response.status}).`);
  }
  let result;
  try {
    result = JSON.parse(body);
  } catch (_) {
    throw new Error(`El servidor envió una respuesta inválida al ${actionLabel} (HTTP ${response.status}).`);
  }
  if (!response.ok) throw new Error(result.error || `${actionLabel} no disponible (HTTP ${response.status}).`);
  return result;
}

function calculateQuote() {
  const addons = [...document.querySelectorAll(".addon-checkbox")].filter(item => item.checked);
  const addonsCost = addons.reduce((sum, item) => sum + Number(item.dataset.price), 0);
  const extraHours = Math.max(0, state.hours - state.baseHours);
  const extraHoursCost = extraHours * state.hourlyRate;

  const subtotal = state.base + extraHoursCost + addonsCost;
  const adjusted = subtotal * (1 + state.seasonalFactor) - state.discount;
  state.total = adjusted % 2 === 0.5 ? Math.floor(adjusted) : Math.round(adjusted);
  const depositUsd = (state.total * 30 / 100).toFixed(2);
  const balanceUsd = (state.total - Number(depositUsd)).toFixed(2);
  const depositVes = formatVesDeposit(depositUsd, state.vesPerUsdRaw);
  document.getElementById("modal-total").textContent = `$${state.total} USD`;
  const modalDeposit = document.getElementById("modal-deposit");
  modalDeposit.textContent = `$${depositUsd} USD`;
  let modalDepositVes = document.getElementById("modal-deposit-ves");
  if (!modalDepositVes) {
    modalDepositVes = document.createElement("strong");
    modalDepositVes.id = "modal-deposit-ves";
    modalDeposit.insertAdjacentElement("afterend", modalDepositVes);
  }
  modalDepositVes.hidden = false;
  modalDepositVes.textContent = depositVes
    ? `Bs. ${depositVes}`
    : "Tasa en bolívares no disponible";
  document.getElementById("modal-balance").textContent = `$${balanceUsd} USD`;
  document.getElementById("hours-display").textContent = `${state.hours} ${state.hours === 1 ? "Hora" : "Horas"}`;
  document.getElementById("hours-less").disabled = state.hours <= state.baseHours;
  document.getElementById("hours-more").disabled = state.hours >= 8;
  document.getElementById("hours-detail").textContent = `Base ${state.baseHours} h` + (extraHours ? ` · +${extraHours} h extra (+$${extraHoursCost} USD)` : " incluida");
  document.getElementById("summary-session").textContent = `${state.hours} h · ${state.location === "studio" ? "Estudio Eusnolia" : "Exterior / Locación"}`;
  document.getElementById("summary-category").textContent = state.category;
  document.getElementById("summary-image-label").textContent = `Sesión ${state.category}`;
  document.getElementById("summary-location").textContent = state.location === "studio" ? "Estudio Eusnolia · Interior" : "Exterior / Locación";
  document.getElementById("summary-base").textContent = `$${state.base} USD`;
  document.getElementById("summary-hours-row").hidden = !extraHoursCost;
  document.getElementById("summary-hours-count").textContent = extraHours;
  document.getElementById("summary-hours-cost").textContent = `$${extraHoursCost} USD`;
  document.getElementById("summary-addons-row").hidden = !addonsCost;
  document.getElementById("summary-addons-cost").textContent = `$${addonsCost} USD`;
  document.getElementById("season-row").hidden = state.total === subtotal;
  document.getElementById("season-cost").textContent = `$${state.total - subtotal} USD`;
  document.getElementById("total-price").textContent = `$${state.total} USD`;
  document.getElementById("summary-deposit-usd").textContent = `$${depositUsd} USD`;
  const ves = document.getElementById("summary-deposit-ves");
  ves.hidden = false;
  ves.textContent = depositVes
    ? `Bs. ${depositVes}`
    : "Tasa en bolívares no disponible";
  document.getElementById("summary-balance-usd").textContent = `$${balanceUsd} USD`;
  document.getElementById("mobile-wizard-total").textContent = `$${state.total} USD`;

  updateWhatsAppLink(addons);
  window.dispatchEvent(new CustomEvent("eusnolia:quote-updated"));
}

async function loadCatalog() {
  try {
    const response = await fetch(window.apiUrl("/api/v1/catalog"));
    const catalog = await readJsonResponse(response, "cargar el catálogo");
    localStorage.setItem("eusnolia_catalog", JSON.stringify(catalog));
    state.seasonalFactor = Number(catalog.seasonMultiplier || 1) - 1;

    const serviceMap = new Map(catalog.services.map(service => [service.id, service]));
    document.querySelectorAll(".service-card").forEach(card => {
      const service = serviceMap.get(card.dataset.service);
      if (!service) {
        card.hidden = true;
        return;
      }
      card.hidden = false;
      card.dataset.base = service.basePrice;
      card.dataset.baseHours = service.baseHours;
      card.dataset.hourlyRate = service.hourlyRate;
      card.dataset.name = service.title;
      card.querySelector("b").textContent = service.title;
      card.querySelector("span").textContent = `Desde $${service.basePrice} USD · Incluye ${service.baseHours} h`;
      if (card.classList.contains("active")) {
        state.base = service.basePrice;
        state.baseHours = service.baseHours;
        state.hourlyRate = service.hourlyRate;
        state.category = service.title;
      }
    });

    const addonMap = new Map(catalog.addons.map(addon => [addon.id, addon]));
    document.querySelectorAll(".addon-checkbox").forEach(input => {
      const addon = addonMap.get(input.dataset.addon);
      if (!addon) {
        input.closest("label").hidden = true;
        return;
      }
      input.closest("label").hidden = false;
      input.dataset.price = addon.price;
      input.dataset.title = addon.name;
      input.closest("label").querySelector("strong > span").textContent = `+$${addon.price} USD`;
      input.closest("label").querySelector("b").textContent = addon.name;
    });
    calculateQuote();
  } catch (_) {
    try {
      const cached = JSON.parse(localStorage.getItem("eusnolia_catalog") || "null");
      if (cached?.services) {
        const activeService = cached.services.find(service => service.id === state.serviceId);
        if (activeService) {
          state.base = activeService.basePrice;
          state.baseHours = Number(activeService.baseHours || 1);
          state.hourlyRate = Number(activeService.hourlyRate || 0);
          state.category = activeService.title;
          calculateQuote();
        }
      }
    } catch (_) {}
  }
}

function updateWhatsAppLink(addons) {
  const name = clientProfileValue("client-name", "name") || "Cliente";
  const email = clientProfileValue("client-email", "email") || "Sin correo";
  const clientPhone = clientProfileValue("client-phone", "phone") || "Sin teléfono";
  const date = state.selectedDate || document.getElementById("event-date").value || "Por definir";
  const addonNames = addons.map(item => item.dataset.title).join(", ") || "Ninguno";
  const locationName = state.location === "exterior" ? "Exterior / locación privada" : "Estudio Eusnolia";
  const phone = "584164338030";
  const chat = document.querySelector(".booking-chat");
  if (chat) {
    const updateChat = () => {
      const session = document.querySelector('#booking[data-current-step="1"]') ? "una sesión" : state.category;
      const message = `Hola, Eusnolia. Me interesa ${session}. ¿Podrías orientarme sobre la disponibilidad y los preparativos?`;
      chat.href = `https://wa.me/${phone}?text=${encodeURIComponent(message)}`;
    };
    updateChat();
    chat.onclick = updateChat;
    chat.hidden = false;
  }
  const lines = [
    "Hola Eusnolia Fotografía!",
    `Soy ${name}. Deseo solicitar una reserva.`,
    "",
    `Servicio: ${state.category}`,
    `Duracion: ${state.hours} horas`,
    `Ubicacion: ${locationName}`,
    `Fecha: ${date}`,
    `Horario: ${state.selectedTime}`,
    `Adicionales: ${addonNames}`,
    `Telefono: ${clientPhone}`,
    `Correo: ${email}`,
    `Total: $${state.total} USD`,
    state.paymentMode === "cash" ? "Pago completo en efectivo el día de la sesión." : "Abono del 30% por Pago Móvil.",
    "",
    "Quedo atento a la confirmacion de disponibilidad."
  ];
  document.getElementById("send-whatsapp").dataset.url = `https://wa.me/${phone}?text=${encodeURIComponent(lines.join("\n"))}`;
}

document.querySelectorAll(".service-card").forEach(card => {
  card.addEventListener("click", () => {
    const changed = state.serviceId !== card.dataset.service;
    document.querySelectorAll(".service-card").forEach(item => item.classList.remove("active"));
    card.classList.add("active");
    state.base = Number(card.dataset.base);
    state.baseHours = Number(card.dataset.baseHours || 1);
    state.hourlyRate = Number(card.dataset.hourlyRate || 0);
    state.category = card.dataset.name;
    state.serviceId = card.dataset.service;
    if (changed) state.hours = state.baseHours;
    calculateQuote();
    window.goToWizardStep(2);
  });
});

document.querySelectorAll(".addon-checkbox").forEach(item => item.addEventListener("change", calculateQuote));
["client-name", "client-email", "client-phone"].forEach(id => {
  document.getElementById(id)?.addEventListener("input", calculateQuote);
});
document.getElementById("event-date").min = new Date().toISOString().split("T")[0];
document.getElementById("quick-time").addEventListener("change", event => {
  state.selectedTime = event.target.value;
  document.getElementById("wizard-selected-time").textContent = state.selectedTime || "Sin seleccionar";
  window.dispatchEvent(new CustomEvent("eusnolia:time-selected", { detail:{ time:state.selectedTime } }));
  calculateQuote();
});
document.querySelectorAll(".location-option").forEach(button => button.addEventListener("click", () => {
  document.querySelectorAll(".location-option").forEach(option => option.classList.remove("active"));
  button.classList.add("active");
  state.location = button.dataset.location;
  document.querySelectorAll(".location-option").forEach(option => option.setAttribute("aria-pressed", option === button));
  calculateQuote();
}));

const bookingModal = document.getElementById("booking-modal");
let bookingHoldTimer = null;
document.getElementById("close-booking").addEventListener("click", closeBooking);
bookingModal.addEventListener("click", event => { if (event.target === bookingModal) closeBooking(); });
function closeBooking() {
  if (bookingHoldTimer) window.clearInterval(bookingHoldTimer);
  bookingHoldTimer = null;
  document.getElementById("booking-hold-status")?.remove();
  setPaymentStep(1);
  const paymentQr = document.querySelector("#booking-modal .payment-qr");
  if (paymentQr) {
    paymentQr.hidden = true;
    paymentQr.querySelector("img").removeAttribute("src");
  }
  const proofForm = document.getElementById("payment-proof-form");
  if (proofForm) {
    proofForm.reset();
    proofForm.hidden = false;
    state.appointmentId = null;
    state.bookingHold = null;
    state.pendingReservation = null;
    state.emailVerificationToken = null;
    state.verifiedEmail = "";
    state.verificationEmail = "";
    state.selectedDate = "";
    state.selectedTime = "";
    for (const id of ["client-name", "client-email", "client-phone", "email-verification-code"]) {
      const field = document.getElementById(id);
      if (field) field.value = "";
    }
    const verificationPanel = document.getElementById("email-verification-panel");
    const verificationStatus = document.getElementById("email-verification-status");
    if (verificationPanel) verificationPanel.hidden = true;
    if (verificationStatus) verificationStatus.textContent = "";
    if (resendCountdownInterval) window.clearInterval(resendCountdownInterval);
    resendCountdownInterval = null;
    if (sendEmailVerificationButton) {
      sendEmailVerificationButton.hidden = false;
      sendEmailVerificationButton.querySelector("span").textContent = "Enviar código al correo";
    }
    document.getElementById("booking-modal-error").textContent = "";
    document.getElementById("payment-proof-success").hidden = true;
    const finish = document.getElementById("payment-finish");
    if (finish) finish.hidden = true;
    document.getElementById("resume-payment").hidden = true;
    document.getElementById("resume-payment").disabled = false;
    document.getElementById("send-whatsapp").removeAttribute("data-url");
    document.getElementById("send-whatsapp").hidden = true;
    document.getElementById("wizard-next").hidden = false;
    document.querySelectorAll(".addon-checkbox").forEach(input => { input.checked = false; });
    const firstService = document.querySelector(".service-card");
    if (firstService) {
      document.querySelectorAll(".service-card").forEach(card => card.classList.toggle("active", card === firstService));
      state.base = Number(firstService.dataset.base);
      state.baseHours = Number(firstService.dataset.baseHours || 1);
      state.hourlyRate = Number(firstService.dataset.hourlyRate || 0);
      state.category = firstService.dataset.name;
      state.serviceId = firstService.dataset.service;
    }
    document.querySelectorAll(".location-option").forEach((option, index) => option.classList.toggle("active", index === 0));
    state.location = "studio";
    state.hours = state.baseHours;
    window.resetBookingWizard?.();
    calculateQuote();
    document.getElementById("send-whatsapp").removeAttribute("data-url");
  }
  bookingModal.classList.add("hidden");
  bookingModal.classList.remove("flex");
  document.body.style.overflow = "";
}

document.getElementById("send-whatsapp").addEventListener("click", event => {
  const url = event.currentTarget.dataset.url;
  if (url) window.open(url, "_blank", "noopener,noreferrer");
  closeBooking();
});

const paymentAmountInput = document.querySelector('#payment-proof-form [name="amount"]');
bindBsAmountInput(paymentAmountInput);
const clientPhoneInput = document.getElementById("client-phone");
clientPhoneInput?.setAttribute("placeholder", "Ej.: 0412-1234567 o +58 424-736-2445");
clientPhoneInput?.setAttribute("maxlength", "24");
clientPhoneInput?.removeAttribute("pattern");
formatWhileTyping(document.querySelector('#payment-proof-form [name="senderPhone"]'), formatVenezuelanPhone, /\d/);

function normalizeWhatsAppPhone(value) {
  const raw = String(value || "").trim();
  let digits = raw.replace(/\D/g, "");
  if (digits.startsWith("00")) digits = digits.slice(2);
  else if (!raw.startsWith("+") && digits.length === 11 && digits.startsWith("0")) digits = `58${digits.slice(1)}`;
  else if (!raw.startsWith("+") && digits.length === 10 && !digits.startsWith("58") && !digits.startsWith("57")) digits = `58${digits}`;
  const normalized = `+${digits}`;
  return /^\+[1-9][0-9]{6,14}$/.test(normalized) ? normalized : "";
}

function isValidClientPhone() {
  const normalized = normalizeWhatsAppPhone(clientPhoneInput?.value);
  if (clientPhoneInput && normalized) clientPhoneInput.value = normalized;
  clientPhoneInput?.setCustomValidity(normalized ? "" : "Ingresa un número válido, por ejemplo 0412-1234567 o +584121234567.");
  return Boolean(normalized && clientPhoneInput?.checkValidity());
}

const whatsappVerificationModal = document.getElementById("whatsapp-verification-modal");
const whatsappPhoneInput = document.getElementById("whatsapp-modal-phone");
const whatsappCedulaInput = document.getElementById("whatsapp-modal-cedula");
const whatsappCodeInput = document.getElementById("whatsapp-otp-code");
const whatsappCodePanel = document.getElementById("whatsapp-otp-code-panel");
const whatsappOtpStatus = document.getElementById("whatsapp-otp-status");
const whatsappVerifiedField = document.getElementById("client-whatsapp-verified");
const whatsappVerificationToken = document.querySelector('#booking-csrf-form [name="csrfmiddlewaretoken"]')?.value || "";
if (whatsappVerifiedField?.value === "true") state.whatsappVerificationToken = "verified-account";

function showWhatsappOtpStatus(message, isError = false) {
  if (!whatsappOtpStatus) return;
  whatsappOtpStatus.textContent = message;
  whatsappOtpStatus.classList.toggle("is-error", isError);
}

function closeWhatsappVerificationModal() {
  whatsappVerificationModal?.classList.add("hidden");
  document.body.style.overflow = "";
}

function openWhatsappVerificationModal(button) {
  state.pendingBookingButton = button;
  whatsappPhoneInput.value = normalizeWhatsAppPhone(clientProfileValue("client-phone", "phone"))
    || clientProfileValue("client-phone", "phone");
  whatsappCedulaInput.value = document.getElementById("client-cedula")?.value || "";
  whatsappCodeInput.value = "";
  whatsappCodePanel.hidden = true;
  showWhatsappOtpStatus("");
  whatsappVerificationModal.classList.remove("hidden");
  document.body.style.overflow = "hidden";
  whatsappPhoneInput.focus();
}

document.getElementById("close-whatsapp-verification")?.addEventListener("click", closeWhatsappVerificationModal);
whatsappVerificationModal?.addEventListener("click", event => {
  if (event.target === whatsappVerificationModal) closeWhatsappVerificationModal();
});

document.getElementById("send-whatsapp-otp")?.addEventListener("click", async event => {
  const button = event.currentTarget;
  const phone = normalizeWhatsAppPhone(whatsappPhoneInput.value);
  if (phone) whatsappPhoneInput.value = phone;
  const cedula = whatsappCedulaInput.value.trim().toUpperCase();
  if (!phone) {
    showWhatsappOtpStatus("Revisa el número. Puedes escribirlo como 0412-1234567 o +584121234567.", true);
    whatsappPhoneInput.focus();
    return;
  }
  if (!/^[VE][0-9]{6,10}$/.test(cedula)) {
    showWhatsappOtpStatus("Ingresa una cédula venezolana válida.", true);
    whatsappCedulaInput.focus();
    return;
  }
  button.disabled = true;
  showWhatsappOtpStatus("Enviando código…");
  try {
    const response = await fetch(window.apiUrl("/api/v1/whatsapp-verification/send"), {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": whatsappVerificationToken },
      body: JSON.stringify({ phone, cedula, website: document.getElementById("booking-website").value })
    });
    const result = await readJsonResponse(response, "enviar el código por WhatsApp");
    whatsappCodePanel.hidden = false;
    showWhatsappOtpStatus(result.testCode
      ? `Simulación de desarrollo. Código de prueba: ${result.testCode}. Vence en 5 minutos.`
      : "Código enviado. Vence en 5 minutos.");
    whatsappCodeInput.focus();
  } catch (error) {
    showWhatsappOtpStatus(error.message, true);
  } finally {
    button.disabled = false;
  }
});

whatsappCodeInput?.addEventListener("input", () => {
  whatsappCodeInput.value = whatsappCodeInput.value.replace(/\D/g, "").slice(0, 6);
});

document.getElementById("verify-whatsapp-otp")?.addEventListener("click", async event => {
  const button = event.currentTarget;
  const phone = normalizeWhatsAppPhone(whatsappPhoneInput.value);
  if (phone) whatsappPhoneInput.value = phone;
  const cedula = whatsappCedulaInput.value.trim().toUpperCase();
  const code = whatsappCodeInput.value.trim();
  if (!/^[0-9]{6}$/.test(code)) {
    showWhatsappOtpStatus("Ingresa los 6 dígitos del mensaje.", true);
    whatsappCodeInput.focus();
    return;
  }
  button.disabled = true;
  showWhatsappOtpStatus("Verificando código…");
  try {
    const response = await fetch(window.apiUrl("/api/v1/whatsapp-verification/verify"), {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": whatsappVerificationToken },
      body: JSON.stringify({ phone, cedula, code, website: document.getElementById("booking-website").value })
    });
    const result = await readJsonResponse(response, "verificar WhatsApp");
    state.whatsappVerificationToken = result.verificationToken;
    state.whatsappPhone = phone;
    state.cedula = cedula;
    document.getElementById("client-cedula").value = cedula;
    if (clientPhoneInput) clientPhoneInput.value = phone;
    whatsappVerifiedField.value = "true";
    closeWhatsappVerificationModal();
    const pendingButton = state.pendingBookingButton;
    state.pendingBookingButton = null;
    if (pendingButton) await window.submitBooking(pendingButton);
  } catch (error) {
    showWhatsappOtpStatus(error.message, true);
  } finally {
    button.disabled = false;
  }
});
const clientEmailInput = document.getElementById("client-email");
const emailVerificationPanel = document.getElementById("email-verification-panel");
const emailVerificationCodeInput = document.getElementById("email-verification-code");
const emailVerificationStatus = document.getElementById("email-verification-status");
const sendEmailVerificationButton = document.getElementById("send-email-verification");
const verifyEmailCodeButton = document.getElementById("verify-email-code");
const emailVerificationSuccessModal = document.getElementById("email-verification-success-modal");
const closeEmailVerificationSuccessButton = document.getElementById("close-email-verification-success");
const continueToPaymentModalButton = document.getElementById("continue-to-payment-modal");
const cashBookingSuccessModal = document.getElementById("cash-booking-success-modal");
const closeCashBookingSuccessButton = document.getElementById("close-cash-booking-success");
let resendCountdownInterval = null;
let emailVerificationModalCloseTimeout = null;

function closeEmailVerificationSuccess() {
  if (!emailVerificationSuccessModal) return;
  window.clearTimeout(emailVerificationModalCloseTimeout);
  emailVerificationSuccessModal.classList.add("hidden");
  document.body.style.overflow = "";
}

function showEmailVerificationSuccess() {
  if (!emailVerificationSuccessModal) return;
  emailVerificationSuccessModal.classList.remove("hidden");
  document.body.style.overflow = "hidden";
  closeEmailVerificationSuccessButton?.focus();
  emailVerificationModalCloseTimeout = window.setTimeout(closeEmailVerificationSuccess, 3000);
}

closeEmailVerificationSuccessButton?.addEventListener("click", closeEmailVerificationSuccess);
function closeCashBookingSuccess() {
  cashBookingSuccessModal?.classList.add("hidden");
  document.body.style.overflow = "";
}

closeCashBookingSuccessButton?.addEventListener("click", closeCashBookingSuccess);
cashBookingSuccessModal?.addEventListener("click", event => {
  if (event.target === cashBookingSuccessModal) closeCashBookingSuccess();
});

continueToPaymentModalButton?.addEventListener("click", () => {
  closeEmailVerificationSuccess();
  document.getElementById("wizard-next")?.click();
});
emailVerificationSuccessModal?.addEventListener("click", event => {
  if (event.target === emailVerificationSuccessModal) closeEmailVerificationSuccess();
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && emailVerificationSuccessModal && !emailVerificationSuccessModal.classList.contains("hidden")) {
    closeEmailVerificationSuccess();
  }
});

function showEmailVerificationStatus(message, kind = "") {
  if (!emailVerificationStatus) return;
  emailVerificationStatus.textContent = message;
  emailVerificationStatus.classList.toggle("is-success", kind === "success");
  emailVerificationStatus.classList.toggle("is-error", kind === "error");
}

if (clientEmailInput && emailVerificationPanel && emailVerificationCodeInput && emailVerificationStatus && sendEmailVerificationButton && verifyEmailCodeButton) {
clientEmailInput.addEventListener("input", () => {
  const currentEmail = clientEmailInput.value.trim().toLowerCase();
  if (state.verificationEmail && currentEmail !== state.verificationEmail) {
    if (resendCountdownInterval) window.clearInterval(resendCountdownInterval);
    resendCountdownInterval = null;
    sendEmailVerificationButton.hidden = false;
    sendEmailVerificationButton.querySelector("span").textContent = "Enviar código al correo";
    state.emailVerificationToken = null;
    state.verifiedEmail = "";
    state.verificationEmail = "";
    emailVerificationCodeInput.value = "";
    emailVerificationCodeInput.disabled = false;
    verifyEmailCodeButton.disabled = false;
    emailVerificationPanel.hidden = true;
    showEmailVerificationStatus("");
  }
});

sendEmailVerificationButton.addEventListener("click", async () => {
  if (!isValidClientPhone()) {
    clientPhoneInput.reportValidity();
    showEmailVerificationStatus("Ingresa primero un teléfono válido con código de país.", "error");
    clientPhoneInput.focus();
    return;
  }
  if (!clientEmailInput.checkValidity()) {
    clientEmailInput.reportValidity();
    return;
  }
  const email = clientEmailInput.value.trim().toLowerCase();
  sendEmailVerificationButton.disabled = true;
  showEmailVerificationStatus("Enviando código…");
  try {
    const response = await fetch(window.apiUrl("/api/v1/email-verification/send"), {
      method:"POST",
      headers:{"Content-Type":"application/json", "X-CSRFToken":whatsappVerificationToken},
      body:JSON.stringify({
        email,
        phone:clientPhoneInput.value.trim(),
        website:document.getElementById("booking-website")?.value || ""
      })
    });
    const result = await readJsonResponse(response, "enviar el código de verificación");
    state.emailVerificationToken = null;
    state.verifiedEmail = "";
    state.verificationEmail = email;
    emailVerificationCodeInput.value = "";
    emailVerificationCodeInput.disabled = false;
    verifyEmailCodeButton.disabled = false;
    emailVerificationPanel.hidden = false;
    const resendSeconds = Math.max(1, Number(result.resendIn) || 60);
    let remainingSeconds = resendSeconds;
    showEmailVerificationStatus(`Enviamos un código de 6 dígitos, válido por ${Math.ceil(result.expiresIn / 60)} minutos. Revisa también spam. Podrás solicitar otro en ${remainingSeconds} s.`);
    sendEmailVerificationButton.hidden = true;
    if (resendCountdownInterval) window.clearInterval(resendCountdownInterval);
    resendCountdownInterval = window.setInterval(() => {
      remainingSeconds -= 1;
      if (remainingSeconds <= 0) {
        window.clearInterval(resendCountdownInterval);
        resendCountdownInterval = null;
        sendEmailVerificationButton.hidden = false;
        sendEmailVerificationButton.querySelector("span").textContent = "Reenviar código";
        showEmailVerificationStatus("Si aún no recibes el correo, puedes solicitar otro código.");
        return;
      }
      showEmailVerificationStatus(`Enviamos el código. Podrás solicitar otro en ${remainingSeconds} s.`);
    }, 1000);
    emailVerificationCodeInput.focus();
  } catch (error) {
    showEmailVerificationStatus(error.message, "error");
  } finally {
    sendEmailVerificationButton.disabled = false;
  }
});

emailVerificationCodeInput.addEventListener("input", () => {
  const digits = emailVerificationCodeInput.value.replace(/\D/g, "").slice(0, 6);
  if (emailVerificationCodeInput.value !== digits) emailVerificationCodeInput.value = digits;
});

verifyEmailCodeButton.addEventListener("click", async () => {
  if (!isValidClientPhone()) {
    clientPhoneInput.reportValidity();
    showEmailVerificationStatus("Ingresa primero un teléfono válido con código de país.", "error");
    clientPhoneInput.focus();
    return;
  }
  const email = clientEmailInput.value.trim().toLowerCase();
  const code = emailVerificationCodeInput.value.trim();
  if (email !== state.verificationEmail) {
    showEmailVerificationStatus("Solicita un código para el correo que aparece arriba.", "error");
    return;
  }
  if (!/^[0-9]{6}$/.test(code)) {
    showEmailVerificationStatus("Ingresa los 6 números que enviamos a tu correo.", "error");
    emailVerificationCodeInput.focus();
    return;
  }

  verifyEmailCodeButton.disabled = true;
  showEmailVerificationStatus("Verificando código…");
  try {
    const response = await fetch(window.apiUrl("/api/v1/email-verification/verify"), {
      method:"POST",
      headers:{"Content-Type":"application/json", "X-CSRFToken":whatsappVerificationToken},
      body:JSON.stringify({ email, phone:clientPhoneInput.value.trim(), code })
    });
    const result = await readJsonResponse(response, "verificar el correo");
    state.emailVerificationToken = result.verificationToken;
    state.verifiedEmail = email;
    emailVerificationCodeInput.disabled = true;
    if (resendCountdownInterval) window.clearInterval(resendCountdownInterval);
    resendCountdownInterval = null;
    sendEmailVerificationButton.hidden = true;
    showEmailVerificationStatus("");
    showEmailVerificationSuccess();
  } catch (error) {
    showEmailVerificationStatus(error.message, "error");
    verifyEmailCodeButton.disabled = false;
  }
});
}

const paymentProofForm = document.getElementById("payment-proof-form");
const paymentEvidenceInput = document.getElementById("payment-evidence");
const paymentFileName = document.getElementById("payment-file-name");
const paymentFileGuidance = document.getElementById("payment-file-guidance");
let paymentPreviewUrl = null;

const paymentPreview = document.createElement("div");
paymentPreview.className = "payment-evidence-preview";
paymentPreview.hidden = true;
const paymentPreviewImage = document.createElement("img");
paymentPreviewImage.alt = "Vista previa del comprobante de pago";
paymentPreviewImage.hidden = true;
const paymentPreviewPlaceholder = document.createElement("div");
paymentPreviewPlaceholder.className = "payment-evidence-placeholder";
const paymentPreviewIcon = document.createElement("i");
paymentPreviewIcon.dataset.lucide = "image-up";
paymentPreviewIcon.setAttribute("aria-hidden", "true");
const paymentPreviewMessage = document.createElement("span");
paymentPreviewMessage.textContent = "La imagen seleccionada aparecerá aquí";
paymentPreviewPlaceholder.append(paymentPreviewIcon, paymentPreviewMessage);
paymentPreview.append(paymentPreviewImage, paymentPreviewPlaceholder);

function setPaymentStep(step) {
  const form = document.getElementById("payment-proof-form");
  if (!form) return;
  form.dataset.paymentStep = String(step);
  for (const selector of [".checkout-total", ".checkout-payment-details"]) {
    const element = form.querySelector(selector);
    if (element) element.hidden = step !== 1;
  }
  for (const selector of [".payment-operation", ".payment-evidence-column"]) {
    const element = form.querySelector(selector);
    if (element) element.hidden = step !== 2;
  }
  const next = form.querySelector(".payment-step-next");
  const back = form.querySelector(".payment-step-back");
  const submit = document.getElementById("payment-proof-submit");
  if (next) {
    next.hidden = step !== 1;
    next.disabled = submit.disabled;
  }
  if (back) back.hidden = step !== 2;
  if (submit) submit.hidden = step !== 2;
  const caption = document.getElementById("payment-step-caption");
  if (caption) caption.textContent = step === 1 ? "Paso 1 de 3 · Datos para pagar" : "Paso 2 de 3 · Comprobante";
  const modal = bookingModal.querySelector(".modal");
  if (modal) modal.scrollTop = 0;
}

function configurePaymentModalLayout() {
  const modalContent = bookingModal.querySelector(".modal");
  const checkoutTotal = modalContent.querySelector(".checkout-total");
  const paymentInstructions = modalContent.querySelector(".payment-instructions");
  const bookingDescription = modalContent.querySelector(".calendar-day-message");
  const modalError = document.getElementById("booking-modal-error");
  const evidenceLabel = paymentProofForm.querySelector(".file-upload-label");
  const submitButton = document.getElementById("payment-proof-submit");
  if (!checkoutTotal || !paymentInstructions || !bookingDescription || !modalError || !evidenceLabel || !submitButton) return;
  const modalHeading = modalContent.querySelector(".modal-heading h2");
  modalHeading.id = "payment-modal-title";
  modalHeading.textContent = "Pago Móvil — Registro y confirmación de reserva";
  modalContent.querySelector(".modal-heading p").textContent = "EUSNOLIA · ESTUDIO FOTOGRÁFICO";
  const caption = document.createElement("p");
  caption.id = "payment-step-caption";
  caption.className = "payment-step-caption";
  caption.setAttribute("aria-live", "polite");
  modalHeading.after(caption);
  bookingModal.setAttribute("role", "dialog");
  bookingModal.setAttribute("aria-modal", "true");
  bookingModal.setAttribute("aria-labelledby", modalHeading.id);
  bookingDescription.textContent = "Tu horario se retiene durante 15 minutos mientras realizas el abono. La sesión se confirma después de verificar el comprobante. Si vence la retención, vuelve a comprobar el horario antes de transferir.";
  checkoutTotal.children[1].querySelector("span").textContent = "Pagar hoy - Abono 30%";
  checkoutTotal.children[2].querySelector("span").textContent = "Pagar en la cita - Saldo 70%";
  submitButton.classList.add("payment-proof-submit");

  const detailsColumn = document.createElement("section");
  detailsColumn.className = "checkout-payment-details";
  detailsColumn.setAttribute("aria-label", "Datos de la reserva y del pago");
  const fieldsSection = document.createElement("section");
  fieldsSection.className = "payment-operation";
  const fieldsHeading = document.createElement("h3");
  fieldsHeading.textContent = "Datos de la operación";
  const fieldsDescription = document.createElement("p");
  fieldsDescription.textContent = "Ingresa los datos del pago realizado.";
  const fields = document.createElement("div");
  fields.className = "payment-proof-fields";
  const methodLabel = document.createElement("label");
  methodLabel.textContent = "Método de abono";
  const methodSelect = document.createElement("select");
  methodSelect.name = "paymentMethod";
  methodSelect.className = "client-field";
  methodSelect.add(new Option("Pago Móvil", "pago_movil"));
  methodSelect.add(new Option("Transferencia bancaria", "transferencia"));
  methodLabel.append(methodSelect);
  const evidenceColumn = document.createElement("aside");
  evidenceColumn.className = "payment-evidence-column";
  evidenceColumn.setAttribute("aria-labelledby", "payment-evidence-title");
  const evidenceHeading = document.createElement("h3");
  evidenceHeading.id = "payment-evidence-title";
  evidenceHeading.textContent = "Comprobante de pago";
  paymentInstructions.querySelector("h3").textContent = "Datos para Pago Móvil";
  const qrTemplate = document.getElementById("payment-qr-template");
  if (qrTemplate) paymentInstructions.append(qrTemplate.content.cloneNode(true));

  const fieldOrder = ["senderBank", "reference", "amount", "senderPhone"];
  const labels = [...paymentProofForm.querySelectorAll("label")].sort((first, second) => {
    const position = label => {
      const index = fieldOrder.indexOf(label.querySelector("[name]")?.name);
      return index < 0 ? fieldOrder.length : index;
    };
    return position(first) - position(second);
  });
  for (const label of labels) {
    if (label !== evidenceLabel) fields.append(label);
  }
  fields.append(methodLabel);
  const footer = document.createElement("div");
  footer.className = "payment-modal-actions";
  const cancel = document.createElement("button");
  cancel.type = "button";
  cancel.className = "payment-cancel";
  cancel.textContent = "Cerrar";
  cancel.addEventListener("click", closeBooking);
  const next = document.createElement("button");
  next.type = "button";
  next.className = "payment-step-next primary-button";
  next.textContent = "Ya realicé el pago";
  next.addEventListener("click", () => setPaymentStep(2));
  const back = document.createElement("button");
  back.type = "button";
  back.className = "payment-step-back payment-cancel";
  back.textContent = "Volver";
  back.addEventListener("click", () => setPaymentStep(1));
  fieldsSection.append(fieldsHeading, fieldsDescription, fields);
  detailsColumn.append(paymentInstructions, bookingDescription);
  evidenceColumn.append(evidenceHeading, evidenceLabel, paymentPreview);
  footer.append(modalError, cancel, back, next, submitButton);
  paymentProofForm.classList.add("checkout-modal-layout");
  paymentProofForm.append(checkoutTotal, detailsColumn, fieldsSection, evidenceColumn, footer);
  document.getElementById("send-whatsapp").hidden = true;
  const finish = document.createElement("button");
  finish.id = "payment-finish";
  finish.type = "button";
  finish.className = "primary-button payment-finish";
  finish.textContent = "Entendido";
  finish.hidden = true;
  finish.addEventListener("click", closeBooking);
  document.getElementById("payment-proof-success").after(finish);
  setPaymentStep(1);
  window.lucide?.createIcons();
}

configurePaymentModalLayout();
const paymentFileZone = document.querySelector(".file-upload-zone");

function updatePaymentFileLabel() {
  const file = paymentEvidenceInput.files[0];
  paymentFileName.textContent = file?.name || "Selecciona una imagen";
  const isTooLarge = Boolean(file && file.size > 5 * 1024 * 1024);
  const isSupportedImage = Boolean(file && (
    ["image/jpeg", "image/png", "image/webp"].includes(file.type.toLowerCase())
    || /\.(jpe?g|png|webp)$/i.test(file.name)
  ));
  paymentFileGuidance.textContent = isTooLarge
    ? "El archivo supera el límite de 5 MB"
    : file && !isSupportedImage
    ? "Selecciona una imagen JPG, PNG o WEBP"
    : "JPG, PNG o WEBP · Máximo 5 MB";
  paymentFileGuidance.classList.toggle("is-error", isTooLarge || Boolean(file && !isSupportedImage));
  if (paymentPreviewUrl) URL.revokeObjectURL(paymentPreviewUrl);
  paymentPreviewUrl = null;
  paymentPreviewImage.hidden = true;
  paymentPreviewPlaceholder.hidden = false;
  paymentPreview.hidden = !(file && !isTooLarge && isSupportedImage);
  if (file && !isTooLarge && isSupportedImage) {
    paymentPreviewUrl = URL.createObjectURL(file);
    paymentPreviewImage.src = paymentPreviewUrl;
    paymentPreviewImage.hidden = false;
    paymentPreviewPlaceholder.hidden = true;
    paymentPreviewImage.onerror = () => {
      paymentPreviewImage.hidden = true;
      paymentPreviewPlaceholder.hidden = false;
      paymentFileGuidance.textContent = "No se pudo mostrar la vista previa de esta imagen.";
      paymentFileGuidance.classList.add("is-error");
    };
  }
}

paymentEvidenceInput.addEventListener("change", updatePaymentFileLabel);
paymentProofForm.addEventListener("reset", () => requestAnimationFrame(updatePaymentFileLabel));
paymentFileZone.addEventListener("dragover", event => {
  event.preventDefault();
  paymentFileZone.classList.add("is-dragging");
});
paymentFileZone.addEventListener("dragleave", event => {
  if (!paymentFileZone.contains(event.relatedTarget)) paymentFileZone.classList.remove("is-dragging");
});
paymentFileZone.addEventListener("drop", event => {
  event.preventDefault();
  paymentFileZone.classList.remove("is-dragging");
  if (!event.dataTransfer.files.length) return;
  const transfer = new DataTransfer();
  transfer.items.add(event.dataTransfer.files[0]);
  paymentEvidenceInput.files = transfer.files;
  paymentEvidenceInput.dispatchEvent(new Event("change", { bubbles:true }));
});

document.getElementById("resume-payment").addEventListener("click", async () => {
  document.getElementById("booking-modal-error").textContent = "";
  await loadPagoMovilInstructions();
  setPaymentStep(1);
  bookingModal.classList.remove("hidden");
  bookingModal.classList.add("flex");
  document.body.style.overflow = "hidden";
});

async function loadPaymentMode() {
  const status = document.getElementById("payment-status");
  try {
    const response = await fetch(window.apiUrl("/api/v1/payment-instructions"), {cache:"no-store"});
    if (response.status === 410) {
      state.paymentMode = "cash";
      status.textContent = "Pago Móvil no disponible. Contacta al estudio para registrar el abono en VES.";
    } else {
      const result = await readJsonResponse(response, "consultar la forma de pago");
      state.paymentMode = "mobile";
      state.demo = result.demo;
      state.vesPerUsdRaw = String(result.vesPerUsd || "");
      status.hidden = true;
      document.getElementById("deposit-policy").hidden = false;
      document.getElementById("payment-deposit").hidden = false;
      document.getElementById("payment-label").textContent = result.demo ? "Pago Móvil / Transferencia en VES · DEMO" : "Pago Móvil / Transferencia en Bolívares (VES)";
    }
    calculateQuote();
  } catch {
    status.textContent = "No se pudo consultar la forma de pago. Reintenta al confirmar.";
  }
}

async function loadPagoMovilInstructions() {
  const status = document.getElementById("pago-movil-status");
  const details = document.getElementById("pago-movil-details");
  const submit = document.getElementById("payment-proof-submit");
  const qrSection = document.querySelector("#booking-modal .payment-qr");
  if (qrSection) {
    qrSection.hidden = true;
    qrSection.querySelector("img").removeAttribute("src");
  }
  try {
    const response = await fetch(window.apiUrl("/api/v1/payment-instructions"));
    const result = await readJsonResponse(response, "cargar los datos de Pago Móvil");
    state.demo = result.demo;
    state.vesPerUsdRaw = String(result.vesPerUsd || "");
    calculateQuote();
    details.replaceChildren();
    const values = [
      ["Titular", result.holder],
      ["Banco", result.bank],
      ["Teléfono", result.phone],
      ["Cédula / RIF", result.identity],
      ["Tipo de cuenta", result.accountType]
    ];
    for (const [label, value] of values) {
      if (!value) continue;
      const term = document.createElement("dt");
      const description = document.createElement("dd");
      term.textContent = label;
      description.textContent = value;
      const copy = document.createElement("button");
      copy.type = "button";
      copy.className = "icon-button payment-copy";
      copy.title = `Copiar ${label}`;
      copy.setAttribute("aria-label", copy.title);
      const icon = document.createElement("i");
      icon.dataset.lucide = "copy";
      copy.append(icon);
      copy.addEventListener("click", async () => {
        let copyStatus = document.getElementById("payment-copy-status");
        if (!copyStatus) {
          copyStatus = document.createElement("p");
          copyStatus.id = "payment-copy-status";
          copyStatus.setAttribute("role", "status");
          details.after(copyStatus);
        }
        try {
          await navigator.clipboard.writeText(value);
          copyStatus.textContent = `${label} copiado.`;
        } catch (_) {
          copyStatus.textContent = `No se pudo copiar. ${label}: ${value}`;
        }
      });
      description.append(copy);
      details.append(term, description);
    }
    let expectedAmount = document.getElementById("pago-movil-expected-amount");
    if (!expectedAmount) {
      expectedAmount = document.createElement("p");
      expectedAmount.id = "pago-movil-expected-amount";
      expectedAmount.className = "payment-expected-amount";
      expectedAmount.setAttribute("role", "status");
      expectedAmount.setAttribute("aria-live", "polite");
      status.insertAdjacentElement("afterend", expectedAmount);
    }
    window.lucide?.createIcons();
    const depositUsd = (state.total * 30 / 100).toFixed(2);
    const depositVes = formatVesDeposit(depositUsd, state.vesPerUsdRaw);
    expectedAmount.textContent = depositVes
      ? `Abono para reservar: $${depositUsd} USD (30%) = Bs. ${depositVes}.`
      : "Configura la tasa VES por USD para mostrar el abono exacto.";
    const missingFields = Array.isArray(result.missingFields) ? result.missingFields : [];
    status.textContent = result.demo
      ? "MODO DE PRUEBA: datos ficticios; no transfieras dinero. El comprobante DEMO no activa ni aparta una reserva real."
      : result.configured
      ? "Transfiere el abono indicado a esta cuenta y adjunta el capture. El estudio revisará el pago antes de confirmar la reserva."
      : `No se puede activar el envío. Faltan por configurar: ${missingFields.join(", ") || "los datos de Pago Móvil"}. Escríbenos por WhatsApp para coordinar el pago.`;
    status.classList.toggle("is-unconfigured", !result.configured);
    status.classList.toggle("is-demo", Boolean(result.demo));
    status.classList.remove("is-error");
    submit.dataset.demo = result.demo ? "true" : "false";
    submit.disabled = !result.configured;
    const next = paymentProofForm.querySelector(".payment-step-next");
    if (next) next.disabled = submit.disabled;
    submit.textContent = result.demo ? "Enviar comprobante de prueba" : result.configured ? "Enviar comprobante" : "Pago Móvil no configurado";
    const hold = state.bookingHold;
    const qrDetails = hold?.qr_pago_movil_datos;
    const validHold = state.pendingReservation && (!hold?.expiresAt || Date.parse(hold.expiresAt) > Date.now());
    if (qrSection && validHold && result.configured && qrDetails
        && ["bank", "phone", "identity", "holder"].every(key => qrDetails[key] === result[key])
        && /^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(hold.qr_pago_movil_base64 || "")) {
      qrSection.querySelector("img").src = hold.qr_pago_movil_base64;
      qrSection.hidden = false;
    }
  } catch (error) {
    status.textContent = error.message;
    status.classList.remove("is-unconfigured");
    status.classList.add("is-error");
    submit.disabled = true;
    const next = paymentProofForm.querySelector(".payment-step-next");
    if (next) next.disabled = true;
    submit.textContent = "Error al cargar Pago Móvil";
  }
}

document.getElementById("payment-proof-form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const submit = document.getElementById("payment-proof-submit");
  const message = document.getElementById("booking-modal-error");
  const evidence = form.elements.evidence.files[0];
  if (!state.pendingReservation) {
    message.textContent = "Completa los datos de la reserva antes de enviar el comprobante.";
    return;
  }
  if (!evidence || evidence.size > 5 * 1024 * 1024) {
    message.textContent = "Adjunta una imagen de máximo 5 MB.";
    return;
  }

  const payload = new FormData(form);
  payload.set("reservation", JSON.stringify(state.pendingReservation));
  payload.set("verificationToken", state.emailVerificationToken || "");
  payload.set("holdToken", state.bookingHold?.holdToken || "");
  if (state.bookingHold?.expiresAt && Date.parse(state.bookingHold.expiresAt) <= Date.now()) {
    message.textContent = "La retención del horario venció. Selecciona de nuevo la fecha y hora.";
    return;
  }
  const reportedAmount = parseBsAmount(form.elements.amount.value);
  if (reportedAmount === null) {
    message.textContent = "Ingresa un monto válido en bolívares.";
    return;
  }
  payload.set("amount", reportedAmount.toFixed(2));
  submit.disabled = true;
  submit.textContent = "Enviando comprobante…";
  message.textContent = "Enviando el comprobante…";
  try {
    const response = await fetch(window.apiUrl("/api/v1/payments/submit"), {
      method:"POST", body:payload, headers:{"X-CSRFToken":whatsappVerificationToken}
    });
    const result = await readJsonResponse(response, "enviar el comprobante");
    const whatsappUrl = result.whatsappUrl && /^https:\/\/wa\.me\/[1-9]\d{6,14}\?text=/.test(result.whatsappUrl)
      ? result.whatsappUrl : "";
    state.appointmentId = result.appointment.id;
    updateWhatsAppLink([...document.querySelectorAll(".addon-checkbox:checked")],result.appointment.depositAmount,result.appointment.balanceDue);
    const reservation = state.pendingReservation;
    const localReservation = {
      id:result.appointment.id,
      name:reservation.client.name,
      email:reservation.client.email,
      phone:reservation.client.phone,
      service:result.appointment.serviceName,
      date:reservation.date,
      time:reservation.timeSlot,
      hours:result.appointment.selectedHours,
      location:reservation.location,
      addons:[...document.querySelectorAll(".addon-checkbox:checked")].map(item => item.dataset.title),
      totalAmount:result.appointment.totalAmount,
      depositAmount:result.appointment.depositAmount,
      balanceDue:result.appointment.balanceDue,
      isDemo:Boolean(result.demo),
      status:"PENDIENTE",
      payments:[result.payment]
    };
    try {
      const saved = JSON.parse(localStorage.getItem("eusnolia_reservations_v2") || "[]");
      const stored = Array.isArray(saved) ? saved : [];
      localStorage.setItem("eusnolia_reservations_v2", JSON.stringify([...stored.filter(item => item.id !== localReservation.id),localReservation]));
    } catch (_) {
      localStorage.removeItem("eusnolia_reservations_v2");
      localStorage.setItem("eusnolia_reservations_v2", JSON.stringify([localReservation]));
    }
    window.dispatchEvent(new CustomEvent("eusnolia:reservation-created", { detail:localReservation }));
    state.pendingReservation = null;
    state.emailVerificationToken = null;
    state.verifiedEmail = "";
    if (bookingHoldTimer) window.clearInterval(bookingHoldTimer);
    bookingHoldTimer = null;
    const holdStatus = document.getElementById("booking-hold-status");
    if (holdStatus) holdStatus.hidden = true;
    document.getElementById("wizard-next").hidden = true;
    const resume = document.getElementById("resume-payment");
    resume.hidden = true;
    form.hidden = true;
    const success = document.getElementById("payment-proof-success");
    success.textContent = result.demo
      ? "Prueba completada. La reserva quedó marcada como DEMO; no se realizó ningún pago, no se apartó el horario ni se enviaron notificaciones."
      : "Gracias por confiar en nosotros. Recibimos tu comprobante y la reserva está pendiente de aprobación por hasta 48 horas. Te enviaremos la confirmación por los canales que autorizaste cuando revisemos el pago.";
    success.hidden = false;
    document.getElementById("payment-finish").hidden = false;
    const caption = document.getElementById("payment-step-caption");
    if (caption) caption.textContent = "Paso 3 de 3 · Comprobante recibido";
    document.getElementById("send-whatsapp").hidden = !whatsappUrl;
    if (whatsappUrl) document.getElementById("send-whatsapp").dataset.url = whatsappUrl;
    message.textContent = "";
  } catch (error) {
    message.textContent = error.message;
    if (error.message.includes("Ese horario ya no está disponible")) {
      state.pendingReservation = null;
      closeBooking();
      document.getElementById("wizard-next").hidden = false;
      document.getElementById("resume-payment").hidden = true;
      document.getElementById("booking-error").textContent = error.message;
      window.goToWizardStep(2);
    }
  } finally {
    if (!form.hidden) {
      submit.disabled = false;
      submit.textContent = submit.dataset.demo === "true" ? "Enviar comprobante de prueba" : "Enviar comprobante";
    }
  }
});

async function submitCashBooking() {
  const response = await fetch(window.apiUrl("/api/v1/bookings/cash"), {
    method: "POST",
    headers: {"Content-Type":"application/json", "X-CSRFToken":whatsappVerificationToken},
    body: JSON.stringify({
      reservation: state.pendingReservation,
      verificationToken: state.emailVerificationToken,
      whatsappVerificationToken: state.whatsappVerificationToken,
      website: document.getElementById("booking-website").value
    })
  });
  const result = await readJsonResponse(response, "solicitar la reserva");
  document.getElementById("cash-booking-confirmed-date").textContent = `${state.pendingReservation.date} · ${state.pendingReservation.timeSlot}`;
  document.getElementById("cash-booking-total-usd").textContent = `$${result.appointment.totalAmount} USD`;
  window.dispatchEvent(new CustomEvent("eusnolia:reservation-created"));
  window.resetBookingWizard();
  cashBookingSuccessModal.classList.remove("hidden");
  document.body.style.overflow = "hidden";
  closeCashBookingSuccessButton.focus();
}

async function submitBooking(button) {
  if (state.appointmentId) return;
  const errorMessage = document.getElementById("booking-error");
  const date = state.selectedDate || document.getElementById("event-date").value;
  const timeSlot = document.getElementById("quick-time").value;
  if (!date || !timeSlot) {
    errorMessage.textContent = "Selecciona una fecha y una franja disponible antes de continuar.";
    return;
  }

  const client = {
    name: clientProfileValue("client-name", "name"),
    email: clientProfileValue("client-email", "email"),
    phone: clientProfileValue("client-phone", "phone"),
    cedula: document.getElementById("client-cedula")?.value || state.cedula,
    whatsappPhone: state.whatsappPhone || clientProfileValue("client-phone", "phone"),
    notificationConsent: {
      email: hasNotificationConsent("email", "email-notifications-consent"),
      whatsapp: hasNotificationConsent("whatsapp", "whatsapp-notifications-consent")
    }
  };
  if (!authenticatedClientContext && (!state.emailVerificationToken || state.verifiedEmail !== client.email.toLowerCase())) {
    errorMessage.textContent = "Verifica tu correo con el código que te enviamos antes de continuar.";
    if (emailVerificationPanel.hidden) sendEmailVerificationButton.focus();
    else emailVerificationCodeInput.focus();
    return;
  }
  button.disabled = true;
  button.textContent = "Procesando…";
  errorMessage.textContent = "";
  const addonIds = [...document.querySelectorAll(".addon-checkbox:checked")].map(item => item.dataset.addon);

  try {
    state.selectedDate = date;
    state.selectedTime = timeSlot;
    state.pendingReservation = {
      date,
      timeSlot,
      location:state.location,
      locationDetail: document.getElementById("session-location-detail")?.value.trim() || "",
      peopleCount: document.getElementById("session-people")?.value ? Number(document.getElementById("session-people").value) : null,
      wardrobeChanges: document.getElementById("session-wardrobe")?.value ? Number(document.getElementById("session-wardrobe").value) : null,
      creativeNote: document.getElementById("session-creative-note")?.value.trim() || "",
      policyAccepted: document.getElementById("booking-policy-accepted")?.checked === true,
      client,
      pricing:{serviceId:state.serviceId,selectedHours:state.hours,addonIds}
    };
    if (!state.paymentMode) await loadPaymentMode();
    if (!state.paymentMode) throw new Error("No se pudo verificar la forma de pago.");
    if (state.paymentMode === "cash") throw new Error("Contacta al estudio para registrar el abono del 30% en VES.");
    const holdResponse = await fetch(window.apiUrl("/api/v1/bookings/hold"), {
      method: "POST", headers: {"Content-Type": "application/json", "X-CSRFToken": whatsappVerificationToken},
      body: JSON.stringify(state.pendingReservation)
    });
    state.bookingHold = await readJsonResponse(holdResponse, "reservar el horario durante 15 minutos");
    await loadPagoMovilInstructions();
    let holdStatus = document.getElementById("booking-hold-status");
    if (!holdStatus) {
      holdStatus = document.createElement("p");
      holdStatus.id = "booking-hold-status";
      holdStatus.setAttribute("role", "timer");
      holdStatus.setAttribute("aria-live", "off");
      bookingModal.querySelector(".modal-heading > div").append(holdStatus);
    }
    holdStatus.hidden = false;
    if (bookingHoldTimer) window.clearInterval(bookingHoldTimer);
    bookingHoldTimer = null;
    if (state.bookingHold.expiresAt && Number.isFinite(Date.parse(state.bookingHold.expiresAt))) {
      const updateHoldTimer = () => {
        const remaining = Math.max(0, Math.ceil((Date.parse(state.bookingHold.expiresAt) - Date.now()) / 1000));
        const minutes = Math.floor(remaining / 60);
        const seconds = String(remaining % 60).padStart(2, "0");
        holdStatus.textContent = remaining ? `Horario retenido: ${minutes}:${seconds} min.` : "La retención venció. Selecciona de nuevo la fecha y hora.";
        if (!remaining) {
          window.clearInterval(bookingHoldTimer);
          bookingHoldTimer = null;
          document.getElementById("payment-proof-submit").disabled = true;
          const next = paymentProofForm.querySelector(".payment-step-next");
          if (next) next.disabled = true;
          const paymentQr = document.querySelector("#booking-modal .payment-qr");
          if (paymentQr) paymentQr.hidden = true;
        }
      };
      updateHoldTimer();
      if (Date.parse(state.bookingHold.expiresAt) > Date.now()) bookingHoldTimer = window.setInterval(updateHoldTimer, 1000);
    } else {
      holdStatus.textContent = "DEMO: no se bloquean horarios ni se realizan pagos.";
    }
    if (state.bookingHold.depositVes) formSetDepositAmount(state.bookingHold.depositVes);
    const heldSummary = state.bookingHold.summary;
    const expectedAmount = document.getElementById("pago-movil-expected-amount");
    if (heldSummary && expectedAmount) {
      expectedAmount.textContent = `Abono para reservar: $${heldSummary.deposit_30_usd} USD (30%) = ${heldSummary.deposit_30_ves} VES.`;
    }
    window.dispatchEvent(new CustomEvent("eusnolia:quote-updated", {detail: {held: true}}));
    setPaymentStep(1);
    bookingModal.classList.remove("hidden");
    bookingModal.classList.add("flex");
    document.body.style.overflow = "hidden";
    document.getElementById("payment-proof-submit").focus();
  } catch (error) {
    errorMessage.textContent = error.message;
    if (error.message.includes("Ese horario ya no está disponible")) window.goToWizardStep(2);
  } finally {
    if (!state.appointmentId && bookingSection.dataset.currentStep === "4") {
      button.disabled = false;
      button.textContent = "Confirmar reserva →";
    }
  }
}

window.submitBooking = submitBooking;

function formSetDepositAmount(amount) {
  document.querySelector('#payment-proof-form [name="amount"]').value = new Intl.NumberFormat("es-VE", {
    minimumFractionDigits: 2, maximumFractionDigits: 2
  }).format(Number(amount));
}

document.querySelectorAll("[data-scroll]").forEach(button => {
  button.addEventListener("click", () => {
    document.getElementById(button.dataset.scroll)?.scrollIntoView({behavior:"smooth"});
  });
});

const heroBackgroundVideo = document.getElementById("hero-background-video");
const heroSequenceData = document.getElementById("hero-video-sequence");
if (heroBackgroundVideo && heroSequenceData) {
  try {
    const heroSequence = JSON.parse(heroSequenceData.textContent || "[]");
    let activeHeroVideo = 0;
    heroBackgroundVideo.loop = false;
    heroBackgroundVideo.addEventListener("ended", () => {
      activeHeroVideo = (activeHeroVideo + 1) % heroSequence.length;
      const nextVideo = heroSequence[activeHeroVideo];
      heroBackgroundVideo.poster = nextVideo.poster_url || "";
      heroBackgroundVideo.src = nextVideo.url;
      heroBackgroundVideo.load();
      heroBackgroundVideo.play().catch(() => {});
    });
  } catch {
    heroBackgroundVideo.loop = true;
  }
}

document.querySelectorAll(".portfolio-filters button").forEach(button => {
  button.addEventListener("click", () => {
    document.querySelectorAll(".portfolio-filters button").forEach(item => item.classList.remove("active"));
    button.classList.add("active");
    const filter = button.dataset.filter;
    document.querySelectorAll(".portfolio-item").forEach(item => {
      item.style.display = filter === "all" || item.dataset.category === filter ? "block" : "none";
    });
  });
});

document.getElementById("portfolio-grid")?.addEventListener("error", event => {
  if (!(event.target instanceof HTMLImageElement)) return;
  event.target.closest(".portfolio-item")?.classList.add("is-image-unavailable");
}, true);

const lightbox = document.getElementById("lightbox");
const lightboxImage = document.getElementById("lightbox-image");
const lightboxVideo = document.getElementById("lightbox-video");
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
    lightboxVideo.onloadeddata = mediaLoaded;
    lightboxVideo.onerror = mediaFailed;
    lightboxVideo.poster = media.thumbnail_url || "";
    lightboxVideo.src = media.url;
    lightboxVideo.load();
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
  if (!bookingModal.classList.contains("hidden")) document.body.style.overflow = "hidden";
  else document.body.style.overflow = "";
  lightboxReturnFocus?.focus();
}

document.getElementById("portfolio-grid")?.addEventListener("click", event => {
  const item = event.target instanceof Element ? event.target.closest(".portfolio-item") : null;
  if (!item) return;
  const mediaElement = document.getElementById(item.dataset.mediaJson);
  try {
    activeMediaItems = JSON.parse(mediaElement?.textContent || "[]");
  } catch (_) {
    activeMediaItems = [];
  }
  if (!activeMediaItems.length) {
    const image = item.querySelector("img");
    activeMediaItems = image ? [{type:"IMAGE", url:image.src, thumbnail_url:image.src}] : [];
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
document.getElementById("close-lightbox").addEventListener("click", closeLightbox);
document.querySelector(".lightbox-media-frame").addEventListener("contextmenu", event => event.preventDefault());
lightbox.addEventListener("click", event => { if (event.target === lightbox) closeLightbox(); });
document.addEventListener("keydown", event => {
  if (!lightbox.classList.contains("hidden")) {
    if (event.key === "Escape") closeLightbox();
    if (event.key === "ArrowLeft") moveLightboxMedia(-1);
    if (event.key === "ArrowRight") moveLightboxMedia(1);
    return;
  }
  if (event.key === "Escape" && !bookingModal.classList.contains("hidden")) closeBooking();
});

document.addEventListener("keydown", event => {
  const editingField = event.target instanceof HTMLElement && event.target.closest("input, textarea, select, [contenteditable='true']");
  if (!event.altKey || event.key.toLowerCase() !== "e" || event.repeat || editingField) return;
  event.preventDefault();
  const adminEntry = document.querySelector(".admin-mobile-entry-floating");
  if (adminEntry) adminEntry.click();
  else window.location.assign("/gestion/");
});

calculateQuote();
loadCatalog();
loadPaymentMode();
