# PDF Editor v10.2.2 — Backend (Python/FastAPI)

Este backend es el que permite:
- Subir el PDF
- Renderizar páginas
- Detectar cajas de texto/imagen
- Aplicar ediciones y exportar el PDF

## Arranque local
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

## Deploy en Koyeb (rápido)
1) Sube esta carpeta a un repo de GitHub (tal cual, en la raíz del repo).
2) En Koyeb: Create Web Service -> GitHub -> selecciona el repo.
3) Run command:
   `python -m uvicorn main:app --host 0.0.0.0 --port $PORT`
4) Cuando te dé una URL, prueba:
   `https://TU-URL/api/health`  -> debe devolver {"ok": true}

## Conectar con Netlify
En tu web de Netlify:
- O pegas esa URL cuando te la pida el editor (sin /api y sin slash final)
- O editas el archivo `_redirects` del front:
  `/api/*  https://TU-URL/api/:splat  200`
