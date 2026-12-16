/** The rate every realtime provider takes PCM16 input audio at. */
export const REALTIME_INPUT_SAMPLE_RATE = 24000;

/** Low-pass corner as a share of the output rate: below the output Nyquist frequency, so little aliases back. */
const LOW_PASS_CUTOFF_SHARE = 0.4;

/** Quality factors of two cascaded second-order sections that together form a 4th-order Butterworth low-pass. */
const BUTTERWORTH_SECTION_QUALITY_FACTORS = [0.5411961, 1.306563];

const PCM16_MIN = -32768;
const PCM16_MAX = 32767;

/** A second-order low-pass section (RBJ cookbook), direct form I; its state carries from one sample to the next. */
class BiquadLowPass {
    private readonly feedforward0: number;
    private readonly feedforward1: number;
    private readonly feedforward2: number;
    private readonly feedback1: number;
    private readonly feedback2: number;
    private previousInput1 = 0;
    private previousInput2 = 0;
    private previousOutput1 = 0;
    private previousOutput2 = 0;

    constructor(sampleRate: number, cutoffFrequency: number, qualityFactor: number) {
        const angularFrequency = (2 * Math.PI * cutoffFrequency) / sampleRate;
        const cosine = Math.cos(angularFrequency);
        const alpha = Math.sin(angularFrequency) / (2 * qualityFactor);
        const normalizer = 1 + alpha;
        this.feedforward0 = (1 - cosine) / 2 / normalizer;
        this.feedforward1 = (1 - cosine) / normalizer;
        this.feedforward2 = (1 - cosine) / 2 / normalizer;
        this.feedback1 = (-2 * cosine) / normalizer;
        this.feedback2 = (1 - alpha) / normalizer;
    }

    apply(input: number): number {
        const output =
            this.feedforward0 * input +
            this.feedforward1 * this.previousInput1 +
            this.feedforward2 * this.previousInput2 -
            this.feedback1 * this.previousOutput1 -
            this.feedback2 * this.previousOutput2;
        this.previousInput2 = this.previousInput1;
        this.previousInput1 = input;
        this.previousOutput2 = this.previousOutput1;
        this.previousOutput1 = output;
        return output;
    }
}

/**
 * Converts a stream of PCM16 mono chunks from one sample rate to another (linear interpolation, low-pass filtered
 * first when downsampling).
 *
 * Stateful: the filter state, the last input sample and the output position carry from one `process` call to the
 * next, so a stream split into chunks of any size gives the same samples as one call over the whole stream.
 * Use one instance per recording.
 */
export class PcmResampler {
    private readonly lowPassSections: BiquadLowPass[];
    /** Absolute index of the next input sample `process` receives. */
    private consumedSampleCount = 0;
    /** Absolute index of the next output sample to produce. */
    private producedSampleCount = 0;
    /** The filtered input sample at absolute index `consumedSampleCount - 1`. */
    private lastFilteredSample = 0;

    constructor(
        private readonly inputRate: number,
        private readonly outputRate: number = REALTIME_INPUT_SAMPLE_RATE
    ) {
        if (!(inputRate > 0) || !(outputRate > 0)) {
            throw new RangeError(`Sample rates must be positive, got ${inputRate} and ${outputRate}`);
        }
        const isDownsampling = inputRate > outputRate;
        this.lowPassSections = isDownsampling
            ? BUTTERWORTH_SECTION_QUALITY_FACTORS.map(
                  (qualityFactor) => new BiquadLowPass(inputRate, outputRate * LOW_PASS_CUTOFF_SHARE, qualityFactor)
              )
            : [];
    }

    /**
     * Resamples the next chunk of the stream. At equal rates the chunk itself is returned,
     * so the caller must pass an array that owns its whole buffer.
     */
    process(chunk: Int16Array): Int16Array {
        if (this.inputRate === this.outputRate) {
            return chunk;
        }

        const filtered = new Float64Array(chunk.length);
        for (let index = 0; index < chunk.length; index++) {
            let sample: number = chunk[index];
            for (const section of this.lowPassSections) {
                sample = section.apply(sample);
            }
            filtered[index] = sample;
        }

        const firstInputIndex = this.consumedSampleCount;
        const lastInputIndex = firstInputIndex + chunk.length - 1;
        const capacity = Math.ceil(((chunk.length + 1) * this.outputRate) / this.inputRate) + 1;
        const output = new Int16Array(capacity);
        let outputLength = 0;

        while (outputLength < capacity) {
            // Integer arithmetic keeps the position exact however long the stream runs.
            const scaledPosition = this.producedSampleCount * this.inputRate;
            const leftIndex = Math.floor(scaledPosition / this.outputRate);
            if (leftIndex + 1 > lastInputIndex) {
                break;
            }
            const fraction = (scaledPosition - leftIndex * this.outputRate) / this.outputRate;
            const left = leftIndex < firstInputIndex ? this.lastFilteredSample : filtered[leftIndex - firstInputIndex];
            const right = filtered[leftIndex + 1 - firstInputIndex];
            output[outputLength++] = toPcm16(left + (right - left) * fraction);
            this.producedSampleCount++;
        }

        if (chunk.length > 0) {
            this.lastFilteredSample = filtered[chunk.length - 1];
            this.consumedSampleCount += chunk.length;
        }
        // A copy, not a view: the realtime client base64-encodes the whole underlying buffer.
        return output.slice(0, outputLength);
    }
}

function toPcm16(value: number): number {
    return Math.min(PCM16_MAX, Math.max(PCM16_MIN, Math.round(value)));
}
