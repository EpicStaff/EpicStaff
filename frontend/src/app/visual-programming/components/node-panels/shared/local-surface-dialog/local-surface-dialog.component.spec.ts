import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { CreateSurfaceRequest } from '../../../../../features/agent-definitions/models/surface.model';
import { SurfaceCardComponent } from '../../../../../features/agent-definitions/pages/agent-definitions-page/components/agent-detail/agent-surfaces-panel/surface-card/surface-card.component';
import { InlineSurface } from '../../../../core/models/task-node.model';
import { LocalSurfaceDialogComponent, LocalSurfaceDialogData } from './local-surface-dialog.component';

/** The surface editor the dialog wraps: its pending knowledge edit lands in the request only once flushed. */
@Component({
    selector: 'app-surface-card',
    template: '',
    providers: [{ provide: SurfaceCardComponent, useExisting: SurfaceCardStubComponent }],
})
class SurfaceCardStubComponent {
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
