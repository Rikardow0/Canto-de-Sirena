# Transcriptor de Videos en Python para Cantos de Sirena

Este microservicio en Python (**FastAPI + faster-whisper**) recibe videos o audios desde `index.html` (incluso cuando está publicado en **GitHub Pages**), transcribe la voz a texto y la devuelve lista para escucharse como nota de voz en *Cantos de Sirena*.

## Requisitos previos
- Python 3.10 o superior
- `ffmpeg` instalado en tu sistema (requerido para extraer el audio de archivos `.mp4`, `.mov`, `.mkv`, `.webm`, etc.)

## 1. Instalación y ejecución local
```bash
cd python-transcriber
python -m venv .venv
source .venv/bin/activate   # En Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Define tu origen permitido (tu URL de GitHub Pages o `http://localhost:3000`) y ejecuta el servidor:

```bash
export ALLOWED_ORIGINS="http://localhost:3000,https://tuusuario.github.io"
export TRANSCRIBER_TOKEN="elige-una-clave-privada"
uvicorn server:app --host 0.0.0.0 --port 8000
```

## 2. Conectar con Cantos de Sirena (GitHub Pages)
1. Abre **Cantos de Sirena** (`index.html` local o publicado en GitHub Pages).
2. Toca **Ajustes** → sección **Transcripción de videos (Python)**.
3. Escribe la URL de tu servidor (por ejemplo `http://localhost:8000` en local, o tu URL HTTPS si lo despliegas en Render, Railway, Fly.io o un túnel HTTPS como Cloudflare Tunnel).
4. Si definiste `TRANSCRIBER_TOKEN`, ingrésalo en el campo de token y pulsa **Probar conexión**.
5. Ve a la pestaña **Video (Python)** en *Nueva nota de voz*, selecciona tu video y pulsa **Transcribir y crear nota**.

> **Nota sobre HTTPS en GitHub Pages:** si abres la web desde `https://tuusuario.github.io` en el celular, el navegador exige que tu servidor Python también responda por **HTTPS** (por ejemplo mediante Render, Railway o Cloudflare Tunnel). En tu propia PC, `http://localhost:8000` funciona directo sin certificado.
