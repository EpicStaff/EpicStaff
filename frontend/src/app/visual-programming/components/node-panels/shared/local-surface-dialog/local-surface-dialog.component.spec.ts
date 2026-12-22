import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, input, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Subject } from 'rxjs';

import { CreateSurfaceRequest } from '../../../../../features/agent-definitions/models/surface.model';
import { SurfaceCardComponent } from '../../../../../features/agent-definitions/pages/agent-definitions-page/components/agent-detail/agent-surfaces-panel/surface-card/surface-card.component';
import { SurfaceCatalogsStore } from '../../../../../features/agent-definitions/services/surface-catalogs-store.service';
import { InlineSurface } from '../../../../core/models/task-node.model';
import { LocalSurfaceDialogComponent, LocalSurfaceDialogData } from './local-surface-dialog.component';

/** The surface editor the dialog wraps: its pending knowledge edit lands in the request only once flushed. */
@Component({
    selector: 'app-surface-card',
    template: '',
    providers: [{ provide: SurfaceCardComponent, useExisting: SurfaceCardStubComponent }],
})
class SurfaceCardStubComponent {
    readonly surface = input<unknown>();
    readonly readOnly = input<boolean>();
    readonly hideHeader = input<boolean>();
    readonly expanded = input<boolean>();
    readonly isCreating = input<boolean>();
    readonly flat = input<boolean>();
    readonly llmConfigId = input<number | null>();
    readonly knowledgeInvalid = signal(false);
    invalidAfterFlush = false;
    connectionsIncomplete = false;
    private flushed = false;

    flushPendingKnowledge(): void {
        this.flushed = true;
        this.knowledgeInvalid.set(this.invalidAfterFlush);
    }

    buildCreateRequest(): Partial<CreateSurfaceRequest> {
        return { instructions: this.flushed ? 'flushed' : 'stale' };
    }

    refuseIfConnectionsIncomplete(): boolean {
        return this.connectionsIncomplete;
    }
}

function render(data: LocalSurfaceDialogData = { mode: 'create', inlineSurface: null, llmConfigId: null }): {
    close: ReturnType<typeof vi.fn>;
    dialog: LocalSurfaceDialogComponent;
    card: SurfaceCardStubComponent;
} {
    const close = vi.fn();
    TestBed.configureTestingModule({
        providers: [
            { provide: DialogRef, useValue: { close } },
            { provide: DIALOG_DATA, useValue: data },
        ],
    });
    TestBed.overrideComponent(LocalSurfaceDialogComponent, {
        set: { template: '<app-surface-card />', imports: [SurfaceCardStubComponent], providers: [] },
    });
    const fixture = TestBed.createComponent(LocalSurfaceDialogComponent);
    fixture.detectChanges();
    const card = fixture.debugElement.children[0].componentInstance as SurfaceCardStubComponent;
    return { close, dialog: fixture.componentInstance, card };
}

describe('LocalSurfaceDialogComponent', () => {
    it('confirms with the edited local surface, keeping its identity and the pending knowledge edit', () => {
        const existing: InlineSurface = {
            id: 7,
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-02T00:00:00Z',
            instructions: 'old',
            python_tools: [],
            mcp_tools: [],
            storage_items: [],
            knowledge: [],
        };
        const { close, dialog } = render({ mode: 'edit', inlineSurface: existing, llmConfigId: null });

        dialog.onConfirm();

        expect(close).toHaveBeenCalledWith({
            id: 7,
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-02T00:00:00Z',
            instructions: 'flushed',
            python_tools: [],
            mcp_tools: [],
            storage_items: [],
            knowledge: [],
        });
    });

    it.each([
        { case: 'the flushed knowledge config is invalid', invalidAfterFlush: true, connectionsIncomplete: false },
        { case: 'a tool connection misses a required setting', invalidAfterFlush: false, connectionsIncomplete: true },
    ])('stays open when $case', ({ invalidAfterFlush, connectionsIncomplete }) => {
        const { close, dialog, card } = render();
        card.invalidAfterFlush = invalidAfterFlush;
        card.connectionsIncomplete = connectionsIncomplete;

        dialog.onConfirm();

        expect(close).not.toHaveBeenCalled();
    });
});

// jsdom has no ResizeObserver; the overflow tooltips of the shell and its buttons only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('LocalSurfaceDialogComponent in its dialog frame', () => {
    function renderInShell() {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        const close = vi.fn();
        TestBed.configureTestingModule({
            providers: [
                // Icons load their SVG over HTTP.
                provideHttpClient(),
                provideHttpClientTesting(),
                {
                    provide: DialogRef,
                    useValue: {
                        close,
                        disableClose: false,
                        keydownEvents: new Subject(),
                        backdropClick: new Subject(),
                    },
                },
                { provide: DIALOG_DATA, useValue: { mode: 'create', inlineSurface: null, llmConfigId: null } },
            ],
        });
        TestBed.overrideComponent(LocalSurfaceDialogComponent, {
            remove: { imports: [SurfaceCardComponent], providers: [SurfaceCatalogsStore] },
            add: { imports: [SurfaceCardStubComponent] },
        });
        const fixture = TestBed.createComponent(LocalSurfaceDialogComponent);
        fixture.detectChanges();
        const element = fixture.nativeElement as HTMLElement;
        const headerButton = (label: string): HTMLButtonElement =>
            Array.from(element.querySelectorAll<HTMLButtonElement>('header button')).find(
                (button) => button.textContent?.trim() === label
            )!;
        const card = fixture.debugElement
            .query((debugElement) => debugElement.name === 'app-surface-card')
            .injector.get(SurfaceCardStubComponent);
        return { fixture, element, close, card, headerButton };
    }

    afterEach(() => vi.unstubAllGlobals());

    // The task panel reads null as "keep the surface as it was".
    it('offers Cancel instead of a close button, and Cancel closes with null', () => {
        const { element, close, headerButton } = renderInShell();

        expect(element.querySelector('[data-test="dialog-shell-close-button"]')).toBeNull();
        headerButton('Cancel').click();

        expect(close.mock.calls).toEqual([[null]]);
    });

    it('disables Confirm while the knowledge settings are invalid', () => {
        const { fixture, card, headerButton } = renderInShell();

        card.knowledgeInvalid.set(true);
        fixture.detectChanges();
        expect(headerButton('Confirm').disabled).toBe(true);

        card.knowledgeInvalid.set(false);
        fixture.detectChanges();
        expect(headerButton('Confirm').disabled).toBe(false);
    });
});
