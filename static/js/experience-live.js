(() => {
  const EDGE_EPS = 6;
  const IDLE_GAP_MS = 280;
  const ARM_MIN_COOLDOWN_MS = 320;
  const CONFIRM_DELTA_MIN = 20;
  const CONFIRM_ON_SHORT_SLIDES = false;
  const curtain = document.getElementById('experience-entry-curtain');
  if (document.documentElement.classList.contains('exp-intro-arrive')) {
    requestAnimationFrame(() => {
      curtain?.classList.add('is-leaving');
      window.setTimeout(() => {
        curtain?.style.setProperty('display', 'none');
        curtain?.style.setProperty('pointer-events', 'none');
        document.documentElement.classList.remove('exp-intro-arrive');
      }, 650);
    });
  }
  const stage = document.getElementById("expStage") || document.querySelector(".exp-stage");
  const dataNode = document.getElementById("experiencia-data");
  if (!stage || !dataNode) { console.error("[Experiencia] Falta escenario o datos JSON"); return; }
  let data;
  try { data = JSON.parse(dataNode.textContent); } catch (error) { console.error("[Experiencia] JSON inválido", error); return; }
  const chapters = Array.isArray(data.chapters) ? data.chapters : [];
  if (!chapters.length) { console.error("[Experiencia] No hay capítulos"); return; }
  const deck = document.getElementById("experience-deck") || stage.parentElement;

  const media = stage.querySelector(".exp-media") || stage.querySelector(".exp-media-layer");
  const copy = stage.querySelector(".exp-copy") || stage.querySelector(".exp-copy-layer");
  media?.classList.add("exp-media");
  copy?.classList.add("exp-copy");
  let scenes = media?.querySelector("#expScenesContainer");
  let copyLayer = copy?.querySelector("#expCopyLayer") || copy;
  if (!media || !copyLayer) { console.error("[Experiencia] Selectores principales no encontrados"); return; }
  if (!scenes) { scenes = document.createElement("div"); scenes.id = "expScenesContainer"; media.prepend(scenes); }
  if (!copyLayer.classList.contains("exp-copy")) copyLayer.className = "exp-copy";

  const fallback = stage.dataset.fallback || "";
  const esc = value => String(value ?? "").replace(/[&<>'"]/g, ch => ({"&":"&amp;","<":"&lt;",">":"&gt;","'":"&#39;","\"":"&quot;"}[ch]));
  const pad = value => String(value).padStart(2, "0");
  scenes.innerHTML = "";
  copyLayer.innerHTML = "";

  chapters.forEach((chapter, index) => {
    const scene = document.createElement("figure");
    scene.className = `exp-scene${index === 0 ? " is-active" : ""}`;
    scene.innerHTML = `<img src="${esc(chapter.image_url || fallback)}" alt="${esc(chapter.image_alt || chapter.title)}" loading="eager" decoding="async" style="object-position:${esc(chapter.object_position || "50% 15%")}">`;
    scenes.appendChild(scene);

    const blockMarkup = [];
    let timelineItems = [];
    let referenceItems = [];
    const flushTimeline = () => {
      if (!timelineItems.length) return;
      blockMarkup.push(`<div class="exp-timeline-list">${timelineItems.join("")}</div>`);
      timelineItems = [];
    };
    const flushReferences = () => {
      if (!referenceItems.length) return;
      blockMarkup.push(`<div class="exp-reference-list">${referenceItems.join("")}</div>`);
      referenceItems = [];
    };
    (chapter.blocks || []).forEach(block => {
      if (block.type === "timeline_item") {
        flushReferences();
        timelineItems.push(`<div class="exp-timeline-item"><span class="exp-timeline-year">${esc(block.year)}</span><div class="exp-timeline-main"><b>${esc(block.title)}</b><p>${esc(block.text)}</p></div></div>`);
        return;
      }
      flushTimeline();
      if (block.type === "reference_apa") {
        referenceItems.push(`<p class="exp-reference">${block.text || ""}</p>`);
        return;
      }
      flushReferences();
      if (block.type === "quote") blockMarkup.push(`<blockquote class="exp-quote"><p>${esc(block.text)}</p>${block.cite ? `<cite>${esc(block.cite)}</cite>` : ""}</blockquote>`);
      else if (block.type === "highlight_grid") blockMarkup.push(`<div class="exp-grid-block">${(block.items || []).map(item => `<div class="exp-grid-card"><span class="exp-grid-label">${esc(item.label)}</span><strong class="exp-grid-value">${esc(item.value)}</strong><p class="exp-grid-detail">${esc(item.detail || "")}</p></div>`).join("")}</div>`);
      else if (block.type === "checklist") blockMarkup.push(`<div class="exp-checklist"><strong>${esc(block.title || block.heading || "")}</strong><ul>${(block.items || []).map(item => `<li>${esc(item)}</li>`).join("")}</ul></div>`);
      else blockMarkup.push(`<p class="exp-body">${esc(block.text)}</p>`);
    });
    flushTimeline();
    flushReferences();
    const blocks = blockMarkup.join("");
    const article = document.createElement("article");
    article.className = `exp-slide-copy${index === 0 ? " is-active" : ""}`;
    article.dataset.index = String(index);
    article.innerHTML = `<div class="exp-copy-scroll" tabindex="0"><div class="exp-copy-inner"><header class="exp-copy-heading"><p class="exp-kicker">${esc(chapter.kicker)}</p><div class="exp-chapter-row"><span>${esc(chapter.chapter_label)}</span><span>${esc(chapter.number || pad(index + 1))}</span></div><h1 class="exp-slide-title">${esc(chapter.title)}</h1></header><div class="exp-copy-content">${blocks}</div></div></div><button class="exp-read-status exp-read-status-next" type="button" hidden></button><button class="exp-read-status exp-read-status-prev" type="button" hidden></button>`;
    copyLayer.appendChild(article);
  });

  const footer = stage.querySelector(".exp-footer") || stage.querySelector(".exp-footer-bar") || stage.querySelector(".exp-controls") || (() => { const el = document.createElement("footer"); el.className="exp-footer"; stage.appendChild(el); return el; })();
  if (!footer.classList.contains("exp-footer")) footer.className = "exp-footer";
  footer.innerHTML = `<div class="exp-counter"><b id="expCurrent">01</b><span>/ ${pad(chapters.length)}</span></div><div class="exp-segments"></div>`;
  const segments = footer.querySelector(".exp-segments");
  chapters.forEach((chapter,index) => { const button=document.createElement("button"); button.type="button"; button.className=`exp-segment${index===0?" is-active":""}`; button.dataset.target=String(index); button.setAttribute("aria-label",`Diapositiva ${chapter.number || pad(index+1)}: ${chapter.title}`); segments.appendChild(button); });
  const current = footer.querySelector("#expCurrent");

  const slides = [...copyLayer.querySelectorAll(".exp-slide-copy")];
  const sceneEls = [...scenes.querySelectorAll(".exp-scene")];
  const segmentEls = [...segments.querySelectorAll(".exp-segment")];
  let active = 0;
  let transitioning = false;
  let transitionTimer = null;
  let edgeState = "idle";
  let armedAtTs = 0;
  let confirmAccum = 0;
  let confirmGestureEligible = false;
  let lastWheelTs = 0;
  let lastKeyTs = 0;
  let targetScrollTop = 0;
  let scrollRaf = null;
  let slideScrollRaf = null;
  let touchStartY = null;
  let programmaticScrollUntil = 0;

  function scroller() { return slides[active]?.querySelector(".exp-copy-scroll"); }
  function setIndicator(button, visible, text, action, direction) {
    if (!button) return;
    button.hidden = !visible;
    button.disabled = !action;
    button.classList.toggle("is-visible", visible);
    button.classList.toggle("is-action", action);
    button.classList.toggle("is-prev", direction === "prev");
    button.innerHTML = action
      ? `<svg class="exp-read-arrow" viewBox="0 0 20 20" aria-hidden="true"><path d="${direction === "prev" ? "m5 12.5 5-5 5 5" : "m5 7.5 5 5 5-5"}"/></svg><span>${text}</span>`
      : text;
    button.setAttribute("aria-label", text);
  }
  function updateIndicators(index, canScroll, atBottom) {
    const slide = slides[index];
    const next = slide?.querySelector(".exp-read-status-next");
    const prev = slide?.querySelector(".exp-read-status-prev");
    const isActive = index === active;
    const isLast = index === chapters.length - 1;
    const isFirst = index === 0;
    const armedNext = isActive && edgeState === "armed-next" && !isLast;
    const armedPrev = isActive && edgeState === "armed-prev" && !isFirst;

    if (armedNext) {
      setIndicator(next, true, "Haz nuevamente scroll para continuar", true, "next");
    } else if (isActive && isLast && canScroll && atBottom) {
      setIndicator(next, true, "Fin de la historia", false, "next");
    } else if (isActive && !canScroll && !isLast && !CONFIRM_ON_SHORT_SLIDES) {
      setIndicator(next, true, "Haz scroll para continuar", true, "next");
    } else {
      setIndicator(next, isActive && canScroll && !atBottom, "Sigue leyendo ↓", false, "next");
    }

    setIndicator(prev, armedPrev, "Haz nuevamente scroll para volver", armedPrev, "prev");
  }
  function updateStatus(index) {
    const slide = slides[index];
    const el = slide?.querySelector(".exp-copy-scroll");
    if (!el) return;
    const maxScroll = Math.max(0, el.scrollHeight - el.clientHeight);
    const canScroll = maxScroll > 4;
    const atBottom = canScroll && el.scrollTop >= maxScroll - EDGE_EPS;
    slide.classList.toggle("has-overflow", canScroll);
    updateIndicators(index, canScroll, atBottom);
    if (index === active) {
      stage.querySelector(".exp-copy-col")?.classList.toggle("read-end", atBottom || edgeState === "armed-next" || !canScroll);
    }
  }
  function clearEdgeState() {
    edgeState = "idle";
    armedAtTs = 0;
    confirmAccum = 0;
    confirmGestureEligible = false;
    updateStatus(active);
  }
  function armEdge(direction, now) {
    const nextState = direction > 0 ? "armed-next" : "armed-prev";
    if (edgeState === nextState) return;
    edgeState = nextState;
    armedAtTs = now;
    confirmAccum = 0;
    confirmGestureEligible = false;
    updateStatus(active);
  }
  function confirmEdge(direction, magnitude, now, isNewGesture) {
    const isLast = active === chapters.length - 1;
    const isFirst = active === 0;
    if ((direction > 0 && isLast) || (direction < 0 && isFirst)) {
      clearEdgeState();
      return;
    }
    const expectedState = direction > 0 ? "armed-next" : "armed-prev";
    if (!scroller()) return;

    if (edgeState !== expectedState) {
      if (!CONFIRM_ON_SHORT_SLIDES && !scrollerCanScroll()) {
        if (isNewGesture) goToSlide(active + direction);
        return;
      }
      armEdge(direction, now);
      return;
    }

    if (isNewGesture) {
      confirmAccum = 0;
      confirmGestureEligible = now - armedAtTs >= ARM_MIN_COOLDOWN_MS;
    }
    if (!isNewGesture && !confirmGestureEligible) return;
    if (!confirmGestureEligible || now - armedAtTs < ARM_MIN_COOLDOWN_MS) return;
    confirmAccum += magnitude;
    if (confirmAccum >= CONFIRM_DELTA_MIN) goToSlide(active + direction);
  }
  function scrollerCanScroll() {
    const el = scroller();
    return Boolean(el && Math.max(0, el.scrollHeight - el.clientHeight) > 4);
  }
  function moveTextBy(delta) {
    const el = scroller();
    if (!el) return;
    const maxScroll = Math.max(0, el.scrollHeight - el.clientHeight);
    const base = delta > 0 ? Math.max(el.scrollTop, targetScrollTop) : Math.min(el.scrollTop, targetScrollTop);
    targetScrollTop = Math.min(maxScroll, Math.max(0, base + delta));
    if (!scrollRaf) scrollRaf = requestAnimationFrame(function scrollText() {
      const difference = targetScrollTop - el.scrollTop;
      el.scrollTop += difference * .28;
      if (Math.abs(difference) > .5) scrollRaf = requestAnimationFrame(scrollText);
      else { el.scrollTop = targetScrollTop; scrollRaf = null; }
    });
    updateStatus(active);
  }
  function goToSlide(index, options = {}) {
    const force = Boolean(options.force);
    const nextIndex = Math.max(0, Math.min(chapters.length - 1, Number(index)));
    if (!force && transitioning) return;
    if (nextIndex === active && !force) return;
    if (transitionTimer) clearTimeout(transitionTimer);
    transitioning = true;
    const direction = nextIndex > active ? 1 : -1;
    active = nextIndex;
    stage.dataset.layout = active % 2 === 0 ? "media-left" : "media-right";
    slides.forEach((slide,i) => slide.classList.toggle("is-active",i===active));
    sceneEls.forEach((scene,i) => scene.classList.toggle("is-active",i===active));
    segmentEls.forEach((segment,i) => segment.classList.toggle("is-active",i===active));
    const el = scroller();
    if (scrollRaf) cancelAnimationFrame(scrollRaf);
    if (slideScrollRaf) cancelAnimationFrame(slideScrollRaf);
    scrollRaf = null;
    slideScrollRaf = null;
    edgeState = "idle";
    confirmAccum = 0;
    armedAtTs = 0;
    confirmGestureEligible = false;
    if (el) {
      slideScrollRaf = requestAnimationFrame(() => {
        slideScrollRaf = requestAnimationFrame(() => {
          slideScrollRaf = null;
          const max = Math.max(0, el.scrollHeight - el.clientHeight);
        targetScrollTop = direction < 0 && max > 6 ? max : 0;
        el.scrollTop = targetScrollTop;
          programmaticScrollUntil = performance.now() + 120;
          updateStatus(active);
        });
      });
    }
    if (current) current.textContent = pad(active + 1);
    const caption = stage.querySelector(".exp-media-caption span");
    if (caption) {
      const chapter = chapters[active];
      const kicker = chapter.kicker || "";
      caption.textContent = kicker ? `${chapter.number || pad(active + 1)} · ${kicker}` : "Fotógrafa";
    }
    console.info("[Experiencia] goToSlide ->", active, { maxScroll: el ? Math.max(0, el.scrollHeight - el.clientHeight) : 0, force });
    transitionTimer = setTimeout(() => { transitioning = false; transitionTimer = null; }, 880);
  }
  const goTo = index => goToSlide(index);

  slides.forEach((slide,index) => {
    const scrollerElement = slide.querySelector(".exp-copy-scroll");
    scrollerElement?.addEventListener("scroll", () => {
      if (!scrollRaf) targetScrollTop = scrollerElement.scrollTop;
      if (index === active && performance.now() >= programmaticScrollUntil) {
        const maxScroll = Math.max(0, scrollerElement.scrollHeight - scrollerElement.clientHeight);
        const canScroll = maxScroll > 4;
        const atBottom = canScroll && scrollerElement.scrollTop >= maxScroll - EDGE_EPS;
        const atTop = scrollerElement.scrollTop <= EDGE_EPS;
        if (edgeState === "armed-next" && !atBottom) clearEdgeState();
        else if (edgeState === "armed-prev" && !atTop) clearEdgeState();
        else if (canScroll && atBottom && index < chapters.length - 1 && edgeState === "idle") armEdge(1, performance.now());
      }
      updateStatus(index);
    }, { passive:true });
    updateStatus(index);
  });

  window.addEventListener("wheel", event => {
    const now = performance.now();
    const isNewGesture = now - lastWheelTs >= IDLE_GAP_MS;
    lastWheelTs = now;
    if (transitioning) { event.preventDefault(); return; }
    const dy = event.deltaMode === 1 ? event.deltaY * 16 : event.deltaMode === 2 ? event.deltaY * innerHeight : event.deltaY;
    if (Math.abs(dy) < 1) return;
    const el = scroller();
    if (!el) return;
    const maxScroll = Math.max(0, el.scrollHeight - el.clientHeight);
    const canScroll = maxScroll > 4;
    const atTop = !canScroll || el.scrollTop <= EDGE_EPS;
    const atBottom = !canScroll || el.scrollTop >= maxScroll - EDGE_EPS;
    const down = dy > 0;

    event.preventDefault();
    if (down) {
      if (edgeState === "armed-prev") clearEdgeState();
      if (canScroll && !atBottom) {
        if (edgeState === "armed-next" && targetScrollTop < maxScroll - EDGE_EPS) clearEdgeState();
        moveTextBy(dy);
        if (targetScrollTop >= maxScroll && active < chapters.length - 1) armEdge(1, now);
        else if (targetScrollTop >= maxScroll && active === chapters.length - 1) updateStatus(active);
        return;
      }
      if (active === chapters.length - 1) {
        clearEdgeState();
        updateStatus(active);
        return;
      }
      confirmEdge(1, Math.abs(dy), now, isNewGesture);
      return;
    }

    if (edgeState === "armed-next") clearEdgeState();
    if (canScroll && !atTop) {
      if (edgeState === "armed-prev" && targetScrollTop > EDGE_EPS) clearEdgeState();
      moveTextBy(dy);
      if (targetScrollTop <= EDGE_EPS && active > 0) armEdge(-1, now);
      return;
    }
    if (active === 0) { clearEdgeState(); return; }
    confirmEdge(-1, Math.abs(dy), now, isNewGesture);
  },{passive:false});

  window.addEventListener("keydown", event => {
    const down = event.key === "ArrowDown" || event.key === "PageDown" || (event.key === " " && !event.shiftKey);
    const up = event.key === "ArrowUp" || event.key === "PageUp" || (event.key === " " && event.shiftKey);
    if (!down&&!up&&event.key!=="Home"&&event.key!=="End") return;
    event.preventDefault();
    if (event.key === "Home") return goTo(0);
    if (event.key === "End") return goTo(chapters.length-1);
    const now = performance.now();
    const isNewGesture = now - lastKeyTs >= IDLE_GAP_MS;
    lastKeyTs = now;
    if (event.repeat || transitioning) return;
    const el = scroller();
    if (!el) return;
    const maxScroll = Math.max(0, el.scrollHeight - el.clientHeight);
    const canScroll = maxScroll > 4;
    const delta = down ? innerHeight * .24 : -innerHeight * .24;
    if (down) {
      if (edgeState === "armed-prev") clearEdgeState();
      if (canScroll && el.scrollTop < maxScroll - EDGE_EPS) {
        targetScrollTop = Math.min(maxScroll, el.scrollTop + delta);
        el.scrollTop = targetScrollTop;
        if (targetScrollTop >= maxScroll && active < chapters.length - 1) armEdge(1, now);
        updateStatus(active);
      } else if (active < chapters.length - 1) confirmEdge(1, Math.abs(delta), now, isNewGesture);
      return;
    }
    if (edgeState === "armed-next") clearEdgeState();
    if (canScroll && el.scrollTop > EDGE_EPS) {
      targetScrollTop = Math.max(0, el.scrollTop + delta);
      el.scrollTop = targetScrollTop;
      if (targetScrollTop <= EDGE_EPS && active > 0) armEdge(-1, now);
      updateStatus(active);
    } else if (active > 0) confirmEdge(-1, Math.abs(delta), now, isNewGesture);
  });
  deck.addEventListener("touchstart", event => {
    touchStartY = event.touches[0]?.clientY ?? null;
  }, { passive:true });
  deck.addEventListener("touchend", event => {
    if (touchStartY === null) return;
    const delta = touchStartY - (event.changedTouches[0]?.clientY ?? touchStartY);
    touchStartY = null;
    if (Math.abs(delta) < 48) return;
    const el = scroller();
    if (!el || transitioning) return;
    const now = performance.now();
    const maxScroll = Math.max(0, el.scrollHeight - el.clientHeight);
    const canScroll = maxScroll > 4;
    const atBottom = !canScroll || el.scrollTop >= maxScroll - EDGE_EPS;
    const atTop = !canScroll || el.scrollTop <= EDGE_EPS;
    targetScrollTop = el.scrollTop;
    if (delta > 0) {
      if (edgeState === "armed-prev") clearEdgeState();
      if (atBottom && active < chapters.length - 1) confirmEdge(1, Math.abs(delta), now, true);
      else if (!canScroll && active < chapters.length - 1) confirmEdge(1, Math.abs(delta), now, true);
    } else {
      if (edgeState === "armed-next") clearEdgeState();
      if (atTop && active > 0) confirmEdge(-1, Math.abs(delta), now, true);
    }
  }, { passive:true });
  slides.forEach((slide, index) => {
    slide.querySelector(".exp-read-status-next")?.addEventListener("click", () => {
      if (index === active && active < chapters.length - 1) goToSlide(active + 1, { force:true });
    });
    slide.querySelector(".exp-read-status-prev")?.addEventListener("click", () => {
      if (index === active && active > 0) goToSlide(active - 1, { force:true });
    });
  });
  segmentEls.forEach(segment => {
    segment.addEventListener("click", () => goToSlide(Number(segment.dataset.target), { force:true }));
  });

  const canvas = document.getElementById("snow-canvas");
  if (canvas) {
    const ctx = canvas.getContext("2d");
    const prefersReducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
    let flakes = [];
    const resize = () => {
      const ratio = Math.min(devicePixelRatio || 1, 2);
      canvas.width = innerWidth * ratio;
      canvas.height = innerHeight * ratio;
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
      const count = Math.min(320, Math.max(160, Math.round(innerWidth * innerHeight / 5500)));
      flakes = Array.from({ length: count }, () => ({
        x: Math.random() * innerWidth,
        y: Math.random() * innerHeight,
        r: 1.8 + Math.random() * 3.8,
        v: .24 + Math.random() * .46,
        o: .24 + Math.random() * .34
      }));
    };
    const draw = () => {
      ctx.clearRect(0, 0, innerWidth, innerHeight);
      flakes.forEach(flake => {
        ctx.strokeStyle = `rgba(242,237,225,${flake.o})`;
        ctx.beginPath();
        ctx.moveTo(flake.x - flake.r, flake.y);
        ctx.lineTo(flake.x + flake.r, flake.y);
        ctx.moveTo(flake.x, flake.y - flake.r);
        ctx.lineTo(flake.x, flake.y + flake.r);
        ctx.stroke();
        flake.y += flake.v;
        if (flake.y > innerHeight) flake.y = -10;
      });
      if (!prefersReducedMotion) requestAnimationFrame(draw);
    };
    resize();
    addEventListener("resize", resize);
    draw();
  }
  console.info("[Experiencia] Ready:", chapters.length, "chapters");
})();