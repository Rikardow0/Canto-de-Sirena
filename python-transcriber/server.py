"""
Servidor local/desplegable en Python para transcribir videos y audios
para Cantos de Sirena (GitHub Pages / local).

Ejecución local:
    pip install -r requirements.txt
    uvicorn server:app --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import array
import hmac
import html
import ipaddress
import json
import math
import os
import random
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from faster_whisper import WhisperModel
from pydantic import BaseModel
from starlette.background import BackgroundTask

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
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Webhook-Secret"],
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


def verify_webhook_auth(
    authorization: Optional[str] = Header(default=None),
    x_webhook_secret: Optional[str] = Header(default=None, alias="X-Webhook-Secret"),
) -> None:
    """Valida autenticación para Zapier/bandeja automática vía Bearer o X-Webhook-Secret."""
    if not TRANSCRIBER_TOKEN:
        return
    provided = ""
    if authorization and authorization.startswith("Bearer "):
        provided = authorization[len("Bearer ") :].strip()
    elif x_webhook_secret:
        provided = x_webhook_secret.strip()
    else:
        raise HTTPException(
            status_code=401,
            detail="Falta el token (Authorization: Bearer o X-Webhook-Secret) para el activador automático.",
        )
    if not hmac.compare_digest(provided, TRANSCRIBER_TOKEN):
        raise HTTPException(
            status_code=403,
            detail="Token de acceso inválido para el activador automático.",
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


DEFAULT_MALE_SPEAKER_NAMES = ["Rikardo", "Raul", "Ike", "Alexis"]
DEFAULT_FEMALE_SPEAKER_NAMES = ["Luna", "Ela"]

_KNOWN_FEMALE_FIRST_NAMES = {
    "luna", "ela", "ana", "laura", "sofia", "maria", "carmen", "elena",
    "paula", "valeria", "camila", "lucia", "daniela", "sara", "clara",
    "andrea", "natalia", "carolina", "isabela", "isabel", "valentina",
    "gabriela", "mariana", "claudia", "patricia", "rosa", "diana", "marta",
    "alicia", "julia", "monica", "veronica", "silvia", "beatriz", "adriana",
    "alejandra", "fernanda", "victoria", "renata", "regina", "jimena",
    "angela", "teresa", "raquel", "irene", "olga", "eva", "ines", "noemi",
    "rocio", "pilar", "belen", "marisol", "lourdes", "lorena", "esther",
    "miriam", "karen", "jessica", "melissa", "vanessa", "carla", "nuria",
    "alba", "emma", "mia", "zoe", "helena", "sabina", "paulina", "paloma",
}

_KNOWN_MALE_FIRST_NAMES = {
    "rikardo", "raul", "ike", "alexis", "carlos", "juan", "pedro", "luis",
    "diego", "andres", "miguel", "jose", "david", "jorge", "pablo", "sergio",
    "daniel", "alejandro", "fernando", "ricardo", "javier", "manuel",
    "antonio", "francisco", "hector", "oscar", "victor", "mateo", "santiago",
    "sebastian", "nicolas", "tomas", "gabriel", "rafael", "eduardo",
    "roberto", "alberto", "alvaro", "adrian", "hugo", "mario", "ivan",
    "ruben", "martin", "lucas", "marcos", "emilio", "enrique", "cesar",
    "felipe", "guillermo", "julian", "cristian", "bruno", "angel", "leo",
    "samuel", "esteban", "mauricio", "rodrigo", "camilo", "fabian", "gustavo",
    "omar", "ramon", "arturo", "armando", "ignacio", "borja", "luca",
}


def _strip_accents_lower(text: str) -> str:
    replacements = str.maketrans("áéíóúüñÁÉÍÓÚÜÑ", "aeiouunaeiouun")
    return (text or "").translate(replacements).lower().strip()


def infer_speaker_gender(name: Optional[str]) -> str:
    """Infiere 'male' o 'female' a partir del nombre del hablante."""
    cleaned = _strip_accents_lower(name or "")
    if not cleaned:
        return "male"
    tokens = [tok.strip(".,;:-") for tok in cleaned.split() if tok.strip(".,;:-")]
    if not tokens:
        return "male"
    if tokens[0] in ("dra", "sra", "srta", "dona"):
        return "female"
    if tokens[0] in ("dr", "sr", "don"):
        return "male"
    first = tokens[0]
    if first in _KNOWN_FEMALE_FIRST_NAMES:
        return "female"
    if first in _KNOWN_MALE_FIRST_NAMES:
        return "male"
    if len(first) >= 3 and first.endswith("a") and first not in ("luca", "joshua", "borja", "bautista", "ezra"):
        return "female"
    return "male"


class DefaultSpeakerNamePicker:
    """Selecciona aleatoriamente nombres por defecto diferenciados entre hombres y mujeres sin repetir."""

    def __init__(self, exclude_names: Optional[list[str]] = None) -> None:
        self.used: set[str] = {_strip_accents_lower(n) for n in (exclude_names or []) if n}
        self.male_pool = list(DEFAULT_MALE_SPEAKER_NAMES)
        self.female_pool = list(DEFAULT_FEMALE_SPEAKER_NAMES)
        random.shuffle(self.male_pool)
        random.shuffle(self.female_pool)
        self._alt_order = ["male", "female"] if random.random() < 0.5 else ["female", "male"]
        self._alt_idx = 0

    def _pop_from(self, pool: list[str]) -> Optional[str]:
        while pool:
            candidate = pool.pop()
            key = _strip_accents_lower(candidate)
            if key not in self.used:
                self.used.add(key)
                return candidate
        return None

    def pick(self, preferred_gender: Optional[str] = None, fallback_num: int = 1) -> tuple[str, str]:
        gender = preferred_gender if preferred_gender in ("male", "female") else self._alt_order[self._alt_idx % 2]
        self._alt_idx += 1

        if gender == "female":
            chosen = self._pop_from(self.female_pool)
            if chosen:
                return chosen, "female"
            alt = self._pop_from(self.male_pool)
            if alt:
                return alt, "male"
        else:
            chosen = self._pop_from(self.male_pool)
            if chosen:
                return chosen, "male"
            alt = self._pop_from(self.female_pool)
            if alt:
                return alt, "female"

        return f"Hablante {fallback_num}", gender


def parse_speaker_names(raw: Optional[str]) -> list[str]:
    """Limpia y limita la lista de nombres de hablantes proporcionada por el usuario."""
    if not raw:
        return []
    names: list[str] = []
    seen: set[str] = set()
    for part in re.split(r"[,;\n]+", raw):
        cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", part).strip()
        cleaned = re.sub(r"\s{2,}", " ", cleaned)[:40]
        if cleaned and cleaned.lower() not in seen:
            names.append(cleaned)
            seen.add(cleaned.lower())
        if len(names) >= 8:
            break
    return names


def _extract_pcm_16k_mono(input_path: Path) -> Optional[array.array]:
    """Extrae audio PCM 16 kHz mono (hasta ~16 min) con ffmpeg para diferenciar timbres de voz."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return None
    pcm_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pcm") as tmp_pcm:
            pcm_path = Path(tmp_pcm.name)
        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(input_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "s16le",
            str(pcm_path),
        ]
        subprocess.run(cmd, check=True, capture_output=True, timeout=120)
        max_bytes = 32 * 1024 * 1024  # ~16 minutos a 16 kHz 16-bit mono
        raw_bytes = pcm_path.read_bytes()[:max_bytes]
        if len(raw_bytes) < 3200:
            return None
        usable_len = len(raw_bytes) - (len(raw_bytes) % 2)
        samples = array.array("h")
        samples.frombytes(raw_bytes[:usable_len])
        return samples
    except (subprocess.SubprocessError, OSError):
        return None
    finally:
        _safe_unlink(pcm_path)


def _segment_acoustic_features(
    samples: array.array, start_s: float, end_s: float, sr: int = 16000
) -> Optional[tuple[float, float, float]]:
    """Calcula firma acústica ligera (cruces por cero, brillo espectral y energía RMS)."""
    start_idx = max(0, int(start_s * sr))
    end_idx = min(len(samples), int(end_s * sr))
    if end_idx - start_idx < 800:
        return None
    # Analizar hasta 4 segundos del segmento para mantener baja latencia
    max_window = 4 * sr
    if end_idx - start_idx > max_window:
        mid = (start_idx + end_idx) // 2
        start_idx = max(0, mid - max_window // 2)
        end_idx = min(len(samples), start_idx + max_window)

    step = 2  # Submuestreo 2x para velocidad en Python puro
    n = 0
    zero_crossings = 0
    sum_abs = 0.0
    sum_diff = 0.0
    sum_sq = 0.0
    prev = samples[start_idx] / 32768.0
    for idx in range(start_idx + step, end_idx, step):
        val = samples[idx] / 32768.0
        if (val >= 0.0 and prev < 0.0) or (val < 0.0 and prev >= 0.0):
            zero_crossings += 1
        sum_abs += abs(val)
        sum_diff += abs(val - prev)
        sum_sq += val * val
        prev = val
        n += 1

    if n < 100:
        return None
    zcr = zero_crossings / n
    spectral_tilt = sum_diff / (sum_abs + 1e-6)
    rms_log = math.log1p(math.sqrt(sum_sq / n) * 10.0)
    return (zcr, spectral_tilt, rms_log)


def assign_speakers_to_segments(
    raw_segments: list[dict],
    custom_names: list[str],
    pcm_samples: Optional[array.array] = None,
    num_speakers: int = 0,
) -> tuple[list[dict], list[dict]]:
    """Agrupa segmentos por voz (firma acústica + pausas) y asigna nombres diferenciados."""
    if not raw_segments:
        return [], []

    if 2 <= num_speakers <= 8:
        target_k = min(num_speakers, len(raw_segments))
    elif len(custom_names) >= 2:
        target_k = min(len(custom_names), len(raw_segments), 8)
    elif len(raw_segments) == 1:
        target_k = 1
    else:
        target_k = 2

    cluster_indices: list[int] = [0] * len(raw_segments)

    if target_k > 1:
        features: list[Optional[tuple[float, float, float]]] = []
        if pcm_samples is not None:
            for seg in raw_segments:
                features.append(_segment_acoustic_features(pcm_samples, seg["start"], seg["end"]))

        valid_indices = [i for i, feat in enumerate(features) if feat is not None]
        if len(valid_indices) >= target_k:
            # Normalización Z-score
            means = [
                sum(features[i][d] for i in valid_indices) / len(valid_indices)  # type: ignore[index]
                for d in range(3)
            ]
            stds = []
            for d in range(3):
                var = sum((features[i][d] - means[d]) ** 2 for i in valid_indices) / len(valid_indices)  # type: ignore[index]
                stds.append(math.sqrt(var) or 1.0)

            norm_vecs: dict[int, tuple[float, float, float]] = {
                i: (
                    (features[i][0] - means[0]) / stds[0],  # type: ignore[index]
                    (features[i][1] - means[1]) / stds[1],  # type: ignore[index]
                    (features[i][2] - means[2]) / stds[2],  # type: ignore[index]
                )
                for i in valid_indices
            }

            def dist_sq(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
                return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2

            # Inicialización determinista por puntos más alejados
            centroids: list[tuple[float, float, float]] = [norm_vecs[valid_indices[0]]]
            while len(centroids) < target_k:
                best_idx = max(
                    valid_indices,
                    key=lambda idx: min(dist_sq(norm_vecs[idx], c) for c in centroids),
                )
                centroids.append(norm_vecs[best_idx])

            assigned: dict[int, int] = {}
            for _ in range(12):
                changed = False
                for idx in valid_indices:
                    vec = norm_vecs[idx]
                    best_c = min(range(target_k), key=lambda c: dist_sq(vec, centroids[c]))
                    if assigned.get(idx) != best_c:
                        assigned[idx] = best_c
                        changed = True
                if not changed:
                    break
                for c in range(target_k):
                    members = [norm_vecs[i] for i in valid_indices if assigned.get(i) == c]
                    if members:
                        centroids[c] = (
                            sum(m[0] for m in members) / len(members),
                            sum(m[1] for m in members) / len(members),
                            sum(m[2] for m in members) / len(members),
                        )

            last_c = 0
            for i in range(len(raw_segments)):
                if i in assigned:
                    last_c = assigned[i]
                cluster_indices[i] = last_c

            # Suavizado ligero para segmentos breves aislados sin pausa
            for i in range(1, len(raw_segments) - 1):
                dur = raw_segments[i]["end"] - raw_segments[i]["start"]
                gap_prev = raw_segments[i]["start"] - raw_segments[i - 1]["end"]
                if (
                    dur < 1.2
                    and gap_prev < 0.35
                    and cluster_indices[i - 1] == cluster_indices[i + 1]
                    and cluster_indices[i] != cluster_indices[i - 1]
                ):
                    cluster_indices[i] = cluster_indices[i - 1]
        else:
            # Respaldo basado en pausas conversacionales cuando no hay muestras PCM
            current = 0
            cluster_indices[0] = 0
            for i in range(1, len(raw_segments)):
                gap = raw_segments[i]["start"] - raw_segments[i - 1]["end"]
                if gap >= 0.75:
                    current = (current + 1) % target_k
                cluster_indices[i] = current

    # Estimar tendencia de género por brillo acústico (ZCR + spectral tilt) cuando hay PCM
    cluster_gender_hints: dict[int, str] = {}
    if target_k > 1 and pcm_samples is not None:
        cluster_brightness: dict[int, list[float]] = {}
        for idx, seg in enumerate(raw_segments):
            feat = _segment_acoustic_features(pcm_samples, seg["start"], seg["end"])
            if feat is not None:
                raw_c = cluster_indices[idx]
                cluster_brightness.setdefault(raw_c, []).append(feat[0] + feat[1])
        if len(cluster_brightness) >= 2:
            avg_by_cluster = {
                c: sum(vals) / len(vals) for c, vals in cluster_brightness.items() if vals
            }
            sorted_clusters = sorted(avg_by_cluster.items(), key=lambda kv: kv[1])
            split_at = max(1, len(sorted_clusters) // 2)
            for pos, (c_id, _score) in enumerate(sorted_clusters):
                cluster_gender_hints[c_id] = "male" if pos < split_at else "female"

    # Re-etiquetar en orden de primera aparición (S1, S2, ...)
    order_map: dict[int, int] = {}
    speakers_list: list[dict] = []
    labeled_segments: list[dict] = []
    name_picker = DefaultSpeakerNamePicker(exclude_names=custom_names)

    for idx, seg in enumerate(raw_segments):
        raw_c = cluster_indices[idx]
        if raw_c not in order_map:
            speaker_num = len(order_map) + 1
            order_map[raw_c] = speaker_num
            speaker_id = f"S{speaker_num}"
            if speaker_num - 1 < len(custom_names):
                speaker_name = custom_names[speaker_num - 1]
                speaker_gender = infer_speaker_gender(speaker_name)
            else:
                hinted_gender = cluster_gender_hints.get(raw_c)
                speaker_name, speaker_gender = name_picker.pick(
                    preferred_gender=hinted_gender,
                    fallback_num=speaker_num,
                )
            speakers_list.append({"id": speaker_id, "name": speaker_name, "gender": speaker_gender})

        speaker_num = order_map[raw_c]
        speaker_info = speakers_list[speaker_num - 1]
        labeled_segments.append(
            {
                "id": idx,
                "speakerId": speaker_info["id"],
                "speaker": speaker_info["name"],
                "speakerGender": speaker_info["gender"],
                "start": round(float(seg["start"]), 2),
                "end": round(float(seg["end"]), 2),
                "text": seg["text"],
            }
        )

    return labeled_segments, speakers_list


def format_diarized_transcript(labeled_segments: list[dict]) -> str:
    """Combina turnos contiguos del mismo hablante en párrafos con 'Nombre: texto'."""
    turns: list[tuple[str, list[str]]] = []
    for seg in labeled_segments:
        speaker = seg["speaker"]
        text = seg["text"]
        if turns and turns[-1][0] == speaker:
            turns[-1][1].append(text)
        else:
            turns.append((speaker, [text]))
    return "\n\n".join(f"{speaker}: {' '.join(parts)}" for speaker, parts in turns).strip()


@app.post("/transcribe")
async def transcribe_video(
    file: UploadFile = File(...),
    language: Optional[str] = Form(default=None),
    diarize: bool = Form(default=False),
    speaker_names: Optional[str] = Form(default=None),
    num_speakers: int = Form(default=0),
    _: None = Depends(verify_token),
) -> dict:
    safe_ext = extract_safe_extension(file.filename)
    lang_code = (language or "").strip().lower()
    if lang_code in ("", "auto"):
        lang_code = None
    elif len(lang_code) > 8 or not lang_code.replace("-", "").isalpha():
        raise HTTPException(status_code=400, detail="Código de idioma inválido.")

    if num_speakers < 0 or num_speakers > 8:
        raise HTTPException(status_code=400, detail="El número de personas debe estar entre 0 y 8.")

    parsed_names = parse_speaker_names(speaker_names)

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

        raw_segments: list[dict] = []
        paragraphs: list[str] = []
        for seg in segments:
            cleaned = (seg.text or "").strip()
            if cleaned:
                paragraphs.append(cleaned)
                raw_segments.append(
                    {
                        "start": float(getattr(seg, "start", 0.0) or 0.0),
                        "end": float(getattr(seg, "end", 0.0) or 0.0),
                        "text": cleaned,
                    }
                )

        plain_text = " ".join(paragraphs).strip()
        if not plain_text:
            raise HTTPException(
                status_code=422,
                detail="No se detectó voz audible en el video o audio enviado.",
            )

        if diarize:
            pcm_samples = _extract_pcm_16k_mono(temp_path)
            labeled_segments, speakers_list = assign_speakers_to_segments(
                raw_segments,
                parsed_names,
                pcm_samples=pcm_samples,
                num_speakers=num_speakers,
            )
            transcript_text = format_diarized_transcript(labeled_segments)
        else:
            if parsed_names:
                default_speaker = parsed_names[0]
                default_gender = infer_speaker_gender(default_speaker)
            else:
                default_speaker, default_gender = DefaultSpeakerNamePicker().pick(fallback_num=1)
            speakers_list = [{"id": "S1", "name": default_speaker, "gender": default_gender}]
            labeled_segments = [
                {
                    "id": idx,
                    "speakerId": "S1",
                    "speaker": default_speaker,
                    "speakerGender": default_gender,
                    "start": round(seg["start"], 2),
                    "end": round(seg["end"], 2),
                    "text": seg["text"],
                }
                for idx, seg in enumerate(raw_segments)
            ]
            transcript_text = plain_text

        base_title = Path(file.filename or "Video transcrito").stem.strip() or "Video transcrito"
        return {
            "title": base_title,
            "text": transcript_text,
            "plainText": plain_text,
            "language": getattr(info, "language", lang_code or "es"),
            "duration": round(float(getattr(info, "duration", 0.0) or 0.0), 1),
            "segmentsCount": len(raw_segments),
            "diarized": bool(diarize),
            "speakers": speakers_list,
            "segments": labeled_segments,
        }
    finally:
        await file.close()
        if temp_path and temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


OUTPUT_AUDIO_PROFILES = {
    "mp3": {
        "media_type": "audio/mpeg",
        "codec_args": ["-vn", "-acodec", "libmp3lame", "-b:a", "192k"],
    },
    "m4a": {
        "media_type": "audio/mp4",
        "codec_args": ["-vn", "-acodec", "aac", "-b:a", "192k"],
    },
    "wav": {
        "media_type": "audio/wav",
        "codec_args": ["-vn", "-acodec", "pcm_s16le", "-ar", "44100", "-ac", "2"],
    },
}


def sanitize_download_stem(filename: Optional[str]) -> str:
    stem = Path(filename or "audio").stem
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "_", stem).strip("._-")
    return (cleaned or "audio")[:64]


def _safe_unlink(path: Optional[Path]) -> None:
    if path and path.exists():
        try:
            path.unlink()
        except OSError:
            pass


@app.post("/convert-audio")
async def convert_video_to_audio(
    file: UploadFile = File(...),
    output_format: str = Form(default="mp3"),
    _: None = Depends(verify_token),
) -> FileResponse:
    safe_ext = extract_safe_extension(file.filename)
    fmt = (output_format or "mp3").strip().lower()
    if fmt not in OUTPUT_AUDIO_PROFILES:
        raise HTTPException(
            status_code=400,
            detail="Formato de audio no permitido. Elige mp3, m4a o wav.",
        )

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise HTTPException(
            status_code=503,
            detail="ffmpeg no está instalado en el servidor Python. Instálalo para convertir videos a audio.",
        )

    input_path: Optional[Path] = None
    output_path: Optional[Path] = None
    total_bytes = 0

    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=safe_ext) as tmp_in:
            input_path = Path(tmp_in.name)
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"El archivo supera el límite máximo permitido de {MAX_UPLOAD_MB} MB.",
                    )
                tmp_in.write(chunk)

        if total_bytes == 0:
            raise HTTPException(status_code=400, detail="El archivo subido está vacío.")

        with tempfile.NamedTemporaryFile(delete=False, suffix=f".{fmt}") as tmp_out:
            output_path = Path(tmp_out.name)

        profile = OUTPUT_AUDIO_PROFILES[fmt]
        cmd = [
            ffmpeg_bin,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(input_path),
            *profile["codec_args"],
            str(output_path),
        ]

        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=300)
        except subprocess.TimeoutExpired:
            raise HTTPException(
                status_code=504,
                detail="La conversión superó el tiempo máximo permitido (5 minutos).",
            )
        except subprocess.CalledProcessError as exc:
            err_msg = (exc.stderr or b"").decode("utf-8", errors="ignore").strip()
            raise HTTPException(
                status_code=422,
                detail=f"No se pudo extraer audio del video. {err_msg[:180]}".strip(),
            )

        if not output_path.exists() or output_path.stat().st_size == 0:
            raise HTTPException(
                status_code=422,
                detail="El video no contiene una pista de audio válida.",
            )

        download_name = f"{sanitize_download_stem(file.filename)}.{fmt}"
        final_output = output_path
        output_path = None  # La limpieza ocurre al terminar de enviar la respuesta
        return FileResponse(
            path=str(final_output),
            media_type=profile["media_type"],
            filename=download_name,
            background=BackgroundTask(_safe_unlink, final_output),
        )
    finally:
        await file.close()
        _safe_unlink(input_path)
        _safe_unlink(output_path)


# ---------------------------------------------------------------------------
# Conversión desde enlace (sin descarga de YouTube: subtítulos públicos +
# enlaces HTTPS directos a archivos multimedia con protección SSRF estricta)
# ---------------------------------------------------------------------------
YOUTUBE_ALLOWED_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "youtu.be",
    "music.youtube.com",
}
YOUTUBE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{11}$")
CONTENT_TYPE_EXT_MAP = {
    "video/mp4": ".mp4",
    "video/quicktime": ".mov",
    "video/x-matroska": ".mkv",
    "video/webm": ".webm",
    "video/x-msvideo": ".avi",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/ogg": ".ogg",
    "audio/flac": ".flac",
}


class TranscribeUrlRequest(BaseModel):
    url: str
    language: Optional[str] = "es"
    diarize: bool = True
    speaker_names: Optional[str] = None
    num_speakers: int = 0


def extract_youtube_video_id(raw_url: str) -> Optional[str]:
    """Extrae y valida el ID de 11 caracteres solo de dominios oficiales de YouTube."""
    parsed = urllib.parse.urlparse((raw_url or "").strip())
    if parsed.scheme not in ("http", "https"):
        return None
    host = (parsed.hostname or "").lower()
    if host not in YOUTUBE_ALLOWED_HOSTS:
        return None

    candidate = ""
    path_parts = [p for p in (parsed.path or "").split("/") if p]
    if host == "youtu.be":
        candidate = path_parts[0] if path_parts else ""
    else:
        qs = urllib.parse.parse_qs(parsed.query)
        if "v" in qs and qs["v"]:
            candidate = qs["v"][0]
        elif len(path_parts) >= 2 and path_parts[0] in ("shorts", "embed", "live"):
            candidate = path_parts[1]

    if YOUTUBE_ID_PATTERN.fullmatch(candidate):
        return candidate
    return None


def _fetch_youtube_public_title(video_id: str) -> str:
    """Obtiene únicamente el título público del video mediante el oEmbed oficial de YouTube."""
    if not YOUTUBE_ID_PATTERN.fullmatch(video_id):
        return "Video de YouTube"
    oembed_url = (
        f"https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={video_id}&format=json"
    )
    req = urllib.request.Request(oembed_url, headers={"User-Agent": "CantosDeSirena/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read(65536).decode("utf-8", errors="ignore"))
            title = str(data.get("title") or "").strip()
            return title[:120] if title else "Video de YouTube"
    except Exception:
        return "Video de YouTube"


def _fetch_youtube_public_captions(video_id: str, lang_code: Optional[str]) -> tuple[list[dict], str]:
    """Obtiene subtítulos/transcripción pública de YouTube sin descargar el archivo de video."""
    try:
        from youtube_transcript_api import YouTubeTranscriptApi  # type: ignore[import-not-found]
    except ImportError:
        raise HTTPException(
            status_code=503,
            detail=(
                "Falta instalar 'youtube-transcript-api' en el servidor Python. "
                "Ejecuta: pip install -r requirements.txt"
            ),
        )

    preferred_langs: list[str] = []
    if lang_code:
        preferred_langs.append(lang_code)
        if "-" in lang_code:
            preferred_langs.append(lang_code.split("-")[0])
    for fallback in ("es", "es-419", "es-ES", "en"):
        if fallback not in preferred_langs:
            preferred_langs.append(fallback)

    try:
        if hasattr(YouTubeTranscriptApi, "fetch"):
            api = YouTubeTranscriptApi()
            fetched = api.fetch(video_id, languages=preferred_langs)
            detected_lang = getattr(fetched, "language_code", lang_code or "es")
            items = list(fetched)
        else:
            items = YouTubeTranscriptApi.get_transcript(video_id, languages=preferred_langs)
            detected_lang = lang_code or "es"
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=(
                "No se encontraron subtítulos públicos disponibles para este enlace de YouTube. "
                f"Detalle: {str(exc)[:140]}"
            ),
        )

    raw_segments: list[dict] = []
    for entry in items:
        text_raw = entry.get("text", "") if isinstance(entry, dict) else getattr(entry, "text", "")
        start_val = entry.get("start", 0.0) if isinstance(entry, dict) else getattr(entry, "start", 0.0)
        dur_val = entry.get("duration", 0.0) if isinstance(entry, dict) else getattr(entry, "duration", 0.0)

        cleaned = html.unescape(str(text_raw or "")).replace("\n", " ").strip()
        cleaned = re.sub(r"\s{2,}", " ", cleaned)
        if not cleaned:
            continue
        start_f = float(start_val or 0.0)
        end_f = start_f + max(0.2, float(dur_val or 0.0))
        raw_segments.append({"start": start_f, "end": end_f, "text": cleaned})

    if not raw_segments:
        raise HTTPException(
            status_code=422,
            detail="La transcripción pública del video está vacía.",
        )
    return raw_segments, str(detected_lang or "es")


def assign_speakers_from_captions(
    raw_segments: list[dict],
    custom_names: list[str],
    num_speakers: int = 0,
) -> tuple[list[dict], list[dict]]:
    """Diferencia personas en subtítulos usando marcas de cambio (>>, -, Nombre:) y pausas."""
    if not raw_segments:
        return [], []

    target_k = (
        min(num_speakers, 8)
        if 2 <= num_speakers <= 8
        else (min(len(custom_names), 8) if len(custom_names) >= 2 else 2)
    )

    labeled: list[dict] = []
    speakers_by_key: dict[str, dict] = {}
    speakers_list: list[dict] = []
    name_picker = DefaultSpeakerNamePicker(exclude_names=custom_names)

    def get_or_create_speaker(slot_idx: int, explicit_name: Optional[str] = None) -> dict:
        key = f"name:{explicit_name.lower()}" if explicit_name else f"slot:{slot_idx}"
        if key not in speakers_by_key:
            num = len(speakers_list) + 1
            sp_id = f"S{num}"
            if explicit_name:
                sp_name = explicit_name[:40]
                sp_gender = infer_speaker_gender(sp_name)
                name_picker.used.add(_strip_accents_lower(sp_name))
            elif slot_idx < len(custom_names):
                sp_name = custom_names[slot_idx]
                sp_gender = infer_speaker_gender(sp_name)
            else:
                sp_name, sp_gender = name_picker.pick(fallback_num=num)
            sp_obj = {"id": sp_id, "name": sp_name, "gender": sp_gender}
            speakers_by_key[key] = sp_obj
            speakers_list.append(sp_obj)
        return speakers_by_key[key]

    current_slot = 0
    explicit_prefix_re = re.compile(r"^([A-ZÁÉÍÓÚÑ][A-Za-zÁÉÍÓÚáéíóúÑñ .'-]{1,26}):\s+(.+)$")

    for idx, seg in enumerate(raw_segments):
        text = seg["text"]
        explicit_name: Optional[str] = None

        match = explicit_prefix_re.match(text)
        if match and len(match.group(1).split()) <= 3:
            explicit_name = match.group(1).strip()
            text = match.group(2).strip()
        else:
            has_turn_cue = text.startswith(">>") or text.startswith("- ") or text.startswith("— ")
            if has_turn_cue:
                text = re.sub(r"^(?:>>|-|—)\s*", "", text).strip()
                if idx > 0:
                    current_slot = (current_slot + 1) % target_k
            elif idx > 0:
                gap = seg["start"] - raw_segments[idx - 1]["end"]
                if gap >= 0.9:
                    current_slot = (current_slot + 1) % target_k

        if not text:
            continue

        sp = get_or_create_speaker(current_slot, explicit_name=explicit_name)
        labeled.append(
            {
                "id": len(labeled),
                "speakerId": sp["id"],
                "speaker": sp["name"],
                "speakerGender": sp["gender"],
                "start": round(float(seg["start"]), 2),
                "end": round(float(seg["end"]), 2),
                "text": text,
            }
        )

    return labeled, speakers_list


def _validate_public_https_url(raw_url: str) -> urllib.parse.ParseResult:
    """Valida que una URL externa sea HTTPS pública y bloquea direcciones privadas/loopback/metadatos."""
    parsed = urllib.parse.urlparse((raw_url or "").strip())
    if parsed.scheme != "https":
        raise HTTPException(
            status_code=400,
            detail="Los enlaces directos a archivos deben usar HTTPS (https://...).",
        )
    if parsed.username or parsed.password:
        raise HTTPException(status_code=400, detail="No se permiten credenciales incrustadas en la URL.")
    if parsed.port not in (None, 443):
        raise HTTPException(status_code=400, detail="Solo se permite el puerto HTTPS estándar (443).")

    host = (parsed.hostname or "").strip().lower()
    if not host or host in ("localhost",) or host.endswith((".local", ".internal", ".localhost")):
        raise HTTPException(status_code=400, detail="El destino del enlace no está permitido.")

    try:
        addr_infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise HTTPException(status_code=400, detail="No se pudo resolver el dominio del enlace.")

    if not addr_infos:
        raise HTTPException(status_code=400, detail="El dominio del enlace no devolvió direcciones válidas.")

    for info in addr_infos:
        ip_str = info[4][0]
        ip_obj = ipaddress.ip_address(ip_str)
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
            or not ip_obj.is_global
        ):
            raise HTTPException(
                status_code=400,
                detail="Por seguridad se bloquean direcciones internas o privadas.",
            )

    return parsed


class _SafeHttpsRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Revalida cada salto de redirección contra la política anti-SSRF (máx. 3 saltos)."""

    max_redirections = 3

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        _validate_public_https_url(resolved)
        return super().redirect_request(req, fp, code, msg, headers, resolved)


def _download_public_media_to_temp(raw_url: str) -> tuple[Path, str]:
    """Descarga un archivo de audio/video directo público HTTPS con tope de tamaño y timeout."""
    parsed = _validate_public_https_url(raw_url)
    path_ext = Path(urllib.parse.unquote(parsed.path)).suffix.lower()
    opener = urllib.request.build_opener(_SafeHttpsRedirectHandler)
    req = urllib.request.Request(
        parsed.geturl(),
        headers={"User-Agent": "CantosDeSirena/1.0"},
    )

    temp_path: Optional[Path] = None
    try:
        with opener.open(req, timeout=30) as resp:
            content_type = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            ext = CONTENT_TYPE_EXT_MAP.get(content_type) or (
                path_ext if path_ext in ALLOWED_EXTENSIONS else ""
            )
            if not ext:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "El enlace no apunta a un archivo de audio o video compatible "
                        "(usa un enlace de YouTube o un archivo directo .mp4/.mp3/.m4a/.wav/.webm)."
                    ),
                )

            total_bytes = 0
            with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
                temp_path = Path(tmp.name)
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > MAX_UPLOAD_BYTES:
                        raise HTTPException(
                            status_code=413,
                            detail=f"El archivo del enlace supera el límite de {MAX_UPLOAD_MB} MB.",
                        )
                    tmp.write(chunk)

            if total_bytes == 0:
                raise HTTPException(status_code=400, detail="El archivo del enlace está vacío.")

            title = Path(urllib.parse.unquote(parsed.path)).stem.strip() or "Audio desde enlace"
            return temp_path, title[:120]
    except HTTPException:
        _safe_unlink(temp_path)
        raise
    except urllib.error.HTTPError as exc:
        _safe_unlink(temp_path)
        raise HTTPException(
            status_code=502,
            detail=f"No se pudo acceder al enlace remoto (HTTP {exc.code}).",
        )
    except Exception:
        _safe_unlink(temp_path)
        raise HTTPException(
            status_code=502,
            detail="No se pudo leer el archivo multimedia desde el enlace proporcionado.",
        )


def _process_url_to_transcript(
    raw_url: str,
    *,
    language: str = "es",
    diarize: bool = True,
    speaker_names: str = "",
    num_speakers: int = 0,
) -> dict:
    """Procesa un enlace de YouTube (subtítulos públicos) o audio/video HTTPS directo sin descargas restringidas."""
    cleaned_url = (raw_url or "").strip()
    if not cleaned_url:
        raise HTTPException(status_code=400, detail="Ingresa un enlace válido.")

    lang_code = (language or "").strip().lower()
    if lang_code in ("", "auto"):
        lang_code = None
    elif len(lang_code) > 8 or not lang_code.replace("-", "").isalpha():
        raise HTTPException(status_code=400, detail="Código de idioma inválido.")

    if num_speakers < 0 or num_speakers > 8:
        raise HTTPException(status_code=400, detail="El número de personas debe estar entre 0 y 8.")

    parsed_names = parse_speaker_names(speaker_names)

    # 1. Enlace de YouTube -> solo subtítulos públicos (sin descargar video ni usar cookies)
    youtube_id = extract_youtube_video_id(cleaned_url)
    if youtube_id:
        raw_segments, detected_lang = _fetch_youtube_public_captions(youtube_id, lang_code)
        title = _fetch_youtube_public_title(youtube_id)
        plain_text = " ".join(seg["text"] for seg in raw_segments).strip()
        duration = round(float(raw_segments[-1]["end"]), 1) if raw_segments else 0.0

        if diarize:
            labeled_segments, speakers_list = assign_speakers_from_captions(
                raw_segments,
                parsed_names,
                num_speakers=num_speakers,
            )
            transcript_text = format_diarized_transcript(labeled_segments)
        else:
            if parsed_names:
                default_speaker = parsed_names[0]
                default_gender = infer_speaker_gender(default_speaker)
            else:
                default_speaker, default_gender = DefaultSpeakerNamePicker().pick(fallback_num=1)
            speakers_list = [{"id": "S1", "name": default_speaker, "gender": default_gender}]
            labeled_segments = [
                {
                    "id": idx,
                    "speakerId": "S1",
                    "speaker": default_speaker,
                    "speakerGender": default_gender,
                    "start": round(seg["start"], 2),
                    "end": round(seg["end"], 2),
                    "text": seg["text"],
                }
                for idx, seg in enumerate(raw_segments)
            ]
            transcript_text = plain_text

        return {
            "title": title,
            "text": transcript_text,
            "plainText": plain_text,
            "language": detected_lang,
            "duration": duration,
            "segmentsCount": len(labeled_segments),
            "diarized": bool(diarize),
            "sourceMode": "youtube-captions",
            "speakers": speakers_list,
            "segments": labeled_segments,
        }

    # 2. Enlace directo HTTPS a un archivo de audio/video público
    temp_path: Optional[Path] = None
    try:
        temp_path, media_title = _download_public_media_to_temp(cleaned_url)
        model = get_whisper_model()
        segments, info = model.transcribe(
            str(temp_path),
            language=lang_code,
            vad_filter=True,
            beam_size=5,
        )

        raw_segments = []
        paragraphs = []
        for seg in segments:
            cleaned = (seg.text or "").strip()
            if cleaned:
                paragraphs.append(cleaned)
                raw_segments.append(
                    {
                        "start": float(getattr(seg, "start", 0.0) or 0.0),
                        "end": float(getattr(seg, "end", 0.0) or 0.0),
                        "text": cleaned,
                    }
                )

        plain_text = " ".join(paragraphs).strip()
        if not plain_text:
            raise HTTPException(
                status_code=422,
                detail="No se detectó voz audible en el archivo del enlace.",
            )

        if diarize:
            pcm_samples = _extract_pcm_16k_mono(temp_path)
            labeled_segments, speakers_list = assign_speakers_to_segments(
                raw_segments,
                parsed_names,
                pcm_samples=pcm_samples,
                num_speakers=num_speakers,
            )
            transcript_text = format_diarized_transcript(labeled_segments)
        else:
            if parsed_names:
                default_speaker = parsed_names[0]
                default_gender = infer_speaker_gender(default_speaker)
            else:
                default_speaker, default_gender = DefaultSpeakerNamePicker().pick(fallback_num=1)
            speakers_list = [{"id": "S1", "name": default_speaker, "gender": default_gender}]
            labeled_segments = [
                {
                    "id": idx,
                    "speakerId": "S1",
                    "speaker": default_speaker,
                    "speakerGender": default_gender,
                    "start": round(seg["start"], 2),
                    "end": round(seg["end"], 2),
                    "text": seg["text"],
                }
                for idx, seg in enumerate(raw_segments)
            ]
            transcript_text = plain_text

        return {
            "title": media_title,
            "text": transcript_text,
            "plainText": plain_text,
            "language": getattr(info, "language", lang_code or "es"),
            "duration": round(float(getattr(info, "duration", 0.0) or 0.0), 1),
            "segmentsCount": len(raw_segments),
            "diarized": bool(diarize),
            "sourceMode": "direct-media",
            "speakers": speakers_list,
            "segments": labeled_segments,
        }
    finally:
        _safe_unlink(temp_path)


@app.post("/transcribe-url")
def transcribe_from_url(
    body: TranscribeUrlRequest,
    _: None = Depends(verify_token),
) -> dict:
    return _process_url_to_transcript(
        body.url,
        language=body.language,
        diarize=body.diarize,
        speaker_names=body.speaker_names,
        num_speakers=body.num_speakers,
    )


# ---------------------------------------------------------------------------
# Activador automático estilo Zapier (Webhook POST + Bandeja automática)
# ---------------------------------------------------------------------------
_INBOX_LOCK = threading.Lock()
MAX_INBOX_ITEMS = 100
MAX_WEBHOOK_TEXT_CHARS = 250_000
INBOX_ITEM_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{4,64}$")


def _get_inbox_file_path() -> Path:
    data_dir = Path(__file__).resolve().parent / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / "inbox.json"


def _load_inbox_items_locked() -> list[dict]:
    path = _get_inbox_file_path()
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, list) else []
    except Exception:
        return []


def _save_inbox_items_locked(items: list[dict]) -> None:
    path = _get_inbox_file_path()
    trimmed = items[-MAX_INBOX_ITEMS:]
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(trimmed, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, path)


def _append_inbox_item(item: dict) -> dict:
    with _INBOX_LOCK:
        items = _load_inbox_items_locked()
        items.append(item)
        _save_inbox_items_locked(items)
    return item


def _list_inbox_items() -> list[dict]:
    with _INBOX_LOCK:
        items = _load_inbox_items_locked()
    return list(reversed(items))


def _delete_inbox_item(item_id: str) -> bool:
    with _INBOX_LOCK:
        items = _load_inbox_items_locked()
        filtered = [entry for entry in items if entry.get("id") != item_id]
        if len(filtered) == len(items):
            return False
        _save_inbox_items_locked(filtered)
        return True


class ZapierWebhookRequest(BaseModel):
    title: str = ""
    text: str = ""
    body: str = ""
    content: str = ""
    url: str = ""
    video_url: str = ""
    source: str = "zapier"
    language: str = "es"
    diarize: bool = True
    speaker_names: str = ""
    num_speakers: int = 0


def _sanitize_short_label(value: str, fallback: str, max_len: int = 120) -> str:
    cleaned = re.sub(r"[\r\n\t]+", " ", (value or "")).strip()
    return cleaned[:max_len] if cleaned else fallback


@app.post("/webhook/zapier")
def receive_zapier_webhook(
    payload: ZapierWebhookRequest,
    _: None = Depends(verify_webhook_auth),
) -> dict:
    """
    Recibe una acción Webhook POST desde Zapier (o Make/n8n/Shortcuts),
    procesa enlaces de video/audio o texto directo y los deja listos en la bandeja
    automática de Cantos de Sirena sin pasar por WhatsApp.
    """
    source_name = _sanitize_short_label(payload.source, "zapier", max_len=48)
    raw_url = (payload.url or payload.video_url or "").strip()
    raw_text = (payload.text or payload.body or payload.content or "").strip()

    if not raw_url and not raw_text:
        raise HTTPException(
            status_code=400,
            detail="Envía al menos un campo 'text' (o 'body'/'content') o un enlace 'url' / 'video_url'.",
        )

    if len(raw_text) > MAX_WEBHOOK_TEXT_CHARS:
        raise HTTPException(
            status_code=413,
            detail=f"El texto excede el límite permitido ({MAX_WEBHOOK_TEXT_CHARS} caracteres).",
        )

    speakers_list: list[dict] = []
    source_mode = "webhook-text"
    detected_lang = (payload.language or "es").strip() or "es"
    resolved_title = _sanitize_short_label(payload.title, "", max_len=120)
    final_text = raw_text

    if raw_url and not raw_text:
        transcript = _process_url_to_transcript(
            raw_url,
            language=payload.language,
            diarize=payload.diarize,
            speaker_names=payload.speaker_names,
            num_speakers=payload.num_speakers,
        )
        final_text = transcript["text"]
        speakers_list = transcript.get("speakers", [])
        source_mode = transcript.get("sourceMode", "webhook-url")
        detected_lang = transcript.get("language", detected_lang)
        if not resolved_title:
            resolved_title = _sanitize_short_label(transcript.get("title", ""), "Nota automática", max_len=120)
    else:
        if not resolved_title:
            first_line = final_text.splitlines()[0].strip() if final_text else ""
            resolved_title = _sanitize_short_label(first_line[:68], f"Nota desde {source_name}", max_len=120)

    word_count = len(re.findall(r"\S+", final_text))
    item_id = f"zap_{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}"
    created_at = int(time.time() * 1000)

    record = {
        "id": item_id,
        "title": resolved_title,
        "text": final_text,
        "source": source_name,
        "sourceMode": source_mode,
        "language": detected_lang,
        "speakers": speakers_list,
        "wordCount": word_count,
        "createdAt": created_at,
    }
    _append_inbox_item(record)

    return {
        "status": "queued",
        "id": item_id,
        "title": resolved_title,
        "source": source_name,
        "sourceMode": source_mode,
        "wordCount": word_count,
        "createdAt": created_at,
    }


@app.get("/inbox")
def list_automated_inbox(_: None = Depends(verify_webhook_auth)) -> dict:
    """Devuelve los elementos pendientes enviados por Zapier para sincronizarlos en el celular o PC."""
    items = _list_inbox_items()
    return {
        "items": items,
        "count": len(items),
    }


@app.delete("/inbox/{item_id}")
def acknowledge_inbox_item(
    item_id: str,
    _: None = Depends(verify_webhook_auth),
) -> dict:
    """Elimina de la cola un elemento una vez que Cantos de Sirena lo guardó en IndexedDB."""
    if not INBOX_ITEM_ID_RE.match(item_id or ""):
        raise HTTPException(status_code=400, detail="Identificador de elemento inválido.")
    removed = _delete_inbox_item(item_id)
    if not removed:
        raise HTTPException(status_code=404, detail="El elemento ya no existe en la bandeja.")
    return {"status": "deleted", "id": item_id}



