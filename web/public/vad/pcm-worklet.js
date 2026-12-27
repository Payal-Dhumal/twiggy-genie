/**
 * Off-main-thread PCM capture worklet for low-latency voice capture.
 * Posts Float32Array chunks (~512 samples) to the main thread for TEN VAD + streaming.
 */
class PcmCaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this._buf = new Float32Array(512);
    this._pos = 0;
  }

  process(inputs) {
    const channel = inputs[0]?.[0];
    if (!channel || channel.length === 0) return true;

    let offset = 0;
    while (offset < channel.length) {
      const space = this._buf.length - this._pos;
      const toCopy = Math.min(space, channel.length - offset);
      this._buf.set(channel.subarray(offset, offset + toCopy), this._pos);
      this._pos += toCopy;
      offset += toCopy;

      if (this._pos >= this._buf.length) {
        const out = this._buf.slice(0);
        this.port.postMessage(out, [out.buffer]);
        this._pos = 0;
      }
    }
    return true;
  }
}

registerProcessor("pcm-capture-processor", PcmCaptureProcessor);
