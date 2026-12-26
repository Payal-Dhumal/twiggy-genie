/**
 * Real-time TEN VAD WebAssembly wrapper for browser voice capture.
 *
 * Loads the official TEN Framework WebAssembly module served from `/vad/ten_vad.js`
 * + `/vad/ten_vad.wasm` (~289 KB total, runs 100% client-side with zero server RAM).
 */

export const TEN_VAD_SAMPLE_RATE = 16000;
export const TEN_VAD_HOP_SIZE = 256; // 16 ms frames at 16 kHz
export const TEN_VAD_DEFAULT_THRESHOLD = 0.5;

interface RawTenVADModule {
  _ten_vad_create(handlePtr: number, hopSize: number, threshold: number): number;
  _ten_vad_process(
    handle: number,
    audioDataPtr: number,
    audioDataLength: number,
    outProbabilityPtr: number,
    outFlagPtr: number
  ): number;
  _ten_vad_destroy(handlePtr: number): number;
  _ten_vad_get_version(): number;
  _malloc(size: number): number;
  _free(ptr: number): void;
  HEAP16: Int16Array;
  HEAPU8: Uint8Array;
  getValue?: (ptr: number, type: "i32" | "float") => number;
  UTF8ToString?: (ptr: number) => string;
}

export interface TenVadFrameResult {
  probability: number;
  isVoice: boolean;
}

function readI32(mod: RawTenVADModule, ptr: number): number {
  if (typeof mod.getValue === "function") return mod.getValue(ptr, "i32");
  return new DataView(mod.HEAPU8.buffer).getInt32(ptr, true);
}

function readF32(mod: RawTenVADModule, ptr: number): number {
  if (typeof mod.getValue === "function") return mod.getValue(ptr, "float");
  return new DataView(mod.HEAPU8.buffer).getFloat32(ptr, true);
}

let cachedModulePromise: Promise<RawTenVADModule> | null = null;

async function loadTenVadModule(): Promise<RawTenVADModule> {
  if (!cachedModulePromise) {
    cachedModulePromise = (async () => {
      // Load runtime ES module from /public/vad/ so Vite leaves the WASM assets untouched.
      const url = "/vad/ten_vad.js";
      const modNs = (await (new Function("u", "return import(u)")(url) as Promise<{
        default: (opts?: Record<string, unknown>) => Promise<RawTenVADModule>;
      }>));
      const factory = modNs.default;
      const instance = await factory({
        locateFile: (file: string) => `/vad/${file}`,
      });
      return instance;
    })().catch((err) => {
      cachedModulePromise = null;
      throw err;
    });
  }
  return cachedModulePromise;
}

export class TenVadProcessor {
  private mod: RawTenVADModule;
  private handlePtr: number;
  private handle: number;
  private audioPtr: number;
  private probPtr: number;
  private flagPtr: number;
  private pending: Int16Array = new Int16Array(0);
  private destroyed = false;
  readonly hopSize: number;

  private constructor(
    mod: RawTenVADModule,
    handlePtr: number,
    handle: number,
    hopSize: number
  ) {
    this.mod = mod;
    this.handlePtr = handlePtr;
    this.handle = handle;
    this.hopSize = hopSize;
    this.audioPtr = mod._malloc(hopSize * 2);
    this.probPtr = mod._malloc(4);
    this.flagPtr = mod._malloc(4);
  }

  static async create(
    threshold: number = TEN_VAD_DEFAULT_THRESHOLD,
    hopSize: number = TEN_VAD_HOP_SIZE
  ): Promise<TenVadProcessor> {
    const mod = await loadTenVadModule();
    const handlePtr = mod._malloc(4);
    const rc = mod._ten_vad_create(handlePtr, hopSize, threshold);
    if (rc !== 0) {
      mod._free(handlePtr);
      throw new Error(`ten_vad_create failed (code=${rc})`);
    }
    const handle = readI32(mod, handlePtr);
    return new TenVadProcessor(mod, handlePtr, handle, hopSize);
  }

  /**
   * Feed arbitrary-length 16 kHz Int16 PCM samples and return one result per 256-sample frame.
   */
  processChunk(samples: Int16Array): TenVadFrameResult[] {
    if (this.destroyed || samples.length === 0) return [];

    // Combine leftover tail with new samples
    const combined = new Int16Array(this.pending.length + samples.length);
    combined.set(this.pending, 0);
    combined.set(samples, this.pending.length);

    const results: TenVadFrameResult[] = [];
    let offset = 0;
    while (offset + this.hopSize <= combined.length) {
      const frame = combined.subarray(offset, offset + this.hopSize);
      // Re-read HEAP16 in case WASM memory grew
      this.mod.HEAP16.set(frame, this.audioPtr >> 1);
      const rc = this.mod._ten_vad_process(
        this.handle,
        this.audioPtr,
        this.hopSize,
        this.probPtr,
        this.flagPtr
      );
      if (rc === 0) {
        const probability = readF32(this.mod, this.probPtr);
        const flag = readI32(this.mod, this.flagPtr);
        results.push({ probability, isVoice: flag === 1 });
      }
      offset += this.hopSize;
    }

    this.pending = combined.slice(offset);
    return results;
  }

  resetPending(): void {
    this.pending = new Int16Array(0);
  }

  destroy(): void {
    if (this.destroyed) return;
    this.destroyed = true;
    try {
      this.mod._ten_vad_destroy(this.handlePtr);
    } catch {
      // ignore
    }
    this.mod._free(this.handlePtr);
    this.mod._free(this.audioPtr);
    this.mod._free(this.probPtr);
    this.mod._free(this.flagPtr);
    this.pending = new Int16Array(0);
  }
}
