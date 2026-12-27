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
  rms: number;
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
      // Runtime ES module import from /public/vad/ — CSP-safe (no new Function / unsafe-eval)
      const url = "/vad/ten_vad.js";
      const modNs = (await import(/* @vite-ignore */ url)) as {
        default: (opts?: Record<string, unknown>) => Promise<RawTenVADModule>;
      };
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
  // Reusable scratch buffer to avoid per-chunk Int16Array allocations
  private scratch: Int16Array;
  private scratchLen = 0;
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
    this.scratch = new Int16Array(Math.max(4096, hopSize * 8));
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
   * Feed arbitrary-length 16 kHz Int16 PCM samples and return frame-aligned
   * TEN VAD probability, voice flag, and exact frame RMS (16 ms per frame).
   */
  processChunk(samples: Int16Array): TenVadFrameResult[] {
    if (this.destroyed || samples.length === 0) return [];

    const needed = this.scratchLen + samples.length;
    if (needed > this.scratch.length) {
      const grown = new Int16Array(Math.max(needed, this.scratch.length * 2));
      grown.set(this.scratch.subarray(0, this.scratchLen), 0);
      this.scratch = grown;
    }
    this.scratch.set(samples, this.scratchLen);
    this.scratchLen = needed;

    const results: TenVadFrameResult[] = [];
    let offset = 0;
    while (offset + this.hopSize <= this.scratchLen) {
      const frame = this.scratch.subarray(offset, offset + this.hopSize);

      // Compute exact frame-level RMS aligned with TEN VAD's 16 ms window
      let sumSq = 0;
      for (let i = 0; i < this.hopSize; i++) {
        const s = frame[i] / 32768.0;
        sumSq += s * s;
      }
      const rms = Math.sqrt(sumSq / this.hopSize);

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
        results.push({ probability, isVoice: flag === 1, rms });
      }
      offset += this.hopSize;
    }

    const remaining = this.scratchLen - offset;
    if (remaining > 0) {
      this.scratch.copyWithin(0, offset, this.scratchLen);
    }
    this.scratchLen = remaining;
    return results;
  }

  resetPending(): void {
    this.scratchLen = 0;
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
    this.scratchLen = 0;
  }
}
