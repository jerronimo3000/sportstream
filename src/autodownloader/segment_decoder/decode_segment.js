// CLI wrapper around the vendored player decoder: reads a WEBP segment body,
// writes the recovered MPEG-TS. Usage: node decode_segment.js <input.webp> <output.ts>
// Exit codes: 0 success, 1 decode failure, 2 bad usage.
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const [inputPath, outputPath] = process.argv.slice(2);
if (!inputPath || !outputPath) {
  console.error("usage: node decode_segment.js <input.webp> <output.ts>");
  process.exit(2);
}

const WORKER_SOURCE = fs.readFileSync(
  path.join(__dirname, "player_decoder_worker.js"),
  "utf8"
);

// The worker ends by handing its decoder factory to deliveryWorker(); expose
// the factory and the embedded binary instead so this process can drive it.
const WORKER_SOURCE_WITH_EXPOSED_DECODER = WORKER_SOURCE.replace(
  "deliveryWorker(createDecoder, __bin);",
  "globalThis.__createDecoder = createDecoder; globalThis.__decoderBinary = __bin;"
);
if (WORKER_SOURCE_WITH_EXPOSED_DECODER === WORKER_SOURCE) {
  console.error("worker patch point not found; re-vendor player_decoder_worker.js");
  process.exit(1);
}

function buildWorkerSandbox() {
  const sandbox = {
    console,
    performance,
    MessageChannel,
    TextDecoder,
    TextEncoder,
    Blob,
    URL,
    fetch,
    AbortController,
    AbortSignal,
    atob: (base64) => Buffer.from(base64, "base64").toString("binary"),
  };
  sandbox.self = sandbox;
  const context = vm.createContext(sandbox);
  vm.runInContext(WORKER_SOURCE_WITH_EXPOSED_DECODER, context);
  return { sandbox, context };
}

function decodeWebpToTransportStream(sandbox, context, inputBytes) {
  sandbox.__segmentInput = inputBytes;
  return vm.runInContext(
    `(async () => {
      const module = await __createDecoder({
        instantiateWasm(imports, done) {
          WebAssembly.instantiate(__decoderBinary, imports).then((result) =>
            done(result.instance)
          );
        },
      });
      const decoder = module._sh_client_media_create(
        __segmentInput.length,
        performance.now()
      );
      if (!decoder) throw new Error("decoder capacity exceeded");
      module.HEAPU8.set(__segmentInput, module._sh_client_media_input(decoder));
      while (true) {
        const state = module._sh_client_media_step(decoder, performance.now());
        if (state < 0) throw new Error("invalid CDN media");
        if (state === 1) {
          const length = module._sh_client_media_length(decoder);
          const pointer = module._sh_client_media_output(decoder);
          return module.HEAPU8.slice(pointer, pointer + length);
        }
      }
    })()`,
    context
  );
}

async function main() {
  const { sandbox, context } = buildWorkerSandbox();
  const inputBytes = fs.readFileSync(inputPath);
  const decodedBytes = await decodeWebpToTransportStream(sandbox, context, inputBytes);
  fs.writeFileSync(outputPath, Buffer.from(decodedBytes));
}

main().catch((error) => {
  console.error(error && error.message ? error.message : String(error));
  process.exit(1);
});