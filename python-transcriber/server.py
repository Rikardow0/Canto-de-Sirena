"""
Servidor local/desplegable en Python para transcribir videos y audios
para Cantos de Sirena (GitHub Pages / local).

Ejecución local:
    pip install -r requirements.txt
    uvicorn server:app --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import hmac
import os
import tempfile
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from faster_whisper import WhisperModel

# ---------------------------------------------------------------------------
# Configuración mediante variables de entorno (sin credenciales hardcodeadas)
# ---------------------------------------------------------------------------
WHISPER_MODEL_NAME = os.getenv("WHISPER_MODEL", "base")
WHISPER_DEVICE = os.getenv("WHISPER_DEVICE", "auto")
WHISPER_COMPUTE_TYPE = os.getenv("WHISPER_COMPUTE_TYPE", "int8")
TRANSCRIBER_TOKEN = os.getenv("TRANSCRIBER_TOKEN", "").strip()
MAX_UPLOAD_MB = max(1, int(os.getenv("MAX_UPLOAD_MB", "200")))
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024

DEFAULT_ORIGINS = (
    "http://localhost:3000,"
    "http://127.0.0.1:3000,"
    "http://localhost:5500,"
    "http://127.0.0.1:5500,"
    "http://localhost:8080"
)
RAW_ORIGINS = os.getenv("ALLOWED_ORIGINS", DEFAULT_ORIGINS)
ALLOWED_ORIGINS = [origin.strip() for origin in RAW_ORIGINS.split(",") if origin.strip()]

ALLOWED_EXTENSIONS = {
    ".mp4",
    ".mov",
    ".mkv",
    ".webm",
    ".avi",
    ".m4v",
    ".mp3",
    ".wav",
    ".m4a",
    ".ogg",
    ".flac",
}

app = FastAPI(
    title="Cantos de Sirena — Transcriptor de Videos (Python)",
    version="1.0.0",
)

# Seguridad CORS: nunca usar "*" cuando hay autenticación configurada
cors_origins = ALLOWED_ORIGINS if ALLOWED_ORIGINS else ["http://localhost:3000"]
if TRANSCRIBER_TOKEN and "*" in cors_origins:
    raise RuntimeError(
        "Configuración insegura: ALLOWED_ORIGINS no puede ser '*' cuando TRANSCRIBER_TOKEN está activo. "
        "Define el origen exacto de tu sitio en GitHub Pages (ej. https://tuusuario.github.io)."
    )

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

_model_instance: Optional[WhisperModel] = None


def get_whisper_model() -> WhisperModel:
    global _model_instance
    if _model_instance is None:
        _model_instance = WhisperModel(
            WHISPER_MODEL_NAME,
            device=WHISPER_DEVICE,
            compute_type=WHISPER_COMPUTE_TYPE,
        )
    return _model_instance


def verify_token(authorization: Optional[str] = Header(default=None)) -> None:
    """Valida el token Bearer en tiempo constante cuando TRANSCRIBER_TOKEN está configurado."""
    if not TRANSCRIBER_TOKEN:
        return
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail="Falta el token de autorización Bearer en la solicitud.",
        )
    provided = authorization[len("Bearer ") :].strip()
    if not hmac.compare_digest(provided, TRANSCRIBER_TOKEN):
        raise HTTPException(
            status_code=403,
            detail="Token de acceso inválido para el servidor de transcripción.",
        )


def extract_safe_extension(filename: Optional[str]) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        allowed_str = ", ".join(sorted(ALLOWED_EXTENSIONS))
        raise HTTPException(
            status_code=400,
            detail=f"Formato no permitido ({ext or 'sin extensión'}). Usa: {allowed_str}.",
        )
    return ext


@app.get("/health")
def health_check(_: None = Depends(verify_token)) -> dict:
    return {
        "status": "ok",
        "service": "cantos-de-sirena-python-transcriber",
        "model": WHISPER_MODEL_NAME,
        "maxUploadMb": MAX_UPLOAD_MB,
        "authRequired": bool(TRANSCRIBER_TOKEN),
    }


@app.post("/transcribe")
async def transcribe_video(
    file: UploadFile = File(...),
    language: Optional[str] = Form(default=None),
    _: None = Depends(verify_token),
) -> dict:
    safe_ext = extract_safe_extension(file.filename)
    lang_code = (language or "").strip().lower()
    if lang_code in ("", "auto"):
        lang_code = None
    elif len(lang_code) > 8 or not lang_code.replace("-", "").isalpha():
        raise HTTPException(status_code=400, detail="Código de idioma inválido.")

    temp_path: Optional[Path] = None
    total_bytes = 0

    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=safe_ext) as tmp:
            temp_path = Path(tmp.name)
            while True:
                chunk = await file.read(1024 * 1024)  # Leer en bloques de 1 MB
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"El archivo supera el límite máximo permitido de {MAX_UPLOAD_MB} MB.",
                    )
                tmp.write(chunk)

        if total_bytes == 0:
            raise HTTPException(status_code=400, detail="El archivo subido está vacío.")

        model = get_whisper_model()
        segments, info = model.transcribe(
            str(temp_path),
            language=lang_code,
            vad_filter=True,
            beam_size=5,
        )

        paragraphs = []
        segment_count = 0
        for seg in segments:
            cleaned = (seg.text or "").strip()
            if cleaned:
                paragraphs.append(cleaned)
                segment_count += 1

        transcript_text = " ".join(paragraphs).strip()
        if not transcript_text:
            raise HTTPException(
                status_code=422,
                detail="No se detectó voz audible en el video o audio enviado.",
            )

        base_title = Path(file.filename or "Video transcrito").stem.strip() or "Video transcrito"
        return {
            "title": base_title,
            "text": transcript_text,
            "language": getattr(info, "language", lang_code or "es"),
            "duration": round(float(getattr(info, "duration", 0.0) or 0.0), 1),
            "segmentsCount": segment_count,
        }
    finally:
        await file.close()
        if temp_path and temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass
