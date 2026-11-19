import { PluginStoreInstalled } from '../models/plugin-store.model';
import { httpsUrlOrNull, pluginStoreInstalledLabel, sameOriginUrlOrNull } from './plugin-store-display.util';

const ORIGIN = 'https://epicstaff.example.com';

function installed(overrides: Partial<PluginStoreInstalled> = {}): PluginStoreInstalled {
    return { version: '1.2.0', market_source_id: 4, state: 'running', ...overrides };
}

describe('pluginStoreInstalledLabel', () => {
    it.each([
        ['nothing installed', null, null],
        ['from this source, at the listed version', installed(), 'Installed'],
        ['from this source, at another version', installed({ version: '1.1.0' }), 'Installed 1.1.0'],
        ['from another source', installed({ market_source_id: 9 }), 'Installed from another source'],
        ['by upload or from a removed source', installed({ market_source_id: null }), 'Installed from another source'],
        ['failing', installed({ state: 'failed' }), 'Installed'],
        ['uninstalled, its data kept', installed({ state: 'uninstalling' }), null],
    ])('%s: %s', (_case, plugin, expected) => {
        expect(pluginStoreInstalledLabel(4, '1.2.0', plugin)).toBe(expected);
    });
});

describe('httpsUrlOrNull', () => {
    it.each([
        ['https://acme.example/support', 'https://acme.example/support'],
        ['http://acme.example/support', null],
        ['javascript:alert(1)', null],
        ['//acme.example/', null],
        ['', null],
        [null, null],
    ])('%s gives %s', (url, expected) => {
        expect(httpsUrlOrNull(url)).toBe(expected);
    });
});

describe('sameOriginUrlOrNull', () => {
    it.each([
        ['/api/plugin-store/media/ab12/', '/api/plugin-store/media/ab12/'],
        [`${ORIGIN}/api/plugin-store/media/ab12/`, `${ORIGIN}/api/plugin-store/media/ab12/`],
        ['https://market.acme.example/icon.png', null],
        ['//market.acme.example/icon.png', null],
        ['http://epicstaff.example.com/api/plugin-store/media/ab12/', null],
        ['data:image/svg+xml;base64,PHN2Zy8+', null],
        ['javascript:alert(1)', null],
        [null, null],
    ])('%s gives %s', (url, expected) => {
        expect(sameOriginUrlOrNull(url, ORIGIN)).toBe(expected);
    });
});
