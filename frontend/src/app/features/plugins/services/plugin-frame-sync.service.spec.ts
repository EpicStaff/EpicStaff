import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { PLUGIN_FRAME_LIMITS } from '../constants/plugin-frame-protocol.constants';
import { PluginTheme } from '../models/plugin-frame-protocol.model';
import {
    createPluginFrame,
    FakeMessageChannel,
    FakeMessagePort,
    PluginFrame,
    postFromWindow,
} from '../testing/plugin-frame-test-harness';
import { PluginFrameSyncService } from './plugin-frame-sync.service';
import { PluginHostThemeService } from './plugin-host-theme.service';

const FRAME_ORIGIN = 'https://weather.plugins.example.com';
const DARK_THEME: PluginTheme = { mode: 'dark', tokens: { '--es-color-accent': '#685fff' } };

describe('PluginFrameSyncService', () => {
    let service: PluginFrameSyncService;
    let pluginFrame: PluginFrame;
    let navChanges: { path: string; replace: boolean }[];
    let availabilityChanges: string[];

    beforeEach(() => {
        vi.stubGlobal('MessageChannel', FakeMessageChannel);
        navChanges = [];
        availabilityChanges = [];
        TestBed.configureTestingModule({
            providers: [
                PluginFrameSyncService,
                { provide: PluginHostThemeService, useValue: { theme: signal(DARK_THEME) } },
            ],
        });
        service = TestBed.inject(PluginFrameSyncService);
        pluginFrame = createPluginFrame();
    });

    afterEach(() => {
        service.detach();
        vi.unstubAllGlobals();
        vi.useRealTimers();
        document.body.innerHTML = '';
    });

    function attach(): void {
        service.attach(pluginFrame.frame, {
            frameOrigin: FRAME_ORIGIN,
            initialPath: '/forecast?city=Berlin',
            org: { id: 3, name: 'Acme' },
            onNavChanged: (path, replace) => navChanges.push({ path, replace }),
            onAvailabilityChanged: (state) => availabilityChanges.push(state),
        });
    }

    /** Posts `es:ready` from the frame and returns the port EpicStaff transferred with its answer. */
    function handshake(): FakeMessagePort {
        postFromWindow(pluginFrame.frameWindow, { type: 'es:ready', protocol: 1 }, FRAME_ORIGIN);
        const port = pluginFrame.posted.at(-1)?.transfer[0];
        if (!(port instanceof FakeMessagePort)) throw new Error('no port was transferred');
        return port;
    }

    it('answers es:ready from the frame with es:init to the exact plugin origin, and a reload drops the old port', () => {
        attach();

        const firstPort = handshake();

        expect(pluginFrame.posted).toEqual([
            {
                message: {
                    type: 'es:init',
                    protocol: 1,
                    theme: DARK_THEME,
                    nav: { path: '/forecast?city=Berlin' },
                    org: { id: 3, name: 'Acme' },
                },
                targetOrigin: FRAME_ORIGIN,
                transfer: [expect.any(FakeMessagePort)],
            },
        ]);

        service.notifyNavigation('/about');
        handshake();

        expect(firstPort.partner?.closed).toBe(true);
        expect(pluginFrame.posted[1].message).toMatchObject({ type: 'es:init', nav: { path: '/about' } });
        firstPort.postMessage({ type: 'nav.changed', path: '/stale', replace: false });
        expect(navChanges).toEqual([]);
    });

    it('ignores es:ready from any other origin or window, and everything once detached', () => {
        attach();
        const otherFrame = createPluginFrame();

        for (const origin of [
            'https://evil.example',
            window.location.origin,
            'null',
            'https://chat.plugins.example.com',
        ]) {
            postFromWindow(pluginFrame.frameWindow, { type: 'es:ready', protocol: 1 }, origin);
        }
        postFromWindow(window, { type: 'es:ready', protocol: 1 }, FRAME_ORIGIN);
        postFromWindow(otherFrame.frameWindow, { type: 'es:ready', protocol: 1 }, FRAME_ORIGIN);
        postFromWindow(null, { type: 'es:ready', protocol: 1 }, FRAME_ORIGIN);
        service.detach();
        postFromWindow(pluginFrame.frameWindow, { type: 'es:ready', protocol: 1 }, FRAME_ORIGIN);

        expect(pluginFrame.posted).toEqual([]);
        expect(otherFrame.posted).toEqual([]);
    });

    it('passes a canonical nav.changed on, and drops an invalid path or an unknown type', () => {
        attach();
        const port = handshake();

        port.postMessage({ type: 'nav.changed', path: '/forecast?city=Paris', replace: false });
        port.postMessage({ type: 'nav.changed', path: '/a%7e?q=a+b', replace: true });
        port.postMessage({ type: 'nav.changed', path: '/../admin', replace: false });
        port.postMessage({ type: 'nav.changed', path: 'https://evil.example/', replace: false });
        port.postMessage({ type: 'something.new', path: '/x' });

        expect(navChanges).toEqual([
            { path: '/forecast?city=Paris', replace: false },
            { path: '/a~?q=a%20b', replace: true },
        ]);
    });

    it('answers es:error without a port when the page speaks another protocol', () => {
        attach();

        postFromWindow(pluginFrame.frameWindow, { type: 'es:ready', protocol: 2 }, FRAME_ORIGIN);

        expect(pluginFrame.posted).toEqual([
            {
                message: { type: 'es:error', protocol: 1, code: 'unsupported_protocol' },
                targetOrigin: FRAME_ORIGIN,
                transfer: [],
            },
        ]);
    });

    it('accepts at most 120 nav.changed a minute, then accepts again once the window moves on', () => {
        vi.useFakeTimers();
        attach();
        const port = handshake();

        for (let index = 0; index < 125; index++) {
            port.postMessage({ type: 'nav.changed', path: `/page/${index}`, replace: false });
        }
        expect(navChanges).toHaveLength(120);
        expect(navChanges.at(-1)?.path).toBe('/page/119');

        vi.advanceTimersByTime(60_000);
        port.postMessage({ type: 'nav.changed', path: '/later', replace: true });
        expect(navChanges.at(-1)).toEqual({ path: '/later', replace: true });
    });

    it('keeps the nav.changed rate window across a re-handshake, so reloading cannot reset it', () => {
        vi.useFakeTimers();
        attach();
        let port = handshake();
        for (let index = 0; index < PLUGIN_FRAME_LIMITS.maxNavChangesPerMinute; index++) {
            port.postMessage({ type: 'nav.changed', path: `/page/${index}`, replace: false });
        }

        port = handshake();
        port.postMessage({ type: 'nav.changed', path: '/after-reload', replace: false });

        expect(navChanges.at(-1)?.path).not.toBe('/after-reload');
    });

    it('passes availability.changed on for maintenance and unavailable only', () => {
        attach();
        const port = handshake();

        port.postMessage({ type: 'availability.changed', state: 'maintenance' });
        port.postMessage({ type: 'availability.changed', state: 'available' });
        port.postMessage({ type: 'availability.changed', state: 'down' });
        port.postMessage({ type: 'availability.changed' });
        port.postMessage({ type: 'availability.changed', state: 'unavailable' });

        expect(availabilityChanges).toEqual(['maintenance', 'unavailable']);
        expect(navChanges).toEqual([]);
    });

    it('accepts at most 6 availability.changed a minute, also across a re-handshake', () => {
        vi.useFakeTimers();
        attach();
        let port = handshake();
        for (let index = 0; index < 6; index++) {
            port.postMessage({ type: 'availability.changed', state: 'maintenance' });
        }

        port = handshake();
        port.postMessage({ type: 'availability.changed', state: 'unavailable' });
        expect(availabilityChanges).toHaveLength(6);
        expect(availabilityChanges).not.toContain('unavailable');

        vi.advanceTimersByTime(60_000);
        port.postMessage({ type: 'availability.changed', state: 'unavailable' });
        expect(availabilityChanges.at(-1)).toBe('unavailable');
    });

    it('counts nav.changed and availability.changed in windows of their own', () => {
        attach();
        const port = handshake();
        for (let index = 0; index < PLUGIN_FRAME_LIMITS.maxAvailabilityChangesPerMinute; index++) {
            port.postMessage({ type: 'availability.changed', state: 'maintenance' });
        }

        port.postMessage({ type: 'nav.changed', path: '/places', replace: false });

        expect(navChanges).toEqual([{ path: '/places', replace: false }]);
    });

    it('sends nav.navigate for a new EpicStaff address, and nothing for the path the page shows', () => {
        attach();
        const port = handshake();
        port.postMessage({ type: 'nav.changed', path: '/about', replace: false });

        service.notifyNavigation('/about');
        service.notifyNavigation('/forecast?city=Rome');

        expect(port.received).toEqual([{ type: 'nav.navigate', path: '/forecast?city=Rome' }]);
    });
});
