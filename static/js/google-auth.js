(() => {
  const config = document.getElementById("google-auth-config");
  if (!config?.dataset.clientId) return;

  const status = document.getElementById("google-auth-status")
    || document.getElementById("client-login-message");
  const csrfToken = document.querySelector("#google-auth-csrf [name='csrfmiddlewaretoken']")?.value || "";

  async function handleGoogleCredential(response) {
    if (!response.credential) {
      if (status) status.textContent = "Google no devolvió una credencial. Inténtalo nuevamente.";
      return;
    }
    if (status) status.textContent = "Verificando tu cuenta de Google…";
    try {
      const result = await fetch(window.apiUrl("/api/v1/client/google-login"), {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": csrfToken
        },
        body: JSON.stringify({ credential: response.credential })
      });
      const payload = await result.json();
      if (!result.ok) throw new Error(payload.error || "No se pudo iniciar sesión con Google.");
      if (payload.phoneRequired) {
        window.location.assign("/mi-cuenta/");
        return;
      }
      window.location.reload();
    } catch (error) {
      if (status) status.textContent = error.message;
    }
  }

  const googleScript = document.createElement("script");
  googleScript.src = "https://accounts.google.com/gsi/client";
  googleScript.async = true;
  googleScript.defer = true;
  googleScript.onload = () => {
    if (!window.google?.accounts?.id) {
      if (status) status.textContent = "No se pudo cargar el inicio de sesión de Google.";
      return;
    }
    window.google.accounts.id.initialize({
      client_id: config.dataset.clientId,
      callback: handleGoogleCredential,
      auto_select: false,
      cancel_on_tap_outside: true,
      use_fedcm_for_prompt: true
    });
    const button = document.getElementById("google-signin-button");
    if (button) {
      let renderedWidth = 0;
      const renderButton = () => {
        const width = Math.min(button.clientWidth, 400);
        if (!width || width === renderedWidth) return;
        renderedWidth = width;
        button.replaceChildren();
        window.google.accounts.id.renderButton(button, {
          theme: "outline", size: "large", text: "continue_with", locale: "es", width
        });
      };
      renderButton();
      if (window.ResizeObserver) new ResizeObserver(renderButton).observe(button);
    }
    if (config.dataset.oneTap === "true") {
      const requestPrompt = () => window.google.accounts.id.prompt();
      const intro = document.getElementById("site-intro");
      if (intro && !intro.hidden) {
        const observer = new MutationObserver(() => {
          if (!intro.hidden) return;
          observer.disconnect();
          requestPrompt();
        });
        observer.observe(intro, { attributes: true, attributeFilter: ["hidden"] });
      } else {
        requestPrompt();
      }
    }
  };
  googleScript.onerror = () => {
    if (status) status.textContent = "No se pudo cargar el inicio de sesión de Google.";
  };
  document.head.append(googleScript);
})();