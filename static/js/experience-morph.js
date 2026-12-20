(() => {
  const deck = document.getElementById("experience-deck");
  const stage = document.getElementById("expStage");
  const dataNode = document.getElementById("experiencia-data");
  if (!deck || !stage || !dataNode) return;

  let data;
  try { data = JSON.parse(dataNode.textContent); } catch (_) { return; }
  const chapters = Array.isArray(data.chapters) ? data.chapters : [];
  if (!chapters.length) return;

  const scenesContainer = document.getElementById("expScenesContainer");
  const copyLayer = document.getElementById("expCopyLayer");
  const segmentsContainer = document.getElementById("expSegments");
  const counter = document.getElementById("expCounter");
  const mediaCaption = document.getElementById("mediaCaptionTag");
  const fallback = stage.dataset.fallback;
  const pad = value => String(value).padStart(2, "0");

  const esc = value => String(value ?? "").replace(/[&<>'"]/g, char => ({"&":"&amp;","<":"&lt;",">":"&gt;","'":"&#39;","\"":"&quot;"}[char]));
  function blockHtml(block) {
    switch (block.type) {
      case "quote": return `<blockquote class="block-quote"><p>“${esc(block.text)}”</p>${block.cite ? `<cite>${esc(block.cite)}</cite>` : ""}</blockquote>`;
      case "highlight_grid": return `<div class="block-highlight-grid">${(block.items || []).map(item => `<div class="highlight-card"><div class="highlight-value">${esc(item.value)}</div><div class="highlight-label">${esc(item.label)}</div><p class="highlight-detail">${esc(item.detail || "")}</p></div>`).join("")}</div>`;
      case "timeline_item": return `<div class="block-timeline-item"><div class="timeline-year">${esc(block.year)}</div><h3>${esc(block.title)}</h3><p>${esc(block.text)}</p></div>`;
      case "checklist": return `<div class="block-checklist"><h3>${esc(block.title || block.heading || "")}</h3><ul>${(block.items || []).map(item => `<li>${esc(item)}</li>`).join("")}</ul></div>`;
      case "reference_apa": return `<div class="block-reference-apa">${block.text || ""}</div>`;
      default: return `<p class="block-paragraph${block.lead ? " is-lead" : ""}">${esc(block.text)}</p>`;
    }
  }

  chapters.forEach((chapter, index) => {
    const scene = document.createElement("figure");
    scene.className = `exp-scene${index === 0 ? " is-active" : ""}`;
    scene.dataset.scene = String(index);
    scene.setAttribute("aria-hidden", String(index !== 0));
    const imageUrl = chapter.image_url || fallback;
    scene.innerHTML = `<img src="${esc(imageUrl)}" alt="${esc(chapter.image_alt || chapter.title)}" loading="eager" decoding="async" style="object-position:${esc(chapter.object_position || "50% 15%")}">`;
    scenesContainer.appendChild(scene);

    const article = document.createElement("article");
    article.className = `exp-slide-copy${index === 0 ? " is-active" : ""}`;
    article.dataset.slide = String(index);
    article.innerHTML = `<div class="exp-copy-scroll" tabindex="0"><div class="exp-copy-inner"><div class="exp-copy-content"><div class="eyebrow">${esc(chapter.kicker)}</div><div class="meta-row"><span class="meta-kicker">${esc(chapter.chapter_label)}</span><span class="meta-number">${esc(chapter.number || pad(index + 1))}</span></div><h${index === 0 ? "1" : "2"} class="slide-title">${esc(chapter.title)}</h${index === 0 ? "1" : "2"}>${(chapter.blocks || []).map(blockHtml).join("")}</div></div></div><div class="copy-scroll-fade"></div><div class="copy-status-pill"><span class="copy-status-text">Desliza para continuar ↓</span><div><div class="mini-bar"><div class="mini-bar-fill"></div></div></div></div>`;
    copyLayer.appendChild(article);

    const segment = document.createElement("button");
    segment.type = "button";
    segment.className = `exp-segment${index === 0 ? " is-active" : ""}`;
    segment.dataset.target = String(index);
    segment.setAttribute("aria-label", `Diapositiva ${chapter.number}: ${chapter.title}`);
    segmentsContainer.appendChild(segment);
  });

  const scenes = [...scenesContainer.querySelectorAll(".exp-scene")];
  const copies = [...copyLayer.querySelectorAll(".exp-slide-copy")];
  const segments = [...segmentsContainer.querySelectorAll(".exp-segment")];
  const prefersReduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  let active = 0;
  let transitioning = false;
  let edgeAmount = 0;
  let edgeDirection = 0;
  let edgeTimer;
  let wheelReset;
  let touchStartY = null;

  function scroller() { return copies[active]?.querySelector(".exp-copy-scroll"); }
  function statusUpdate(index) {
    const copy = copies[index];
    const el = scrollerFor(index);
    if (!copy || !el) return;
    const max = Math.max(0, el.scrollHeight - el.clientHeight);
    const atBottom = el.scrollTop >= max - 3;
    const fade = copy.querySelector(".copy-scroll-fade");
    const text = copy.querySelector(".copy-status-text");
    if (fade) fade.classList.toggle("is-visible", max > 4 && !atBottom);
    if (text) text.textContent = atBottom ? (index === chapters.length - 1 ? "Fin de la presentación" : "Sigue deslizando para continuar →") : (max > 4 ? "Sigue leyendo ↓" : "Desliza para continuar ↓");
  }
  function scrollerFor(index) { return copies[index]?.querySelector(".exp-copy-scroll"); }

  function goTo(target) {
    if (transitioning || target < 0 || target >= chapters.length || target === active) return;
    transitioning = true;
    const direction = target > active ? 1 : -1;
    active = target;
    stage.dataset.active = String(active);
    stage.dataset.layout = active % 2 === 0 ? "media-left" : "media-right";
    scenes.forEach((scene, i) => { scene.classList.toggle("is-active", i === active); scene.setAttribute("aria-hidden", String(i !== active)); });
    copies.forEach((copy, i) => copy.classList.toggle("is-active", i === active));
    segments.forEach((segment, i) => segment.classList.toggle("is-active", i === active));
    const el = scrollerFor(active);
    if (el) {
      const max = Math.max(0, el.scrollHeight - el.clientHeight);
      el.scrollTop = direction > 0 ? 0 : (max > 4 ? max : 0);
    }
    counter.innerHTML = `${pad(active + 1)} <span>/ ${pad(chapters.length)}</span>`;
    mediaCaption.textContent = `${chapters[active].number || pad(active + 1)} · ${chapters[active].kicker || ""}`;
    setTimeout(() => { transitioning = false; edgeAmount = 0; }, prefersReduced ? 200 : 950);
  }

  copies.forEach((copy, i) => scrollerFor(i)?.addEventListener("scroll", () => statusUpdate(i), { passive:true }));

  window.addEventListener("wheel", event => {
    if (transitioning) { event.preventDefault(); return; }
    const dy = event.deltaMode === 1 ? event.deltaY * 18 : event.deltaMode === 2 ? event.deltaY * innerHeight : event.deltaY;
    if (Math.abs(dy) < 1) return;
    const el = scroller();
    const max = Math.max(0, el.scrollHeight - el.clientHeight);
    const canScroll = max > 4;
    const down = dy > 0;
    const atTop = el.scrollTop <= 2;
    const atBottom = el.scrollTop >= max - 2;
    if (canScroll && ((down && !atBottom) || (!down && !atTop))) {
      el.scrollTop = Math.min(max, Math.max(0, el.scrollTop + dy));
      statusUpdate(active);
      edgeAmount = 0;
      return;
    }
    event.preventDefault();
    const dir = down ? 1 : -1;
    if ((dir > 0 && active === chapters.length - 1) || (dir < 0 && active === 0)) return;
    if (edgeDirection !== dir) { edgeDirection = dir; edgeAmount = 0; }
    edgeAmount += Math.abs(dy);
    clearTimeout(edgeTimer); clearTimeout(wheelReset);
    wheelReset = setTimeout(() => { edgeAmount = 0; }, 220);
    edgeTimer = setTimeout(() => { if (edgeAmount >= (canScroll ? 115 : 75)) goTo(active + dir); }, 450);
  }, { passive:false });

  window.addEventListener("keydown", event => {
    if (["INPUT","TEXTAREA"].includes(event.target?.tagName)) return;
    const el = scroller();
    const max = Math.max(0, el.scrollHeight - el.clientHeight);
    const down = event.key === "ArrowDown" || event.key === "PageDown" || (event.key === " " && !event.shiftKey);
    const up = event.key === "ArrowUp" || event.key === "PageUp" || (event.key === " " && event.shiftKey);
    if (down) { event.preventDefault(); if (max > 4 && el.scrollTop < max - 2) el.scrollTop = Math.min(max, el.scrollTop + innerHeight * .24); else goTo(active + 1); }
    else if (up) { event.preventDefault(); if (max > 4 && el.scrollTop > 2) el.scrollTop = Math.max(0, el.scrollTop - innerHeight * .24); else goTo(active - 1); }
    else if (event.key === "Home") { event.preventDefault(); goTo(0); }
    else if (event.key === "End") { event.preventDefault(); goTo(chapters.length - 1); }
  });

  deck.addEventListener("touchstart", event => { touchStartY = event.touches[0]?.clientY ?? null; }, { passive:true });
  deck.addEventListener("touchend", event => {
    if (touchStartY === null) return;
    const delta = touchStartY - (event.changedTouches[0]?.clientY ?? touchStartY);
    touchStartY = null;
    if (Math.abs(delta) < 48) return;
    const el = scroller();
    const max = Math.max(0, el.scrollHeight - el.clientHeight);
    if (delta > 0 && (max <= 4 || el.scrollTop >= max - 4)) goTo(active + 1);
    if (delta < 0 && (max <= 4 || el.scrollTop <= 4)) goTo(active - 1);
  }, { passive:true });

  segments.forEach(segment => segment.addEventListener("click", () => goTo(Number(segment.dataset.target))));
  copies.forEach((_, i) => statusUpdate(i));

  if (!prefersReduced && window.matchMedia("(pointer:fine)").matches) {
    stage.addEventListener("pointermove", event => {
      const nx = event.clientX / innerWidth - .5;
      const ny = event.clientY / innerHeight - .5;
      document.documentElement.style.setProperty("--px", `${nx * 22}px`);
      document.documentElement.style.setProperty("--py", `${ny * 18}px`);
    }, { passive:true });
  }

  counter.innerHTML = `01 <span>/ ${pad(chapters.length)}</span>`;
})();