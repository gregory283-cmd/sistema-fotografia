(() => {
  const deck = document.getElementById("experience-deck");
  if (!deck) return;

  const slides = [...deck.querySelectorAll("[data-experience-slide]")];
  const dots = [...deck.querySelectorAll("[data-experience-go-to]")];
  const currentLabel = deck.querySelector("[data-experience-current]");
  const totalLabel = deck.querySelector("[data-experience-total]");
  const portrait = deck.querySelector("[data-experience-portrait]");
  const nextPortrait = deck.querySelector("[data-experience-next-photo]");
  const prevButton = deck.querySelector("[data-experience-prev]");
  const nextButton = deck.querySelector("[data-experience-next]");
  const fallback = portrait?.dataset.defaultSrc || "";
  let activeIndex = 0;
  let isTransitioning = false;
  let wheelAccumulator = 0;
  let wheelResetTimer;
  let touchStartY = null;

  const pad = value => String(value + 1).padStart(2, "0");

  function updateReadHint(slide) {
    const scroller = slide.querySelector(".experience-slide-scroll");
    if (!scroller) return;
    const overflow = scroller.scrollHeight > scroller.clientHeight + 2;
    slide.classList.toggle("has-overflow", overflow);
    slide.classList.toggle("read-end", !overflow || scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 2);
  }

  function setPhoto(source) {
    if (!portrait || !nextPortrait) return;
    const nextSource = source || fallback;
    if (portrait.getAttribute("src") === nextSource) return;
    nextPortrait.src = nextSource;
    nextPortrait.onload = () => {
      nextPortrait.classList.add("is-visible");
      portrait.classList.add("is-fading");
      window.setTimeout(() => {
        portrait.src = nextSource;
        portrait.classList.remove("is-fading");
        nextPortrait.classList.remove("is-visible");
        nextPortrait.removeAttribute("src");
      }, 420);
    };
  }

  function setActiveSlide(index, direction = 0) {
    if (!slides.length || isTransitioning && index !== activeIndex) return;
    const nextIndex = Math.max(0, Math.min(index, slides.length - 1));
    if (nextIndex === activeIndex && deck.dataset.activeSlide === String(nextIndex)) return;
    isTransitioning = true;
    const previousIndex = activeIndex;
    activeIndex = nextIndex;
    deck.dataset.activeSlide = String(activeIndex);
    deck.dataset.slideIndex = String(activeIndex);
    deck.dataset.layout = activeIndex % 2 === 0 ? "left" : "right";

    slides.forEach((slide, slideIndex) => {
      slide.classList.toggle("is-active", slideIndex === activeIndex);
      slide.classList.toggle("is-prev", slideIndex < activeIndex);
      slide.classList.toggle("is-next", slideIndex > activeIndex);
      if (slideIndex === activeIndex) slide.setAttribute("aria-current", "step");
      else slide.removeAttribute("aria-current");
      updateReadHint(slide);
    });
    dots.forEach((dot, dotIndex) => {
      if (dotIndex === activeIndex) dot.setAttribute("aria-current", "step");
      else dot.removeAttribute("aria-current");
    });
    if (currentLabel) currentLabel.textContent = pad(activeIndex);
    if (totalLabel) totalLabel.textContent = pad(slides.length - 1).replace(/^0/, String(slides.length).padStart(2, "0"));
    if (prevButton) prevButton.disabled = activeIndex === 0;
    if (nextButton) nextButton.disabled = activeIndex === slides.length - 1;

    const activeSlide = slides[activeIndex];
    const scroller = activeSlide?.querySelector(".experience-slide-scroll");
    if (scroller) scroller.scrollTop = direction < 0 && scroller.scrollHeight > scroller.clientHeight ? scroller.scrollHeight : 0;
    setPhoto(activeSlide?.dataset.experiencePhoto);
    window.setTimeout(() => {
      isTransitioning = false;
      wheelAccumulator = 0;
    }, 900);
  }

  function goSlide(index, direction = index >= activeIndex ? 1 : -1) {
    if (isTransitioning) return;
    setActiveSlide(index, direction);
  }

  slides.forEach(slide => {
    const scroller = slide.querySelector(".experience-slide-scroll");
    scroller?.addEventListener("scroll", () => updateReadHint(slide), { passive: true });
  });

  function activeScroller() { return slides[activeIndex]?.querySelector(".experience-slide-scroll"); }
  function canScrollInside(direction) {
    const scroller = activeScroller();
    if (!scroller) return false;
    const overflow = scroller.scrollHeight > scroller.clientHeight + 2;
    if (!overflow) return false;
    if (direction > 0) return scroller.scrollTop + scroller.clientHeight < scroller.scrollHeight - 2;
    return scroller.scrollTop > 2;
  }

  deck.addEventListener("wheel", event => {
    event.preventDefault();
    if (isTransitioning) return;
    const direction = event.deltaY > 0 ? 1 : -1;
    const scroller = activeScroller();
    if (scroller && scroller.scrollHeight > scroller.clientHeight + 2) {
      if (direction > 0 && scroller.scrollTop + scroller.clientHeight < scroller.scrollHeight - 2) {
        scroller.scrollTop += event.deltaY;
        wheelAccumulator = 0;
        return;
      }
      if (direction < 0 && scroller.scrollTop > 2) {
        scroller.scrollTop += event.deltaY;
        wheelAccumulator = 0;
        return;
      }
    }
    wheelAccumulator += direction * Math.abs(event.deltaY);
    window.clearTimeout(wheelResetTimer);
    wheelResetTimer = window.setTimeout(() => { wheelAccumulator = 0; }, 220);
    if (Math.abs(wheelAccumulator) < 55) return;
    if (direction > 0 && activeIndex < slides.length - 1) goSlide(activeIndex + 1, 1);
    if (direction < 0 && activeIndex > 0) goSlide(activeIndex - 1, -1);
    wheelAccumulator = 0;
  }, { passive:false });

  window.addEventListener("keydown", event => {
    if (["ArrowDown","PageDown","ArrowUp","PageUp","Home","End"].indexOf(event.key) === -1) return;
    event.preventDefault();
    if (isTransitioning) return;
    if (event.key === "Home") return goSlide(0, -1);
    if (event.key === "End") return goSlide(slides.length - 1, 1);
    const down = event.key === "ArrowDown" || event.key === "PageDown";
    const scroller = activeScroller();
    if (scroller && scroller.scrollHeight > scroller.clientHeight + 2) {
      if (down && scroller.scrollTop + scroller.clientHeight < scroller.scrollHeight - 2) {
        scroller.scrollTop += scroller.clientHeight * .85;
        return;
      }
      if (!down && scroller.scrollTop > 2) {
        scroller.scrollTop -= scroller.clientHeight * .85;
        return;
      }
    }
    goSlide(activeIndex + (down ? 1 : -1), down ? 1 : -1);
  });

  deck.addEventListener("touchstart", event => { touchStartY = event.touches[0]?.clientY ?? null; }, { passive:true });
  deck.addEventListener("touchend", event => {
    if (touchStartY === null) return;
    const endY = event.changedTouches[0]?.clientY ?? touchStartY;
    const delta = touchStartY - endY;
    touchStartY = null;
    if (Math.abs(delta) < 45 || isTransitioning) return;
    if (canScrollInside(delta > 0 ? 1 : -1)) return;
    goSlide(activeIndex + (delta > 0 ? 1 : -1), delta > 0 ? 1 : -1);
  }, { passive:true });

  dots.forEach(dot => dot.addEventListener("click", () => goSlide(Number(dot.dataset.experienceGoTo))));
  prevButton?.addEventListener("click", () => goSlide(activeIndex - 1, -1));
  nextButton?.addEventListener("click", () => goSlide(activeIndex + 1, 1));

  slides.forEach(slide => updateReadHint(slide));
  if (totalLabel) totalLabel.textContent = String(slides.length).padStart(2, "0");

  const preview = document.createElement("img");
  preview.className = "experience-certificate-preview";
  preview.alt = "";
  document.body.appendChild(preview);
  deck.querySelectorAll("[data-preview]").forEach(item => {
    const show = () => {
      preview.src = item.dataset.preview;
      preview.classList.add("is-visible");
    };
    item.addEventListener("mouseenter", show);
    item.addEventListener("mouseleave", () => preview.classList.remove("is-visible"));
  });

  if (!window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    const stage = deck.querySelector(".experience-stage");
    let parallaxFrame;
    stage?.addEventListener("pointermove", event => {
      if (!window.matchMedia("(pointer:fine)").matches) return;
      if (parallaxFrame) cancelAnimationFrame(parallaxFrame);
      parallaxFrame = requestAnimationFrame(() => {
        const x = (event.clientX / window.innerWidth - .5) * 12;
        const y = (event.clientY / window.innerHeight - .5) * 8;
        deck.style.setProperty("--photo-x", `${-x}px`);
        deck.style.setProperty("--photo-y", `${-y}px`);
        const frame = deck.querySelector(".experience-morph");
        frame.style.transform = `translate3d(${x * .35}px,calc(-50% + ${y * .35}px),0)`;
      });
    });
  }

  setActiveSlide(0);
})();