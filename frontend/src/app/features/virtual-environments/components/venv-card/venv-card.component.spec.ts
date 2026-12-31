import { TestBed } from '@angular/core/testing';

import { Venv } from '../../models/venv.model';
import { VenvCardComponent } from './venv-card.component';

// jsdom has no ResizeObserver; appOverflowItems only needs it to exist to start measuring.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const VENV: Venv = {
    id: 7,
    name: 'ml base',
    libs: [],
    status: 'completed',
    error: null,
    owner: null,
    created_at: null,
    is_favorite: false,
    is_default: false,
};

describe('VenvCardComponent opening the venv', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it.each([
        { canEdit: true, opens: 1 },
        { canEdit: false, opens: 0 },
    ])('opens the venv $opens time(s) on a card click, canEdit $canEdit', ({ canEdit, opens }) => {
        TestBed.configureTestingModule({ imports: [VenvCardComponent] });
        const fixture = TestBed.createComponent(VenvCardComponent);
        fixture.componentRef.setInput('venv', VENV);
        fixture.componentRef.setInput('canEdit', canEdit);
        const edits = vi.fn();
        fixture.componentInstance.editRequested.subscribe(edits);
        fixture.detectChanges();

        (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>('.venv-card')!.click();

        expect(edits).toHaveBeenCalledTimes(opens);
    });
});

describe('VenvCardComponent updates and selection', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    function render(venv: Venv, inputs: Record<string, unknown> = {}) {
        TestBed.configureTestingModule({ imports: [VenvCardComponent] });
        const fixture = TestBed.createComponent(VenvCardComponent);
        fixture.componentRef.setInput('venv', venv);
        for (const [name, value] of Object.entries(inputs)) fixture.componentRef.setInput(name, value);
        fixture.detectChanges();
        return fixture;
    }

    function lib(name: string, version: string, availableVersion: string | null) {
        return {
            name,
            version,
            specification: '>=1.0',
            available_version: availableVersion,
            description: null,
            is_custom: false,
        };
    }

    it('shows the updates arrow only for libraries with an available version', () => {
        const withUpdate = render({ ...VENV, libs: [lib('pandas', '2.1.0', '2.2.0'), lib('numpy', '2.0.0', null)] });
        expect(
            (withUpdate.nativeElement as HTMLElement).querySelector('[aria-label="Updates available"]')
        ).not.toBeNull();
        TestBed.resetTestingModule();

        const withoutUpdate = render({ ...VENV, libs: [lib('numpy', '2.0.0', null)] });
        expect(
            (withoutUpdate.nativeElement as HTMLElement).querySelector('[aria-label="Updates available"]')
        ).toBeNull();
    });

    it('shows no checkbox until the list picks venvs', () => {
        const fixture = render(VENV, { canEdit: true, canSelect: true });

        expect((fixture.nativeElement as HTMLElement).querySelector('[data-test="venv-card-select"]')).toBeNull();
    });

    it('picks instead of opening the venv while the list picks venvs', () => {
        const fixture = render(VENV, { canEdit: true, canSelect: true, selectionMode: true, selected: false });
        const edits = vi.fn();
        const selections = vi.fn();
        fixture.componentInstance.editRequested.subscribe(edits);
        fixture.componentInstance.selectedChange.subscribe(selections);

        (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>('.venv-card')!.click();

        expect(edits).not.toHaveBeenCalled();
        expect(selections.mock.calls).toEqual([[true]]);
    });

    it('picks itself from Select in its menu', () => {
        const fixture = render(VENV, { canSelect: true });
        const selections = vi.fn();
        fixture.componentInstance.selectedChange.subscribe(selections);

        (fixture.nativeElement as HTMLElement)
            .querySelector<HTMLElement>('[data-test="actions-menu-trigger"]')!
            .click();
        fixture.detectChanges();
        document.querySelector<HTMLElement>('[data-test="actions-menu-select"]')!.click();

        expect(selections.mock.calls).toEqual([[true]]);
    });

    it.each([
        { canSelect: true, canExport: true, canDelete: true, items: ['Select', 'Export', 'Delete'] },
        { canSelect: false, canExport: true, canDelete: true, items: ['Export', 'Delete'] },
        { canSelect: false, canExport: true, canDelete: false, items: ['Export'] },
        { canSelect: false, canExport: false, canDelete: false, items: [] },
    ])('offers $items in its menu', ({ canSelect, canExport, canDelete, items }) => {
        const fixture = render(VENV, { canSelect, canExport, canDelete });
        const trigger = (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>(
            '[data-test="actions-menu-trigger"]'
        );

        trigger?.click();
        fixture.detectChanges();

        expect(
            Array.from(document.querySelectorAll('.actions-menu__item')).map((item) => item.textContent!.trim())
        ).toEqual(items);
    });

    it('selects once from its own checkbox', () => {
        const fixture = render(VENV, { canEdit: true, selectionMode: true, selected: false });
        const selections = vi.fn();
        fixture.componentInstance.selectedChange.subscribe(selections);

        (fixture.nativeElement as HTMLElement)
            .querySelector<HTMLInputElement>('[data-test="venv-card-select"] input')!
            .click();

        expect(selections.mock.calls).toEqual([[true]]);
    });

    function arrow(fixture: ReturnType<typeof render>): HTMLButtonElement {
        return (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(
            '[data-test="venv-card-updates-button"]'
        )!;
    }

    function hoverArrow(fixture: ReturnType<typeof render>): HTMLElement | null {
        arrow(fixture).dispatchEvent(new MouseEvent('mouseenter'));
        fixture.detectChanges();
        return document.querySelector<HTMLElement>('[data-test="venv-card-updates"]');
    }

    const UPDATABLE = { ...VENV, libs: [lib('pandas', '2.1.0', '2.2.0'), lib('requests', '2.31.0', '2.33.0')] };

    it('lists the updates on hover, from the installed version to the new one', () => {
        const fixture = render(UPDATABLE, { canEdit: true });

        const list = hoverArrow(fixture);

        expect(list?.textContent).toContain('2 updates available:');
        expect(list?.textContent).toContain('2.1.0 → 2.2.0');
        expect(list?.textContent).toContain('2.31.0 → 2.33.0');
        expect(list?.querySelector('button')).toBeNull();
    });

    it('lists the first 10 updates on hover and counts the rest', () => {
        const libs = Array.from({ length: 12 }, (_, index) => lib(`library-${index}`, '1.0.0', `1.${index + 1}.0`));
        const fixture = render({ ...VENV, libs }, { canEdit: true });

        const list = hoverArrow(fixture);

        expect(list?.textContent).toContain('12 updates available:');
        expect(list?.textContent).toContain('library-9');
        expect(list?.textContent).not.toContain('library-10');
        expect(list?.textContent).toContain('and 2 more');
    });

    it('shows no "more" line for 10 updates or fewer', () => {
        const libs = Array.from({ length: 10 }, (_, index) => lib(`library-${index}`, '1.0.0', `1.${index + 1}.0`));
        const fixture = render({ ...VENV, libs }, { canEdit: true });

        expect(hoverArrow(fixture)?.textContent).not.toContain('more');
    });

    it('updates every library with an update when I click the arrow', () => {
        const fixture = render(UPDATABLE, { canEdit: true });
        const requests = vi.fn();
        fixture.componentInstance.updateRequested.subscribe(requests);

        arrow(fixture).click();

        expect(requests).toHaveBeenCalledWith(new Set(['pandas', 'requests']));
    });

    it.each([
        { case: 'the libraries are locked', venv: { ...UPDATABLE, libs_lock: 'Locked by a grant.' }, canEdit: true },
        { case: 'the venv is building', venv: { ...UPDATABLE, status: 'processing' as const }, canEdit: true },
        {
            case: 'the venv waits for a custom library to build',
            venv: { ...UPDATABLE, status: 'waiting' as const },
            canEdit: true,
        },
        { case: 'I may not edit it', venv: UPDATABLE, canEdit: false },
    ])('lists the updates but updates nothing on click when $case', ({ venv, canEdit }) => {
        const fixture = render(venv, { canEdit });
        const requests = vi.fn();
        fixture.componentInstance.updateRequested.subscribe(requests);

        expect(hoverArrow(fixture)?.textContent).toContain('2.1.0 → 2.2.0');
        arrow(fixture).click();

        expect(requests).not.toHaveBeenCalled();
        expect(arrow(fixture).getAttribute('aria-disabled')).toBe('true');
    });

    it('places the arrow before the star', () => {
        const fixture = render(UPDATABLE, { canEdit: true });
        const actions = Array.from(
            (fixture.nativeElement as HTMLElement).querySelectorAll('.venv-card__actions > *')
        ).map((node) => node.getAttribute('data-test') ?? node.getAttribute('aria-label'));

        expect(actions.indexOf('venv-card-updates-button')).toBeLessThan(actions.indexOf('Add to favorites'));
    });
});

describe('VenvCardComponent default venv', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    function render(venv: Venv, inputs: Record<string, unknown> = {}) {
        TestBed.configureTestingModule({ imports: [VenvCardComponent] });
        const fixture = TestBed.createComponent(VenvCardComponent);
        fixture.componentRef.setInput('venv', venv);
        for (const [name, value] of Object.entries(inputs)) fixture.componentRef.setInput(name, value);
        fixture.detectChanges();
        return fixture;
    }

    function openMenu(fixture: ReturnType<typeof render>): string[] {
        (fixture.nativeElement as HTMLElement)
            .querySelector<HTMLElement>('[data-test="actions-menu-trigger"]')
            ?.click();
        fixture.detectChanges();
        return Array.from(document.querySelectorAll('.actions-menu__item')).map((item) => item.textContent!.trim());
    }

    it.each([
        { isDefault: true, shown: true },
        { isDefault: false, shown: false },
    ])('shows the Default badge: $shown when is_default is $isDefault', ({ isDefault, shown }) => {
        const fixture = render({ ...VENV, is_default: isDefault });

        const badge = (fixture.nativeElement as HTMLElement).querySelector('[data-test="venv-card-default-badge"]');

        expect(badge !== null).toBe(shown);
    });

    it.each([
        { case: 'a ready venv', venv: VENV, canEdit: true, items: ['Set as default'] },
        { case: 'a failed venv', venv: { ...VENV, status: 'failed' as const }, canEdit: true, items: [] },
        { case: 'the default', venv: { ...VENV, is_default: true }, canEdit: true, items: ['Remove default'] },
        { case: 'a ready venv without update permission', venv: VENV, canEdit: false, items: [] },
        {
            case: 'the default without update permission',
            venv: { ...VENV, is_default: true },
            canEdit: false,
            items: [],
        },
    ])('offers $items in the menu of $case', ({ venv, canEdit, items }) => {
        const fixture = render(venv, { canEdit });

        expect(openMenu(fixture)).toEqual(items);
    });

    it.each([
        { venv: VENV, item: 'set-default', emitted: true },
        { venv: { ...VENV, is_default: true }, item: 'remove-default', emitted: false },
    ])('asks for is_default $emitted from its menu item $item', ({ venv, item, emitted }) => {
        const fixture = render(venv, { canEdit: true });
        const changes = vi.fn();
        fixture.componentInstance.defaultChange.subscribe(changes);

        openMenu(fixture);
        document.querySelector<HTMLElement>(`[data-test="actions-menu-${item}"]`)!.click();

        expect(changes.mock.calls).toEqual([[emitted]]);
    });
});
