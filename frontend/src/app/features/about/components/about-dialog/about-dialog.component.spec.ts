import { DialogRef } from '@angular/cdk/dialog';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NEVER } from 'rxjs';

import { ToastService } from '../../../../services/notifications';
import { FrontendBuild, SystemInfo } from '../../models/system-info.model';
import { SystemInfoService } from '../../services/system-info.service';
import { AboutDialogComponent } from './about-dialog.component';

const SHA = '3f9c2a1e8b7d4c5a6e9f0123456789abcdef0123';

const INFO: SystemInfo = {
    version: 'v1.6.0',
    git_ref: 'main',
    git_sha: SHA,
    commit_date: '2026-11-24T08:00:00Z',
    import_version: 6,
    timezone: 'UTC',
    features: { chats: true, plugins: false, session_audit: true, user_audit: false },
};
const FRONTEND: FrontendBuild = { gitSha: SHA, commitDate: '2026-11-24T08:00:00Z' };

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('AboutDialogComponent', () => {
    let fixture: ComponentFixture<AboutDialogComponent>;
    let element: HTMLElement;
    let writeText: ReturnType<typeof vi.fn>;
    /** The page's own clipboard, put back after each test. */
    let originalClipboard: PropertyDescriptor | undefined;

    beforeEach(() => {
        // jsdom has no ResizeObserver; the buttons collapse on overflow and need one.
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        writeText = vi.fn().mockResolvedValue(undefined);
        originalClipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard');
        Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });

        TestBed.configureTestingModule({
            providers: [
                { provide: SystemInfoService, useValue: { systemInfo: signal(INFO), frontendBuild: signal(FRONTEND) } },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
                { provide: DialogRef, useValue: { close: vi.fn(), keydownEvents: NEVER } },
            ],
        });
        fixture = TestBed.createComponent(AboutDialogComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        if (originalClipboard) {
            Object.defineProperty(navigator, 'clipboard', originalClipboard);
        } else {
            delete (navigator as { clipboard?: Clipboard }).clipboard;
        }
    });

    function footerButton(label: string): HTMLButtonElement {
        const found = Array.from(element.querySelectorAll<HTMLButtonElement>('.dialog__actions button')).find(
            (button) => button.textContent!.trim() === label
        );
        if (!found) {
            throw new Error(`The footer has no "${label}" button.`);
        }
        return found;
    }

    it('copies the diagnostics text without the page query or hash', async () => {
        const originalUrl = location.href;
        history.pushState(null, '', '/flows/12?token=secret#node-3');
        try {
            footerButton('Copy').click();
            await fixture.whenStable();
        } finally {
            history.pushState(null, '', originalUrl);
        }

        const copied = writeText.mock.calls[0][0] as string;
        expect(copied).toContain('EpicStaff v1.6.0\nBranch: main\n');
        expect(copied).toContain(`Page: ${location.origin}/flows/12\n`);
        expect(copied).not.toContain('token=secret');
        expect(copied).not.toContain('node-3');
        expect(copied).toContain(`Browser: ${navigator.userAgent}\n`);
    });
});
