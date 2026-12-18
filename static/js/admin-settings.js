(() => {
  const enableButton = document.getElementById("admin-passkey-enable");
  const status = document.getElementById("admin-passkey-status");
  const list = document.getElementById("admin-passkey-list");
  const error = document.getElementById("admin-passkey-error");
  const csrf = document.querySelector("#admin-csrf-form [name=csrfmiddlewaretoken]")?.value || "";
  const isMobile = window.matchMedia("(max-width: 760px) and (pointer: coarse)").matches;

  function decodeBuffer(value) {
    const base64 = value.replace(/-/g, "+").replace(/_/g, "/");
    return Uint8Array.from(atob(base64 + "=".repeat((4 - base64.length % 4) % 4)), char => char.charCodeAt(0));
  }

  function encodeBuffer(buffer) {
    return btoa(String.fromCharCode(...new Uint8Array(buffer)))
      .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
  }

  async function jsonRequest(path, options = {}) {
    const response = await fetch(window.apiUrl(path), {
      credentials: "same-origin",
      ...options,
      headers: { "X-CSRFToken": csrf, ...(options.headers || {}) }
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "No se pudo completar la operación.");
    return result;
  }

  function renderPasskeys(items) {
    list.replaceChildren();
    for (const passkey of items) {
      const item = document.createElement("article");
      item.className = "admin-passkey-item";
      const detail = document.createElement("div");
      const name = document.createElement("b");
      name.textContent = passkey.deviceName;
      const created = document.createElement("span");
      created.textContent = `Registrada ${new Intl.DateTimeFormat("es-VE", { dateStyle: "medium" }).format(new Date(passkey.createdAt))}`;
      detail.append(name, created);
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "icon-button";
      remove.dataset.deletePasskey = passkey.id;
      remove.setAttribute("aria-label", `Eliminar passkey ${passkey.deviceName}`);
      remove.title = "Eliminar passkey";
      const icon = document.createElement("i");
      icon.dataset.lucide = "trash-2";
      remove.append(icon);
      item.append(detail, remove);
      list.append(item);
    }
    status.textContent = `${items.length} ${items.length === 1 ? "passkey registrada" : "passkeys registradas"}`;
    window.lucide?.createIcons();
  }

  async function loadPasskeys() {
    const result = await jsonRequest("/api/v1/admin/passkeys");
    renderPasskeys(result.items || []);
  }

  async function createPasskey() {
    error.textContent = "";
    enableButton.disabled = true;
    status.textContent = "Preparando el registro seguro…";
    try {
      if (!window.isSecureContext || !window.PublicKeyCredential || !navigator.credentials?.create) {
        throw new Error("Las passkeys requieren un navegador compatible y una conexión HTTPS segura.");
      }
      const platformCheck = PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable;
      if (!platformCheck) throw new Error("Actualiza el navegador para usar passkeys en este teléfono.");
      const platformAvailable = await platformCheck.call(PublicKeyCredential);
      if (!platformAvailable) throw new Error("Este teléfono no ofrece un autenticador biométrico o PIN compatible.");
      const options = await jsonRequest("/api/v1/admin/passkeys/register/options", { method: "POST" });
      const publicKey = options.publicKey || options;
      publicKey.challenge = decodeBuffer(publicKey.challenge);
      publicKey.user.id = decodeBuffer(publicKey.user.id);
      publicKey.excludeCredentials = (publicKey.excludeCredentials || []).map(item => ({ ...item, id: decodeBuffer(item.id) }));
      const credential = await navigator.credentials.create({ publicKey });
      const result = await jsonRequest("/api/v1/admin/passkeys/register/verify", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          deviceName: "Teléfono",
          credential: {
            id: credential.id,
            rawId: encodeBuffer(credential.rawId),
            type: credential.type,
            authenticatorAttachment: credential.authenticatorAttachment,
            clientExtensionResults: credential.getClientExtensionResults(),
            response: {
              attestationObject: encodeBuffer(credential.response.attestationObject),
              clientDataJSON: encodeBuffer(credential.response.clientDataJSON),
              transports: credential.response.getTransports?.() || []
            }
          }
        })
      });
      if (!result.success) throw new Error("No se pudo guardar el dispositivo.");
      await loadPasskeys();
      status.textContent = "Passkey activada. En el próximo ingreso podrás usar este teléfono.";
    } catch (registrationError) {
      status.textContent = "";
      error.textContent = registrationError.name === "NotAllowedError"
        ? "El registro se canceló o no se confirmó en el teléfono."
        : registrationError.message;
    } finally {
      enableButton.disabled = false;
    }
  }

  enableButton.hidden = !isMobile;
  enableButton.addEventListener("click", createPasskey);
  list.addEventListener("click", async event => {
    const button = event.target.closest("[data-delete-passkey]");
    if (!button) return;
    button.disabled = true;
    error.textContent = "";
    try {
      await jsonRequest(`/api/v1/admin/passkeys/${encodeURIComponent(button.dataset.deletePasskey)}`, { method: "DELETE" });
      await loadPasskeys();
    } catch (deleteError) {
      error.textContent = deleteError.message;
      button.disabled = false;
    }
  });
  loadPasskeys().catch(loadError => { error.textContent = loadError.message; });
})();

(() => {
  const form = document.getElementById("admin-settings-form");
  if (!form) return;
  const modeInput = form.querySelector("[name='settings-season_mode']");
  const cards = [...form.querySelectorAll("[data-season-card]")];
  const autoToggle = form.querySelector("[data-season-auto]");
  const actions = form.querySelector("[data-season-actions]");
  const pendingLabel = form.querySelector("[data-season-pending-label]");
  const progress = form.querySelector("[data-season-progress]");
  const progressLabel = form.querySelector("[data-season-progress-label]");
  const progressBar = form.querySelector("[data-season-progress-bar]");
  const cancelButton = form.querySelector("[data-season-cancel]");
  const applyButton = form.querySelector("[data-season-apply]");
  const labels = { classic: "Temporada habitual", halloween: "Halloween", christmas: "Navidad", easter: "Semana Santa", "amor-amistad": "Amor y Amistad", auto: "Activación automática" };
  let pendingMode = null;
  let submitAfterProgress = false;

  function showPending(mode) {
    pendingMode = mode;
    actions.hidden = false;
    pendingLabel.textContent = `Cambiar a ${labels[mode] || labels.classic}`;
    cards.forEach(card => {
      card.classList.toggle("is-selected", card.dataset.seasonCard === mode);
      card.setAttribute("aria-pressed", String(card.dataset.seasonCard === mode));
    });
    if (mode !== "auto") autoToggle.checked = false;
  }

  function clearPending() {
    pendingMode = null;
    actions.hidden = true;
    autoToggle.checked = form.dataset.configuredSeason === "auto";
    cards.forEach(card => {
      card.classList.remove("is-selected");
      card.setAttribute("aria-pressed", "false");
    });
  }

  cards.forEach(card => card.addEventListener("click", () => showPending(card.dataset.seasonCard)));
  autoToggle.addEventListener("change", () => {
    showPending(autoToggle.checked ? "auto" : form.dataset.currentSeason);
  });
  cancelButton.addEventListener("click", clearPending);
  applyButton.addEventListener("click", () => {
    if (!pendingMode) return;
    if (!form.reportValidity()) return;
    modeInput.value = pendingMode;
    document.documentElement.dataset.season = pendingMode === "auto" ? form.dataset.currentSeason : pendingMode;
    actions.hidden = true;
    progress.hidden = false;
    progressLabel.textContent = "Guardando ajustes…";
    progressBar.style.width = "100%";
    applyButton.disabled = true;
    cancelButton.disabled = true;
    submitAfterProgress = true;
    form.requestSubmit();
  });
  form.addEventListener("submit", event => {
    if (submitAfterProgress) return;
    if (pendingMode) {
      event.preventDefault();
      actions.hidden = false;
    }
  });
})();

document.querySelectorAll(".admin-category-media-input").forEach(input => {
  input.addEventListener("change", () => {
    const count = input.files.length;
    const label = input.closest(".admin-category-file-label").querySelector("[data-category-file-count]");
    label.textContent = count ? `${count} ${count === 1 ? "archivo seleccionado" : "archivos seleccionados"}` : "Selecciona varios archivos";
  });
});