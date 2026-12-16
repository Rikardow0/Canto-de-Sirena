import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';

function loadCantosCore() {
  const htmlPath = path.resolve(process.cwd(), 'index.html');
  const html = fs.readFileSync(htmlPath, 'utf8');
  const scriptMatches = [...html.matchAll(/<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)<\/script>/gi)];
  assert.ok(scriptMatches.length > 0, 'Expected inline <script> block in index.html');
  const inlineCode = scriptMatches[scriptMatches.length - 1][1];

  const sandbox: Record<string, unknown> = {
    console,
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    Date,
    Math,
    URL,
    Blob,
    ArrayBuffer,
    DataView,
    Uint8Array,
    Float32Array,
    Int16Array,
    Promise,
    Error,
    Number,
    String,
    Array,
    Object,
    JSON,
    FormData,
    navigator: {},
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;

  vm.runInNewContext(inlineCode, sandbox);
  return (sandbox as any).__CantosCore;
}

const core = loadCantosCore();
const {
  DocumentProcessor,
  VideoTranscriber,
  VideoAudioConverter,
  TranscriptFormatter,
  NativeTTSEngine,
  PlayerController,
} = core;

test('DocumentProcessor.sanitizeText replaces URLs, strips decorative bars, and preserves title pauses', () => {
  const input = [
    'Capítulo Uno',
    '=========================',
    'Visita https://ejemplo.org/ruta/muy/larga?param=123&otro=456 para más detalles.',
    '*** --- ___',
    'También revisa www.cantosdesirena.dev/guia   con   espacios   extra.',
  ].join('\n');

  const clean = DocumentProcessor.sanitizeText(input);
  assert.ok(clean.includes('Capítulo Uno.'), 'Short heading should get a natural pause period');
  assert.ok(!clean.includes('https://'), 'Long URL must be replaced');
  assert.ok(!clean.includes('www.cantosdesirena.dev'), 'www URL must be replaced');
  assert.equal((clean.match(/enlace web/g) || []).length, 2, 'Both URLs should become "enlace web"');
  assert.ok(!clean.includes('==='), 'Repeated decorative === must be removed');
  assert.ok(!clean.includes('***'), 'Repeated decorative *** must be removed');
  assert.ok(!clean.includes('   '), 'Extra spaces must be normalized');
});

test('DocumentProcessor.chunkText splits long prose into 160-220 char chunks without splitting words', () => {
  const longText = [
    'La navegación nocturna requiere atención constante a las corrientes marinas y al pulso del viento sobre la cubierta.',
    'Cada frase del cuaderno de bitácora debe escucharse con claridad, manteniendo pausas naturales que permitan comprender las ideas sin fatiga.',
    'Cuando un documento extenso se divide en fragmentos equilibrados, el sintetizador de voz responde de forma instantánea incluso en teléfonos de gama media.',
    'Además, el usuario puede avanzar, retroceder o tocar cualquier barra de la onda sonora para ubicarse en el pasaje exacto que necesita repasar.'
  ].join(' ');

  const chunks: string[] = DocumentProcessor.chunkText(longText, 160, 220);
  assert.ok(chunks.length >= 2, 'Long text must produce multiple chunks');
  for (const chunk of chunks) {
    assert.ok(chunk.length <= 220, `Chunk exceeded 220 chars: ${chunk.length}`);
  }
  // Verify all words are preserved intact
  const originalWords = longText.split(/\s+/).join(' ');
  const rejoinedWords = chunks.join(' ').split(/\s+/).join(' ');
  assert.equal(rejoinedWords, originalWords);
});

test('DocumentProcessor.isLegacyDocFile detects .doc extension and OLE2 header', () => {
  assert.equal(DocumentProcessor.isLegacyDocFile({ name: 'informe.doc' }), true);
  assert.equal(DocumentProcessor.isLegacyDocFile({ name: 'informe.docx' }), false);
  assert.equal(DocumentProcessor.isLegacyDocFile({ name: 'notas.txt' }), false);
  assert.equal(
    DocumentProcessor.isLegacyDocFile({ name: 'disfrazado.docx' }, new Uint8Array([0xd0, 0xcf, 0x11, 0xe0])),
    true
  );
  assert.equal(
    DocumentProcessor.isLegacyDocFile({ name: 'valido.docx' }, new Uint8Array([0x50, 0x4b, 0x03, 0x04])),
    false
  );
});

test('NativeTTSEngine.sortVoices prioritizes LatAm Spanish and General Spanish first', () => {
  const unsorted = [
    { name: 'English US', lang: 'en-US', localService: true },
    { name: 'Spanish Spain', lang: 'es-ES', localService: true },
    { name: 'French', lang: 'fr-FR', localService: true },
    { name: 'Spanish Mexico', lang: 'es-MX', localService: true },
    { name: 'Spanish Colombia', lang: 'es-CO', localService: true },
    { name: 'Spanish LatAm', lang: 'es-419', localService: true },
    { name: 'Spanish US', lang: 'es-US', localService: true },
  ];

  const sorted = Array.from(NativeTTSEngine.sortVoices(unsorted), (v: any) => v.lang);
  assert.deepEqual(sorted, ['es-CO', 'es-419', 'es-MX', 'es-US', 'es-ES', 'en-US', 'fr-FR']);
});

test('PlayerController anti-overlap sessionId ignores stale onEnd and supports on-the-fly speed cycling', () => {
  const calls: Array<{ text: string; rate: number; onEnd: () => void }> = [];
  let stopCount = 0;

  const mockEngine = {
    speakChunk(text: string, opts: any) {
      calls.push({ text, rate: opts.rate, onEnd: opts.onEnd });
    },
    stop() {
      stopCount += 1;
    },
    pause() {},
    resume() {},
  };

  const savedProgress: Array<[string, number]> = [];
  const controller = new PlayerController({
    nativeEngine: mockEngine,
    neuralEngine: mockEngine,
    onProgressSave: (id: string, idx: number) => savedProgress.push([id, idx]),
  });

  const doc = DocumentProcessor.buildDocumentPayload(
    'Primera oración de prueba para verificar el controlador. Segunda oración para comprobar avance. Tercera oración final.',
    'Prueba de sesión',
    'paste'
  );
  // Ensure 3 explicit chunks for deterministic testing
  doc.chunks = ['Uno dos tres.', 'Cuatro cinco seis.', 'Siete ocho nueve.'];
  doc.wordCount = 9;

  controller.loadDocument(doc, false);
  assert.equal(controller.rate, 1.25, 'Default speed must start at 1.25x');

  controller.play();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].rate, 1.25);

  const staleOnEnd = calls[0].onEnd;

  // Cycle speed on the fly while playing -> must cancel and restart same chunk at 1.5x
  const nextSpeed = controller.cycleSpeed();
  assert.equal(nextSpeed, 1.5);
  assert.equal(controller.currentChunkIndex, 0, 'Speed change must keep same chunk index');
  assert.equal(calls.length, 2, 'Should relaunch current chunk with new rate');
  assert.equal(calls[1].rate, 1.5);
  assert.ok(stopCount >= 2, 'Must cleanly stop active utterance before relaunching');

  // Fire stale onEnd from the old 1.25x utterance -> must be completely ignored!
  staleOnEnd();
  assert.equal(controller.currentChunkIndex, 0, 'Stale onEnd from previous sessionId must be ignored');
  assert.equal(calls.length, 2, 'Stale onEnd must not trigger overlapping speakChunk');

  // Now fire valid onEnd from active session -> advances to chunk 1 and saves progress
  calls[1].onEnd();
  assert.equal(controller.currentChunkIndex, 1);
  assert.equal(calls.length, 3);
  assert.deepEqual(savedProgress[savedProgress.length - 1], [doc.id, 1]);

  // Verify full speed cycle wraps 1.5 -> 1.75 -> 2 -> 1 -> 1.25
  controller.pause();
  assert.equal(controller.cycleSpeed(), 1.75);
  assert.equal(controller.cycleSpeed(), 2);
  assert.equal(controller.cycleSpeed(), 1);
  assert.equal(controller.cycleSpeed(), 1.25);
});

test('PlayerController calculates duration at 150 WPM dynamically adjusted by speed', () => {
  const mockEngine = { speakChunk() {}, stop() {}, pause() {}, resume() {} };
  const controller = new PlayerController({
    nativeEngine: mockEngine,
    neuralEngine: mockEngine,
  });

  // 150 words at 1.0x = 60 seconds (01:00); at 2.0x = 30 seconds (00:30)
  const words150 = Array.from({ length: 150 }, (_, i) => `palabra${i}`).join(' ');
  controller.loadDocument({
    id: 'doc_duration',
    title: 'Duración',
    chunks: [words150],
    wordCount: 150,
    currentChunkIndex: 0,
  });

  controller.setRate(1);
  assert.equal(controller.getDurationStats().totalFormatted, '01:00');

  controller.setRate(2);
  assert.equal(controller.getDurationStats().totalFormatted, '00:30');

  controller.setRate(1.25);
  // 150 words / (150 * 1.25 / 60) = 48 seconds -> 00:48
  assert.equal(controller.getDurationStats().totalFormatted, '00:48');
});

test('VideoTranscriber validates URLs and media files strictly', () => {
  assert.equal(
    VideoTranscriber.normalizeBaseUrl('https://mi-transcriptor.onrender.com///'),
    'https://mi-transcriptor.onrender.com'
  );
  assert.throws(() => VideoTranscriber.normalizeBaseUrl(''), /Configura primero/);
  assert.throws(() => VideoTranscriber.normalizeBaseUrl('javascript:alert(1)'), /http:\/\/ o https:\/\//);

  assert.doesNotThrow(() => VideoTranscriber.validateMediaFile({ name: 'clase.mp4', type: 'video/mp4', size: 1024 }));
  assert.throws(() => VideoTranscriber.validateMediaFile({ name: 'malware.exe', type: 'application/octet-stream', size: 512 }), /Formato no compatible/);
  assert.throws(() => VideoTranscriber.validateMediaFile({ name: 'vacio.mp4', type: 'video/mp4', size: 0 }), /vacío/);
});

test('VideoTranscriber sends Bearer token on checkHealth and transcribe and handles errors', async () => {
  const captured: Array<{ url: string; init: any }> = [];
  const fakeFetch = async (url: string, init: any) => {
    captured.push({ url, init });
    if (url.endsWith('/health')) {
      return {
        ok: true,
        status: 200,
        async json() {
          return { status: 'ok', model: 'base' };
        },
      };
    }
    return {
      ok: true,
      status: 200,
      async json() {
        return {
          title: 'Clase grabada',
          text: 'Esta es una transcripción generada por el servidor Python con Whisper.',
          language: 'es',
          duration: 14.5,
          segmentsCount: 2,
        };
      },
    };
  };

  const health = await VideoTranscriber.checkHealth('http://localhost:8000/', 'mi-token-secreto', fakeFetch);
  assert.equal(health.model, 'base');
  assert.equal(captured[0].url, 'http://localhost:8000/health');
  assert.equal(captured[0].init.headers.Authorization, 'Bearer mi-token-secreto');

  const sampleBlob = new Blob(['fake-mp4-bytes'], { type: 'video/mp4' });
  Object.defineProperty(sampleBlob, 'name', { value: 'demo.mp4' });

  const result = await VideoTranscriber.transcribe(sampleBlob, {
    baseUrl: 'http://localhost:8000',
    token: 'mi-token-secreto',
    language: 'es',
    fetchImpl: fakeFetch,
  });

  assert.equal(captured[1].url, 'http://localhost:8000/transcribe');
  assert.equal(captured[1].init.method, 'POST');
  assert.equal(captured[1].init.headers.Authorization, 'Bearer mi-token-secreto');
  assert.equal(result.title, 'Clase grabada');
  assert.ok(result.text.includes('servidor Python'));

  // Verify 401 surfaces clear error
  await assert.rejects(
    () =>
      VideoTranscriber.transcribe(sampleBlob, {
        baseUrl: 'http://localhost:8000',
        fetchImpl: async () => ({
          ok: false,
          status: 401,
          async json() {
            return { detail: 'Token inválido' };
          },
        }),
      }),
    /Token inválido/
  );
});

test('VideoAudioConverter.encodeWavFromChannels produces valid 16-bit PCM RIFF/WAVE bytes', () => {
  const left = new Float32Array([0, 0.5, -0.5, 1.2, -1.5]);
  const right = new Float32Array([0, -0.25, 0.25, 1.0, -1.0]);
  const wavBuffer: ArrayBuffer = VideoAudioConverter.encodeWavFromChannels([left, right], 44100);

  // 44-byte header + 5 frames * 2 channels * 2 bytes = 64 bytes
  assert.equal(wavBuffer.byteLength, 44 + 5 * 2 * 2);
  const view = new DataView(wavBuffer);
  const readTag = (offset: number) =>
    String.fromCharCode(
      view.getUint8(offset),
      view.getUint8(offset + 1),
      view.getUint8(offset + 2),
      view.getUint8(offset + 3)
    );

  assert.equal(readTag(0), 'RIFF');
  assert.equal(readTag(8), 'WAVE');
  assert.equal(readTag(12), 'fmt ');
  assert.equal(readTag(36), 'data');
  assert.equal(view.getUint16(20, true), 1); // PCM
  assert.equal(view.getUint16(22, true), 2); // Stereo
  assert.equal(view.getUint32(24, true), 44100); // Sample rate
  assert.equal(view.getUint16(34, true), 16); // Bits per sample
  assert.equal(view.getUint32(40, true), 20); // Data payload bytes

  // Clamped +1.2 -> 32767 (frame 3 left), -1.5 -> -32768 (frame 4 left)
  assert.equal(view.getInt16(44 + 3 * 4, true), 32767);
  assert.equal(view.getInt16(44 + 4 * 4, true), -32768);
});

test('VideoAudioConverter.convertViaPython sends output_format, Bearer token, and validates errors', async () => {
  const captured: Array<{ url: string; init: any }> = [];
  const fakeFetch = async (url: string, init: any) => {
    captured.push({ url, init });
    return {
      ok: true,
      status: 200,
      async blob() {
        return new Blob([new Uint8Array([0x49, 0x44, 0x33, 0x03])], { type: 'audio/mpeg' });
      },
    };
  };

  const sampleVideo = new Blob(['fake-video-bytes'], { type: 'video/mp4' });
  Object.defineProperty(sampleVideo, 'name', { value: 'Clase de Física.mp4' });

  const converted = await VideoAudioConverter.convertViaPython(sampleVideo, {
    baseUrl: 'http://localhost:8000/',
    token: 'tok-audio-123',
    format: 'mp3',
    title: 'Clase de Física',
    fetchImpl: fakeFetch,
  });

  assert.equal(captured[0].url, 'http://localhost:8000/convert-audio');
  assert.equal(captured[0].init.method, 'POST');
  assert.equal(captured[0].init.headers.Authorization, 'Bearer tok-audio-123');
  assert.equal(captured[0].init.body.get('output_format'), 'mp3');
  assert.equal(converted.filename, 'Clase-de-Fisica.mp3');
  assert.equal(converted.format, 'mp3');
  assert.equal(converted.mode, 'python');
  assert.equal(converted.blob.size, 4);

  // Rejects disallowed format
  await assert.rejects(
    () =>
      VideoAudioConverter.convertViaPython(sampleVideo, {
        baseUrl: 'http://localhost:8000',
        format: 'exe',
        fetchImpl: fakeFetch,
      }),
    /Formato de audio no permitido/
  );

  // Surfaces 503 when FFmpeg is missing on server
  await assert.rejects(
    () =>
      VideoAudioConverter.convertViaPython(sampleVideo, {
        baseUrl: 'http://localhost:8000',
        format: 'm4a',
        fetchImpl: async () => ({
          ok: false,
          status: 503,
          async json() {
            return { detail: 'FFmpeg no está instalado en el servidor Python.' };
          },
        }),
      }),
    /FFmpeg no está instalado/
  );
});

test('TranscriptFormatter differentiates speakers by name, supports live renaming, reassignment, and timestamps', () => {
  assert.deepEqual(
    Array.from(TranscriptFormatter.parseSpeakerNames(' Ana, Carlos ; Ana , Dra. Sofía \n')),
    ['Ana', 'Carlos', 'Dra. Sofía']
  );

  const normalized = TranscriptFormatter.normalizeTranscriptResult(
    {
      title: 'Entrevista radial',
      text: 'Hablante 1: Bienvenidos.\n\nHablante 2: Gracias por invitarme.',
      language: 'es',
      duration: 18,
      diarized: true,
      speakers: [
        { id: 'S1', name: 'Hablante 1' },
        { id: 'S2', name: 'Hablante 2' },
      ],
      segments: [
        { id: 0, speakerId: 'S1', speaker: 'Hablante 1', start: 0, end: 3.5, text: 'Bienvenidos al programa.' },
        { id: 1, speakerId: 'S1', speaker: 'Hablante 1', start: 3.6, end: 6.2, text: 'Hoy hablamos de ciencia.' },
        { id: 2, speakerId: 'S2', speaker: 'Hablante 2', start: 7.5, end: 11.0, text: 'Muchas gracias por invitarme.' },
      ],
    },
    { customNamesRaw: 'Ana, Carlos', differentiateSpeakers: true }
  );

  // Adjacent S1 segments merge cleanly under "Ana:"
  const textDefault = TranscriptFormatter.formatAsText(normalized);
  assert.equal(
    textDefault,
    'Ana: Bienvenidos al programa. Hoy hablamos de ciencia.\n\nCarlos: Muchas gracias por invitarme.'
  );

  // Live rename S1 -> "Dra. Sofía" updates output immediately
  normalized.speakers = TranscriptFormatter.renameSpeaker(normalized.speakers, 'S1', 'Dra. Sofía');
  normalized.includeTimestamps = true;
  const textTimed = TranscriptFormatter.formatAsText(normalized);
  assert.equal(
    textTimed,
    '[00:00] Dra. Sofía: Bienvenidos al programa. Hoy hablamos de ciencia.\n\n[00:07] Carlos: Muchas gracias por invitarme.'
  );

  // Reassign segment 2 from Carlos (S2) back to Dra. Sofía (S1)
  normalized.segments = TranscriptFormatter.cycleTurnSpeaker(normalized.segments, normalized.speakers, [2]);
  normalized.includeTimestamps = false;
  assert.equal(
    TranscriptFormatter.formatAsText(normalized),
    'Dra. Sofía: Bienvenidos al programa. Hoy hablamos de ciencia. Muchas gracias por invitarme.'
  );
});

test('VideoTranscriber.transcribe sends diarize and speaker_names form fields to Python', async () => {
  const captured: Array<{ body: FormData }> = [];
  const sampleVideo = new Blob(['fake-video'], { type: 'video/mp4' });
  Object.defineProperty(sampleVideo, 'name', { value: 'dialogo.mp4' });

  const res = await VideoTranscriber.transcribe(sampleVideo, {
    baseUrl: 'http://localhost:8000',
    language: 'es',
    diarize: true,
    speakerNames: 'Ana, Carlos',
    fetchImpl: async (_url: string, init: any) => {
      captured.push({ body: init.body });
      return {
        ok: true,
        status: 200,
        async json() {
          return {
            title: 'dialogo',
            text: 'Ana: Hola.\n\nCarlos: Qué tal.',
            plainText: 'Hola. Qué tal.',
            diarized: true,
            speakers: [
              { id: 'S1', name: 'Ana' },
              { id: 'S2', name: 'Carlos' },
            ],
            segments: [
              { id: 0, speakerId: 'S1', speaker: 'Ana', start: 0, end: 2, text: 'Hola.' },
              { id: 1, speakerId: 'S2', speaker: 'Carlos', start: 3, end: 5, text: 'Qué tal.' },
            ],
          };
        },
      };
    },
  });

  assert.equal(captured[0].body.get('diarize'), 'true');
  assert.equal(captured[0].body.get('speaker_names'), 'Ana, Carlos');
  assert.equal(res.diarized, true);
  assert.equal(res.speakers.length, 2);
  assert.equal(res.segments.length, 2);
});

test('VideoTranscriber.validateVideoLink and transcribeUrl validate links and call /transcribe-url', async () => {
  assert.equal(
    VideoTranscriber.validateVideoLink('https://www.youtube.com/watch?v=dQw4w9WgXcQ').isYouTube,
    true
  );
  assert.equal(
    VideoTranscriber.validateVideoLink('https://cdn.ejemplo.org/clase.mp3').isYouTube,
    false
  );
  assert.throws(() => VideoTranscriber.validateVideoLink('javascript:alert(1)'), /https:\/\/ o http:\/\//);
  assert.throws(() => VideoTranscriber.validateVideoLink('http://ejemplo.org/clase.mp4'), /deben usar https:\/\//);

  const captured: Array<{ url: string; init: any }> = [];
  const res = await VideoTranscriber.transcribeUrl('https://youtu.be/dQw4w9WgXcQ', {
    baseUrl: 'http://localhost:8000/',
    token: 'tok-link',
    language: 'es',
    diarize: true,
    speakerNames: 'Ana, Carlos',
    fetchImpl: async (url: string, init: any) => {
      captured.push({ url, init });
      return {
        ok: true,
        status: 200,
        async json() {
          return {
            title: 'Charla pública',
            text: 'Ana: Hola.\n\nCarlos: Bienvenidos.',
            plainText: 'Hola. Bienvenidos.',
            diarized: true,
            sourceMode: 'youtube-captions',
            speakers: [
              { id: 'S1', name: 'Ana' },
              { id: 'S2', name: 'Carlos' },
            ],
            segments: [
              { id: 0, speakerId: 'S1', speaker: 'Ana', start: 0, end: 3, text: 'Hola.' },
              { id: 1, speakerId: 'S2', speaker: 'Carlos', start: 4, end: 7, text: 'Bienvenidos.' },
            ],
          };
        },
      };
    },
  });

  assert.equal(captured[0].url, 'http://localhost:8000/transcribe-url');
  assert.equal(captured[0].init.headers.Authorization, 'Bearer tok-link');
  const sentBody = JSON.parse(captured[0].init.body);
  assert.equal(sentBody.url, 'https://youtu.be/dQw4w9WgXcQ');
  assert.equal(sentBody.diarize, true);
  assert.equal(sentBody.speaker_names, 'Ana, Carlos');
  assert.equal(res.sourceMode, 'youtube-captions');
  assert.equal(res.speakers.length, 2);
});

test('PlayerController assigns distinct speakerIndex values to different named speakers during playback', () => {
  const spokenCalls: Array<{ text: string; speakerIndex: number }> = [];
  const mockEngine = {
    speakChunk(text: string, opts: any) {
      spokenCalls.push({ text, speakerIndex: opts.speakerIndex });
    },
    stop() {},
    pause() {},
    resume() {},
  };

  const controller = new PlayerController({
    nativeEngine: mockEngine,
    neuralEngine: mockEngine,
  });

  controller.loadDocument({
    id: 'doc_speakers',
    title: 'Diálogo',
    chunks: [
      'Ana: Hola, empezamos el episodio.',
      'Continuamos con la introducción.',
      '[00:05] Carlos: Muchas gracias por invitarme.',
      'Ana: Gracias a ti por venir.',
    ],
    wordCount: 20,
    currentChunkIndex: 0,
  });

  assert.equal(controller.getSpeakerIndexForChunk(0), 0);
  assert.equal(controller.getSpeakerIndexForChunk(1), 0); // Continues Ana
  assert.equal(controller.getSpeakerIndexForChunk(2), 1); // Carlos gets speaker index 1
  assert.equal(controller.getSpeakerIndexForChunk(3), 0); // Back to Ana

  controller.seekToChunk(2);
  controller.play();
  assert.equal(spokenCalls[spokenCalls.length - 1].speakerIndex, 1);
  controller.stop();
});

test('TranscriptFormatter assigns random differentiated male/female default names when no custom names are given', () => {
  const maleSet = new Set(['Rikardo', 'Raul', 'Ike', 'Alexis']);
  const femaleSet = new Set(['Luna', 'Ela']);
  const allDefaults = new Set([...maleSet, ...femaleSet]);

  let seq = 0;
  const deterministicRng = () => {
    const values = [0.2, 0.75, 0.4, 0.1, 0.9, 0.3, 0.6];
    const v = values[seq % values.length];
    seq += 1;
    return v;
  };

  const normalized = TranscriptFormatter.normalizeTranscriptResult(
    {
      title: 'Conversación sin nombres',
      diarized: true,
      speakers: [
        { id: 'S1', name: 'Hablante 1' },
        { id: 'S2', name: 'Hablante 2' },
        { id: 'S3', name: 'Hablante 3' },
        { id: 'S4', name: 'Hablante 4' },
      ],
      segments: [
        { id: 0, speakerId: 'S1', speaker: 'Hablante 1', start: 0, end: 2, text: 'Hola.' },
        { id: 1, speakerId: 'S2', speaker: 'Hablante 2', start: 3, end: 5, text: 'Qué tal.' },
        { id: 2, speakerId: 'S3', speaker: 'Hablante 3', start: 6, end: 8, text: 'Todo bien.' },
        { id: 3, speakerId: 'S4', speaker: 'Hablante 4', start: 9, end: 11, text: 'Excelente.' },
      ],
    },
    { customNamesRaw: '', differentiateSpeakers: true, rng: deterministicRng }
  );

  const chosenNames = normalized.speakers.map((s: any) => s.name);
  // All 4 must be unique default names from the requested pool
  assert.equal(new Set(chosenNames).size, 4, 'Default random names must not repeat');
  for (const sp of normalized.speakers) {
    assert.ok(allDefaults.has(sp.name), `Unexpected default name: ${sp.name}`);
    if (maleSet.has(sp.name)) {
      assert.equal(sp.gender, 'male', `${sp.name} must be male`);
    } else if (femaleSet.has(sp.name)) {
      assert.equal(sp.gender, 'female', `${sp.name} must be female`);
    }
  }
  // Must differentiate both male and female speakers
  const genders = new Set(normalized.speakers.map((s: any) => s.gender));
  assert.ok(genders.has('male') && genders.has('female'), 'Should include both male and female default speakers');

  // Adding a 5th speaker picks another unused default name
  const withAdded = TranscriptFormatter.addSpeaker(normalized.speakers, deterministicRng);
  assert.equal(withAdded.length, 5);
  assert.ok(allDefaults.has(withAdded[4].name));
  assert.equal(new Set(withAdded.map((s: any) => s.name)).size, 5);

  // Toggling gender switches male <-> female cleanly
  const beforeGender = withAdded[0].gender;
  const toggled = TranscriptFormatter.toggleSpeakerGender(withAdded, withAdded[0].id);
  assert.notEqual(toggled[0].gender, beforeGender);
});

test('NativeTTSEngine and NeuralTTSEngine differentiate male vs female voices and PlayerController passes speakerGender', () => {
  const { NeuralTTSEngine } = core;
  const voices = [
    { voiceURI: 'es-m1', name: 'Microsoft Jorge - Spanish (Mexico)', lang: 'es-MX', localService: true },
    { voiceURI: 'es-f1', name: 'Microsoft Paulina - Spanish (Mexico)', lang: 'es-MX', localService: true },
    { voiceURI: 'es-m2', name: 'Google Diego Español', lang: 'es-419', localService: true },
    { voiceURI: 'es-f2', name: 'Google Helena Español', lang: 'es-ES', localService: true },
  ];

  const malePick = NativeTTSEngine.selectVoiceForSpeaker(voices, { speakerIndex: 0, speakerGender: 'male' });
  const femalePick = NativeTTSEngine.selectVoiceForSpeaker(voices, { speakerIndex: 1, speakerGender: 'female' });
  assert.equal(NativeTTSEngine.classifyVoiceGender(malePick.voice.name), 'male');
  assert.equal(NativeTTSEngine.classifyVoiceGender(femalePick.voice.name), 'female');
  assert.ok(malePick.pitch < 1.0, 'Male pitch should be deeper (< 1.0)');
  assert.ok(femalePick.pitch > 1.0, 'Female pitch should be brighter (> 1.0)');

  assert.equal(NeuralTTSEngine.selectVoiceForSpeaker('nova', { speakerIndex: 0, speakerGender: 'male' }), 'onyx');
  assert.equal(NeuralTTSEngine.selectVoiceForSpeaker('nova', { speakerIndex: 0, speakerGender: 'female' }), 'nova');

  const spoken: Array<{ speakerIndex: number; speakerGender: string }> = [];
  const mockEngine = {
    speakChunk(_text: string, opts: any) {
      spoken.push({ speakerIndex: opts.speakerIndex, speakerGender: opts.speakerGender });
    },
    stop() {},
    pause() {},
    resume() {},
  };

  const controller = new PlayerController({
    nativeEngine: mockEngine,
    neuralEngine: mockEngine,
  });

  controller.loadDocument({
    id: 'doc_gender_voices',
    title: 'Voces diferenciadas',
    chunks: [
      'Rikardo: Bienvenidos al episodio de hoy.',
      'Luna: Gracias Rikardo, encantada de estar aquí.',
      'Alexis: Yo también quiero participar.',
    ],
    speakerGenders: {
      rikardo: 'male',
      luna: 'female',
      alexis: 'female', // explicit user override must be respected
    },
    wordCount: 18,
    currentChunkIndex: 0,
  });

  assert.equal(controller.getSpeakerProfileForChunk(0).speakerGender, 'male');
  assert.equal(controller.getSpeakerProfileForChunk(1).speakerGender, 'female');
  assert.equal(controller.getSpeakerProfileForChunk(2).speakerGender, 'female');

  controller.seekToChunk(1);
  controller.play();
  assert.equal(spoken[spoken.length - 1].speakerGender, 'female');
  controller.stop();
});

test('AnnotationManager creates, chronologically sorts, removes, and exports timestamped notes', () => {
  const { AnnotationManager } = core;
  assert.equal(AnnotationManager.formatTimestamp(0), '00:00');
  assert.equal(AnnotationManager.formatTimestamp(83), '01:23');
  assert.equal(AnnotationManager.formatTimestamp(3665), '1:01:05');

  assert.throws(() => AnnotationManager.createAnnotation({ text: '   ', timestampSec: 12 }), /Escribe primero/);

  const lateNote = AnnotationManager.createAnnotation({
    id: 'n2',
    text: 'Revisar conclusión final',
    chunkIndex: 4,
    timestampSec: 145,
    chunkSnippet: 'En conclusión, todo queda guardado localmente.',
    createdAt: 1000,
  });
  const earlyNote = AnnotationManager.createAnnotation({
    id: 'n1',
    text: 'Definición clave',
    chunkIndex: 1,
    timestampSec: 18,
    chunkSnippet: 'Cantos de Sirena funciona en el navegador.',
    createdAt: 2000,
  });

  let notes = AnnotationManager.addAnnotation([], lateNote);
  notes = AnnotationManager.addAnnotation(notes, earlyNote);
  assert.deepEqual(
    Array.from(notes, (n: any) => [n.id, n.timestampFormatted]),
    [
      ['n1', '00:18'],
      ['n2', '02:25'],
    ]
  );

  const exported = AnnotationManager.formatForExport('Clase 1', notes);
  assert.ok(exported.includes('Notas — Clase 1'));
  assert.ok(exported.includes('[00:18] Definición clave'));
  assert.ok(exported.includes('[02:25] Revisar conclusión final'));

  const afterRemove = AnnotationManager.removeAnnotation(notes, 'n1');
  assert.equal(afterRemove.length, 1);
  assert.equal(afterRemove[0].id, 'n2');
});

test('OfflineCacheManager caches complete documents offline (native + neural audio blobs)', async () => {
  const { OfflineCacheManager } = core;
  const savedDocs = new Map<string, any>();
  const savedBlobs = new Map<string, Blob>();
  const markedMeta = new Map<string, any>();
  const addedCacheUrls: string[] = [];

  const mockStorage = {
    async saveDocument(doc: any) {
      savedDocs.set(doc.id, { ...doc });
    },
    async getOfflineAudioChunk(docId: string, idx: number) {
      return savedBlobs.get(`${docId}::${idx}`) || null;
    },
    async saveOfflineAudioChunk(docId: string, idx: number, blob: Blob) {
      savedBlobs.set(`${docId}::${idx}`, blob);
    },
    async markDocumentOfflineReady(docId: string, meta: any) {
      markedMeta.set(docId, meta);
    },
  };

  const mockCaches = {
    async open(_name: string) {
      return {
        async add(url: string) {
          addedCacheUrls.push(url);
        },
        async put(_url: string) {},
      };
    },
  };

  const mockNav = {
    storage: {
      async persist() {
        return true;
      },
    },
  };

  const doc = {
    id: 'doc_offline_1',
    title: 'Guía offline',
    chunks: ['Rikardo: Primer fragmento.', 'Luna: Segundo fragmento.', 'Tercer fragmento.'],
    wordCount: 9,
  };

  // Native mode caches app + full document without hitting neural network
  const nativeRes = await OfflineCacheManager.prepareDocumentOffline({
    doc,
    engineType: 'native',
    storage: mockStorage,
    cachesRef: mockCaches,
    navigatorRef: mockNav,
  });
  assert.equal(nativeRes.offlineReady, true);
  assert.equal(nativeRes.totalChunks, 3);
  assert.equal(nativeRes.cachedAudioChunks, 0);
  assert.equal(nativeRes.persistedStorage, true);
  assert.equal(nativeRes.appCached, true);
  assert.ok(addedCacheUrls.includes('./index.html'));
  assert.equal(savedDocs.get('doc_offline_1').offlineReady, true);

  // Neural mode caches every chunk's MP3 blob with progress callbacks
  const progressEvents: Array<[number, number]> = [];
  const fetchedCalls: Array<{ text: string; speakerGender: string }> = [];
  const mockNeuralEngine = {
    async fetchChunkBlob(text: string, _rate: number, _sig: any, speakerOpts: any) {
      fetchedCalls.push({ text, speakerGender: speakerOpts.speakerGender });
      return new Blob([`mp3:${text}`], { type: 'audio/mpeg' });
    },
  };

  const neuralRes = await OfflineCacheManager.prepareDocumentOffline({
    doc,
    engineType: 'neural',
    storage: mockStorage,
    neuralEngine: mockNeuralEngine,
    cachesRef: mockCaches,
    navigatorRef: mockNav,
    onProgress: (curr: number, total: number) => progressEvents.push([curr, total]),
  });

  assert.equal(neuralRes.offlineReady, true);
  assert.equal(neuralRes.cachedAudioChunks, 3);
  assert.equal(savedBlobs.size, 3);
  assert.deepEqual(progressEvents, [
    [1, 3],
    [2, 3],
    [3, 3],
  ]);
  assert.equal(fetchedCalls[0].speakerGender, 'male');
  assert.equal(fetchedCalls[1].speakerGender, 'female');
  assert.equal(markedMeta.get('doc_offline_1').offlineAudioCount, 3);
});

test('ZapierInboxClient builds webhook/inbox URLs, handles auth headers, syncs inbox items, and marks them offline-ready', async () => {
  const { ZapierInboxClient } = core;

  assert.equal(
    ZapierInboxClient.buildWebhookUrl('https://mi-bot.onrender.com///'),
    'https://mi-bot.onrender.com/webhook/zapier'
  );
  assert.equal(
    ZapierInboxClient.buildInboxUrl('http://localhost:8000/'),
    'http://localhost:8000/inbox'
  );

  const textTpl = ZapierInboxClient.buildTemplatePayload('text');
  assert.ok(textTpl.title && textTpl.text && textTpl.source === 'zapier-gmail');
  const urlTpl = ZapierInboxClient.buildTemplatePayload('url');
  assert.ok(urlTpl.url.includes('youtube.com') && urlTpl.diarize === true);

  const calls: Array<{ url: string; method: string; headers: any; body?: string }> = [];
  const fakeFetch = async (url: string, init: any) => {
    calls.push({ url, method: init.method, headers: init.headers, body: init.body });
    if (init.method === 'POST' && url.endsWith('/webhook/zapier')) {
      return {
        ok: true,
        status: 200,
        async json() {
          return { status: 'queued', id: 'zap_9911_abcd' };
        },
      };
    }
    if (init.method === 'GET' && url.endsWith('/inbox')) {
      return {
        ok: true,
        status: 200,
        async json() {
          return {
            count: 1,
            items: [
              {
                id: 'zap_9911_abcd',
                title: 'Correo importante de Zapier',
                source: 'zapier-gmail',
                speakers: [
                  { id: 'S1', name: 'Rikardo', gender: 'male' },
                  { id: 'S2', name: 'Luna', gender: 'female' },
                ],
                text: 'Rikardo: Hola equipo.\n\nLuna: Resumen listo para escuchar.',
              },
            ],
          };
        },
      };
    }
    if (init.method === 'DELETE' && url.includes('/inbox/zap_9911_abcd')) {
      return {
        ok: true,
        status: 200,
        async json() {
          return { status: 'deleted', id: 'zap_9911_abcd' };
        },
      };
    }
    return { ok: false, status: 404, async json() { return { detail: 'No encontrado' }; } };
  };

  const sent = await ZapierInboxClient.sendWebhook({
    baseUrl: 'http://localhost:8000',
    token: 'sec-zap-1',
    payload: { title: 'Test', text: 'Contenido' },
    fetchImpl: fakeFetch,
  });
  assert.equal(sent.status, 'queued');
  assert.equal(calls[0].headers.Authorization, 'Bearer sec-zap-1');
  assert.equal(calls[0].headers['X-Webhook-Secret'], 'sec-zap-1');

  const inbox = await ZapierInboxClient.fetchPendingItems({
    baseUrl: 'http://localhost:8000',
    token: 'sec-zap-1',
    fetchImpl: fakeFetch,
  });
  assert.equal(inbox.count, 1);
  assert.equal(inbox.items[0].id, 'zap_9911_abcd');

  const doc = ZapierInboxClient.convertInboxItemToDocument(inbox.items[0]);
  assert.equal(doc.title, 'Correo importante de Zapier');
  assert.equal(doc.externalId, 'zap_9911_abcd');
  assert.equal(doc.automationSource, 'zapier-gmail');
  assert.equal(doc.offlineReady, true);
  assert.equal(doc.speakerGenders.rikardo, 'male');
  assert.equal(doc.speakerGenders.luna, 'female');

  const ack = await ZapierInboxClient.acknowledgeItem({
    baseUrl: 'http://localhost:8000',
    token: 'sec-zap-1',
    itemId: 'zap_9911_abcd',
    fetchImpl: fakeFetch,
  });
  assert.equal(ack.deleted, true);

  await assert.rejects(
    () =>
      ZapierInboxClient.acknowledgeItem({
        baseUrl: 'http://localhost:8000',
        itemId: '../etc/passwd',
        fetchImpl: fakeFetch,
      }),
    /Identificador de elemento inválido/
  );
});







