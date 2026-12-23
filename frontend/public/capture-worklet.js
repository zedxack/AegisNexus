// Hands the microphone to the page in frames of 20 ms (the audio context runs at 16 kHz). A file of
// its own: the page's CSP lets worklets load only from this server.
class Capture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.frame = new Float32Array(320);
    this.at = 0;
  }
  process([[channel]]) {
    if (channel) {
      for (const x of channel) {
        this.frame[this.at++] = x;
        if (this.at === this.frame.length) {
          this.port.postMessage(this.frame);
          this.at = 0;
        }
      }
    }
    return true;
  }
}
registerProcessor("capture", Capture);
