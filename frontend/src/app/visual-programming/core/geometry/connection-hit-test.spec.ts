import { IPoint } from '@foblex/2d';

import { polylineIntersectsRect, Rect } from './connection-hit-test';

describe('polylineIntersectsRect', () => {
    const rect: Rect = { x: 100, y: 100, width: 200, height: 60 };

    it.each<{ case: string; path: IPoint[]; expected: boolean }>([
        { case: 'an empty path', path: [], expected: false },
        { case: 'a single point inside the rect', path: [{ x: 150, y: 130 }], expected: false },
        {
            case: 'a segment crossing the rect',
            path: [
                { x: 0, y: 130 },
                { x: 400, y: 130 },
            ],
            expected: true,
        },
        {
            case: 'a segment crossing only a corner',
            path: [
                { x: 50, y: 50 },
                { x: 200, y: 200 },
            ],
            expected: true,
        },
        {
            case: 'a segment starting inside the rect',
            path: [
                { x: 150, y: 120 },
                { x: 500, y: 120 },
            ],
            expected: true,
        },
        {
            case: 'a segment entirely inside the rect',
            path: [
                { x: 150, y: 120 },
                { x: 250, y: 140 },
            ],
            expected: true,
        },
        {
            case: 'a segment ending on the rect corner',
            path: [
                { x: 50, y: 50 },
                { x: 100, y: 100 },
            ],
            expected: true,
        },
        {
            case: 'a segment passing 1px above the rect',
            path: [
                { x: 0, y: 99 },
                { x: 400, y: 99 },
            ],
            expected: false,
        },
        {
            case: 'a segment to the right of the rect',
            path: [
                { x: 350, y: 0 },
                { x: 350, y: 300 },
            ],
            expected: false,
        },
        {
            case: 'a polyline whose later segment crosses',
            path: [
                { x: 0, y: 50 },
                { x: 50, y: 50 },
                { x: 50, y: 130 },
                { x: 200, y: 130 },
            ],
            expected: true,
        },
    ])('$case hits: $expected', ({ path, expected }) => {
        expect(polylineIntersectsRect(path, rect)).toBe(expected);
    });
});
