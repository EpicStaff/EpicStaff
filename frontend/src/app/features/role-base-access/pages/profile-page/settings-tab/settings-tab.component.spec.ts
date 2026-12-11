import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { SettingsTabComponent } from './settings-tab.component';

// jsdom has no ResizeObserver; the menu's overflow tooltips only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('SettingsTabComponent', () => {
    afterEach(() => vi.unstubAllGlobals());

    // The account keeps only settings of the user's own view; settings that shape what is shared with the organization
    // (new agents, LLM configs, knowledge, voice) have no section.
    it('offers only the General, Flow editor, Shortcuts and Code sections', () => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({ providers: [provideRouter([])] });
        const fixture = TestBed.createComponent(SettingsTabComponent);
        fixture.detectChanges();

        const links = Array.from((fixture.nativeElement as HTMLElement).querySelectorAll<HTMLAnchorElement>('nav a'));

        expect(links.map((link) => [link.textContent?.trim(), link.getAttribute('href')])).toEqual([
            ['General', '/general'],
            ['Flow editor', '/flow-editor'],
            ['Shortcuts', '/shortcuts'],
            ['Code', '/code'],
        ]);
    });
});
