class Pcm16CaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this._targetRate = 16000;
    this._chunkSamples = 640; // 40 ms @ 16 kHz = 1,280 bytes
    this._buffer = [];
    this._phase = 0;
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || !input[0] || input[0].length === 0) {
      return true;
    }
    const channelData = input[0];
    const ratio = sampleRate / this._targetRate;

    if (Math.abs(ratio - 1) < 0.001) {
      for (let i = 0; i < channelData.length; i += 1) {
        this._buffer.push(channelData[i]);
      }
    } else {
      let pos = this._phase;
      while (pos < channelData.length) {
        const idx = Math.floor(pos);
        this._buffer.push(channelData[idx]);
        pos += ratio;
      }
      this._phase = pos - channelData.length;
    }

    while (this._buffer.length >= this._chunkSamples) {
      const slice = this._buffer.splice(0, this._chunkSamples);
      const outBuffer = new ArrayBuffer(this._chunkSamples * 2);
      const view = new DataView(outBuffer);
      let sumSquares = 0;
      for (let i = 0; i < this._chunkSamples; i += 1) {
        const sample = slice[i];
        sumSquares += sample * sample;
        const clamped = Math.max(-1, Math.min(1, sample));
        const int16Sample = clamped < 0 ? Math.round(clamped * 0x8000) : Math.round(clamped * 0x7fff);
        view.setInt16(i * 2, int16Sample, true); // explicit little-endian PCM16
      }
      const rms = Math.sqrt(sumSquares / this._chunkSamples);
      this.port.postMessage({ pcmBuffer: outBuffer, rms }, [outBuffer]);
    }
    return true;
  }
}

registerProcessor("pcm16-capture-processor", Pcm16CaptureProcessor);
