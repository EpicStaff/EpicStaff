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

describe('TimezoneSelectorComponent default option', () => {
    const DEFAULT_LABEL = 'Instance default (UTC)';

    function mount(value: string | null, defaultOptionLabel: string | null) {
        const fixture = TestBed.createComponent(TimezoneSelectorComponent);
        fixture.componentRef.setInput('defaultOptionLabel', defaultOptionLabel);
        fixture.detectChanges();
        fixture.componentInstance.writeValue(value);
        const picked: (string | null)[] = [];
        fixture.componentInstance.registerOnChange((iana) => picked.push(iana));
        document.body.appendChild(fixture.nativeElement);
        fixture.detectChanges();
        return { fixture, picked };
    }

    function open(fixture: ComponentFixture<TimezoneSelectorComponent>): void {
        fixture.nativeElement.querySelector('.tz-selector__btn').click();
        fixture.detectChanges();
    }

    function options(): HTMLElement[] {
        return Array.from(document.querySelectorAll<HTMLElement>('.tz-selector__option'));
    }

    afterEach(() => {
        document
            .querySelectorAll('app-timezone-selector, .cdk-overlay-container')
            .forEach((element) => element.remove());
    });

    it('lists the default entry first, and picking it sets null and shows its label', () => {
        const { fixture, picked } = mount('Europe/Kyiv', DEFAULT_LABEL);
        open(fixture);

        expect(options()[0].textContent).toContain(DEFAULT_LABEL);
        options()[0].click();
        fixture.detectChanges();

        expect(picked).toEqual([null]);
        expect(fixture.nativeElement.querySelector('.tz-selector__text').textContent).toContain(DEFAULT_LABEL);
    });

    it('shows the default label for a null value', () => {
        const { fixture } = mount(null, DEFAULT_LABEL);

        expect(fixture.nativeElement.querySelector('.tz-selector__text').textContent).toContain(DEFAULT_LABEL);
    });

    it('has no default entry without the input', () => {
        const { fixture } = mount('Europe/Kyiv', null);
        open(fixture);

        expect(options().some((option) => option.textContent?.includes('default'))).toBe(false);
    });
    it('names the trigger by the label element it is pointed at', () => {
        const { fixture } = mount('Europe/Kyiv', null);
        fixture.componentRef.setInput('ariaLabelledby', 'tz-label');
        fixture.detectChanges();

        expect(fixture.nativeElement.querySelector('.tz-selector__btn').getAttribute('aria-labelledby')).toBe(
            'tz-label'
        );
    });

    it('marks the selected value as selected, not the keyboard-highlighted option', () => {
        const { fixture } = mount('Asia/Tokyo', null);
        open(fixture);
        const search = document.querySelector<HTMLInputElement>('.tz-selector__search')!;
        search.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
        fixture.detectChanges();

        const selected = options().filter((option) => option.getAttribute('aria-selected') === 'true');
        expect(selected.map((option) => option.querySelector('.tz-selector__iana')!.textContent)).toEqual([
            'Asia/Tokyo',
        ]);
    });
});
