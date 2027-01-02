// Capture at the device's native rate so WebViews need not provide a 16 kHz AudioContext.
// Average samples into 16 kHz mono PCM. The unconnected output signal stays silent.
"use strict";
class KaskadMic extends AudioWorkletProcessor {
  constructor() {
    super();
    this.frame = new Int16Array(320);
    this.index = this.phase = this.sum = this.count = 0;
  }

  process(inputs) {
    const samples = inputs[0][0];
    if (!samples) return true;
    for (let i = 0; i < samples.length; ++i) {
      this.sum += samples[i];
      this.count++;
      this.phase += 16000;
      if (this.phase < sampleRate) continue;
      this.phase -= sampleRate;
      this.frame[this.index++] = Math.round(Math.max(-1, Math.min(1, this.sum / this.count)) * 32767);
      this.sum = this.count = 0;
      if (this.index === this.frame.length) {
        this.port.postMessage(this.frame, [this.frame.buffer]);
        this.frame = new Int16Array(320);
        this.index = 0;
      }
    }
    return true;
  }
}
registerProcessor("kaskad-mic-16k-v2", KaskadMic);
