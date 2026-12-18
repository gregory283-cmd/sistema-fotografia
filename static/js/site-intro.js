(() => {
  const SEEN_KEY = "eusnolia-site-intro-seen-v7";
  const intro = document.getElementById("site-intro");
  const video = document.getElementById("site-intro-video");
  const skipButton = document.getElementById("site-intro-skip");
  const soundButton = document.getElementById("site-intro-sound");
  const progress = document.getElementById("site-intro-progress");
  let active = false;
  let dismissing = false;

  function dismissIntro() {
    if (!active || dismissing) return;
    dismissing = true;
    try {
      sessionStorage.setItem(SEEN_KEY, "1");
    } catch (_) {}
    video.pause();
    intro.classList.add("is-leaving");
    window.setTimeout(() => {
      intro.hidden = true;
    }, 850);
  }

  try {
    if (sessionStorage.getItem(SEEN_KEY) === "1") {
      intro.hidden = true;
      video.pause();
      return;
    }
  } catch (_) {}

  active = true;

  intro.addEventListener("pointerdown", dismissIntro);
  intro.addEventListener("click", dismissIntro);
  skipButton.addEventListener("click", dismissIntro);
  soundButton.addEventListener("pointerdown", event => event.stopPropagation());
  soundButton.addEventListener("click", event => {
    event.preventDefault();
    event.stopPropagation();
    if (video.paused) {
      video.muted = false;
      video.volume = 1;
      video.play().then(() => {
        soundButton.textContent = "Silenciar";
        soundButton.setAttribute("aria-label", "Silenciar");
      }).catch(() => {
        soundButton.textContent = "Permite el sonido en el navegador";
      });
      return;
    }
    video.muted = !video.muted;
    soundButton.textContent = video.muted ? "Activar sonido" : "Silenciar";
    soundButton.setAttribute("aria-label", soundButton.textContent);
  });
  video.addEventListener("ended", dismissIntro);
  video.addEventListener("error", dismissIntro);
  video.addEventListener("timeupdate", () => {
    if (video.duration) progress.style.width = `${Math.min(100, video.currentTime / video.duration * 100)}%`;
  });

  video.muted = false;
  video.volume = 1;
  video.play().then(() => {
    soundButton.textContent = "Silenciar";
    soundButton.setAttribute("aria-label", "Silenciar");
    soundButton.hidden = false;
  }).catch(() => {
    video.muted = true;
    video.play().catch(() => {});
    soundButton.textContent = "Activar sonido";
    soundButton.setAttribute("aria-label", "Activar sonido");
    soundButton.hidden = false;
  });
})();
