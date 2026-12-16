import { OverlayContainer } from '@angular/cdk/overlay';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode } from '@shared/models';
import { Observable, of, Subject, tap, throwError } from 'rxjs';

import { PermissionsService } from '../../../../../../../services/auth/permissions.service';
import { ToastService } from '../../../../../../../services/notifications';
import { CollectionStatus, CreateCollectionDtoResponse } from '../../../../../models/collection.model';
import { COLLECTION_AUTOSAVE_DEBOUNCE_MS } from '../../../../../services/collection-field-save.service';
import { CollectionsStorageService } from '../../../../../services/collections-storage.service';
import { CollectionBasicsComponent } from './collection-basics.component';

const COLLECTION: CreateCollectionDtoResponse = {
    collection_id: 7,
    collection_name: 'CoreStack',
    description: 'Release notes',
    status: CollectionStatus.COMPLETED,
    document_count: 0,
    rag_configurations: [],
    created_at: '2026-03-12T13:28:23Z',
    updated_at: '2026-03-12T13:28:23Z',
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

interface Rendered {
    fixture: ComponentFixture<CollectionBasicsComponent>;
    host: HTMLElement;
    update: ReturnType<typeof vi.fn>;
    toast: { success: ReturnType<typeof vi.fn>; error: ReturnType<typeof vi.fn> };
}

function render(
    allowedActions: ActionCode[],
    respond: (body: Partial<CreateCollectionDtoResponse>) => Observable<CreateCollectionDtoResponse> = (body) =>
        of({ ...COLLECTION, ...body }),
    collectionOverrides: Partial<CreateCollectionDtoResponse> = {}
): Rendered {
    // Stands in for the storage cache: a response updates the cached collection, as the real storage does.
    const cache = signal<CreateCollectionDtoResponse[]>([COLLECTION, { ...COLLECTION, collection_id: 8 }]);
    const update = vi.fn((id: number, body: Partial<CreateCollectionDtoResponse>) =>
        respond(body).pipe(
            tap(() =>
                cache.update((collections) =>
                    collections.map((collection) =>
                        collection.collection_id === id ? { ...collection, ...body } : collection
                    )
                )
            )
        )
    );
    const toast = { success: vi.fn(), error: vi.fn() };
    TestBed.configureTestingModule({
        providers: [
            {
                provide: PermissionsService,
                useValue: { can: (_: unknown, action: ActionCode) => allowedActions.includes(action) },
            },
            { provide: CollectionsStorageService, useValue: { updateCollectionById: update, fullCollections: cache } },
            { provide: ToastService, useValue: toast },
        ],
    });
    const fixture = TestBed.createComponent(CollectionBasicsComponent);
    fixture.componentRef.setInput('collection', { ...COLLECTION, ...collectionOverrides });
    fixture.detectChanges();
    return { fixture, host: fixture.nativeElement as HTMLElement, update, toast };
}

function openMenu({ fixture, host }: Rendered): HTMLElement {
    host.querySelector<HTMLButtonElement>('[aria-label="More actions"]')!.click();
    fixture.detectChanges();
    return TestBed.inject(OverlayContainer).getContainerElement();
}

function menuItems(rendered: Rendered): HTMLButtonElement[] {
    return Array.from(openMenu(rendered).querySelectorAll<HTMLButtonElement>('[role="menuitem"]'));
}

function menuLabels(rendered: Rendered): (string | undefined)[] {
    return menuItems(rendered).map((item) => item.textContent?.trim());
}

function guidance(host: HTMLElement): HTMLTextAreaElement | null {
    return host.querySelector<HTMLTextAreaElement>('textarea#collection-guidance');
}

function nameInput(host: HTMLElement): HTMLInputElement {
    return host.querySelector<HTMLInputElement>('input#col-name')!;
}

function type(
    fixture: ComponentFixture<CollectionBasicsComponent>,
    field: HTMLInputElement | HTMLTextAreaElement,
    value: string
): void {
    field.value = value;
    field.dispatchEvent(new Event('input'));
    fixture.detectChanges();
}

function blur(fixture: ComponentFixture<CollectionBasicsComponent>, field: HTMLTextAreaElement): void {
    field.dispatchEvent(new Event('blur'));
    fixture.detectChanges();
}

// jsdom has no ResizeObserver; the guidance field only needs it to exist to watch its width.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

const EDITOR = [ActionCode.Read, ActionCode.Update, ActionCode.Delete, ActionCode.Export];
const VIEWER = [ActionCode.Read];

describe('CollectionBasicsComponent permissions', () => {
    it('gives a read-only user no editable fields, no Export and no Delete', () => {
        const rendered = render(VIEWER);

        expect(guidance(rendered.host)).toBeNull();
        expect(rendered.host.querySelector('input#col-name')).toBeNull();
        expect(menuLabels(rendered)).toEqual(['View details']);
    });

    it('offers View details, Export and Delete in that order to a user with every action', () => {
        expect(menuLabels(render(EDITOR))).toEqual(['View details', 'Export', 'Delete']);
    });

    it('hides Export from a user who may delete but not export', () => {
        expect(menuLabels(render([ActionCode.Read, ActionCode.Delete]))).toEqual(['View details', 'Delete']);
    });

    it('hides Delete from a user who may export but not delete', () => {
        expect(menuLabels(render([ActionCode.Read, ActionCode.Export]))).toEqual(['View details', 'Export']);
    });
});

describe('CollectionBasicsComponent export menu item', () => {
    it('disables Export and shows "Exporting…" while an export of the collection is in flight', () => {
        const rendered = render(EDITOR);
        rendered.fixture.componentRef.setInput('exporting', true);
        rendered.fixture.detectChanges();

        const exportItem = menuItems(rendered)[1];
        expect(exportItem.textContent?.trim()).toBe('Exporting…');
        expect(exportItem.getAttribute('aria-disabled')).toBe('true');
    });

    it('enables Export and labels it "Export" when no export is in flight', () => {
        const rendered = render(EDITOR);

        const exportItem = menuItems(rendered)[1];
        expect(exportItem.textContent?.trim()).toBe('Export');
        expect(exportItem.getAttribute('aria-disabled')).not.toBe('true');
    });

    it.each([
        {
            case: 'without Edit or Delete: read-only name, no Delete',
            actions: [ActionCode.Read],
            edit: false,
            menu: ['View details'],
        },
        {
            case: 'with Edit and Delete: editable name, Delete offered',
            actions: [ActionCode.Read, ActionCode.Update, ActionCode.Delete],
            edit: true,
            menu: ['View details', 'Delete'],
        },
    ])('judges a collection $case, whatever the role grants', ({ actions, edit, menu }) => {
        const rendered = render(Object.values(ActionCode), undefined, { entity_actions_allowed: actions });

        expect(rendered.host.querySelector('input#col-name') !== null).toBe(edit);
        expect(menuLabels(rendered)).toEqual(menu);
    });
});

describe('CollectionBasicsComponent guidance for agents autosave', () => {
    it('saves the trimmed guidance when the field loses focus, not while typing', () => {
        const { fixture, host, update } = render(EDITOR);
        expect(guidance(host)!.value).toBe('Release notes');

        type(fixture, guidance(host)!, '  Release notes for agents  ');
        expect(update).not.toHaveBeenCalled();
        blur(fixture, guidance(host)!);

        expect(update).toHaveBeenCalledExactlyOnceWith(7, { description: 'Release notes for agents' });
    });

    it('does not save guidance that was not edited or matches the stored one', () => {
        const { fixture, host, update } = render(EDITOR);

        blur(fixture, guidance(host)!);
        type(fixture, guidance(host)!, 'Release notes ');
        blur(fixture, guidance(host)!);

        expect(update).not.toHaveBeenCalled();
    });

    it('saves cleared guidance, which unlike the name may be empty', () => {
        const { fixture, host, update } = render(EDITOR);

        type(fixture, guidance(host)!, '   ');
        blur(fixture, guidance(host)!);

        expect(update).toHaveBeenCalledExactlyOnceWith(7, { description: '' });
    });

    it('saves guidance up to the backend limit and never longer guidance', () => {
        const { fixture, host, update } = render(EDITOR);

        type(fixture, guidance(host)!, 'x'.repeat(2001));
        blur(fixture, guidance(host)!);

        expect(update).not.toHaveBeenCalled();

        type(fixture, guidance(host)!, 'x'.repeat(2000));
        blur(fixture, guidance(host)!);

        expect(update).toHaveBeenCalledExactlyOnceWith(7, { description: 'x'.repeat(2000) });
    });

    it('reverts to the stored guidance when the save fails', () => {
        const { fixture, host } = render(EDITOR, () => throwError(() => new Error('500')));

        type(fixture, guidance(host)!, 'Draft guidance');
        blur(fixture, guidance(host)!);

        expect(guidance(host)!.value).toBe('Release notes');
    });

    it('sends nothing on a blur after a failed save', () => {
        const { fixture, host, update } = render(EDITOR, () => throwError(() => new Error('500')));

        type(fixture, guidance(host)!, 'Draft guidance');
        blur(fixture, guidance(host)!);
        blur(fixture, guidance(host)!);

        expect(update).toHaveBeenCalledOnce();
    });

    it('leaves the guidance being typed alone when a save for the previous collection fails', () => {
        const response = new Subject<CreateCollectionDtoResponse>();
        const { fixture, host } = render(EDITOR, () => response);

        type(fixture, guidance(host)!, 'For collection 7');
        fixture.componentRef.setInput('collection', { ...COLLECTION, collection_id: 8, description: 'Other' });
        fixture.detectChanges();
        type(fixture, guidance(host)!, 'For collection 8');
        response.error(new Error('500'));
        fixture.detectChanges();

        expect(guidance(host)!.value).toBe('For collection 8');
    });

    it('follows guidance changed elsewhere once its own save has succeeded', () => {
        const { fixture, host } = render(EDITOR);

        type(fixture, guidance(host)!, 'Saved here');
        blur(fixture, guidance(host)!);
        fixture.componentRef.setInput('collection', { ...COLLECTION, description: 'Edited in wizard' });
        fixture.detectChanges();

        expect(guidance(host)!.value).toBe('Edited in wizard');
    });

    it('keeps guidance typed after a rejected save and sends it on the next blur', () => {
        const response = new Subject<CreateCollectionDtoResponse>();
        const { fixture, host, update } = render(EDITOR, () => response);

        type(fixture, guidance(host)!, 'First');
        blur(fixture, guidance(host)!);
        type(fixture, guidance(host)!, 'First and more');
        response.error(new Error('500'));
        fixture.detectChanges();

        expect(guidance(host)!.value).toBe('First and more');

        blur(fixture, guidance(host)!);

        expect(update.mock.calls.map(([, body]) => body)).toEqual([
            { description: 'First' },
            { description: 'First and more' },
        ]);
    });

    it.each([
        [
            'another collection is selected',
            (fixture: ComponentFixture<CollectionBasicsComponent>): void => {
                fixture.componentRef.setInput('collection', { ...COLLECTION, collection_id: 8 });
                fixture.detectChanges();
            },
        ],
        [
            'the component is destroyed',
            (fixture: ComponentFixture<CollectionBasicsComponent>): void => fixture.destroy(),
        ],
    ])('sends blurred guidance once when %s before the save fails', (_, leave) => {
        const response = new Subject<CreateCollectionDtoResponse>();
        const { fixture, host, update } = render(EDITOR, () => response);

        type(fixture, guidance(host)!, 'Sent on blur');
        blur(fixture, guidance(host)!);
        leave(fixture);
        response.error(new Error('500'));

        expect(update).toHaveBeenCalledExactlyOnceWith(7, { description: 'Sent on blur' });
    });

    it('saves unsaved guidance to the edited collection when another is selected without a blur', () => {
        const { fixture, host, update } = render(EDITOR);

        type(fixture, guidance(host)!, 'For collection 7');
        fixture.componentRef.setInput('collection', { ...COLLECTION, collection_id: 8, description: 'Other' });
        fixture.detectChanges();

        expect(update).toHaveBeenCalledExactlyOnceWith(7, { description: 'For collection 7' });
        expect(guidance(host)!.value).toBe('Other');
    });

    it('saves unsaved guidance when the component is destroyed without a blur', () => {
        const { fixture, host, update } = render(EDITOR);

        type(fixture, guidance(host)!, 'Typed just before leaving');
        fixture.destroy();

        expect(update).toHaveBeenCalledExactlyOnceWith(7, { description: 'Typed just before leaving' });
    });

    it('keeps guidance typed while a save is in flight and saves it on the next blur', () => {
        const response = new Subject<CreateCollectionDtoResponse>();
        const { fixture, host, update } = render(EDITOR, () => response);

        type(fixture, guidance(host)!, 'First');
        blur(fixture, guidance(host)!);
        type(fixture, guidance(host)!, 'First and more');
        response.next({ ...COLLECTION, description: 'First' });
        response.complete();
        fixture.componentRef.setInput('collection', { ...COLLECTION, description: 'First' });
        fixture.detectChanges();

        expect(guidance(host)!.value).toBe('First and more');

        blur(fixture, guidance(host)!);

        expect(update).toHaveBeenLastCalledWith(7, { description: 'First and more' });
    });

    it('still saves guidance equal to the stored one while a different guidance is in flight', () => {
        const responses: Subject<CreateCollectionDtoResponse>[] = [];
        const { fixture, host, update } = render(EDITOR, () => {
            const response = new Subject<CreateCollectionDtoResponse>();
            responses.push(response);
            return response;
        });

        type(fixture, guidance(host)!, 'Changed');
        blur(fixture, guidance(host)!);
        type(fixture, guidance(host)!, 'Release notes');
        blur(fixture, guidance(host)!);
        responses[0].next({ ...COLLECTION, description: 'Changed' });
        responses[0].complete();

        expect(update.mock.calls.map(([, body]) => body)).toEqual([
            { description: 'Changed' },
            { description: 'Release notes' },
        ]);
    });

    it('follows guidance changed elsewhere while the field is not being edited', () => {
        const { fixture, host } = render(EDITOR);

        fixture.componentRef.setInput('collection', { ...COLLECTION, description: 'Edited in wizard' });
        fixture.detectChanges();

        expect(guidance(host)!.value).toBe('Edited in wizard');
    });
});

describe('CollectionBasicsComponent collection name autosave', () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    it('saves the trimmed name once typing pauses', () => {
        const { fixture, host, update } = render(EDITOR);

        type(fixture, nameInput(host), 'CoreStack');
        vi.advanceTimersByTime(COLLECTION_AUTOSAVE_DEBOUNCE_MS - 1);
        type(fixture, nameInput(host), 'CoreStack v2 ');
        vi.advanceTimersByTime(COLLECTION_AUTOSAVE_DEBOUNCE_MS - 1);
        expect(update).not.toHaveBeenCalled();

        vi.advanceTimersByTime(1);

        expect(update).toHaveBeenCalledExactlyOnceWith(7, { collection_name: 'CoreStack v2' });
    });

    it('does not save an empty name', () => {
        const { fixture, host, update } = render(EDITOR);

        type(fixture, nameInput(host), '   ');
        vi.advanceTimersByTime(COLLECTION_AUTOSAVE_DEBOUNCE_MS);

        expect(update).not.toHaveBeenCalled();
    });

    it('does not save a name that matches the stored one', () => {
        const { fixture, host, update } = render(EDITOR);

        type(fixture, nameInput(host), 'CoreStack ');
        vi.advanceTimersByTime(COLLECTION_AUTOSAVE_DEBOUNCE_MS);

        expect(update).not.toHaveBeenCalled();
    });

    it('keeps the unsaved name when the save fails', () => {
        const { fixture, host } = render(EDITOR, () => throwError(() => new Error('500')));

        type(fixture, nameInput(host), 'Draft name');
        vi.advanceTimersByTime(COLLECTION_AUTOSAVE_DEBOUNCE_MS);
        fixture.componentRef.setInput('collection', { ...COLLECTION });
        fixture.detectChanges();

        expect(nameInput(host).value).toBe('Draft name');
    });

    it('saves to the edited collection right away when another is selected mid-debounce', () => {
        const { fixture, host, update } = render(EDITOR);

        type(fixture, nameInput(host), 'For collection 7');
        fixture.componentRef.setInput('collection', { ...COLLECTION, collection_id: 8, collection_name: 'Other' });
        fixture.detectChanges();

        expect(update).toHaveBeenCalledExactlyOnceWith(7, { collection_name: 'For collection 7' });
        expect(nameInput(host).value).toBe('Other');

        type(fixture, nameInput(host), 'For collection 8');
        vi.advanceTimersByTime(COLLECTION_AUTOSAVE_DEBOUNCE_MS);

        expect(update).toHaveBeenLastCalledWith(8, { collection_name: 'For collection 8' });
        expect(update).toHaveBeenCalledTimes(2);
    });

    it('finishes a save already in flight after the component is destroyed', () => {
        const response = new Subject<CreateCollectionDtoResponse>();
        const { fixture, host, update, toast } = render(EDITOR, () => response);

        type(fixture, nameInput(host), 'In flight');
        vi.advanceTimersByTime(COLLECTION_AUTOSAVE_DEBOUNCE_MS);
        fixture.destroy();
        response.next({ ...COLLECTION, collection_name: 'In flight' });
        response.complete();

        expect(update).toHaveBeenCalledExactlyOnceWith(7, { collection_name: 'In flight' });
        expect(toast.success).toHaveBeenCalledOnce();
    });

    it('still saves a name equal to the stored one while a different name is in flight', () => {
        const responses: Subject<CreateCollectionDtoResponse>[] = [];
        const { fixture, host, update } = render(EDITOR, () => {
            const response = new Subject<CreateCollectionDtoResponse>();
            responses.push(response);
            return response;
        });

        type(fixture, nameInput(host), 'CoreStack v2');
        vi.advanceTimersByTime(COLLECTION_AUTOSAVE_DEBOUNCE_MS);
        type(fixture, nameInput(host), 'CoreStack');
        vi.advanceTimersByTime(COLLECTION_AUTOSAVE_DEBOUNCE_MS);
        responses[0].next({ ...COLLECTION, collection_name: 'CoreStack v2' });
        responses[0].complete();

        expect(update.mock.calls.map(([, body]) => body)).toEqual([
            { collection_name: 'CoreStack v2' },
            { collection_name: 'CoreStack' },
        ]);
    });

    it('keeps a name typed while a save is in flight instead of resetting it to the saved value', () => {
        const response = new Subject<CreateCollectionDtoResponse>();
        const { fixture, host } = render(EDITOR, () => response);

        type(fixture, nameInput(host), 'First');
        vi.advanceTimersByTime(COLLECTION_AUTOSAVE_DEBOUNCE_MS);
        type(fixture, nameInput(host), 'First and more');
        response.next({ ...COLLECTION, collection_name: 'First' });
        response.complete();
        fixture.componentRef.setInput('collection', { ...COLLECTION, collection_name: 'First' });
        fixture.detectChanges();

        expect(nameInput(host).value).toBe('First and more');
    });

    it('follows a name changed elsewhere while the field is not being edited', () => {
        const { fixture, host } = render(EDITOR);

        fixture.componentRef.setInput('collection', { ...COLLECTION, collection_name: 'Renamed in wizard' });
        fixture.detectChanges();

        expect(nameInput(host).value).toBe('Renamed in wizard');
    });
});
