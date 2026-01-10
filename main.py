from __future__ import annotations


import re
import math

import os
import shutil
import tempfile
import uuid
from typing import Any, Dict, List, Optional, Tuple

import fitz  # PyMuPDF
from fastapi import FastAPI, File, UploadFile, HTTPException, Query, Body
from fastapi.responses import FileResponse, Response, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware

APP_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(__file__)
STATIC_DIR = os.path.join(BASE_DIR, "static")
PUBLIC_DIR = os.path.join(BASE_DIR, "public")

TMP_ROOT = os.path.join(tempfile.gettempdir(), "pdf_editor_v10")
os.makedirs(TMP_ROOT, exist_ok=True)

def _safe_hex_color(s: str) -> Tuple[float, float, float]:
    s = (s or "").strip()
    if not s.startswith("#"):
        raise ValueError("color must be like #rrggbb")
    h = s[1:]
    if len(h) == 3:
        h = "".join([c + c for c in h])
    if len(h) != 6:
        raise ValueError("color must be like #rrggbb")
    r = int(h[0:2], 16) / 255.0
    g = int(h[2:4], 16) / 255.0
    b = int(h[4:6], 16) / 255.0
    return (r, g, b)

def _atomic_replace(src: str, dst: str) -> None:
    tmp = dst + ".tmp"
    shutil.copyfile(src, tmp)
    os.replace(tmp, dst)

def _doc_path(doc_id: str) -> str:
    return os.path.join(TMP_ROOT, f"{doc_id}.pdf")

def _font_dir(doc_id: str) -> str:
    d = os.path.join(TMP_ROOT, f"{doc_id}_fonts")
    os.makedirs(d, exist_ok=True)
    return d

def _save_upload_to_path(upload: UploadFile, path: str) -> None:
    with open(path, "wb") as f:
        shutil.copyfileobj(upload.file, f)

def _get_page_size(doc: fitz.Document, page_num: int) -> Tuple[float, float]:
    p = doc[page_num - 1]
    r = p.rect
    return (float(r.width), float(r.height))

def _extract_text_boxes(doc: fitz.Document, page_num: int) -> List[Dict[str, Any]]:
    page = doc[page_num - 1]
    d = page.get_text("dict")
    boxes: List[Dict[str, Any]] = []
    # We aggregate by "lines" (not per character) so editing is manageable.
    for b in d.get("blocks", []):
        if b.get("type") != 0:
            continue
        for line in b.get("lines", []):
            spans = line.get("spans", [])
            text = "".join([s.get("text", "") for s in spans]).strip()
            if not text:
                continue
            bbox = line.get("bbox") or b.get("bbox")
            if not bbox:
                continue
            x0, y0, x1, y1 = map(float, bbox)
            boxes.append({
                "id": str(uuid.uuid4()),
                "text": text,
                "bbox": [x0, y0, x1, y1],
            })
    return boxes

def _extract_image_boxes(doc: fitz.Document, page_num: int) -> List[Dict[str, Any]]:
    page = doc[page_num - 1]
    d = page.get_text("dict")
    boxes: List[Dict[str, Any]] = []
    for b in d.get("blocks", []):
        if b.get("type") != 1:
            continue
        bbox = b.get("bbox")
        if not bbox:
            continue
        x0, y0, x1, y1 = map(float, bbox)
        boxes.append({
            "id": str(uuid.uuid4()),
            "bbox": [x0, y0, x1, y1],
        })
    return boxes

def _shift_toc(toc: List[list], insert_at_1based: int, delta: int) -> List[list]:
    out = []
    for item in toc:
        if len(item) < 3:
            continue
        lvl, title, pg = item[0], item[1], item[2]
        # pg is 1-based
        if pg >= insert_at_1based:
            pg += delta
        new_item = item[:]
        new_item[2] = pg
        out.append(new_item)
    return out

def _delete_toc_range(toc: List[list], start_1based: int, count: int) -> List[list]:
    end = start_1based + count - 1
    out = []
    for item in toc:
        if len(item) < 3:
            continue
        pg = item[2]
        if start_1based <= pg <= end:
            # drop bookmarks pointing to removed pages
            continue
        if pg > end:
            item = item[:]
            item[2] = pg - count
        out.append(item)
    return out

def _reset_page_labels(doc: fitz.Document) -> None:
    # Viewer pagination (PageLabels). This does NOT rewrite visible footer numbers inside content.
    doc.set_page_labels([{"startpage": 0, "prefix": "", "firstpagenum": 1, "style": "D"}])

def _save_doc(doc: fitz.Document, doc_id: str) -> None:
    dst = _doc_path(doc_id)
    tmp = dst + ".work"
    # full save to avoid incremental quirks
    doc.save(tmp, deflate=True, garbage=4)
    doc.close()
    _atomic_replace(tmp, dst)
    os.remove(tmp)


import binascii
import json
from collections import Counter

def _clamp_byte(x: int) -> int:
    return max(0, min(255, int(x)))

def _rgb_to_hex(rgb: Tuple[float, float, float]) -> str:
    r = _clamp_byte(round(rgb[0] * 255))
    g = _clamp_byte(round(rgb[1] * 255))
    b = _clamp_byte(round(rgb[2] * 255))
    return f"#{r:02x}{g:02x}{b:02x}"

def _infer_page_bg_hex(doc_path: str, page_num: int) -> str:
    """Heuristic: sample the border pixels of a low-res render and return the most common color."""
    doc = fitz.open(doc_path)
    try:
        page = doc[page_num - 1]
        pix = page.get_pixmap(matrix=fitz.Matrix(0.25, 0.25), alpha=False)  # low res
        w, h = pix.width, pix.height
        if w < 10 or h < 10:
            return "#ffffff"
        # sample edges and a few interior points (avoid center text)
        samples = []
        stride = pix.n  # bytes per pixel (3)
        data = pix.samples
        def get(x, y):
            i = (y * w + x) * stride
            return (data[i], data[i+1], data[i+2])
        step = max(1, min(w, h) // 30)
        # top & bottom edges
        for x in range(0, w, step):
            samples.append(get(x, 0))
            samples.append(get(x, h-1))
        # left & right edges
        for y in range(0, h, step):
            samples.append(get(0, y))
            samples.append(get(w-1, y))
        # corners extra
        for (x,y) in [(0,0),(w-1,0),(0,h-1),(w-1,h-1)]:
            for dx in range(0, min(5, w)):
                for dy in range(0, min(5, h)):
                    samples.append(get(clamp(x+dx,0,w-1), clamp(y+dy,0,h-1)))
        # quantize colors to reduce noise
        def q(c):
            return (c[0]//8, c[1]//8, c[2]//8)
        qc = Counter(q(c) for c in samples)
        (r,g,b), _ = qc.most_common(1)[0]
        return f"#{(r*8):02x}{(g*8):02x}{(b*8):02x}"
    finally:
        doc.close()

def clamp(v, a, b):
    return a if v < a else b if v > b else v

_HTML_BAD = re.compile(r"(?is)<\s*script[^>]*>.*?<\s*/\s*script\s*>")
_HTML_ONATTR = re.compile(r"(?i)\son\w+\s*=\s*(['\"]).*?\1")
_HTML_JSURL = re.compile(r"(?i)javascript:")

def _sanitize_html(html: str) -> str:
    html = html or ""
    html = _HTML_BAD.sub("", html)
    html = _HTML_ONATTR.sub("", html)
    html = _HTML_JSURL.sub("", html)
    # keep it bounded
    if len(html) > 20000:
        html = html[:20000]
    return html

app = FastAPI(title="PDF Editor v10 (PyMuPDF backend)")

# ------------------------------
# Landing
# ------------------------------
LANDING_HTML = "<!doctype html>\n<html lang=\"es\">\n<head>\n  <meta charset=\"utf-8\" />\n  <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\" />\n  <title>PDF Editor</title>\n  <link rel=\"icon\" href=\"/favicon.svg\" />\n  <style>\n    :root{--bg:#0f0b09;--text:#f2e9e4;--muted:#b8a9a0;--border:rgba(255,255,255,.12);--shadow:0 18px 60px rgba(0,0,0,.45);--r:18px;--brand:#b06b4c;--brand2:#e6b8a2}\n    *{box-sizing:border-box}\n    body{margin:0;min-height:100vh;color:var(--text);font-family:ui-sans-serif,system-ui,-apple-system,Segoe UI,Roboto,Arial;\n      background:radial-gradient(1200px 700px at 20% 10%, rgba(176,107,76,.35), transparent 60%),\n               radial-gradient(900px 650px at 90% 20%, rgba(230,184,162,.18), transparent 55%),\n               linear-gradient(180deg,#0f0b09,#0b0706 60%,#070504)}\n    .wrap{max-width:1100px;margin:0 auto;padding:38px 18px 70px}\n    .top{display:flex;justify-content:space-between;align-items:center;gap:14px;padding:6px 4px 22px}\n    .logo{display:flex;align-items:center;gap:12px}\n    .badge{width:44px;height:44px;border-radius:14px;background:linear-gradient(135deg, rgba(176,107,76,.95), rgba(230,184,162,.75));box-shadow:var(--shadow);\n      display:grid;place-items:center;border:1px solid rgba(255,255,255,.12)}\n    .pill{display:inline-flex;gap:10px;align-items:center;padding:8px 12px;border-radius:999px;border:1px solid var(--border);background:rgba(255,255,255,.04);color:var(--muted);font-size:12px}\n    .btn{appearance:none;border:0;cursor:pointer;padding:12px 16px;border-radius:14px;font-weight:800;background:linear-gradient(135deg, rgba(176,107,76,1), rgba(230,184,162,.88));color:#241512;\n      box-shadow:0 14px 40px rgba(176,107,76,.22);text-decoration:none;display:inline-flex;align-items:center;gap:10px}\n    .btn.secondary{background:rgba(255,255,255,.06);color:var(--text);border:1px solid rgba(255,255,255,.14);box-shadow:none;font-weight:700}\n    .grid{display:grid;grid-template-columns:1.15fr .85fr;gap:22px}\n    @media(max-width:920px){.grid{grid-template-columns:1fr}}\n    .card{background:linear-gradient(180deg, rgba(255,255,255,.06), rgba(255,255,255,.03));border:1px solid var(--border);border-radius:var(--r);box-shadow:var(--shadow);padding:22px}\n    h1{margin:0 0 10px;font-size:42px;line-height:1.04}\n    p{margin:0 0 14px;color:var(--muted);line-height:1.65}\n    .chips{display:flex;gap:10px;flex-wrap:wrap;margin-top:10px}\n    .chip{padding:8px 10px;border-radius:999px;border:1px solid rgba(255,255,255,.12);background:rgba(255,255,255,.04);color:rgba(255,255,255,.75);font-size:12px}\n    .steps{display:grid;gap:10px;margin-top:12px}\n    .step{display:flex;gap:12px;padding:12px;border-radius:14px;background:rgba(0,0,0,.18);border:1px solid rgba(255,255,255,.10)}\n    .n{width:32px;height:32px;border-radius:12px;display:grid;place-items:center;font-weight:900;color:var(--brand2);background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.12)}\n    .footer{margin-top:22px;color:rgba(255,255,255,.55);font-size:12px;display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap}\n    a.link{color:rgba(255,255,255,.78);text-decoration:none}\n  </style>\n</head>\n<body>\n  <div class=\"wrap\">\n    <div class=\"top\">\n      <div class=\"logo\">\n        <div class=\"badge\" aria-hidden=\"true\">\n          <svg viewBox=\"0 0 24 24\" fill=\"none\" width=\"26\" height=\"26\">\n            <path d=\"M4 20V6a2 2 0 0 1 2-2h8l6 6v10a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2Z\" stroke=\"rgba(255,255,255,.92)\" stroke-width=\"1.6\"/>\n            <path d=\"M14 4v6h6\" stroke=\"rgba(255,255,255,.92)\" stroke-width=\"1.6\"/>\n          </svg>\n        </div>\n        <div>\n          <div style=\"font-weight:900\">PDF Editor</div>\n          <div class=\"pill\">Edición visual · Rápido · Preciso</div>\n        </div>\n      </div>\n      <a class=\"btn secondary\" href=\"/editor/\">Abrir herramienta</a>\n    </div>\n\n    <div class=\"grid\">\n      <div class=\"card\">\n        <h1>Edita tus PDFs sin complicaciones</h1>\n        <p>\n          Sube tu PDF, selecciona el contenido y ajústalo a tu gusto. Perfecto para corregir textos,\n          sustituir imágenes, añadir páginas y exportar la versión final.\n        </p>\n\n        <div class=\"chips\">\n          <div class=\"chip\">✅ Texto: tamaño, color, negrita/cursiva/subrayado</div>\n          <div class=\"chip\">✅ Imágenes: reemplazar y ajustar caja</div>\n          <div class=\"chip\">✅ Páginas: añadir / duplicar / eliminar</div>\n          <div class=\"chip\">✅ Página de publicidad por casillas</div>\n          <div class=\"chip\">✅ Descargar PDF final</div>\n        </div>\n\n        <div style=\"display:flex; gap:12px; flex-wrap:wrap; margin-top:16px\">\n          <a class=\"btn\" href=\"/editor/\">Empezar ahora →</a>\n          <a class=\"btn secondary\" href=\"#como\">Cómo funciona</a>\n        </div>\n      </div>\n\n      <div class=\"card\" id=\"como\">\n        <div style=\"margin:0 0 12px; font-size:14px; color:var(--brand2); letter-spacing:.8px; text-transform:uppercase\">Cómo funciona</div>\n\n        <div class=\"steps\">\n          <div class=\"step\"><div class=\"n\">1</div><div><b>Sube el PDF</b><div style=\"color:var(--muted); font-size:13px; line-height:1.5\">En el editor, usa el botón para cargar tu archivo.</div></div></div>\n          <div class=\"step\"><div class=\"n\">2</div><div><b>Detecta elementos</b><div style=\"color:var(--muted); font-size:13px; line-height:1.5\">Activa “Detectar texto” o “Detectar imágenes” para marcarlos.</div></div></div>\n          <div class=\"step\"><div class=\"n\">3</div><div><b>Edita y ajusta</b><div style=\"color:var(--muted); font-size:13px; line-height:1.5\">Selecciona una caja, ajusta posición/tamaño y aplica cambios.</div></div></div>\n          <div class=\"step\"><div class=\"n\">4</div><div><b>Páginas</b><div style=\"color:var(--muted); font-size:13px; line-height:1.5\">Añade páginas, duplica o elimina. Crea una página de publicidad eligiendo cuántas casillas quieres.</div></div></div>\n          <div class=\"step\"><div class=\"n\">5</div><div><b>Descarga</b><div style=\"color:var(--muted); font-size:13px; line-height:1.5\">Cuando termines, descarga el PDF final.</div></div></div>\n        </div>\n      </div>\n    </div>\n\n    <div class=\"footer\">\n      <div>© PDF Editor</div>\n      <div><a class=\"link\" href=\"/editor/\">Abrir herramienta</a></div>\n    </div>\n  </div>\n</body>\n</html>\n"

@app.get("/")
def landing():
    return Response(LANDING_HTML, media_type="text/html")

@app.get("/favicon.svg")
def favicon():
    return FileResponse(os.path.join(PUBLIC_DIR, "favicon.svg"), media_type="image/svg+xml")

@app.get("/robots.txt")
def robots():
    return FileResponse(os.path.join(PUBLIC_DIR, "robots.txt"), media_type="text/plain")


# CORS for local usage (safe)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.post("/api/upload")
async def upload_pdf(file: UploadFile = File(...)) -> Dict[str, Any]:
    if file.content_type not in ("application/pdf", "application/x-pdf", "application/octet-stream"):
        raise HTTPException(400, "Upload must be a PDF")
    doc_id = uuid.uuid4().hex
    path = _doc_path(doc_id)
    _save_upload_to_path(file, path)

    try:
        doc = fitz.open(path)
    except Exception as e:
        raise HTTPException(400, f"Invalid PDF: {e}")

    try:
        pages = doc.page_count
        toc = doc.get_toc(simple=False)
        labels = doc.get_page_labels()
        w, h = _get_page_size(doc, 1) if pages else (0.0, 0.0)
    finally:
        doc.close()

    return {"docId": doc_id, "pageCount": pages, "toc": toc, "pageLabels": labels, "pageSize": {"w": w, "h": h}}

@app.get("/api/doc/{doc_id}/meta")
async def doc_meta(doc_id: str) -> Dict[str, Any]:
    path = _doc_path(doc_id)
    if not os.path.exists(path):
        raise HTTPException(404, "doc not found")

    doc = fitz.open(path)
    try:
        pages = doc.page_count
        toc = doc.get_toc(simple=False)
        labels = doc.get_page_labels()
        w, h = _get_page_size(doc, 1) if pages else (0.0, 0.0)
    finally:
        doc.close()

    return {"pageCount": pages, "toc": toc, "pageLabels": labels, "pageSize": {"w": w, "h": h}}

@app.get("/api/doc/{doc_id}/page/{page_num}/render")
async def render_page(doc_id: str, page_num: int, zoom: float = Query(1.6, ge=0.5, le=4.0)) -> Response:
    path = _doc_path(doc_id)
    if not os.path.exists(path):
        raise HTTPException(404, "doc not found")
    doc = fitz.open(path)
    if page_num < 1 or page_num > doc.page_count:
        doc.close()
        raise HTTPException(400, "invalid page")
    try:
        page = doc[page_num - 1]
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        png = pix.tobytes("png")
    finally:
        doc.close()
    return Response(content=png, media_type="image/png")

@app.get("/api/doc/{doc_id}/page/{page_num}/boxes")
async def get_boxes(doc_id: str, page_num: int) -> Dict[str, Any]:
    path = _doc_path(doc_id)
    if not os.path.exists(path):
        raise HTTPException(404, "doc not found")
    doc = fitz.open(path)
    if page_num < 1 or page_num > doc.page_count:
        doc.close()
        raise HTTPException(400, "invalid page")
    try:
        w, h = _get_page_size(doc, page_num)
        text = _extract_text_boxes(doc, page_num)
        images = _extract_image_boxes(doc, page_num)
    finally:
        doc.close()
    return {"pageSize": {"w": w, "h": h}, "text": text, "images": images}

@app.post("/api/doc/{doc_id}/page/{page_num}/apply_text")
async def apply_text(
    doc_id: str,
    page_num: int,
    payload: Dict[str, Any] = Body(...),
) -> Dict[str, Any]:
    """
    Real edit strategy (works broadly):
    - Optional redaction of bbox (removes original content).
    - Insert new text into bbox with style.
    """
    path = _doc_path(doc_id)
    if not os.path.exists(path):
        raise HTTPException(404, "doc not found")

    bbox = payload.get("bbox")
    text = (payload.get("text") or "").strip()
    if not bbox or len(bbox) != 4:
        raise HTTPException(400, "bbox required")
    if text == "":
        raise HTTPException(400, "text empty")

    font_size = float(payload.get("fontSize") or 14)
    font_size = max(4.0, min(font_size, 300.0))
    color = payload.get("color") or "#111111"
    bg = payload.get("bg")  # optional, if null -> no fill
    redact = bool(payload.get("redact") or False)

    font_path = payload.get("fontPath")  # optional path in doc fonts dir
    align = int(payload.get("align") or 0)  # 0 left, 1 center, 2 right, 3 justify

    try:
        r_color = _safe_hex_color(color)
    except Exception:
        raise HTTPException(400, "invalid color")

    fill_color = None
    if bg:
        try:
            fill_color = _safe_hex_color(bg)
        except Exception:
            raise HTTPException(400, "invalid bg")

    doc = fitz.open(path)
    if page_num < 1 or page_num > doc.page_count:
        doc.close()
        raise HTTPException(400, "invalid page")

    try:
        page = doc[page_num - 1]
        rect = fitz.Rect(*map(float, bbox)).normalize()

        # Redact old content (this is the key difference vs "just drawing on top")
        if redact:
            page.add_redact_annot(rect, fill=fill_color if fill_color else (1, 1, 1))
            page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_REMOVE)

        # If no redaction but bg is requested, draw a background rectangle
        if (not redact) and fill_color:
            page.draw_rect(rect, fill=fill_color, color=None)

        # Insert new text into the same bbox
        kwargs = {}
        if font_path:
            full_font = os.path.join(_font_dir(doc_id), os.path.basename(font_path))
            if os.path.exists(full_font):
                kwargs["fontfile"] = full_font

        # insert_textbox returns a float: negative means "didn't fit"
        rc = page.insert_textbox(
            rect,
            text,
            fontsize=font_size,
            color=r_color,
            align=align,
            **kwargs,
        )
        if rc < 0:
            # Try auto-shrink a bit
            for s in [font_size * 0.9, font_size * 0.8, font_size * 0.7]:
                rc2 = page.insert_textbox(rect, text, fontsize=s, color=r_color, align=align, **kwargs)
                if rc2 >= 0:
                    break

        _reset_page_labels(doc)
        _save_doc(doc, doc_id)
    except Exception as e:
        try:
            doc.close()
        except Exception:
            pass
        raise HTTPException(500, f"apply_text failed: {e}")

    return {"ok": True}

@app.post("/api/doc/{doc_id}/page/{page_num}/apply_image")
async def apply_image(
    doc_id: str,
    page_num: int,
    bbox: str = Query(..., description="JSON list [x0,y0,x1,y1] in PDF coords"),
    redact: bool = Query(False),
    file: UploadFile = File(...),
) -> Dict[str, Any]:
    """
    Replace/insert image:
    - Optional redaction of bbox (removes whatever is there incl. images).
    - Insert image into bbox (stretch to fit).
    """
    path = _doc_path(doc_id)
    if not os.path.exists(path):
        raise HTTPException(404, "doc not found")
    try:
        import json as _json
        bb = _json.loads(bbox)
        if not isinstance(bb, list) or len(bb) != 4:
            raise ValueError
    except Exception:
        raise HTTPException(400, "bbox must be JSON list [x0,y0,x1,y1]")

    img_bytes = await file.read()
    if not img_bytes:
        raise HTTPException(400, "empty image")

    doc = fitz.open(path)
    if page_num < 1 or page_num > doc.page_count:
        doc.close()
        raise HTTPException(400, "invalid page")

    try:
        page = doc[page_num - 1]
        rect = fitz.Rect(*map(float, bb)).normalize()

        if redact:
            page.add_redact_annot(rect, fill=(1, 1, 1))
            page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_REMOVE)

        page.insert_image(rect, stream=img_bytes, keep_proportion=False)

        _reset_page_labels(doc)
        _save_doc(doc, doc_id)
    except Exception as e:
        try:
            doc.close()
        except Exception:
            pass
        raise HTTPException(500, f"apply_image failed: {e}")

    return {"ok": True}

@app.post("/api/doc/{doc_id}/fonts/upload")
async def upload_font(doc_id: str, file: UploadFile = File(...)) -> Dict[str, Any]:
    path = _doc_path(doc_id)
    if not os.path.exists(path):
        raise HTTPException(404, "doc not found")

    name = os.path.basename(file.filename or "font.ttf")
    if not (name.lower().endswith(".ttf") or name.lower().endswith(".otf")):
        raise HTTPException(400, "font must be .ttf or .otf")

    out = os.path.join(_font_dir(doc_id), name)
    _save_upload_to_path(file, out)
    return {"ok": True, "fontPath": name}

@app.post("/api/doc/{doc_id}/pages/add")
async def add_page(doc_id: str, payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    """
    Add a new page and update:
    - Bookmarks (ToC) page targets shifted.
    - PageLabels reset to 1..N.
    """
    path = _doc_path(doc_id)
    if not os.path.exists(path):
        raise HTTPException(404, "doc not found")

    after_page = int(payload.get("afterPage") or 0)  # 0 means insert at beginning
    background = payload.get("background") or "#ffffff"
    size = payload.get("size") or "current"  # current | a4

    doc = fitz.open(path)
    try:
        n = doc.page_count
        if after_page < 0 or after_page > n:
            raise HTTPException(400, "afterPage out of range")

        toc = doc.get_toc(simple=False)

        if size == "a4":
            width, height = fitz.paper_size("a4")  # points
        else:
            # use current page size
            if n == 0:
                width, height = fitz.paper_size("a4")
            else:
                w, h = _get_page_size(doc, max(1, min(after_page if after_page else 1, n)))
                width, height = w, h

        insert_idx = after_page  # 0-based insertion position
        page = doc.new_page(pno=insert_idx, width=width, height=height)

        # Fill background (solid)
        try:
            bg = _safe_hex_color(background)
        except Exception:
            bg = (1, 1, 1)
        page.draw_rect(page.rect, fill=bg, color=None)

        # Shift bookmarks
        toc2 = _shift_toc(toc, insert_at_1based=insert_idx + 1, delta=1)
        doc.set_toc(toc2)

        _reset_page_labels(doc)
        _save_doc(doc, doc_id)
    except HTTPException:
        doc.close()
        raise
    except Exception as e:
        try:
            doc.close()
        except Exception:
            pass
        raise HTTPException(500, f"add_page failed: {e}")

    return {"ok": True}

@app.post("/api/doc/{doc_id}/pages/duplicate")
async def duplicate_page(doc_id: str, payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    """
    Duplicate one page, inserting it after itself (or at a specified position).
    Updates bookmarks + page labels.
    """
    path = _doc_path(doc_id)
    if not os.path.exists(path):
        raise HTTPException(404, "doc not found")

    page_num = int(payload.get("page") or 1)
    after_page = payload.get("afterPage")
    after_page = int(after_page) if after_page is not None else page_num

    # Open src and dst separately so insert_pdf works reliably
    src = fitz.open(path)
    dst = fitz.open(path)

    try:
        n = src.page_count
        if page_num < 1 or page_num > n:
            raise HTTPException(400, "invalid page")
        if after_page < 0 or after_page > n:
            raise HTTPException(400, "afterPage out of range")

        toc = dst.get_toc(simple=False)

        insert_idx = after_page  # 0-based insertion position
        dst.insert_pdf(src, from_page=page_num - 1, to_page=page_num - 1, start_at=insert_idx)

        # shift bookmarks after insertion point
        toc2 = _shift_toc(toc, insert_at_1based=insert_idx + 1, delta=1)
        dst.set_toc(toc2)

        _reset_page_labels(dst)
        # save
        tmp = _doc_path(doc_id) + ".work"
        dst.save(tmp, deflate=True, garbage=4)
        dst.close()
        src.close()
        _atomic_replace(tmp, _doc_path(doc_id))
        os.remove(tmp)
    except HTTPException:
        try: src.close()
        except Exception: pass
        try: dst.close()
        except Exception: pass
        raise
    except Exception as e:
        try: src.close()
        except Exception: pass
        try: dst.close()
        except Exception: pass
        raise HTTPException(500, f"duplicate_page failed: {e}")

    return {"ok": True}

@app.delete("/api/doc/{doc_id}/page/{page_num}")
async def delete_page(doc_id: str, page_num: int) -> Dict[str, Any]:
    path = _doc_path(doc_id)
    if not os.path.exists(path):
        raise HTTPException(404, "doc not found")

    doc = fitz.open(path)
    try:
        n = doc.page_count
        if n <= 1:
            raise HTTPException(400, "cannot delete last page")
        if page_num < 1 or page_num > n:
            raise HTTPException(400, "invalid page")

        toc = doc.get_toc(simple=False)

        doc.delete_page(page_num - 1)

        toc2 = _delete_toc_range(toc, start_1based=page_num, count=1)
        doc.set_toc(toc2)

        _reset_page_labels(doc)
        _save_doc(doc, doc_id)
    except HTTPException:
        doc.close()
        raise
    except Exception as e:
        try:
            doc.close()
        except Exception:
            pass
        raise HTTPException(500, f"delete_page failed: {e}")

    return {"ok": True}

@app.get("/api/doc/{doc_id}/download")
async def download(doc_id: str) -> FileResponse:
    path = _doc_path(doc_id)
    if not os.path.exists(path):
        raise HTTPException(404, "doc not found")
    return FileResponse(path, media_type="application/pdf", filename="editado.pdf")

# Serve frontend AFTER API routes (order matters)


@app.get("/api/doc/{doc_id}/page/{page_num}/bg_color")
async def page_bg_color(doc_id: str, page_num: int) -> Dict[str, Any]:
    path = _doc_path(doc_id)
    if not os.path.exists(path):
        raise HTTPException(404, "doc not found")
    doc = fitz.open(path)
    try:
        if page_num < 1 or page_num > doc.page_count:
            raise HTTPException(400, "invalid page")
    finally:
        doc.close()
    return {"bg": _infer_page_bg_hex(path, page_num)}

@app.post("/api/doc/{doc_id}/page/{page_num}/apply_richtext")
async def apply_richtext(
    doc_id: str,
    page_num: int,
    payload: Dict[str, Any] = Body(...),
) -> Dict[str, Any]:
    """
    Rich text edit:
    - Optional redaction of bbox (removes original).
    - Insert HTML into bbox (supports bold/italic/underline/spans/colors/font-size/font-family).
    - Optional background + optional border.
    - Supports custom fonts by passing fontFile + fontFamily (uploaded previously).
    """
    path = _doc_path(doc_id)
    if not os.path.exists(path):
        raise HTTPException(404, "doc not found")

    bbox = payload.get("bbox")
    html = payload.get("html")
    if not bbox or len(bbox) != 4:
        raise HTTPException(400, "bbox required")
    html = _sanitize_html(html)
    if not html or html.strip() == "":
        raise HTTPException(400, "html empty")

    css = payload.get("css") or ""
    css = str(css)[:20000]

    bg = payload.get("bg")
    redact = bool(payload.get("redact") or False)

    font_file = payload.get("fontFile")   # filename stored in doc font dir
    font_family = payload.get("fontFamily")  # e.g. Custom_Inter

    border = bool(payload.get("border") or False)
    border_color = payload.get("borderColor") or "#111111"
    border_width = float(payload.get("borderWidth") or 1.0)
    border_width = max(0.2, min(border_width, 12.0))

    fill_color = None
    if bg:
        try:
            fill_color = _safe_hex_color(bg)
        except Exception:
            raise HTTPException(400, "invalid bg")

    try:
        bcol = _safe_hex_color(border_color)
    except Exception:
        bcol = (0.07, 0.07, 0.07)

    doc = fitz.open(path)
    if page_num < 1 or page_num > doc.page_count:
        doc.close()
        raise HTTPException(400, "invalid page")

    try:
        page = doc[page_num - 1]
        rect = fitz.Rect(*map(float, bbox)).normalize()

        if redact:
            page.add_redact_annot(rect, fill=fill_color if fill_color else (1, 1, 1))
            page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_REMOVE)
        elif fill_color:
            page.draw_rect(rect, fill=fill_color, color=None)

        if border:
            page.draw_rect(rect, color=bcol, width=border_width)

        archive = None
        css2 = css

        if font_file and font_family:
            fdir = _font_dir(doc_id)
            full_font = os.path.join(fdir, os.path.basename(font_file))
            if os.path.exists(full_font):
                archive = fitz.Archive(fdir)
                if "@font-face" not in css2:
                    css2 = f"""
@font-face {{
  font-family: {font_family};
  src: url('{os.path.basename(font_file)}');
}}
""" + css2

        page.insert_htmlbox(rect, html, css=css2, archive=archive, overlay=True)
        _reset_page_labels(doc)
        _save_doc(doc, doc_id)
    except Exception as e:
        try:
            doc.close()
        except Exception:
            pass
        raise HTTPException(500, f"apply_richtext failed: {e}")

    return {"ok": True}

@app.post("/api/doc/{doc_id}/pages/add_advertising")
async def add_advertising_page(doc_id: str, payload: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
    """
    Insert a new "Publicidad" page with a grid of white boxes.
    - background: hex color (defaults to inferred from current page if missing)
    - cells: number of boxes
    - layout: near-square grid (cols ~ sqrt(cells))
    """
    path = _doc_path(doc_id)
    if not os.path.exists(path):
        raise HTTPException(404, "doc not found")

    after_page = int(payload.get("afterPage") or 0)
    cells = int(payload.get("cells") or 6)
    cells = max(1, min(cells, 60))

    background = payload.get("background")
    if not background:
        # infer from reference page
        ref_page = after_page if after_page else 1
        background = _infer_page_bg_hex(path, max(1, ref_page))

    cell_fill = payload.get("cellFill") or "#ffffff"

    size = payload.get("size") or "current"  # current | a4

    doc = fitz.open(path)
    try:
        n = doc.page_count
        if after_page < 0 or after_page > n:
            raise HTTPException(400, "afterPage out of range")

        toc = doc.get_toc(simple=False)

        if size == "a4":
            width, height = fitz.paper_size("a4")
        else:
            if n == 0:
                width, height = fitz.paper_size("a4")
            else:
                ref = max(1, min(after_page if after_page else 1, n))
                w, h = _get_page_size(doc, ref)
                width, height = w, h

        insert_idx = after_page
        page = doc.new_page(pno=insert_idx, width=width, height=height)

        try:
            bgc = _safe_hex_color(background)
        except Exception:
            bgc = (0.9, 0.2, 0.2)
        try:
            cfill = _safe_hex_color(cell_fill)
        except Exception:
            cfill = (1, 1, 1)

        # background
        page.draw_rect(page.rect, fill=bgc, color=None)

        # grid layout
        cols = int(math.ceil(math.sqrt(cells)))
        rows = int(math.ceil(cells / cols))

        # margins / gutters as relative proportions (looks like your sample)
        margin = min(width, height) * 0.07
        gutter = min(width, height) * 0.025

        avail_w = width - 2 * margin - (cols - 1) * gutter
        avail_h = height - 2 * margin - (rows - 1) * gutter

        if avail_w <= 10 or avail_h <= 10:
            margin = min(width, height) * 0.04
            gutter = min(width, height) * 0.02
            avail_w = width - 2 * margin - (cols - 1) * gutter
            avail_h = height - 2 * margin - (rows - 1) * gutter

        cell_w = avail_w / cols
        cell_h = avail_h / rows

        for i in range(cells):
            r = i // cols
            c = i % cols
            x0 = margin + c * (cell_w + gutter)
            y0 = margin + r * (cell_h + gutter)
            rect = fitz.Rect(x0, y0, x0 + cell_w, y0 + cell_h)
            page.draw_rect(rect, fill=cfill, color=None)

        # Shift ToC targets
        toc2 = _shift_toc(toc, insert_at_1based=insert_idx + 1, delta=1)

        # Add a bookmark for this page (level 1) at top
        toc2.append([1, "Publicidad", insert_idx + 1])
        doc.set_toc(toc2)

        _reset_page_labels(doc)
        _save_doc(doc, doc_id)
    except HTTPException:
        doc.close()
        raise
    except Exception as e:
        try:
            doc.close()
        except Exception:
            pass
        raise HTTPException(500, f"add_advertising failed: {e}")

    return {"ok": True}


app.mount("/editor", StaticFiles(directory=STATIC_DIR, html=True), name="editor")


@app.get('/api/health')
def health():
    return {'ok': True}
