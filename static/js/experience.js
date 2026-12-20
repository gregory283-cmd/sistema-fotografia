(() => {
  const deck = document.getElementById("experience-deck");
  if (!deck) return;
  const slides = [...deck.querySelectorAll("[data-experience-slide]")];
  const dots = [...deck.querySelectorAll("[data-exp-go]")];
  const currentLabel = deck.querySelector("[data-exp-current]");
  const totalLabel = deck.querySelector("[data-exp-total]");
  const portrait = deck.querySelector("[data-experience-portrait]");
  const nextPortrait = deck.querySelector("[data-experience-next-photo]");
  const prevButton = deck.querySelector("[data-exp-prev]");
  const nextButton = deck.querySelector("[data-exp-next]");
  const fallback = portrait?.dataset.defaultSrc || "";
  const pad = value => String(value).padStart(2, "0");
  let activeIndex = -1;
  let transitioning = false;
  let wheelAccumulator = 0;
  let wheelReset;
  let edgeTimer;
  let touchStartY = null;

  function scrollerOf(index) { return slides[index]?.querySelector(".exp-copy-scroll") || null; }
  function updateCopyStatus(slide) {
    const scroller = slide.querySelector(".exp-copy-scroll");
    const status = slide.querySelector(".exp-read-status");
    const label = slide.querySelector(".exp-read-label");
    const progress = slide.querySelector(".exp-read-progress i");
    if (!scroller) return;
    const overflow = scroller.scrollHeight > scroller.clientHeight + 4;
    const atBottom = scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 4;
    slide.classList.toggle("has-overflow", overflow);
    if (status) status.style.display = overflow ? "grid" : "none";
    if (label) label.textContent = atBottom ? "Desliza otra vez para continuar →" : "Sigue leyendo ↓";
    if (progress) {
      const range = scroller.scrollHeight - scroller.clientHeight;
      progress.style.width = `${range ? Math.min(100, scroller.scrollTop / range * 100) : 100}%`;
    }
  }
  function setPhoto(source) {
    if (!portrait || !nextPortrait) return;
    const nextSource = source || fallback;
    if (portrait.getAttribute("src") === nextSource) return;
    nextPortrait.onload = () => {
      nextPortrait.classList.add("is-visible"); portrait.classList.add("is-fading");
      setTimeout(() => { portrait.src = nextSource; portrait.classList.remove("is-fading"); nextPortrait.classList.remove("is-visible"); nextPortrait.removeAttribute("src"); }, 420);
    };
    nextPortrait.src = nextSource;
  }

  function showSlide(index, direction = 1) {
    if (transitioning || !slides.length) return;
    const nextIndex = Math.max(0, Math.min(index, slides.length - 1));
    if (nextIndex === activeIndex) return;
    transitioning = true;
    activeIndex = nextIndex;
    deck.dataset.activeSlide = String(activeIndex);
    deck.dataset.layout = activeIndex % 2 === 0 ? "left" : "right";
    slides.forEach((slide, i) => {
      slide.classList.toggle("is-active", i === activeIndex);
      if (i === activeIndex) slide.setAttribute("aria-current", "step"); else slide.removeAttribute("aria-current");
      updateCopyStatus(slide);
    });
    dots.forEach((dot, i) => i === activeIndex ? dot.setAttribute("aria-current", "step") : dot.removeAttribute("aria-current"));
    if (currentLabel) currentLabel.textContent = pad(activeIndex + 1);
    if (totalLabel) totalLabel.textContent = pad(slides.length);
    if (prevButton) prevButton.disabled = activeIndex === 0;
    if (nextButton) nextButton.disabled = activeIndex === slides.length - 1;
    const scroller = scrollerOf(activeIndex);
    if (scroller) scroller.scrollTop = direction < 0 && scroller.scrollHeight > scroller.clientHeight + 4 ? scroller.scrollHeight : 0;
    setPhoto(slides[activeIndex]?.dataset.experiencePhoto);
    setTimeout(() => { transitioning = false; wheelAccumulator = 0; }, 950);
  }
  function requestSlide(index) { showSlide(index, index < activeIndex ? -1 : 1); }

  slides.forEach(slide => slide.querySelector(".exp-copy-scroll")?.addEventListener("scroll", () => updateCopyStatus(slide), { passive:true }));

  deck.addEventListener("wheel", event => {
    if (transitioning) { event.preventDefault(); return; }
    const direction = event.deltaY > 0 ? 1 : -1;
    const scroller = scrollerOf(activeIndex);
    const canScroll = scroller && scroller.scrollHeight > scroller.clientHeight + 4;
    const atTop = scroller && scroller.scrollTop <= 2;
    const atBottom = scroller && scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 4;
    if (canScroll && direction > 0 && !atBottom) return;
    if (canScroll && direction < 0 && !atTop) return;
    event.preventDefault();
    wheelAccumulator += direction * Math.abs(event.deltaY);
    clearTimeout(wheelReset); clearTimeout(edgeTimer);
    wheelReset = setTimeout(() => { wheelAccumulator = 0; }, 220);
    edgeTimer = setTimeout(() => {
      if (Math.abs(wheelAccumulator) < 35) return;
      if (direction > 0 && activeIndex < slides.length - 1) requestSlide(activeIndex + 1);
      if (direction < 0 && activeIndex > 0) requestSlide(activeIndex - 1);
      wheelAccumulator = 0;
    }, 450);
  }, { passive:false });

  window.addEventListener("keydown", event => {
    const keys = ["ArrowDown","PageDown","ArrowUp","PageUp"," ","Home","End"];
    if (!keys.includes(event.key) || transitioning) return;
    event.preventDefault();
    if (event.key === "Home") return requestSlide(0);
    if (event.key === "End") return requestSlide(slides.length - 1);
    const down = event.key !== "ArrowUp" && event.key !== "PageUp";
    const scroller = scrollerOf(activeIndex);
    const canScroll = scroller && scroller.scrollHeight > scroller.clientHeight + 4;
    const atTop = scroller && scroller.scrollTop <= 2;
    const atBottom = scroller && scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 4;
    if (canScroll && down && !atBottom) { scroller.scrollTop += scroller.clientHeight * .85; return; }
    if (canScroll && !down && !atTop) { scroller.scrollTop -= scroller.clientHeight * .85; return; }
    requestSlide(activeIndex + (down ? 1 : -1));
  });

  deck.addEventListener("touchstart", event => { touchStartY = event.touches[0]?.clientY ?? null; }, { passive:true });
  deck.addEventListener("touchend", event => {
    if (touchStartY === null || transitioning) return;
    const delta = touchStartY - (event.changedTouches[0]?.clientY ?? touchStartY);
    touchStartY = null;
    if (Math.abs(delta) < 45) return;
    const scroller = scrollerOf(activeIndex);
    const canScroll = scroller && scroller.scrollHeight > scroller.clientHeight + 4;
    const atTop = scroller && scroller.scrollTop <= 2;
    const atBottom = scroller && scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 4;
    if (canScroll && delta > 0 && !atBottom) return;
    if (canScroll && delta < 0 && !atTop) return;
    requestSlide(activeIndex + (delta > 0 ? 1 : -1));
  }, { passive:true });

  dots.forEach(dot => dot.addEventListener("click", () => requestSlide(Number(dot.dataset.expGo))));
  prevButton?.addEventListener("click", () => requestSlide(activeIndex - 1));
  nextButton?.addEventListener("click", () => requestSlide(activeIndex + 1));
  slides.forEach(updateCopyStatus);
  if (currentLabel) currentLabel.textContent = "01";
  if (totalLabel) totalLabel.textContent = pad(slides.length);
  if (prevButton) prevButton.disabled = true;
  if (nextButton) nextButton.disabled = slides.length <= 1;

  if (!window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    deck.querySelector(".exp-stage")?.addEventListener("pointermove", event => {
      if (!window.matchMedia("(pointer:fine)").matches) return;
      deck.style.setProperty("--photo-x", `${-(event.clientX / innerWidth - .5) * 12}px`);
      deck.style.setProperty("--photo-y", `${-(event.clientY / innerHeight - .5) * 8}px`);
    }, { passive:true });
  }
  deck.dataset.layout = "left";
  showSlide(0, 1);
})();