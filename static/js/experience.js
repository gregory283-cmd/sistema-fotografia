(() => {
  const deck = document.getElementById("experience-deck");
  if (!deck) return;

  const slides = [...deck.querySelectorAll("[data-experience-slide]")];
  const portrait = deck.querySelector("[data-experience-portrait]");

  function setActiveSlide(index) {
    const activeIndex = Math.max(0, Math.min(index, slides.length - 1));
    deck.dataset.activeSlide = String(activeIndex);
    slides.forEach((slide, slideIndex) => {
      const active = slideIndex === activeIndex;
      slide.classList.toggle("is-active", active);
      if (active) slide.setAttribute("aria-current", "step");
      else slide.removeAttribute("aria-current");
    });
    if (portrait) {
      const photo = slides[activeIndex]?.dataset.experiencePhoto;
      portrait.src = photo || portrait.dataset.defaultSrc;
    }
  }

  const observer = new IntersectionObserver(entries => {
    const visible = entries.filter(entry => entry.isIntersecting).sort((a, b) => b.intersectionRatio - a.intersectionRatio)[0];
    if (visible) setActiveSlide(Number(visible.target.dataset.experienceSlide));
  }, { threshold: [0.35, 0.55, 0.75], rootMargin: "-12% 0px -12% 0px" });
  slides.forEach(slide => observer.observe(slide));

  const preview = document.createElement("img");
  preview.className = "experience-certificate-preview";
  preview.alt = "";
  document.body.appendChild(preview);
  deck.querySelectorAll("[data-preview]").forEach(item => {
    const show = () => {
      preview.src = item.dataset.preview;
      preview.classList.add("is-visible");
      const rect = item.getBoundingClientRect();
      preview.style.left = `${Math.min(window.innerWidth - preview.offsetWidth - 16, Math.max(16, rect.right + 12))}px`;
      preview.style.top = `${Math.min(window.innerHeight - preview.offsetHeight - 16, Math.max(16, rect.top))}px`;
    };
    item.addEventListener("mouseenter", show);
    item.addEventListener("focus", show);
    item.addEventListener("mouseleave", () => preview.classList.remove("is-visible"));
    item.addEventListener("blur", () => preview.classList.remove("is-visible"));
  });

  if (window.matchMedia("(pointer:fine)").matches) {
    const snow = document.querySelector(".seasonal-snowfall");
    let frame;
    window.addEventListener("pointermove", event => {
      if (!snow) return;
      if (frame) cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        const x = (event.clientX / window.innerWidth - .5) * 18;
        const y = (event.clientY / window.innerHeight - .5) * 12;
        snow.style.transform = `translate3d(${x}px,${y}px,0)`;
      });
    }, { passive: true });
  }

  setActiveSlide(0);
})();