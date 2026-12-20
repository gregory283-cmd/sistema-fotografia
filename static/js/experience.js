(() => {
  const deck = document.getElementById("experience-deck");
  if (!deck) return;

  const slides = [...deck.querySelectorAll("[data-experience-slide]")];
  const progressButtons = [...deck.querySelectorAll("[data-experience-go-to]")];
  const currentLabel = deck.querySelector("[data-experience-current]");
  const titleLabel = deck.querySelector("[data-experience-title]");
  const portrait = deck.querySelector("[data-experience-portrait]");
  const certificatePreview = document.querySelector("[data-certificate-preview-layer]");
  const certificatePreviewImage = certificatePreview?.querySelector("img");
  const certificatePreviewTitle = certificatePreview?.querySelector("p");
  const titles = slides.map(slide => slide.dataset.slideLabel || "Escena");
  let previewTimer = 0;

  function setActiveSlide(index) {
    const activeIndex = Math.max(0, Math.min(index, slides.length - 1));
    const changedSlide = deck.dataset.activeSlide !== String(activeIndex);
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
    if (changedSlide) slides[activeIndex].querySelector(".experience-slide-copy")?.scrollTo({ top: 0 });
    if (portrait) {
      const activeSlide = slides[activeIndex];
      const photoUrl = activeSlide.dataset.photoSrc || portrait.dataset.defaultSrc;
      if (photoUrl && portrait.getAttribute("src") !== photoUrl) {
        portrait.classList.add("is-changing");
        portrait.addEventListener("load", () => portrait.classList.remove("is-changing"), { once: true });
        portrait.src = photoUrl;
      }
      portrait.alt = activeSlide.dataset.photoAlt || "Eusnolia, fotógrafa";
    }
  }

  const observer = new IntersectionObserver(entries => {
    const visibleSlide = entries
      .filter(entry => entry.isIntersecting)
      .sort((first, second) => second.intersectionRatio - first.intersectionRatio)[0];
    if (visibleSlide) setActiveSlide(Number(visibleSlide.target.dataset.experienceSlide));
  }, { threshold: [0.25, 0.5, 0.7], rootMargin: "-10% 0px -10% 0px" });

  slides.forEach(slide => observer.observe(slide));
  const hideCertificatePreview = () => {
    window.clearTimeout(previewTimer);
    previewTimer = window.setTimeout(() => {
      certificatePreview?.classList.remove("is-visible");
      if (certificatePreview) certificatePreview.hidden = true;
    }, 140);
  };
  deck.querySelectorAll("[data-certificate-preview]").forEach(link => {
    const showPreview = () => {
      if (!certificatePreview || !certificatePreviewImage) return;
      window.clearTimeout(previewTimer);
      certificatePreviewImage.src = link.dataset.previewSrc;
      certificatePreviewImage.alt = link.dataset.previewAlt || "Vista previa del certificado";
      if (certificatePreviewTitle) certificatePreviewTitle.textContent = link.dataset.previewTitle || "Certificado";
      certificatePreview.hidden = false;
      certificatePreview.classList.add("is-visible");
      const linkBox = link.getBoundingClientRect();
      const previewBox = certificatePreview.getBoundingClientRect();
      const left = Math.max(14, Math.min(linkBox.left, window.innerWidth - previewBox.width - 14));
      const top = linkBox.bottom + previewBox.height + 16 <= window.innerHeight
        ? linkBox.bottom + 10
        : Math.max(14, linkBox.top - previewBox.height - 10);
      certificatePreview.style.left = `${left}px`;
      certificatePreview.style.top = `${top}px`;
    };
    link.addEventListener("pointerenter", showPreview);
    link.addEventListener("pointerleave", hideCertificatePreview);
    link.addEventListener("focus", showPreview);
    link.addEventListener("blur", hideCertificatePreview);
  });
  certificatePreview?.addEventListener("pointerenter", () => window.clearTimeout(previewTimer));
  certificatePreview?.addEventListener("pointerleave", hideCertificatePreview);
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && certificatePreview && !certificatePreview.hidden) {
      window.clearTimeout(previewTimer);
      certificatePreview.hidden = true;
      certificatePreview.classList.remove("is-visible");
    }
  });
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