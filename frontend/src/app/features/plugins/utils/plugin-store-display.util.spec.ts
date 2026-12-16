import {
    PluginStoreInstallBlocker,
    PluginStoreInstalled,
    PluginStoreOrganizationStatus,
} from '../models/plugin-store.model';
import {
    httpsUrlOrNull,
    pluginStoreInstallBlockerShortText,
    pluginStoreInstallBlockerText,
    pluginStoreInstalledLabel,
    pluginStoreOrganizationStatusLabel,
    pluginStoreOrganizationStatusTone,
    sameOriginUrlOrNull,
} from './plugin-store-display.util';

const ORIGIN = 'https://epicstaff.example.com';

function installed(overrides: Partial<PluginStoreInstalled> = {}): PluginStoreInstalled {
    return { version: '1.2.0', market_source_id: 4, market_source_name: 'Acme market', state: 'running', ...overrides };
}

describe('pluginStoreInstalledLabel', () => {
    it.each([
        ['nothing installed', null, null],
        ['from this source, at the listed version', installed(), 'Installed'],
        ['from this source, at another version', installed({ version: '1.1.0' }), 'Installed 1.1.0'],
        [
            'from another source, named',
            installed({ market_source_id: 9, market_source_name: 'Beacon market' }),
            'Installed from Beacon market',
        ],
        [
            'by upload or from a removed source',
            installed({ market_source_id: null, market_source_name: null }),
            'Installed from another source',
        ],
        ['failing', installed({ state: 'failed' }), 'Installed'],
        ['uninstalled, its data kept', installed({ state: 'uninstalling' }), null],
    ])('%s: %s', (_case, plugin, expected) => {
        expect(pluginStoreInstalledLabel(4, '1.2.0', plugin)).toBe(expected);
    });
});

describe('pluginStoreOrganizationStatusLabel and Tone', () => {
    it.each<[PluginStoreOrganizationStatus | null, string | null, string]>([
        [null, null, 'neutral'],
        ['unavailable', null, 'neutral'],
        ['available', 'Available', 'neutral'],
        ['added', 'Added', 'success'],
        ['update_pending', 'Update pending', 'warning'],
        ['revoked', 'Revoked by market', 'danger'],
        ['suspended', 'Suspended', 'warning'],
    ])('%s: %s (%s)', (status, label, tone) => {
        expect([pluginStoreOrganizationStatusLabel(status), pluginStoreOrganizationStatusTone(status)]).toEqual([
            label,
            tone,
        ]);
    });
});

describe('pluginStoreInstallBlockerText', () => {
    const RULE = 'A plugin id can be installed from one source only, and updates come only from that source.';
    const SWITCH = 'To switch, delete it permanently on its page in Plugins first.';
    const REVIEW = "Approve or reject it on the plugin's page in Plugins first.";
    const BEACON = { id: 9, name: 'Beacon market' };

    it.each<[PluginStoreInstallBlocker, string]>([
        [
            { code: 'installed_from_other_source', source: BEACON, source_url: null },
            `Installed from Beacon market. ${RULE} ${SWITCH}`,
        ],
        [
            { code: 'installed_from_other_source', source: null, source_url: null },
            `Installed from another source. ${RULE} ${SWITCH}`,
        ],
        [
            { code: 'installed_from_removed_source', source: null, source_url: null },
            `Installed from a market source that was removed. ${RULE} ${SWITCH}`,
        ],
        [
            { code: 'installed_from_upload', source: null, source_url: null },
            `Installed from an uploaded package. ${RULE} ${SWITCH}`,
        ],
        [
            { code: 'review_pending_from_other_source', source: BEACON, source_url: null },
            `A package from Beacon market is waiting for review. ${RULE} ${REVIEW}`,
        ],
        [
            { code: 'review_pending_from_upload', source: null, source_url: null },
            `An uploaded package is waiting for review. ${RULE} ${REVIEW}`,
        ],
        [
            {
                code: 'review_pending_from_other_source',
                source: null,
                source_url: 'https://old-market.example/index.json',
            },
            'A package from the removed source https://old-market.example/index.json is waiting for review. ' +
                `${RULE} ${REVIEW}`,
        ],
        [
            {
                code: 'installed_from_removed_source',
                source: null,
                source_url: 'https://old-market.example/index.json',
            },
            `Installed from the removed source https://old-market.example/index.json. ${RULE} ${SWITCH}`,
        ],
    ])('%o', (blocker, expected) => {
        expect(pluginStoreInstallBlockerText(blocker)).toBe(expected);
    });
});

describe('pluginStoreInstallBlockerShortText', () => {
    const BEACON = { id: 9, name: 'Beacon market' };
    const REMOVED_URL = 'https://old-market.example/index.json';

    it.each<[PluginStoreInstallBlocker, string]>([
        [
            { code: 'installed_from_other_source', source: BEACON, source_url: REMOVED_URL },
            "Can't install: installed from Beacon market",
        ],
        [
            { code: 'installed_from_removed_source', source: null, source_url: REMOVED_URL },
            "Can't install: installed from a removed source",
        ],
        [{ code: 'installed_from_upload', source: null, source_url: null }, "Can't install: installed from an upload"],
        [
            { code: 'review_pending_from_other_source', source: BEACON, source_url: REMOVED_URL },
            "Can't install: a package from Beacon market awaits review",
        ],
        [
            { code: 'review_pending_from_other_source', source: null, source_url: REMOVED_URL },
            "Can't install: a package from another source awaits review",
        ],
        [
            { code: 'review_pending_from_upload', source: null, source_url: null },
            "Can't install: an uploaded package awaits review",
        ],
    ])('%o', (blocker, expected) => {
        expect(pluginStoreInstallBlockerShortText(blocker)).toBe(expected);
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
