(() => {
  const validationModal = document.getElementById("admin-validation-modal");
  const passkeyButton = document.getElementById("admin-passkey-login");
  const csrf = document.querySelector('#admin-login-form [name="csrfmiddlewaretoken"]')?.value || "";
  const isMobile = window.matchMedia("(max-width: 760px) and (pointer: coarse)").matches;

  function destination(fallback) {
    const appointment = new URLSearchParams(window.location.search).get("appointment") || "";
    return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(appointment)
      ? `/gestion/agenda/?appointment=${encodeURIComponent(appointment)}` : fallback;
  }

  function showValidation(detail) {
    document.getElementById("admin-validation-detail").textContent = detail;
    validationModal.hidden = false;
  }

  function hideValidation() {
    validationModal.hidden = true;
  }

  function encodeBuffer(buffer) {
    return btoa(String.fromCharCode(...new Uint8Array(buffer)))
      .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
  }

  function decodeBuffer(value) {
    const base64 = value.replace(/-/g, "+").replace(/_/g, "/");
    return Uint8Array.from(atob(base64 + "=".repeat((4 - base64.length % 4) % 4)), char => char.charCodeAt(0));
  }

  async function readJsonResponse(response) {
    const body = await response.text();
    try {
      return JSON.parse(body);
    } catch {
      if (!response.headers.get("content-type")?.includes("application/json")) {
        const message = [400, 403].includes(response.status)
          ? `Django rechazó el hostname ${window.location.host} (HTTP ${response.status}). Añádelo a DJANGO_ALLOWED_HOSTS y añade https://${window.location.host} a CSRF_TRUSTED_ORIGINS; luego reinicia el servidor y abre el login desde ese mismo enlace.`
          : `El servidor devolvió una página HTML en lugar de JSON (HTTP ${response.status}). Comprueba la URL activa del túnel y vuelve a abrir el login.`;
        throw new Error(message);
      }
      throw new Error(`El servidor devolvió JSON inválido (HTTP ${response.status}).`);
    }
  }

  function serializeAssertion(credential) {
    return {
      id: credential.id,
      rawId: encodeBuffer(credential.rawId),
      type: credential.type,
      authenticatorAttachment: credential.authenticatorAttachment,
      clientExtensionResults: credential.getClientExtensionResults(),
      response: {
        authenticatorData: encodeBuffer(credential.response.authenticatorData),
        clientDataJSON: encodeBuffer(credential.response.clientDataJSON),
        signature: encodeBuffer(credential.response.signature),
        userHandle: credential.response.userHandle ? encodeBuffer(credential.response.userHandle) : null
      }
    };
  }

  if (passkeyButton) {
    passkeyButton.hidden = !isMobile || !window.PublicKeyCredential || !navigator.credentials?.get;
    window.lucide?.createIcons();
  }

  document.getElementById("admin-login-form").addEventListener("submit", async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const submit = document.getElementById("admin-login-submit");
    const error = document.getElementById("admin-login-error");
    const fields = new FormData(form);
    error.textContent = "";
    submit.disabled = true;
    submit.firstChild.textContent = "Verificando… ";
    const csrf = form.querySelector("[name=csrfmiddlewaretoken]").value;
    showValidation("Estamos verificando tu usuario y contraseña para abrir el panel administrativo.");
    try {
      const response = await fetch(window.apiUrl?.("/api/v1/admin/login") || "/api/v1/admin/login", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Accept": "application/json", "Content-Type": "application/json", "X-CSRFToken": csrf },
        body: JSON.stringify({ username: fields.get("username"), password: fields.get("password") })
      });
      const result = await readJsonResponse(response);
      if (!response.ok) throw new Error(result.error || "No se pudo iniciar sesión.");
      window.location.assign(destination(window.ADMIN_SUMMARY_URL));
    } catch (loginError) {
      error.textContent = loginError instanceof TypeError
        ? "No se pudo conectar con el servidor. Inténtalo de nuevo."
        : loginError.message;
      document.getElementById("admin-password").value = "";
      document.getElementById("admin-password").focus();
    } finally {
      hideValidation();
      submit.disabled = false;
      submit.firstChild.textContent = "Entrar al estudio ";
    }
  });

  passkeyButton?.addEventListener("click", async () => {
    const error = document.getElementById("admin-login-error");
    passkeyButton.disabled = true;
    error.textContent = "";
    showValidation("Confirma tu identidad con el desbloqueo seguro de este teléfono.");
    try {
      const optionsResponse = await fetch("/api/v1/admin/passkeys/authenticate/options", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Accept": "application/json", "X-CSRFToken": csrf }
      });
      const options = await readJsonResponse(optionsResponse);
      if (!optionsResponse.ok) throw new Error(options.error || "No se pudo iniciar el ingreso con passkey.");
      const publicKey = options.publicKey || options;
      publicKey.challenge = decodeBuffer(publicKey.challenge);
      const credential = await navigator.credentials.get({ publicKey });
      const response = await fetch("/api/v1/admin/passkeys/authenticate/verify", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Accept": "application/json", "Content-Type": "application/json", "X-CSRFToken": csrf },
        body: JSON.stringify({ credential: serializeAssertion(credential) })
      });
      const result = await readJsonResponse(response);
      if (!response.ok) throw new Error(result.error || "No se pudo validar la passkey.");
      window.location.assign(destination(result.redirectUrl || window.ADMIN_SUMMARY_URL));
    } catch (passkeyError) {
      error.textContent = passkeyError.name === "NotAllowedError"
        ? "No se confirmó la identidad en el teléfono. Inténtalo otra vez o usa tu contraseña."
        : passkeyError.message;
    } finally {
      hideValidation();
      passkeyButton.disabled = false;
    }
  });
})();
