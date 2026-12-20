(() => {
  const link = document.querySelector('[data-experience-intro]');
  if (!link) return;
  let isLaunchingIntro = false;

  function resetOverlay() {
    isLaunchingIntro = false;
    document.querySelectorAll('[data-experience-intro-overlay]').forEach(element => element.remove());
  }

  function launch(targetUrl) {
    if (isLaunchingIntro) return;
    isLaunchingIntro = true;

    const prefetch = document.createElement('link');
    prefetch.rel = 'prefetch';
    prefetch.href = targetUrl;
    if (!document.querySelector(`link[rel="prefetch"][href="${CSS.escape(targetUrl)}"]`)) document.head.appendChild(prefetch);

    const overlay = document.createElement('div');
    overlay.dataset.experienceIntroOverlay = '';
    overlay.className = 'experience-intro-overlay';
    overlay.innerHTML = '<video autoplay playsinline webkit-playsinline preload="auto"></video><button type="button" class="experience-intro-sound" aria-label="Silenciar video">Silenciar</button><button type="button" class="experience-intro-skip">Saltar intro</button>';
    document.body.appendChild(overlay);

    const video = overlay.querySelector('video');
    const soundButton = overlay.querySelector('.experience-intro-sound');
    const skip = overlay.querySelector('.experience-intro-skip');
    video.src = document.querySelector('script[data-experience-intro-source]')?.textContent.trim()
      || '/static/images/historia.mp4';
    video.defaultPlaybackRate = 2;
    video.playbackRate = 2;
    video.muted = false;
    video.volume = 1;

    let navigating = false;
    let timeoutId;

    function navigate() {
      if (navigating) return;
      navigating = true;
      window.clearTimeout(timeoutId);
      video.style.opacity = '0';
      video.style.transform = 'scale(1.02)';
      window.setTimeout(() => {
        try { sessionStorage.setItem('exp_from_intro', '1'); } catch (_) {}
        window.location.assign(targetUrl);
      }, reduced ? 80 : 380);
    }

    function skipIntro() { navigate(); }
    skip.addEventListener('click', skipIntro);
    soundButton.addEventListener('click', event => {
      event.preventDefault();
      event.stopPropagation();
      video.muted = !video.muted;
      soundButton.textContent = video.muted ? 'Activar sonido' : 'Silenciar';
      soundButton.setAttribute('aria-label', video.muted ? 'Activar sonido' : 'Silenciar video');
      if (!video.muted && video.paused) video.play().catch(() => {
        video.muted = true;
        soundButton.textContent = 'Activar sonido';
        soundButton.setAttribute('aria-label', 'Activar sonido');
      });
    });
    const escapeHandler = event => {
      if (event.key === 'Escape') skipIntro();
    };
    document.addEventListener('keydown', escapeHandler);

    requestAnimationFrame(() => overlay.classList.add('is-visible'));
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const reveal = () => overlay.classList.add('video-ready');
    video.addEventListener('playing', reveal);
    video.addEventListener('canplay', reveal);
    video.addEventListener('ended', navigate);
    video.addEventListener('error', navigate);
    video.addEventListener('timeupdate', () => {
      if (!Number.isFinite(video.duration) || !video.duration) return;
      if (video.duration - video.currentTime <= .45) navigate();
    });

    timeoutId = window.setTimeout(navigate, 7000);
    try {
      const playPromise = video.play();
      if (playPromise && typeof playPromise.catch === 'function') playPromise.catch(() => {
        video.muted = true;
        soundButton.textContent = 'Activar sonido';
        soundButton.setAttribute('aria-label', 'Activar sonido');
        video.play().catch(navigate);
      });
    } catch (_) { navigate(); }

    overlay.addEventListener('pageshow', resetOverlay);
  }

  link.addEventListener('click', event => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    const targetUrl = link.href;
    launch(targetUrl);
  });

  window.addEventListener('pageshow', event => {
    if (event.persisted) resetOverlay();
  });
})();