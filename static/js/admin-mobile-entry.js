(() => {
  const trigger = document.querySelector(".topbar .brand, .account-brand");
  if (!trigger) return;

  const holdDuration = 900;
  let holdTimer = 0;
  let holdOrigin = null;
  let triggered = false;

  function clearHold() {
    window.clearTimeout(holdTimer);
    holdTimer = 0;
    holdOrigin = null;
  }

  trigger.addEventListener("pointerdown", event => {
    if (event.pointerType !== "touch" || !window.matchMedia("(max-width: 760px)").matches) return;
    clearHold();
    triggered = false;
    holdOrigin = { x: event.clientX, y: event.clientY };
    holdTimer = window.setTimeout(() => {
      triggered = true;
      window.location.assign("/gestion/");
    }, holdDuration);
  });

  trigger.addEventListener("pointermove", event => {
    if (!holdOrigin) return;
    if (Math.hypot(event.clientX - holdOrigin.x, event.clientY - holdOrigin.y) > 14) clearHold();
  });
  trigger.addEventListener("pointerup", clearHold);
  trigger.addEventListener("pointercancel", clearHold);
  trigger.addEventListener("contextmenu", event => event.preventDefault());
  trigger.addEventListener("click", event => {
    if (!triggered) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    triggered = false;
  }, true);
})();