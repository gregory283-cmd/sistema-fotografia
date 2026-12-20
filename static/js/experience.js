(() => {
  const deck = document.getElementById("experience-deck");
  if (!deck) return;

  const slides = [...deck.querySelectorAll("[data-experience-slide]")];
  const progressButtons = [...deck.querySelectorAll("[data-experience-go-to]")];
  const currentLabel = deck.querySelector("[data-experience-current]");
  const titleLabel = deck.querySelector("[data-experience-title]");
  const titles = ["Apertura", "Los comienzos", "Formación", "La sesión", "Referencias"];

  function setActiveSlide(index) {
    const activeIndex = Math.max(0, Math.min(index, slides.length - 1));
    deck.dataset.activeSlide = String(activeIndex);
    slides.forEach((slide, slideIndex) => {
      const active = slideIndex === activeIndex;
      slide.classList.toggle("is-active", active);
      if (active) slide.setAttribute("aria-current", "step");
      else slide.removeAttribute("aria-current");
    });
    progressButtons.forEach((button, buttonIndex) => {
      if (buttonIndex === activeIndex) button.setAttribute("aria-current", "step");
      else button.removeAttribute("aria-current");
    });
    if (currentLabel) currentLabel.textContent = String(activeIndex + 1).padStart(2, "0");
    if (titleLabel) titleLabel.textContent = titles[activeIndex];
  }

  const observer = new IntersectionObserver(entries => {
    const visibleSlide = entries
      .filter(entry => entry.isIntersecting)
      .sort((first, second) => second.intersectionRatio - first.intersectionRatio)[0];
    if (visibleSlide) setActiveSlide(Number(visibleSlide.target.dataset.experienceSlide));
  }, { threshold: [0.25, 0.5, 0.7], rootMargin: "-10% 0px -10% 0px" });

  slides.forEach(slide => observer.observe(slide));
  progressButtons.forEach(button => {
    button.addEventListener("click", () => {
      slides[Number(button.dataset.experienceGoTo)]?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  });
  deck.querySelectorAll("[data-experience-next]").forEach(button => {
    button.addEventListener("click", () => {
      slides[Number(button.dataset.experienceNext)]?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  });
  setActiveSlide(0);
})();