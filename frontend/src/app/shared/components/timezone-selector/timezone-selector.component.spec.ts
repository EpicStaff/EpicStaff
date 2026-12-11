import { ComponentFixture, TestBed } from '@angular/core/testing';

import { TimezoneSelectorComponent } from './timezone-selector.component';

describe('TimezoneSelectorComponent search', () => {
    function mount(value: string | null, offerBrowserZone?: boolean) {
        const fixture = TestBed.createComponent(TimezoneSelectorComponent);
        if (offerBrowserZone !== undefined) fixture.componentRef.setInput('offerBrowserZone', offerBrowserZone);
        fixture.detectChanges();
        fixture.componentInstance.writeValue(value);
        fixture.detectChanges();
        const picked: (string | null)[] = [];
        fixture.componentInstance.registerOnChange((zone) => picked.push(zone));
        document.body.appendChild(fixture.nativeElement);
        return { fixture, picked };
    }

    function search(): HTMLInputElement {
        return document.querySelector<HTMLInputElement>('.tz-selector__search')!;
    }

    function open(fixture: ComponentFixture<TimezoneSelectorComponent>): void {
        vi.useFakeTimers();
        fixture.nativeElement.querySelector('.tz-selector__btn').click();
        fixture.detectChanges();
        vi.advanceTimersByTime(50);
        fixture.detectChanges();
    }

    function typeAndPressEnter(fixture: ComponentFixture<TimezoneSelectorComponent>, text: string): void {
        search().value = text;
        search().dispatchEvent(new Event('input'));
        fixture.detectChanges();
        search().dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', code: 'Enter', bubbles: true }));
        fixture.detectChanges();
    }

    function pickFirstOption(fixture: ComponentFixture<TimezoneSelectorComponent>): string {
        const first = document.querySelector<HTMLElement>('.tz-selector__option')!;
        const label = first.textContent?.trim() ?? '';
        first.click();
        fixture.detectChanges();
        return label;
    }

    afterEach(() => {
        vi.useRealTimers();
        vi.restoreAllMocks();
        document
            .querySelectorAll('app-timezone-selector, .cdk-overlay-container')
            .forEach((element) => element.remove());
    });

    it.each<[string, string, string[]]>([
        ['picks the first match', 'tokyo', ['Asia/Tokyo']],
        ['picks nothing when nothing matches', 'no such zone', []],
    ])('%s on Enter after typing %j', (_case, text, expected) => {
        const { fixture, picked } = mount('Europe/Kyiv');
        open(fixture);

        typeAndPressEnter(fixture, text);

        expect(picked).toEqual(expected);
    });

    // An empty value means "no zone of its own": the field follows the browser's zone.
    it('offers the browser timezone first, naming the zone, and picking it writes an empty value', () => {
        vi.spyOn(Intl.DateTimeFormat.prototype, 'resolvedOptions').mockReturnValue({
            timeZone: 'Asia/Tokyo',
        } as Intl.ResolvedDateTimeFormatOptions);
        const { fixture, picked } = mount('America/New_York', true);
        open(fixture);

        expect(pickFirstOption(fixture)).toContain('Asia/Tokyo');
        expect(picked).toEqual([null]);
    });
});
