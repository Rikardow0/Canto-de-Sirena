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
    Uint8Array,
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
const { DocumentProcessor, VideoTranscriber, NativeTTSEngine, PlayerController } = core;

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

