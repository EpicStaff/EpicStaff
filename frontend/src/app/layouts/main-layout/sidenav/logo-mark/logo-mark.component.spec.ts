import { eyeLookTowards } from './logo-mark.component';

describe('eyeLookTowards', () => {
    it.each([
        { case: 'level with the logo, bottom of the window', deltaX: 0, heightInWindow: 1, x: 0, y: 0 },
        { case: 'far right', deltaX: 2000, heightInWindow: 1, x: 0.8, y: 0 },
        { case: 'halfway right', deltaX: 300, heightInWindow: 1, x: 0.4, y: 0 },
        { case: 'far left', deltaX: -2000, heightInWindow: 1, x: -0.8, y: 0 },
        { case: 'top of the window: full lift', deltaX: 0, heightInWindow: 0, x: 0, y: -1.5 },
        { case: 'middle of the window: half the lift', deltaX: 0, heightInWindow: 0.5, x: 0, y: -0.75 },
        { case: 'outside the window below: clamped', deltaX: 0, heightInWindow: 1.4, x: 0, y: 0 },
    ])('$case', ({ deltaX, heightInWindow, x, y }) => {
        const look = eyeLookTowards(deltaX, heightInWindow);

        expect(look.x).toBeCloseTo(x);
        expect(look.y).toBeCloseTo(y);
    });
});
