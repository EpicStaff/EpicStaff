import { TestBed } from '@angular/core/testing';

import { FlowSettingsService } from './flow-settings.service';

const STORAGE_KEY = 'flow-settings';

describe('FlowSettingsService', () => {
    beforeEach(() => localStorage.clear());

    it.each([
        {
            stored: { alwaysShowNodeNumbers: 'true' },
            read: (settings: FlowSettingsService) => settings.alwaysShowNodeNumbers(),
            expected: false,
        },
        {
            stored: { highlightUnusedNodes: 1 },
            read: (settings: FlowSettingsService) => settings.highlightUnusedNodes(),
            expected: false,
        },
        {
            stored: { arrowColors: null },
            read: (settings: FlowSettingsService) => settings.arrowColorsEnabled(),
            expected: true,
        },
        {
            stored: { edgeStyle: 'curvy' },
            read: (settings: FlowSettingsService) => settings.edgeStyle(),
            expected: 'orthogonal',
        },
    ])('ignores a stored value of the wrong type or shape: $stored', ({ stored, read, expected }) => {
        localStorage.setItem(STORAGE_KEY, JSON.stringify(stored));

        expect(read(TestBed.inject(FlowSettingsService))).toBe(expected);
    });

    it('falls back to the defaults when the stored settings are not JSON', () => {
        localStorage.setItem(STORAGE_KEY, '{not json');

        const service = TestBed.inject(FlowSettingsService);

        expect(service.edgeStyle()).toBe('orthogonal');
        expect(service.alwaysShowNodeNumbers()).toBe(false);
    });
});
