import { ComponentFixture, TestBed } from '@angular/core/testing';
import type { Mock } from 'vitest';

import { SELECTED_MICROPHONE_STORAGE_KEY, WavRecorderService } from '../../../../../services/wav-recorder.service';
import { MicrophoneSelectorComponent } from './microphone-selector.component';

// jsdom has no ResizeObserver; the items' overflow tooltip only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function audioInput(deviceId: string, label: string): MediaDeviceInfo {
    return { deviceId, kind: 'audioinput', label, groupId: '' } as MediaDeviceInfo;
}

const LAPTOP = audioInput('mic-laptop', 'Laptop microphone');
const HEADSET = audioInput('mic-headset', 'Headset');

describe('MicrophoneSelectorComponent', () => {
    let fixture: ComponentFixture<MicrophoneSelectorComponent>;
    let host: HTMLElement;
    let getUserMedia: Mock;
    let enumerateDevices: Mock;
    let picked: string[];

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        // A browser that grants the microphone and lists two; each getUserMedia call is a permission prompt.
        getUserMedia = vi.fn(() => Promise.resolve({ getTracks: () => [{ stop: () => undefined }] }));
        enumerateDevices = vi.fn(() => Promise.resolve([LAPTOP, HEADSET]));
        Object.defineProperty(navigator, 'mediaDevices', {
            configurable: true,
            value: { getUserMedia, enumerateDevices, addEventListener: () => undefined },
        });
        localStorage.clear();
        vi.spyOn(console, 'error').mockImplementation(() => undefined);

        fixture = TestBed.createComponent(MicrophoneSelectorComponent);
        host = fixture.nativeElement as HTMLElement;
        // In the chat controls the menu anchors to the control bar; here the host stands in for it.
        fixture.componentRef.setInput('menuAnchor', host);
        picked = [];
        fixture.componentInstance.deviceChanged.subscribe((deviceId) => picked.push(deviceId));
        fixture.detectChanges();
    });

    afterEach(() => {
        fixture.destroy();
        localStorage.clear();
        delete (navigator as { mediaDevices?: unknown }).mediaDevices;
        vi.unstubAllGlobals();
        vi.restoreAllMocks();
    });

    function trigger(): HTMLButtonElement {
        return host.querySelector<HTMLButtonElement>('button[aria-haspopup="menu"]')!;
    }

    /** The menu is rendered in the overlay container, outside the component. */
    function menu(): HTMLElement | null {
        return document.querySelector<HTMLElement>('[role="menu"]');
    }

    function menuItems(): HTMLButtonElement[] {
        return Array.from(document.querySelectorAll<HTMLButtonElement>('[role="menuitemradio"]'));
    }

    async function open(): Promise<void> {
        trigger().click();
        await settle();
    }

    async function settle(): Promise<void> {
        fixture.detectChanges();
        await fixture.whenStable();
        fixture.detectChanges();
    }

    it('lists the microphones on the first open, asking the browser under that click and only once', async () => {
        trigger().click();
        // Still inside the click: a prompt asked after an await would lose the user gesture.
        expect(getUserMedia).toHaveBeenCalledTimes(1);
        await settle();
        expect(menuItems().map((item) => item.textContent!.trim())).toEqual(['Laptop microphone', 'Headset']);

        trigger().click();
        await settle();
        await open();

        expect(getUserMedia).toHaveBeenCalledTimes(1);
        expect(menuItems()).toHaveLength(2);
    });

    it('picking another microphone saves it for the next recording and reports it', async () => {
        localStorage.setItem(SELECTED_MICROPHONE_STORAGE_KEY, LAPTOP.deviceId);
        await open();

        menuItems()[1].click();
        await settle();

        expect(localStorage.getItem(SELECTED_MICROPHONE_STORAGE_KEY)).toBe(HEADSET.deviceId);
        expect(picked).toEqual([HEADSET.deviceId]);
    });

    it('picking the microphone already in use reports nothing', async () => {
        localStorage.setItem(SELECTED_MICROPHONE_STORAGE_KEY, HEADSET.deviceId);
        await open();

        menuItems()[1].click();
        await settle();

        expect(picked).toEqual([]);
        expect(localStorage.getItem(SELECTED_MICROPHONE_STORAGE_KEY)).toBe(HEADSET.deviceId);
    });

    it.each([
        {
            case: 'a blocked microphone',
            browser: () =>
                getUserMedia.mockImplementation(() =>
                    Promise.reject(new DOMException('Permission denied', 'NotAllowedError'))
                ),
        },
        { case: 'no microphones', browser: () => enumerateDevices.mockImplementation(() => Promise.resolve([])) },
    ])('shows $case as a warning instead of a list', async ({ browser }) => {
        browser();

        await open();

        expect(menuItems()).toEqual([]);
        const warning = menu()!.querySelector<HTMLElement>('[role="status"]')!;
        expect(warning.textContent!.trim()).not.toBe('');
    });

    it('the keys walk the microphones, wrapping, and Escape hands the focus back to the chevron', async () => {
        localStorage.setItem(SELECTED_MICROPHONE_STORAGE_KEY, LAPTOP.deviceId);
        await open();
        const focused = (): string | undefined => document.activeElement?.textContent?.trim();
        // The CDK key manager reads keyCode, which jsdom's KeyboardEvent init does not set.
        const keyCodes: Record<string, number> = { ArrowUp: 38, ArrowDown: 40, Home: 36, End: 35, Escape: 27 };
        const press = (key: string): void => {
            const event = new KeyboardEvent('keydown', { key, bubbles: true });
            Object.defineProperty(event, 'keyCode', { value: keyCodes[key] });
            document.activeElement!.dispatchEvent(event);
        };
        expect(focused()).toBe('Laptop microphone');

        press('ArrowUp');
        expect(focused()).toBe('Headset');
        press('ArrowDown');
        expect(focused()).toBe('Laptop microphone');
        press('End');
        expect(focused()).toBe('Headset');
        press('Home');
        expect(focused()).toBe('Laptop microphone');

        press('Escape');
        await settle();
        expect(menu()).toBeNull();
        expect(document.activeElement).toBe(trigger());
    });

    it('a click on another button of the bar closes the menu', async () => {
        const bar = document.createElement('div');
        const muteButton = document.createElement('button');
        bar.appendChild(muteButton);
        document.body.appendChild(bar);
        fixture.componentRef.setInput('menuAnchor', bar);
        await open();
        expect(menu()).not.toBeNull();

        muteButton.click();
        await settle();

        expect(menu()).toBeNull();
        bar.remove();
    });

    it('unplugging the chosen microphone moves to the one left; the choice made on load is not reported', async () => {
        const devices = TestBed.inject(WavRecorderService).audioDevices;
        localStorage.setItem(SELECTED_MICROPHONE_STORAGE_KEY, LAPTOP.deviceId);
        devices.set([LAPTOP, HEADSET]);
        await settle();
        expect(picked).toEqual([]);

        devices.set([HEADSET]);
        await settle();

        expect(picked).toEqual([HEADSET.deviceId]);
        expect(localStorage.getItem(SELECTED_MICROPHONE_STORAGE_KEY)).toBe(HEADSET.deviceId);
    });
});
