import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { Observable, of, Subject, throwError } from 'rxjs';

import { PluginGrant } from '../../models/plugin-admin.model';
import { PluginSuspendPreview } from '../../models/plugin-suspend-preview.model';
import { buildPluginGrant, buildSuspendPreview } from '../../testing/plugin-fixtures';
import {
    PluginSuspendDialogComponent,
    PluginSuspendDialogData,
    PluginSuspendDialogKind,
} from './plugin-suspend-dialog.component';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const GRANT = buildPluginGrant();
const SUSPENDED: PluginGrant = {
    ...GRANT,
    state: 'suspended',
    allowed_actions: ['resume'],
    suspended_at: '2026-10-21T09:00:00Z',
    purge_after: '2026-11-20T09:00:00Z',
};

describe('PluginSuspendDialogComponent', () => {
    function render(
        preview: Observable<PluginSuspendPreview>,
        answer: Observable<PluginGrant>,
        kind: PluginSuspendDialogKind = 'suspend'
    ) {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        // The requests the caller hands the dialog: the admin grants table's, or the Store panel's.
        const storage = {
            getSuspendPreview: vi.fn(() => preview),
            suspendGrant: vi.fn(() => answer),
        };
        const dialogRef = {
            close: vi.fn(),
            keydownEvents: new Subject<KeyboardEvent>(),
            backdropClick: new Subject<MouseEvent>(),
        };
        const data: PluginSuspendDialogData<PluginGrant> = {
            kind,
            pluginName: 'Weather',
            organizationName: 'Acme',
            loadPreview: storage.getSuspendPreview,
            suspend: storage.suspendGrant,
        };
        TestBed.configureTestingModule({
            imports: [PluginSuspendDialogComponent],
            providers: [
                { provide: DIALOG_DATA, useValue: data },
                { provide: DialogRef, useValue: dialogRef },
            ],
        });
        const fixture = TestBed.createComponent(PluginSuspendDialogComponent);
        const element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
        const button = (label: string): HTMLButtonElement =>
            Array.from(element.querySelectorAll<HTMLButtonElement>('button')).find(
                (candidate) => candidate.textContent?.trim() === label
            )!;
        const suspendButton = (): HTMLButtonElement => button('Suspend');
        return { fixture, element, storage, dialogRef, button, suspendButton };
    }

    afterEach(() => vi.unstubAllGlobals());

    it('suspends the grant once, and closes with the suspended grant when the server answers', () => {
        const answer = new Subject<PluginGrant>();
        const { fixture, storage, dialogRef, suspendButton } = render(of(buildSuspendPreview()), answer);

        suspendButton().click();
        fixture.detectChanges();
        suspendButton().click();

        expect(storage.suspendGrant).toHaveBeenCalledTimes(1);
        expect(dialogRef.close).not.toHaveBeenCalled();

        answer.next(SUSPENDED);

        expect(dialogRef.close).toHaveBeenCalledWith(SUSPENDED);
    });

    it.each<[string, () => Observable<PluginSuspendPreview>]>([
        ['still loading', () => new Subject<PluginSuspendPreview>()],
        ['failed to load', () => throwError(() => new HttpErrorResponse({ status: 500 }))],
    ])('suspends and closes with the suspended grant while the preview is %s', (_state, preview) => {
        const { storage, dialogRef, suspendButton } = render(preview(), of(SUSPENDED));

        suspendButton().click();

        expect(storage.suspendGrant).toHaveBeenCalledTimes(1);
        expect(dialogRef.close).toHaveBeenCalledWith(SUSPENDED);
    });

    it('stays open and can be tried again when the suspension is refused', () => {
        const refusal = throwError(
            () =>
                new HttpErrorResponse({
                    status: 409,
                    error: {
                        type: 'client_error',
                        errors: [
                            { code: 'grant_not_suspendable', detail: 'Not suspendable.', attr: null, context: null },
                        ],
                    },
                })
        );
        const { fixture, element, dialogRef, suspendButton } = render(of(buildSuspendPreview()), refusal);

        suspendButton().click();
        fixture.detectChanges();

        expect(dialogRef.close).not.toHaveBeenCalled();
        expect(element.querySelector('.dialog__error')).not.toBeNull();
        expect(suspendButton().disabled).toBe(false);
    });

    it("counts the organization's flows the caller's role may not read, instead of saying none stops", () => {
        const preview = buildSuspendPreview({
            flows: { organization: { total: 3, items: [] }, plugin: { total: 0, items: [] } },
        });
        const { element } = render(of(preview), of(SUSPENDED));

        const organizationFlows = Array.from(element.querySelectorAll('app-plugin-preview-section')).find((section) =>
            section.querySelector('h3')?.textContent?.includes('Flows of this organization that will stop')
        );
        expect(organizationFlows?.querySelector('.section__hidden')?.textContent?.replace(/\s+/g, ' ').trim()).toBe(
            "3 in all; names hidden: your role can't read flows"
        );
        expect(organizationFlows?.querySelector('.section__empty')).toBeNull();
    });

    it('removes the plugin from the organization through the Store wording, and closes with what the removal answered', () => {
        const { storage, dialogRef, button } = render(of(buildSuspendPreview()), of(SUSPENDED), 'remove');

        button('Remove from organization').click();

        expect(storage.suspendGrant).toHaveBeenCalledTimes(1);
        expect(dialogRef.close).toHaveBeenCalledWith(SUSPENDED);
    });
});
