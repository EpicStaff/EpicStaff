import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, NgZone, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Router } from '@angular/router';
import { ConfirmationDialogService } from '@shared/components';
import { ActionCode, BulkDeleteGroup, BulkDeleteResponse, ResourceCode } from '@shared/models';
import { BulkDeleteService } from '@shared/services';
import { map, of, Subject, throwError } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { RecycleBinSettingsService } from '../../../../services/recycle-bin';
import { GraphVersionDto } from '../../models/graph.model';
import { CreateGraphWarningsService } from '../../services/create-graph-warnings.service';
import { FlowsApiService } from '../../services/flows-api.service';
import { VersionHistoryPanelComponent } from './version-history-panel.component';

const VERSIONS: GraphVersionDto[] = [
    { id: 1, graph_id: 7, name: 'First', description: '', created_at: '2026-09-01T10:00:00Z' },
    { id: 2, graph_id: 7, name: 'Second', description: 'Second description', created_at: '2026-09-02T10:00:00Z' },
];

/** The flow editor hosts the panel inside an OnPush view; this stands in for it. */
@Component({
    selector: 'app-on-push-panel-host',
    imports: [VersionHistoryPanelComponent],
    changeDetection: ChangeDetectionStrategy.OnPush,
    template: '<app-version-history-panel [graphId]="7" />',
})
class OnPushPanelHostComponent {}

function deletedResponse(ids: number[]): BulkDeleteResponse {
    return {
        dry_run: false,
        deleted_count: ids.length,
        deleted_ids: ids,
        deletable_ids: ids,
        not_found_ids: [],
        skipped: [],
        usage: {},
    };
}

describe('VersionHistoryPanelComponent', () => {
    let fixture: ComponentFixture<VersionHistoryPanelComponent>;
    let component: VersionHistoryPanelComponent;
    let updateGraphVersion: ReturnType<typeof vi.fn>;
    let getGraphVersions: ReturnType<typeof vi.fn>;
    let bulkDeleteGraphVersions: ReturnType<typeof vi.fn>;
    let createGraphFromVersion: ReturnType<typeof vi.fn>;
    let navigate: ReturnType<typeof vi.fn>;
    let confirm: ReturnType<typeof vi.fn>;
    let deleted: GraphVersionDto[];
    /** Read when a panel is created; every other action is always granted. */
    let isDeleteGranted: boolean;

    beforeEach(() => {
        isDeleteGranted = true;
        // The card's overflow tooltips observe their size; jsdom has no ResizeObserver.
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        );
        updateGraphVersion = vi.fn();
        // A fresh list per load: the panel updates the list it receives in place.
        getGraphVersions = vi.fn(() => of([...VERSIONS]));
        bulkDeleteGraphVersions = vi.fn((ids: number[]) => of(deletedResponse(ids)));
        createGraphFromVersion = vi.fn();
        navigate = vi.fn().mockResolvedValue(true);
        // Only the OK-only trigger-node refusal opens it; its result is never read.
        confirm = vi.fn();
        // Stands in for the preview + confirmation dialog as if the user confirmed: runs the panel's own delete target.
        const bulkDelete = {
            run: vi.fn((groups: BulkDeleteGroup[]) =>
                groups[0].target
                    .bulkDelete(groups[0].items.map((item) => item.id))
                    .pipe(map((response) => [{ group: groups[0], response }]))
            ),
        };

        TestBed.configureTestingModule({
            imports: [VersionHistoryPanelComponent],
            providers: [
                {
                    provide: FlowsApiService,
                    useValue: {
                        getGraphVersions,
                        updateGraphVersion,
                        bulkDeleteGraphVersions,
                        createGraphFromVersion,
                    } as unknown as FlowsApiService,
                },
                { provide: BulkDeleteService, useValue: bulkDelete as unknown as BulkDeleteService },
                { provide: ConfirmationDialogService, useValue: { confirm } },
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (_resource: ResourceCode, action: ActionCode) =>
                            action !== ActionCode.Delete || isDeleteGranted,
                        canAny: (_resource: ResourceCode, actions: ActionCode[]) =>
                            actions.some((action) => action !== ActionCode.Delete || isDeleteGranted),
                    } as unknown as PermissionsService,
                },
                {
                    provide: ToastService,
                    useValue: { success: vi.fn(), error: vi.fn(), warning: vi.fn() } as unknown as ToastService,
                },
                { provide: Router, useValue: { navigate } as unknown as Router },
                { provide: RecycleBinSettingsService, useValue: { retentionDays: signal(14) } },
                {
                    provide: CreateGraphWarningsService,
                    useValue: { setPending: vi.fn() } as unknown as CreateGraphWarningsService,
                },
            ],
        });

        createPanel();
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        document.querySelectorAll('.cdk-overlay-container').forEach((container) => container.remove());
    });

    function createPanel(): void {
        fixture = TestBed.createComponent(VersionHistoryPanelComponent);
        component = fixture.componentInstance;
        fixture.componentRef.setInput('graphId', 7);
        deleted = [];
        component.versionDeleted.subscribe((version) => deleted.push(version));
        fixture.detectChanges();
    }

    function cards(): HTMLElement[] {
        return Array.from(fixture.nativeElement.querySelectorAll('.version-card'));
    }

    function cardNames(): string[] {
        return cards().map((card) => card.querySelector('.version-name')?.textContent?.trim() ?? '');
    }

    function openMenuAndClick(cardIndex: number, itemLabel: string): void {
        cards()[cardIndex].querySelector<HTMLButtonElement>('.version-menu button')!.click();
        fixture.detectChanges();
        const item = Array.from(document.querySelectorAll<HTMLButtonElement>('.action-dropdown-panel__item')).find(
            (button) => button.textContent?.trim() === itemLabel
        );
        expect(item).toBeDefined();
        item!.click();
        fixture.detectChanges();
    }

    /** Double-clicks the name, waits for the input to show it, and types the new name. */
    async function rename(cardIndex: number, value: string): Promise<void> {
        cards()
            [cardIndex].querySelector('.version-name')!
            .dispatchEvent(new MouseEvent('dblclick', { bubbles: true, cancelable: true, detail: 2 }));
        fixture.detectChanges();
        await fixture.whenStable();
        const input = fixture.nativeElement.querySelector('.version-edit-input') as HTMLInputElement;
        input.value = value;
        input.dispatchEvent(new Event('input'));
        input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
        fixture.detectChanges();
    }

    it('sends nothing for a blank name and saves a new name trimmed', async () => {
        await rename(0, '   ');

        expect(updateGraphVersion).not.toHaveBeenCalled();
        expect(cardNames()).toEqual(['First', 'Second']);

        updateGraphVersion.mockReturnValue(of({ ...VERSIONS[0], name: 'Renamed' }));
        await rename(0, '  Renamed  ');

        expect(updateGraphVersion).toHaveBeenCalledExactlyOnceWith(1, { name: 'Renamed', description: '' });
        expect(cardNames()).toEqual(['Renamed', 'Second']);
    });

    it('offers neither the select dropdown nor any Delete without the delete permission', () => {
        isDeleteGranted = false;
        createPanel();

        expect(fixture.nativeElement.querySelector('app-bulk-select-dropdown')).toBeNull();
        expect(fixture.nativeElement.querySelector('.footer-delete-button')).toBeNull();
        cards()[0].querySelector<HTMLButtonElement>('.version-menu button')!.click();
        fixture.detectChanges();
        const menuItemLabels = Array.from(
            document.querySelectorAll<HTMLButtonElement>('.action-dropdown-panel__item')
        ).map((button) => button.textContent?.trim() ?? '');
        expect(menuItemLabels).toContain('Restore this version');
        expect(menuItemLabels).not.toContain('Delete');
    });

    describe('new flow from a version', () => {
        let closedCount: number;

        beforeEach(() => {
            closedCount = 0;
            component.closed.subscribe(() => closedCount++);
        });

        it('creates the flow from that version and opens it', () => {
            createGraphFromVersion.mockReturnValue(of({ created: true, graph_id: 42, warnings: [] }));

            openMenuAndClick(0, 'Create flow from this');

            expect(createGraphFromVersion).toHaveBeenCalledExactlyOnceWith(1);
            expect(navigate).toHaveBeenCalledWith(['/flows', 42]);
            expect(closedCount).toBe(1);
        });

        it.each([
            ['trigger nodes', 'flow_with_trigger_nodes_requires_use_permission'],
            ['Human approval node approvers', 'approvers_need_run_permission'],
        ])(
            'explains a refusal over %s in a dialog, with no failure toast, no navigation and the panel left open',
            (_case, code) => {
                createGraphFromVersion.mockReturnValue(
                    throwError(
                        () =>
                            new HttpErrorResponse({
                                status: 403,
                                error: {
                                    type: 'client_error',
                                    errors: [{ code, detail: 'Refused.', attr: null, context: null }],
                                },
                            })
                    )
                );

                openMenuAndClick(0, 'Create flow from this');

                expect(confirm).toHaveBeenCalledOnce();
                expect(TestBed.inject(ToastService).error).not.toHaveBeenCalled();
                expect(navigate).not.toHaveBeenCalled();
                expect(closedCount).toBe(0);
            }
        );
    });

    it('removes the card and tells the parent when a version is deleted', () => {
        openMenuAndClick(1, 'Delete');

        expect(bulkDeleteGraphVersions).toHaveBeenCalledWith([2]);
        expect(deleted).toEqual([VERSIONS[1]]);
        expect(cardNames()).toEqual(['First']);
    });

    it('deletes the versions selected in select mode from the footer', () => {
        fixture.nativeElement.querySelector('app-bulk-select-dropdown .bulk-select__main').click();
        fixture.detectChanges();
        cards()[1].dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, detail: 1 }));
        fixture.detectChanges();

        fixture.nativeElement.querySelector('.footer-delete-button button').click();
        fixture.detectChanges();

        expect(bulkDeleteGraphVersions).toHaveBeenCalledWith([2]);
        expect(deleted).toEqual([VERSIONS[1]]);
        expect(cardNames()).toEqual(['First']);
    });

    it('keeps the latest load when an earlier, slower load finishes after it', () => {
        const earlierLoad = new Subject<GraphVersionDto[]>();
        const laterLoad = new Subject<GraphVersionDto[]>();
        getGraphVersions.mockReturnValueOnce(earlierLoad).mockReturnValueOnce(laterLoad);

        component.loadVersions();
        component.loadVersions();
        laterLoad.next([VERSIONS[1]]);
        earlierLoad.next([VERSIONS[0]]);
        fixture.detectChanges();

        expect(cardNames()).toEqual(['Second']);
    });

    describe('inside an OnPush parent, as in the flow editor', () => {
        let hostFixture: ComponentFixture<OnPushPanelHostComponent>;

        function hostCards(): HTMLElement[] {
            return Array.from(hostFixture.nativeElement.querySelectorAll('.version-card'));
        }

        /** A response arrives the way HttpClient delivers it in the app: inside the Angular zone. */
        function respond<T>(response: Subject<T>, value: T): void {
            TestBed.inject(NgZone).run(() => {
                response.next(value);
                response.complete();
            });
        }

        /** What the app does after an async event: let change detection run from the root, marking nothing. */
        async function settle(): Promise<void> {
            await hostFixture.whenStable();
            hostFixture.detectChanges();
        }

        it('shows the versions once the request answers, not the loading text', async () => {
            const versionsResponse = new Subject<GraphVersionDto[]>();
            getGraphVersions.mockReturnValue(versionsResponse);
            hostFixture = TestBed.createComponent(OnPushPanelHostComponent);
            await settle();
            expect(hostFixture.nativeElement.textContent).toContain('Loading versions...');

            respond(versionsResponse, VERSIONS);
            await settle();

            expect(hostFixture.nativeElement.textContent).not.toContain('Loading versions...');
            expect(hostCards().map((card) => card.querySelector('.version-name')?.textContent?.trim())).toEqual([
                'First',
                'Second',
            ]);
        });

        it('shows the new name on the card once the rename is saved', async () => {
            const renameResponse = new Subject<GraphVersionDto>();
            updateGraphVersion.mockReturnValue(renameResponse);
            hostFixture = TestBed.createComponent(OnPushPanelHostComponent);
            await settle();

            hostCards()[0]
                .querySelector('.version-name')!
                .dispatchEvent(new MouseEvent('dblclick', { bubbles: true, cancelable: true, detail: 2 }));
            await settle();
            const input = hostCards()[0].querySelector<HTMLInputElement>('.version-edit-input')!;
            input.value = 'Renamed';
            input.dispatchEvent(new Event('input'));
            input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
            await settle();

            respond(renameResponse, { ...VERSIONS[0], name: 'Renamed' });
            await settle();

            expect(hostCards()[0].querySelector('.version-edit-input')).toBeNull();
            expect(hostCards()[0].querySelector('.version-name')?.textContent?.trim()).toBe('Renamed');
        });

        it('removes the card once a delete from its menu goes through', async () => {
            const deleteResponse = new Subject<BulkDeleteResponse>();
            bulkDeleteGraphVersions.mockReturnValue(deleteResponse);
            hostFixture = TestBed.createComponent(OnPushPanelHostComponent);
            await settle();

            hostCards()[1].querySelector<HTMLButtonElement>('.version-menu button')!.click();
            await settle();
            const deleteItem = Array.from(
                document.querySelectorAll<HTMLButtonElement>('.action-dropdown-panel__item')
            ).find((button) => button.textContent?.trim() === 'Delete');
            deleteItem!.click();
            await settle();

            respond(deleteResponse, deletedResponse([2]));
            await settle();

            expect(hostCards().map((card) => card.querySelector('.version-name')?.textContent?.trim())).toEqual([
                'First',
            ]);
        });
    });
});
