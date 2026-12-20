(() => {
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

    const blocks = (chapter.blocks || []).map(block => {
      if (block.type === "quote") return `<blockquote class="exp-quote"><p>${esc(block.text)}</p>${block.cite ? `<cite>${esc(block.cite)}</cite>` : ""}</blockquote>`;
      if (block.type === "highlight_grid") return `<div class="exp-grid-block">${(block.items || []).map(item => `<div class="exp-grid-card"><strong>${esc(item.value)}</strong><b>${esc(item.label)}</b><p>${esc(item.detail || "")}</p></div>`).join("")}</div>`;
      if (block.type === "timeline_item") return `<div class="exp-timeline-item"><span class="exp-timeline-year">${esc(block.year)}</span><div class="exp-timeline-main"><b>${esc(block.title)}</b><p>${esc(block.text)}</p></div></div>`;
      if (block.type === "checklist") return `<div class="exp-checklist"><strong>${esc(block.title || block.heading || "")}</strong><ul>${(block.items || []).map(item => `<li>${esc(item)}</li>`).join("")}</ul></div>`;
      if (block.type === "reference_apa") return `<p class="exp-reference">${block.text || ""}</p>`;
      return `<p class="exp-body">${esc(block.text)}</p>`;
    }).join("");
    const article = document.createElement("article");
    article.className = `exp-slide-copy${index === 0 ? " is-active" : ""}`;
    article.dataset.index = String(index);
    article.innerHTML = `<div class="exp-copy-scroll" tabindex="0"><div class="exp-copy-inner"><div class="exp-copy-content"><p class="exp-kicker">${esc(chapter.kicker)}</p><div class="exp-chapter-row"><span>${esc(chapter.chapter_label)}</span><span>${esc(chapter.number || pad(index + 1))}</span></div><h1 class="exp-slide-title">${esc(chapter.title)}</h1>${blocks}</div></div></div><div class="exp-read-status">Sigue leyendo ↓</div>`;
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
  let edgeAmount = 0;
  let edgeDirection = 0;
  let edgeTimer;
  let wheelReset;
  let edgeLockUntil = 0;
  let targetScrollTop = 0;
  let scrollRaf = null;
  let touchStartY = null;

  function scroller() { return slides[active]?.querySelector(".exp-copy-scroll"); }
  function updateStatus(index) {
    const slide = slides[index];
    const el = slide?.querySelector(".exp-copy-scroll");
    const status = slide?.querySelector(".exp-read-status");
    if (!el || !status) return;
    const max = Math.max(0, el.scrollHeight - el.clientHeight);
    const atBottom = el.scrollTop >= max - 4;
    status.textContent = max > 4 ? (atBottom ? (index === chapters.length - 1 ? "Fin de la presentación" : "Desliza otra vez para continuar →") : "Sigue leyendo ↓") : "";
    stage.querySelector(".exp-copy-col")?.classList.toggle("read-end", atBottom || max <= 4);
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
    scrollRaf = null;
    edgeAmount = 0;
    edgeLockUntil = 0;
    if (el) {
      requestAnimationFrame(() => requestAnimationFrame(() => {
        const max = Math.max(0, el.scrollHeight - el.clientHeight);
        targetScrollTop = direction < 0 && max > 6 ? max : 0;
        el.scrollTop = targetScrollTop;
      }));
    }
    if (current) current.textContent = pad(active + 1);
    const caption = stage.querySelector(".exp-media-caption span");
    if (caption) {
      const chapter = chapters[active];
      const kicker = chapter.kicker || "";
      caption.textContent = kicker ? `${chapter.number || pad(active + 1)} · ${kicker}` : "Fotógrafa";
    }
    edgeAmount = 0;
    edgeLockUntil = 0;
    console.info("[Experiencia] goToSlide ->", active, { maxScroll: el ? Math.max(0, el.scrollHeight - el.clientHeight) : 0, force });
    transitionTimer = setTimeout(() => { transitioning = false; transitionTimer = null; }, 880);
  }
  const goTo = index => goToSlide(index);

  slides.forEach((slide,index) => {
    const scrollerElement = slide.querySelector(".exp-copy-scroll");
    scrollerElement?.addEventListener("scroll", () => {
      if (!scrollRaf) targetScrollTop = scrollerElement.scrollTop;
      updateStatus(index);
    }, { passive:true });
    updateStatus(index);
  });

  window.addEventListener("wheel", event => {
    if (transitioning) { event.preventDefault(); return; }
    const dy = event.deltaMode === 1 ? event.deltaY * 16 : event.deltaMode === 2 ? event.deltaY * innerHeight : event.deltaY;
    if (Math.abs(dy) < 1) return;
    const el = scroller();
    const max = Math.max(0, el.scrollHeight - el.clientHeight);
    const target = typeof targetScrollTop === "number" ? targetScrollTop : el.scrollTop;
    const atTop = el.scrollTop <= 6 && target <= 6;
    const atBottom = max <= 2 || (el.scrollTop >= max - 6 && target >= max - 6);
    const down = dy > 0;

    if (max > 6 && ((down && !atBottom) || (!down && !atTop))) {
      targetScrollTop = Math.min(max, Math.max(0, target + dy));
      if (!scrollRaf) scrollRaf = requestAnimationFrame(function lerp() {
        const diff = targetScrollTop - el.scrollTop;
        el.scrollTop += diff * .28;
        if (Math.abs(diff) > .5) scrollRaf = requestAnimationFrame(lerp);
        else { el.scrollTop = targetScrollTop; scrollRaf = null; }
      });
      edgeAmount = 0;
      updateStatus(active);
      event.preventDefault();
      return;
    }

    event.preventDefault();
    const dir = down ? 1 : -1;
    if (max <= 2 && Math.abs(dy) >= 30) { goToSlide(active + dir); return; }
    if ((dir > 0 && active === chapters.length-1)||(dir < 0 && active===0)) return;
    if (performance.now() < edgeLockUntil) return;
    if (edgeDirection !== dir) { edgeDirection = dir; edgeAmount = 0; }
    edgeAmount += Math.abs(dy);
    clearTimeout(edgeTimer); clearTimeout(wheelReset);
    wheelReset = setTimeout(() => { edgeAmount = 0; }, 450);
    if (edgeAmount >= 45) {
      edgeLockUntil = performance.now() + 260;
      goToSlide(active + dir);
      edgeAmount = 0;
    }
  },{passive:false});

  window.addEventListener("keydown", event => {
    const down = event.key === "ArrowDown" || event.key === "PageDown" || (event.key === " " && !event.shiftKey);
    const up = event.key === "ArrowUp" || event.key === "PageUp" || (event.key === " " && event.shiftKey);
    if (!down&&!up&&event.key!=="Home"&&event.key!=="End") return;
    event.preventDefault();
    if (event.key === "Home") return goTo(0);
    if (event.key === "End") return goTo(chapters.length-1);
    const el=scroller(); const max=Math.max(0,el.scrollHeight-el.clientHeight);
    if(down){if(max>4&&el.scrollTop<max-2){el.scrollTop=Math.min(max,el.scrollTop+innerHeight*.24);updateStatus(active)}else goTo(active+1)}
    if(up){if(max>4&&el.scrollTop>2){el.scrollTop=Math.max(0,el.scrollTop-innerHeight*.24);updateStatus(active)}else goTo(active-1)}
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
    const max = Math.max(0, el.scrollHeight - el.clientHeight);
    if (delta > 0 && (max <= 4 || el.scrollTop >= max - 4)) goToSlide(active + 1);
    if (delta < 0 && (max <= 4 || el.scrollTop <= 4)) goToSlide(active - 1);
  }, { passive:true });
  segmentEls.forEach(segment => {
    segment.addEventListener("click", () => goToSlide(Number(segment.dataset.target), { force:true }));
  });

  const canvas = document.getElementById("snow-canvas");
  if (canvas) { const ctx=canvas.getContext("2d"); let flakes=[]; const resize=()=>{canvas.width=innerWidth*Math.min(devicePixelRatio||1,2);canvas.height=innerHeight*Math.min(devicePixelRatio||1,2);ctx.setTransform(Math.min(devicePixelRatio||1,2),0,0,Math.min(devicePixelRatio||1,2),0,0);flakes=Array.from({length:32},()=>({x:Math.random()*innerWidth,y:Math.random()*innerHeight,r:3+Math.random()*8,v:.12+Math.random()*.28,o:.08+Math.random()*.16}))}; const draw=()=>{ctx.clearRect(0,0,innerWidth,innerHeight);flakes.forEach(p=>{ctx.strokeStyle=`rgba(242,237,225,${p.o})`;ctx.beginPath();ctx.moveTo(p.x-p.r,p.y);ctx.lineTo(p.x+p.r,p.y);ctx.moveTo(p.x,p.y-p.r);ctx.lineTo(p.x,p.y+p.r);ctx.stroke();p.y+=p.v;if(p.y>innerHeight)p.y=-10});requestAnimationFrame(draw)}; resize(); addEventListener("resize",resize); draw(); }
  console.info("[Experiencia] Ready:", chapters.length, "chapters");
})();