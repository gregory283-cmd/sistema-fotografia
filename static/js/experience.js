(() => {
  const deck = document.getElementById("experience-deck");
  if (!deck) return;

  const slides = [...deck.querySelectorAll("[data-experience-slide]")];
  const progressButtons = [...deck.querySelectorAll("[data-experience-go-to]")];
  const currentLabel = deck.querySelector("[data-experience-current]");
  const titleLabel = deck.querySelector("[data-experience-title]");
  const portrait = deck.querySelector("[data-experience-portrait]");
  const titles = ["Apertura", "Los comienzos", "Formación", "La sesión", "Referencias"];
  let cycleTimer;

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
    if (titleLabel) titleLabel.textContent = titles[activeIndex] || slides[activeIndex]?.querySelector(".experience-chapter")?.textContent.trim() || "";
    if (portrait) {
      const photo = slides[activeIndex]?.dataset.experiencePhoto;
      portrait.src = photo || portrait.dataset.defaultSrc;
    }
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
  deck.querySelectorAll("[data-experience-photo-jump]").forEach(button => {
    button.addEventListener("click", () => {
      slides[Number(button.dataset.experiencePhotoJump)]?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  });
  deck.querySelectorAll("[data-experience-next]").forEach(button => {
    button.addEventListener("click", () => {
      slides[Number(button.dataset.experienceNext)]?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  });

  const preview = document.createElement("img");
  preview.className = "experience-certificate-preview";
  preview.alt = "";
  document.body.appendChild(preview);
  slides.forEach(slide => {
    const copy = slide.querySelector(".experience-slide-copy");
    if (!copy) return;
    copy.addEventListener("wheel", event => {
      const canScrollDown = copy.scrollTop + copy.clientHeight < copy.scrollHeight - 2;
      const canScrollUp = copy.scrollTop > 2;
      if ((event.deltaY > 0 && canScrollDown) || (event.deltaY < 0 && canScrollUp)) event.preventDefault();
      if ((event.deltaY > 0 && canScrollDown) || (event.deltaY < 0 && canScrollUp)) copy.scrollTop += event.deltaY;
    }, { passive: false });
  });

  deck.querySelectorAll("[data-preview]").forEach(item => {
    const show = event => {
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
    const snow = deck.closest("body")?.querySelector(".seasonal-snowfall") || document.querySelector(".seasonal-snowfall");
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