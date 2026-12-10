import { formatClockDuration, readClockDuration, readDigits } from './duration.util';

describe('readClockDuration', () => {
    it('reads a typed clock duration into seconds, counting parts above 59 and full-width digits', () => {
        expect(readClockDuration('01:02:05')).toBe(3725);
        expect(readClockDuration('00:00:90')).toBe(90);
        expect(readClockDuration('100:00:00')).toBe(360_000);
        expect(readDigits('０１:３０')).toBe('0130');
    });

    it('reads back the clock it shows, hours past 99 included', () => {
        expect(formatClockDuration(360_061)).toBe('100:01:01');
        expect(readClockDuration(formatClockDuration(360_061))).toBe(360_061);
    });
});

describe('readDigits', () => {
    it('keeps the typed digits in order, dropping every other character', () => {
        expect(readDigits('10 min')).toBe('10');
        expect(readDigits('-1.5')).toBe('15');
        expect(readDigits('abc')).toBe('');
    });
});
