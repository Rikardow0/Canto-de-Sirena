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
5. Ve a la pestaña **Video** en *Nueva nota de voz*, selecciona **Subir archivo** o **Desde enlace** y elige:
   - **Desde enlace** (`POST /transcribe-url`): pega un enlace de YouTube (lee únicamente los subtítulos públicos con `youtube-transcript-api`, sin descargar el video) o un enlace HTTPS directo a un archivo `.mp4`/`.mp3`/`.m4a`/`.wav` público para convertirlo directo a texto con nombres diferenciados y escucharlo con voces.
   - **Convertir a audio** (para archivos subidos): extrae y descarga el sonido en `.mp3`, `.m4a` (vía `ffmpeg` en Python) o `.wav`.
   - **Convertir a texto**: transcribe diferenciando personas con nombres (`Ana:`, `Carlos:`, etc.), edita o reasigna nombres en vivo, copia/descarga en `.txt` o escúchalo como nota de voz interactiva.

## 3. Activador automático con Zapier (sin enviarte nada por WhatsApp)
Para unir varios procesos en una sola tubería automática, crea un Zap con la estructura estándar de Zapier:
1. **Trigger (Activador):** correo nuevo en Gmail, enlace guardado en Google Sheets/Notion, archivo nuevo en Google Drive o video nuevo en un canal.
2. **Action (Webhooks by Zapier → POST):**
   - **URL:** `https://tu-servidor-python/webhook/zapier`
   - **Headers:** `X-Webhook-Secret: <tu TRANSCRIBER_TOKEN>` (o `Authorization: Bearer <token>`)
   - **JSON:** `{"title": "Resumen", "text": "..."}` o `{"url": "https://www.youtube.com/watch?v=...", "language": "es", "diarize": true}`
3. **Bandeja automática (`GET /inbox` y `DELETE /inbox/{id}`):** cada vez que abres *Cantos de Sirena* (o cada 30 s con el activador encendido en la pestaña **Automatizar**), la app descarga tus notas listas para escuchar sin internet y las limpia de la cola.

> **Nota sobre HTTPS en GitHub Pages:** si abres la web desde `https://tuusuario.github.io` en el celular, el navegador exige que tu servidor Python también responda por **HTTPS** (por ejemplo mediante Render, Railway o Cloudflare Tunnel). En tu propia PC, `http://localhost:8000` funciona directo sin certificado.
