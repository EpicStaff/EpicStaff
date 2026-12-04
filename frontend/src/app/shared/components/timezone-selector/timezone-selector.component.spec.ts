import { ComponentFixture, TestBed } from '@angular/core/testing';

import { normalizeIana, TimezoneSelectorComponent } from './timezone-selector.component';

describe('normalizeIana', () => {
    it('maps the legacy Kiev zone to Kyiv and keeps current names', () => {
        expect(normalizeIana('Europe/Kiev')).toBe('Europe/Kyiv');
        expect(normalizeIana('America/New_York')).toBe('America/New_York');
    });
});

describe('TimezoneSelectorComponent search', () => {
    function mount(value: string) {
        const fixture = TestBed.createComponent(TimezoneSelectorComponent);
        fixture.detectChanges();
        fixture.componentInstance.writeValue(value);
        const picked: string[] = [];
        fixture.componentInstance.registerOnChange((iana) => picked.push(iana));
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

    afterEach(() => {
        vi.useRealTimers();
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
});
