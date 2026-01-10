(() => {
  const $ = (id) => document.getElementById(id);

  // Header UI
  const pdfInput = $("pdfInput");
  const prevBtn = $("prevBtn");
  const nextBtn = $("nextBtn");
  const pageInfo = $("pageInfo");

  const toggleText = $("toggleText");
  const toggleImg = $("toggleImg");

  const addText = $("addText");
  const addImg = $("addImg");
  const imgInput = $("imgInput");

  const addPage = $("addPage");
  const addAdPage = $("addAdPage");
  const dupPage = $("dupPage");
  const delPage = $("delPage");
  const downloadBtn = $("downloadBtn");

  // Stage
  const pageImg = $("pageImg");
  const layer = $("layer");
  const stage = $("stage");

  const toast = $("toast");

  // Sidebar
  const selType = $("selType");
  const xIn = $("x"), yIn = $("y"), wIn = $("w"), hIn = $("h");

  const richText = $("richText");
  const rtBold = $("rtBold");
  const rtItalic = $("rtItalic");
  const rtUnderline = $("rtUnderline");
  const rtColor = $("rtColor");
  const rtSize = $("rtSize");
  const rtFont = $("rtFont");

  const align = $("align");
  const lineHeight = $("lineHeight");
  const bg = $("bg");
  const border = $("border");
  const redact = $("redact");
  const useBg = $("useBg");
  const applyTextBtn = $("applyTextBtn");
  const applyImgBtn = $("applyImgBtn");
  const fontInput = $("fontInput");

  // State
  let docId = null;
  let pageCount = 0;
  let pageNum = 1;
  let zoom = 1.6;

  let showText = false;
  let showImages = false;

  let pageW = 0, pageH = 0;

  let selection = null; // {kind, bbox, html, imageFile}

  function showToast(msg, kind="ok") {
    toast.textContent = msg;
    toast.className = `toast show ${kind}`;
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => toast.className = "toast", 3600);
  }

  function enable(on) {
    [prevBtn,nextBtn,toggleText,toggleImg,addText,addImg,addPage,addAdPage,dupPage,delPage,downloadBtn,fontInput].forEach(b => b.disabled = !on);
    updateNav();
  }

  function updateNav() {
    prevBtn.disabled = !docId || pageNum <= 1;
    nextBtn.disabled = !docId || pageNum >= pageCount;
    delPage.disabled = !docId || pageCount <= 1;
    pageInfo.textContent = docId ? `Página ${pageNum} / ${pageCount}` : "Sin PDF";
  }

  function clearLayer() { layer.innerHTML = ""; }

  function setSidebarEnabled(on, label) {
    selType.textContent = label || "Nada";
    [xIn,yIn,wIn,hIn,align,lineHeight,bg,border,redact,useBg,applyTextBtn,applyImgBtn,rtBold,rtItalic,rtUnderline,rtColor,rtSize,rtFont].forEach(el => el.disabled = !on);
    richText.setAttribute("contenteditable", on ? "true" : "false");
    if (!on) {
      xIn.value = yIn.value = wIn.value = hIn.value = "";
      richText.innerHTML = "";
      applyTextBtn.disabled = true;
      applyImgBtn.disabled = true;
    }
  }

  function bboxToXYWH(bb) {
    const [x0,y0,x1,y1] = bb;
    return { x:x0, y:y0, w:(x1-x0), h:(y1-y0) };
  }
  function xywhToBbox(x,y,w,h) { return [x, y, x+w, y+h]; }

  function clamp(v,a,b) { return Math.max(a, Math.min(b, v)); }

  function pdfToPx(v) { return v * zoom; }
  function pxToPdf(v) { return v / zoom; }

  // ---------- Rich editing (supports multiple styles in one phrase) ----------
  function exec(cmd) {
    richText.focus();
    document.execCommand(cmd, false, null);
  }

  function mergeAdjacentSpans(root) {
    const spans = root.querySelectorAll("span");
    for (const sp of spans) {
      const next = sp.nextSibling;
      if (next && next.nodeType === Node.ELEMENT_NODE && next.tagName === "SPAN") {
        if (sp.getAttribute("style") === next.getAttribute("style")) {
          while (next.firstChild) sp.appendChild(next.firstChild);
          next.remove();
        }
      }
    }
  }

  function wrapSelectionWithSpan(styleObj) {
    richText.focus();
    const sel = window.getSelection();
    if (!sel || sel.rangeCount === 0) return false;
    const range = sel.getRangeAt(0);

    if (!richText.contains(range.commonAncestorContainer)) return false;
    if (range.collapsed) {
      showToast("Selecciona un fragmento del texto para aplicar estilo.", "ok");
      return false;
    }

    const span = document.createElement("span");
    span.style.cssText = Object.entries(styleObj).map(([k,v]) => `${k}:${v}`).join(";");

    const frag = range.extractContents();  // keeps nested tags
    span.appendChild(frag);
    range.insertNode(span);

    sel.removeAllRanges();
    const r2 = document.createRange();
    r2.selectNodeContents(span);
    r2.collapse(false);
    sel.addRange(r2);

    mergeAdjacentSpans(richText);
    return true;
  }

  rtBold.addEventListener("click", () => exec("bold"));
  rtItalic.addEventListener("click", () => exec("italic"));
  rtUnderline.addEventListener("click", () => exec("underline"));

  rtColor.addEventListener("input", () => wrapSelectionWithSpan({ color: rtColor.value }));

  rtSize.addEventListener("change", () => {
    const px = clamp(parseFloat(rtSize.value || "14"), 6, 200);
    wrapSelectionWithSpan({ "font-size": `${px}px` });
  });

  rtFont.addEventListener("change", () => {
    const v = rtFont.value;
    if (v === "__custom__") {
      fontInput.click();
      rtFont.value = "Helvetica";
      return;
    }
    if (v.startsWith("custom::")) {
      const parts = v.split("::");
      const fam = parts[1] || "CustomFont";
      wrapSelectionWithSpan({ "font-family": fam });
      return;
    }
    wrapSelectionWithSpan({ "font-family": v });
  });

  function safeName(s) {
    return String(s).replace(/[^a-z0-9]+/gi, "_");
  }

  fontInput.addEventListener("change", async () => {
    const f = fontInput.files?.[0];
    if (!f) return;
    if (!docId) {
      showToast("Carga un PDF primero para asociar la fuente.", "error");
      fontInput.value = "";
      return;
    }
    try {
      const fd = new FormData();
      fd.append("file", f);
      showToast("Subiendo fuente…", "ok");
      const r = await fetch(`/api/doc/${docId}/fonts/upload`, { method:"POST", body: fd });
      if (!r.ok) throw new Error(await r.text());
      const j = await r.json();
      const file = j.fontPath;
      const family = "Custom_" + safeName(file).slice(0, 40);

      const opt = document.createElement("option");
      opt.value = `custom::${family}::${file}`;
      opt.textContent = `Custom: ${file}`;
      const customPicker = [...rtFont.options].find(o => o.value === "__custom__");
      rtFont.insertBefore(opt, customPicker);

      showToast("Fuente añadida al selector ✅", "ok");
    } catch (err) {
      console.error(err);
      showToast(String(err?.message || err), "error");
      alert(String(err?.message || err));
    } finally {
      fontInput.value = "";
    }
  });

  // ---------- Page render ----------
  async function renderPage() {
    if (!docId) return;
    clearSelection();
    clearLayer();

    const imgRes = await fetch(`/api/doc/${docId}/page/${pageNum}/render?zoom=${encodeURIComponent(zoom)}`);
    if (!imgRes.ok) throw new Error("No se pudo renderizar la página");
    const blob = await imgRes.blob();
    const url = URL.createObjectURL(blob);

    pageImg.onload = () => {
      layer.style.width = pageImg.width + "px";
      layer.style.height = pageImg.height + "px";
      stage.style.width = pageImg.width + "px";
      stage.style.height = pageImg.height + "px";
      URL.revokeObjectURL(url);
    };
    pageImg.src = url;

    await refreshBoxes();
    updateNav();
  }

  async function refreshBoxes() {
    if (!docId) return;
    const res = await fetch(`/api/doc/${docId}/page/${pageNum}/boxes`);
    if (!res.ok) throw new Error("No se pudieron leer cajas");
    const j = await res.json();
    pageW = j.pageSize.w;
    pageH = j.pageSize.h;

    clearLayer();

    if (showText) for (const b of j.text) addBox("text", b.bbox, { text: b.text });
    if (showImages) for (const b of j.images) addBox("image", b.bbox, {});

    if (selection) drawSelectionBox();
  }

  function addHandles(boxEl) {
    for (const pos of ["nw","ne","sw","se"]) {
      const h = document.createElement("div");
      h.className = `handle ${pos}`;
      h.dataset.handle = pos;
      boxEl.appendChild(h);
    }
  }

  function addBox(kind, bboxPdf, meta) {
    const el = document.createElement("div");
    el.className = `box ${kind === "image" ? "img" : ""}`;
    const {x,y,w,h} = bboxToXYWH(bboxPdf);

    el.style.left = pdfToPx(x) + "px";
    el.style.top = pdfToPx(y) + "px";
    el.style.width = pdfToPx(w) + "px";
    el.style.height = pdfToPx(h) + "px";

    el.addEventListener("pointerdown", (ev) => {
      ev.stopPropagation();
      select(kind, bboxPdf, meta);
    });

    layer.appendChild(el);
  }

  function clearSelection() {
    selection = null;
    const old = layer.querySelector(".box.selection");
    if (old) old.remove();
    setSidebarEnabled(false, "Nada");
  }

  function escapeHtml(s) {
    return String(s)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#039;");
  }

  function select(kind, bboxPdf, meta) {
    selection = {
      kind: kind === "text" ? "text" : "image",
      bbox: bboxPdf.slice(),
      html: kind === "text" ? escapeHtml(meta?.text || "") : "",
      imageFile: null,
    };
    drawSelectionBox();

    const {x,y,w,h} = bboxToXYWH(selection.bbox);
    xIn.value = Math.round(x);
    yIn.value = Math.round(y);
    wIn.value = Math.round(w);
    hIn.value = Math.round(h);

    if (selection.kind === "text") {
      setSidebarEnabled(true, "Texto detectado");
      richText.innerHTML = selection.html;
      applyTextBtn.disabled = false;
      applyImgBtn.disabled = true;
      redact.value = "true";
      useBg.value = "true";
    } else {
      setSidebarEnabled(true, "Imagen detectada");
      richText.innerHTML = "";
      applyTextBtn.disabled = true;
      applyImgBtn.disabled = false;
      redact.value = "true";
      useBg.value = "false";
    }
  }

  function drawSelectionBox() {
    const old = layer.querySelector(".box.selection");
    if (old) old.remove();
    if (!selection) return;

    const el = document.createElement("div");
    el.className = "box selection sel";
    const {x,y,w,h} = bboxToXYWH(selection.bbox);
    el.style.left = pdfToPx(x) + "px";
    el.style.top = pdfToPx(y) + "px";
    el.style.width = pdfToPx(w) + "px";
    el.style.height = pdfToPx(h) + "px";
    el.style.pointerEvents = "auto";
    addHandles(el);

    el.addEventListener("pointerdown", (ev) => {
      ev.stopPropagation();
      startDragResize(ev, el);
    });

    layer.appendChild(el);
  }

  function startDragResize(ev, el) {
    if (!selection) return;
    const handleEl = ev.target?.classList?.contains("handle") ? ev.target : null;
    const handle = handleEl ? handleEl.dataset.handle : null;

    const startX = ev.clientX;
    const startY = ev.clientY;

    const {x,y,w,h} = bboxToXYWH(selection.bbox);
    const start = { x, y, w, h };

    el.setPointerCapture(ev.pointerId);

    const onMove = (e) => {
      const dx = pxToPdf(e.clientX - startX);
      const dy = pxToPdf(e.clientY - startY);

      let nx = start.x, ny = start.y, nw = start.w, nh = start.h;
      const minW = 8, minH = 8;

      if (!handle) {
        nx = clamp(start.x + dx, 0, pageW - start.w);
        ny = clamp(start.y + dy, 0, pageH - start.h);
      } else {
        if (handle.includes("e")) nw = clamp(start.w + dx, minW, pageW - start.x);
        if (handle.includes("s")) nh = clamp(start.h + dy, minH, pageH - start.y);

        if (handle.includes("w")) {
          const newW = clamp(start.w - dx, minW, start.x + start.w);
          nx = clamp(start.x + dx, 0, start.x + start.w - minW);
          nw = newW;
        }
        if (handle.includes("n")) {
          const newH = clamp(start.h - dy, minH, start.y + start.h);
          ny = clamp(start.y + dy, 0, start.y + start.h - minH);
          nh = newH;
        }
      }

      selection.bbox = xywhToBbox(nx, ny, nw, nh);

      xIn.value = Math.round(nx);
      yIn.value = Math.round(ny);
      wIn.value = Math.round(nw);
      hIn.value = Math.round(nh);

      el.style.left = pdfToPx(nx) + "px";
      el.style.top = pdfToPx(ny) + "px";
      el.style.width = pdfToPx(nw) + "px";
      el.style.height = pdfToPx(nh) + "px";
    };

    const onUp = () => {
      el.removeEventListener("pointermove", onMove);
      el.removeEventListener("pointerup", onUp);
      el.removeEventListener("pointercancel", onUp);
    };

    el.addEventListener("pointermove", onMove);
    el.addEventListener("pointerup", onUp);
    el.addEventListener("pointercancel", onUp);
  }

  function syncFromInputs() {
    if (!selection) return;
    const x = clamp(parseFloat(xIn.value || "0"), 0, pageW);
    const y = clamp(parseFloat(yIn.value || "0"), 0, pageH);
    const w = clamp(parseFloat(wIn.value || "1"), 8, pageW);
    const h = clamp(parseFloat(hIn.value || "1"), 8, pageH);
    selection.bbox = xywhToBbox(x, y, w, h);
    drawSelectionBox();
  }
  [xIn,yIn,wIn,hIn].forEach(el => el.addEventListener("input", syncFromInputs));

  // ---------- Actions ----------
  pdfInput.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const fd = new FormData();
      fd.append("file", file);
      showToast("Subiendo PDF…", "ok");
      const res = await fetch("/api/upload", { method:"POST", body: fd });
      if (!res.ok) throw new Error(await res.text());
      const j = await res.json();
      docId = j.docId;
      pageCount = j.pageCount;
      pageNum = 1;

      // remove any custom options
      [...rtFont.options].forEach(o => { if (o.value.startsWith("custom::")) o.remove(); });

      enable(true);
      showToast("PDF cargado ✅", "ok");
      await renderPage();
    } catch (err) {
      console.error(err);
      showToast(String(err?.message || err), "error");
      alert(String(err?.message || err));
    }
  });

  prevBtn.addEventListener("click", async () => { if (docId && pageNum > 1) { pageNum--; await renderPage(); } });
  nextBtn.addEventListener("click", async () => { if (docId && pageNum < pageCount) { pageNum++; await renderPage(); } });

  toggleText.addEventListener("click", async () => { showText = !showText; toggleText.textContent = `Detectar texto: ${showText?"ON":"OFF"}`; await refreshBoxes(); });
  toggleImg.addEventListener("click", async () => { showImages = !showImages; toggleImg.textContent = `Detectar imágenes: ${showImages?"ON":"OFF"}`; await refreshBoxes(); });

  addText.addEventListener("click", () => {
    if (!docId) return;
    selection = { kind:"new-text", bbox:[40,40,360,140], html:"", imageFile:null };
    drawSelectionBox();
    const {x,y,w,h} = bboxToXYWH(selection.bbox);
    xIn.value=Math.round(x); yIn.value=Math.round(y); wIn.value=Math.round(w); hIn.value=Math.round(h);
    setSidebarEnabled(true, "Nuevo texto");
    richText.innerHTML = "";
    applyTextBtn.disabled = false;
    applyImgBtn.disabled = true;
    redact.value = "false";
    useBg.value = "false";
  });

  addImg.addEventListener("click", () => {
    if (!docId) return;
    selection = { kind:"new-image", bbox:[60,80,380,280], html:"", imageFile:null };
    drawSelectionBox();
    const {x,y,w,h} = bboxToXYWH(selection.bbox);
    xIn.value=Math.round(x); yIn.value=Math.round(y); wIn.value=Math.round(w); hIn.value=Math.round(h);
    setSidebarEnabled(true, "Nueva imagen");
    applyTextBtn.disabled = true;
    applyImgBtn.disabled = false;
    redact.value = "false";
    useBg.value = "false";
    imgInput.click();
  });

  imgInput.addEventListener("change", (e) => {
    const f = e.target.files?.[0];
    if (!f || !selection) return;
    selection.imageFile = f;
    showToast("Imagen lista. Ajusta la caja y pulsa “Cambiar/poner imagen”.", "ok");
    imgInput.value = "";
  });

  async function inferBg() {
    try {
      const res = await fetch(`/api/doc/${docId}/page/${pageNum}/bg_color`);
      if (!res.ok) return "#ffffff";
      const j = await res.json();
      return j.bg || "#ffffff";
    } catch {
      return "#ffffff";
    }
  }

  applyTextBtn.addEventListener("click", async () => {
    if (!docId || !selection) return;
    if (!(selection.kind === "text" || selection.kind === "new-text")) return;

    try {
      const size = clamp(parseFloat(rtSize.value || "14"), 6, 200);
      const lh = clamp(parseFloat(lineHeight.value || "1.2"), 1, 3);
      const ta = align.value;

      let fontFamily = rtFont.value;
      let fontFile = null;

      if (fontFamily.startsWith("custom::")) {
        const parts = fontFamily.split("::");
        fontFamily = parts[1] || "CustomFont";
        fontFile = parts[2] || null;
      }

      const baseCss = `
* { box-sizing: border-box; }
.boxroot { font-family: ${fontFamily}; font-size: ${size}px; line-height: ${lh}; text-align: ${ta}; }
.boxroot * { line-height: ${lh}; }
`;

      const html = `<div class="boxroot">${richText.innerHTML || ""}</div>`;

      const payload = {
        bbox: selection.bbox,
        html,
        css: baseCss,
        redact: (redact.value === "true") && (selection.kind !== "new-text"),
        bg: (useBg.value === "true") ? bg.value : null,
        fontFamily: fontFile ? fontFamily : null,
        fontFile: fontFile,
        border: (border.value === "true"),
        borderColor: "#111111",
        borderWidth: 1.0
      };

      showToast("Aplicando texto…", "ok");
      const res = await fetch(`/api/doc/${docId}/page/${pageNum}/apply_richtext`, {
        method:"POST",
        headers: { "Content-Type":"application/json" },
        body: JSON.stringify(payload)
      });
      if (!res.ok) throw new Error(await res.text());

      await refreshMeta();
      await renderPage();
      showToast("Texto aplicado ✅", "ok");
    } catch (err) {
      console.error(err);
      showToast(String(err?.message || err), "error");
      alert(String(err?.message || err));
    }
  });

  applyImgBtn.addEventListener("click", async () => {
    if (!docId || !selection) return;
    if (!(selection.kind === "image" || selection.kind === "new-image")) return;

    try {
      if (!selection.imageFile) {
        imgInput.click();
        showToast("Selecciona una imagen y vuelve a pulsar.", "ok");
        return;
      }

      const fd = new FormData();
      fd.append("file", selection.imageFile);

      const doRedact = (redact.value === "true") && (selection.kind !== "new-image");

      showToast("Aplicando imagen…", "ok");
      const res = await fetch(`/api/doc/${docId}/page/${pageNum}/apply_image?bbox=${encodeURIComponent(JSON.stringify(selection.bbox))}&redact=${doRedact}`, {
        method:"POST",
        body: fd
      });
      if (!res.ok) throw new Error(await res.text());

      await refreshMeta();
      await renderPage();
      showToast("Imagen aplicada ✅", "ok");
    } catch (err) {
      console.error(err);
      showToast(String(err?.message || err), "error");
      alert(String(err?.message || err));
    }
  });

  addPage.addEventListener("click", async () => {
    if (!docId) return;
    const inferred = await inferBg();
    const background = prompt("Color de fondo de la nueva página (hex):", inferred) || inferred;
    const size = confirm("¿Usar tamaño A4? (Cancelar = tamaño igual a la página actual)") ? "a4" : "current";

    try {
      showToast("Añadiendo página…", "ok");
      const res = await fetch(`/api/doc/${docId}/pages/add`, {
        method:"POST",
        headers: {"Content-Type":"application/json"},
        body: JSON.stringify({ afterPage: pageNum, background, size })
      });
      if (!res.ok) throw new Error(await res.text());
      await refreshMeta();
      pageNum = Math.min(pageNum + 1, pageCount);
      await renderPage();
      showToast("Página añadida ✅", "ok");
    } catch (err) {
      console.error(err);
      showToast(String(err?.message || err), "error");
      alert(String(err?.message || err));
    }
  });

  addAdPage.addEventListener("click", async () => {
    if (!docId) return;
    const inferred = await inferBg();

    const background = prompt("Color de fondo de la página de publicidad (hex):", inferred) || inferred;
    const cellsRaw = prompt("¿Cuántas casillas quieres? (ej 6, 8, 9, 12)", "9") || "9";
    const cells = Math.max(1, Math.min(parseInt(cellsRaw, 10) || 9, 60));
    const size = confirm("¿Usar tamaño A4? (Cancelar = tamaño igual a la página actual)") ? "a4" : "current";

    try {
      showToast("Creando página de publicidad…", "ok");
      const res = await fetch(`/api/doc/${docId}/pages/add_advertising`, {
        method:"POST",
        headers: {"Content-Type":"application/json"},
        body: JSON.stringify({ afterPage: pageNum, background, cells, size, cellFill: "#ffffff" })
      });
      if (!res.ok) throw new Error(await res.text());
      await refreshMeta();
      pageNum = Math.min(pageNum + 1, pageCount);
      await renderPage();
      showToast("Página de publicidad añadida ✅", "ok");
    } catch (err) {
      console.error(err);
      showToast(String(err?.message || err), "error");
      alert(String(err?.message || err));
    }
  });

  dupPage.addEventListener("click", async () => {
    if (!docId) return;
    try {
      showToast("Duplicando página…", "ok");
      const res = await fetch(`/api/doc/${docId}/pages/duplicate`, {
        method:"POST",
        headers: {"Content-Type":"application/json"},
        body: JSON.stringify({ page: pageNum, afterPage: pageNum })
      });
      if (!res.ok) throw new Error(await res.text());
      await refreshMeta();
      pageNum = Math.min(pageNum + 1, pageCount);
      await renderPage();
      showToast("Página duplicada ✅", "ok");
    } catch (err) {
      console.error(err);
      showToast(String(err?.message || err), "error");
      alert(String(err?.message || err));
    }
  });

  delPage.addEventListener("click", async () => {
    if (!docId) return;
    if (!confirm("¿Eliminar esta página?")) return;

    try {
      showToast("Eliminando página…", "ok");
      const res = await fetch(`/api/doc/${docId}/page/${pageNum}`, { method:"DELETE" });
      if (!res.ok) throw new Error(await res.text());
      await refreshMeta();
      pageNum = Math.max(1, Math.min(pageNum, pageCount));
      await renderPage();
      showToast("Página eliminada ✅", "ok");
    } catch (err) {
      console.error(err);
      showToast(String(err?.message || err), "error");
      alert(String(err?.message || err));
    }
  });

  async function refreshMeta() {
    const res = await fetch(`/api/doc/${docId}/meta`);
    if (!res.ok) throw new Error(await res.text());
    const j = await res.json();
    pageCount = j.pageCount;
    updateNav();
  }

  downloadBtn.addEventListener("click", () => {
    if (!docId) return;
    window.open(`/api/doc/${docId}/download`, "_blank");
  });

  layer.addEventListener("pointerdown", () => clearSelection());
})();