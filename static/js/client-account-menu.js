(() => {
  document.querySelectorAll("[data-client-account-menu]").forEach(menu => {
    const trigger = menu.querySelector("[data-client-account-trigger]");
    const panel = menu.querySelector(".client-account-menu-panel");
    const setOpen = isOpen => {
      trigger.setAttribute("aria-expanded", String(isOpen));
      panel.hidden = !isOpen;
    };

    trigger.addEventListener("click", () => setOpen(panel.hidden));
    panel.querySelectorAll("a[href]").forEach(link => {
      link.addEventListener("click", () => setOpen(false));
    });
    menu.querySelectorAll(".client-account-menu-avatar img").forEach(image => {
      image.addEventListener("error", () => { image.hidden = true; }, { once: true });
    });
    document.addEventListener("click", event => {
      if (!menu.contains(event.target)) setOpen(false);
    });
    document.addEventListener("keydown", event => {
      if (event.key === "Escape" && !panel.hidden) {
        setOpen(false);
        trigger.focus();
      }
    });

    const logoutForm = menu.querySelector("[data-client-logout-form]");
    if (!logoutForm) return;
    logoutForm.addEventListener("submit", async event => {
      event.preventDefault();
      const button = logoutForm.querySelector("button[type='submit']");
      const error = logoutForm.querySelector(".client-account-menu-error");
      button.disabled = true;
      error.hidden = true;
      try {
        const csrfToken = logoutForm.querySelector("[name='csrfmiddlewaretoken']")?.value || "";
        const response = await fetch(window.apiUrl("/api/v1/client/logout"), {
          method: "POST",
          credentials: "same-origin",
          headers: { "X-CSRFToken": csrfToken },
          body: "{}"
        });
        if (!response.ok) throw new Error("logout failed");
        window.location.assign("/");
      } catch {
        error.hidden = false;
        button.disabled = false;
      }
    });
  });
})();