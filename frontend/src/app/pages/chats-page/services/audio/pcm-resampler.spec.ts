import { PcmResampler } from './pcm-resampler';

/** PCM16 mono sine wave, as the recorder hands it on. */
function sine(sampleRate: number, frequency: number, sampleCount: number): Int16Array {
    const samples = new Int16Array(sampleCount);
    for (let index = 0; index < sampleCount; index++) {
        // A phase offset keeps the first sample off zero, so every crossing is a real one.
        samples[index] = Math.round(10000 * Math.sin((2 * Math.PI * frequency * index) / sampleRate + 0.3));
    }
    return samples;
}

function zeroCrossingsPerSecond(samples: Int16Array, sampleRate: number): number {
    let crossings = 0;
    for (let index = 1; index < samples.length; index++) {
        if (samples[index - 1] < 0 !== samples[index] < 0) {
            crossings++;
        }
    }
    return crossings / (samples.length / sampleRate);
}

describe('PcmResampler', () => {
    // The realtime providers take 24 kHz; Firefox records at the device rate.
    it.each([
        { inputRate: 48000, inputSamples: 4800, outputSamples: 2400 },
        { inputRate: 44100, inputSamples: 4410, outputSamples: 2400 },
    ])(
        'turns $inputSamples samples at $inputRate Hz into $outputSamples samples at 24 kHz',
        ({ inputRate, inputSamples, outputSamples }) => {
            const resampler = new PcmResampler(inputRate);

            const output = resampler.process(sine(inputRate, 440, inputSamples));

            expect(output.length).toBe(outputSamples);
        }
    );

    it('passes 24 kHz audio through unchanged', () => {
        const input = Int16Array.from([0, 1, -1, 32767, -32768, 1234, -4321, 17]);

        const output = new PcmResampler(24000).process(input);

        expect(Array.from(output)).toEqual([0, 1, -1, 32767, -32768, 1234, -4321, 17]);
    });

    it('keeps the pitch: a 1 kHz tone at 48 kHz is still 1 kHz at 24 kHz', () => {
        const oneSecond = sine(48000, 1000, 48000);

        const output = new PcmResampler(48000).process(oneSecond);

        // 1 kHz crosses zero 2000 times a second; within 1 %.
        const crossings = zeroCrossingsPerSecond(output, 24000);
        expect(crossings).toBeGreaterThanOrEqual(1980);
        expect(crossings).toBeLessThanOrEqual(2020);
    });

    // Downsampling must first cut what the 24 kHz output cannot hold (above 12 kHz), or it folds back as a false tone:
    // 15 kHz would come out as a full-level 9 kHz. Speech below the cutoff keeps its level.
    it.each([
        // Measured 9980: a cutoff set too low would cut speech.
        { frequency: 1000, minPeak: 9000, maxPeak: 10100 },
        // Measured 554; without the filter it stays near 10000.
        { frequency: 15000, minPeak: 0, maxPeak: 1500 },
    ])(
        'a $frequency Hz tone at amplitude 10000 peaks between $minPeak and $maxPeak at 24 kHz',
        ({ frequency, minPeak, maxPeak }) => {
            const oneSecond = sine(48000, frequency, 48000);

            const output = new PcmResampler(48000).process(oneSecond);

            // Skip the filter's start-up transient.
            const settled = Array.from(output.subarray(100));
            const peak = Math.max(...settled.map(Math.abs));
            expect(peak).toBeGreaterThanOrEqual(minPeak);
            expect(peak).toBeLessThanOrEqual(maxPeak);
        }
    );

    it('gives the same samples whether the input arrives in 7 chunks or in one', () => {
        // 44.1 kHz does not divide evenly into 24 kHz, so each chunk boundary falls between output samples.
        const input = sine(44100, 440, 4410);
        const chunkSizes = [1, 37, 512, 999, 630, 1200, 1031];

        const whole = new PcmResampler(44100).process(input);

        const chunked = new PcmResampler(44100);
        const pieces: number[] = [];
        let offset = 0;
        for (const size of chunkSizes) {
            pieces.push(...chunked.process(input.subarray(offset, offset + size)));
            offset += size;
        }

        expect(offset).toBe(4410);
        expect(pieces).toEqual(Array.from(whole));
    });
});
