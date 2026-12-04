// Side-effect import: the real tab pages' dependency graph reaches shared/utils/http-error.util.ts,
// which reads the `validationErrors` augmentation declared by this interceptor module.
import '../../../../core/interceptors/validation-errors.interceptor';

import { Dialog } from '@angular/cdk/dialog';
import { Component } from '@angular/core';
import { ComponentFixture, DeferBlockBehavior, DeferBlockState, TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { ActionCode, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { KeyValueTablesPageComponent } from '../../../key-value-tables/pages/key-value-tables-page/key-value-tables-page.component';
import { CollectionsImportComponent } from '../../../knowledge-sources/components/collections-import/collections-import.component';
import { CollectionsListPageComponent } from '../../../knowledge-sources/pages/collections-list-page/collections-list-page.component';
import { CollectionCreationService } from '../../../knowledge-sources/services/collection-creation.service';
import { StorageItem } from '../../models/storage.models';
import { StorageApiService } from '../../services/storage-api.service';
import { StorageDragService } from '../../services/storage-drag.service';
import { StoragePageComponent } from './components/storage-page/storage-page.component';
import { FilesListPageComponent, TAB_SPRING_LOAD_DELAY_MS } from './files-list-page.component';

@Component({ selector: 'app-storage-page', template: '<div class="storage-stub">storage</div>' })
class StoragePageStubComponent {}

@Component({ selector: 'app-collections-list-page', template: '<div class="collections-stub">collections</div>' })
class CollectionsListPageStubComponent {}

@Component({ selector: 'app-collections-import', template: '<div class="collections-import-stub">import</div>' })
class CollectionsImportStubComponent {}

@Component({ selector: 'app-key-value-tables-page', template: '<div class="key-value-tables-stub">kv</div>' })
class KeyValueTablesPageStubComponent {}

const file: StorageItem = { id: 1, name: 'a.pdf', path: 'a.pdf', type: 'file' };

describe('FilesListPageComponent', () => {
    let harness: RouterTestingHarness;
    let storageDrag: StorageDragService;
    let canReadKnowledge: boolean;
    let canAll: boolean;
    /** False gives the built-in Viewer and Member roles: everything readable, no knowledge-source create. */
    let canCreateKnowledge: boolean;

    function fixture(): ComponentFixture<unknown> {
        return harness.fixture;
    }

    function query(selector: string): HTMLElement | null {
        return (fixture().nativeElement as HTMLElement).querySelector(selector);
    }

    async function settle(): Promise<void> {
        fixture().detectChanges();
        await fixture().whenStable();
        fixture().detectChanges();
    }

    /**
     * The lazy loading of the tab pages is Angular's @defer (with a real-time `@loading` minimum);
     * what this spec covers is the @if inside each block, so the blocks are loaded up front.
     */
    let deferBlocksLoaded = false;
    async function loadDeferBlocks(): Promise<void> {
        for (const block of await fixture().getDeferBlocks()) await block.render(DeferBlockState.Complete);
        deferBlocksLoaded = true;
    }

    async function navigate(url: string): Promise<void> {
        await harness.navigateByUrl(url);
        if (!deferBlocksLoaded) await loadDeferBlocks();
        await settle();
    }

    beforeEach(async () => {
        vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
        deferBlocksLoaded = false;
        canReadKnowledge = true;
        canAll = true;
        canCreateKnowledge = true;
        // jsdom has no ResizeObserver; the header's overflow directives need one.
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        );

        TestBed.configureTestingModule({
            deferBlockBehavior: DeferBlockBehavior.Manual,
            providers: [
                provideRouter([
                    {
                        path: 'storage',
                        component: FilesListPageComponent,
                        children: [
                            {
                                path: 'knowledge-sources',
                                canActivate: [() => canReadKnowledge],
                                children: [],
                            },
                            { path: 'files', children: [] },
                            { path: 'key-value-tables', children: [] },
                        ],
                    },
                ]),
                { provide: Dialog, useValue: { open: vi.fn() } },
                { provide: StorageApiService, useValue: { triggerRefresh: vi.fn() } },
                { provide: CollectionCreationService, useValue: { createCollection: vi.fn() } },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) =>
                            canAll &&
                            (canCreateKnowledge ||
                                resource !== ResourceCode.KnowledgeSources ||
                                action !== ActionCode.Create),
                    },
                },
            ],
        });
        TestBed.overrideComponent(FilesListPageComponent, {
            remove: {
                imports: [
                    CollectionsListPageComponent,
                    CollectionsImportComponent,
                    StoragePageComponent,
                    KeyValueTablesPageComponent,
                ],
            },
            add: {
                imports: [
                    CollectionsListPageStubComponent,
                    CollectionsImportStubComponent,
                    StoragePageStubComponent,
                    KeyValueTablesPageStubComponent,
                ],
            },
        });
        await TestBed.compileComponents();
        storageDrag = TestBed.inject(StorageDragService);
        harness = await RouterTestingHarness.create();
    });

    afterEach(() => {
        storageDrag?.end();
        vi.unstubAllGlobals();
        vi.useRealTimers();
    });

    it.each([
        { label: 'shows', permitted: true },
        { label: 'hides', permitted: false },
    ])('$label the header create button on the storage tab by permission', async ({ permitted }) => {
        canAll = permitted;
        await navigate('/storage/files');

        expect(query('.header-actions app-button') !== null).toBe(permitted);
    });

    describe('spring-loaded tabs', () => {
        async function waitForSpringLoad(): Promise<void> {
            await vi.advanceTimersByTimeAsync(TAB_SPRING_LOAD_DELAY_MS);
            await settle();
        }

        function tab(link: string): HTMLElement {
            return query(`app-tab-button[data-tab="${link}"]`) as HTMLElement;
        }

        async function restOnTab(link: string): Promise<void> {
            tab(link).dispatchEvent(new Event('dragenter', { bubbles: true }));
            fixture().detectChanges();
            await waitForSpringLoad();
        }

        /** The tabs showing the "you can drop here" haze. */
        function highlightedTabs(): (string | null)[] {
            const highlighted = (fixture().nativeElement as HTMLElement).querySelectorAll(
                'app-tab-button.tab-drop-available'
            );
            return Array.from(highlighted, (element) => element.getAttribute('data-tab'));
        }

        it('does not navigate to a tab the guard refuses', async () => {
            await navigate('/storage/files');
            storageDrag.start(file);
            canReadKnowledge = false;
            await settle();

            await restOnTab('knowledge-sources');

            expect(TestBed.inject(Router).url).toBe('/storage/files');
            expect(query('.storage-stub')).not.toBeNull();
        });

        it('offers no tab to a user who may not import into knowledge sources (Viewer, Member)', async () => {
            await navigate('/storage/files');
            // Only now, after the page was built: a permission read once at construction would miss it.
            canCreateKnowledge = false;
            storageDrag.start(file);
            await settle();

            expect(highlightedTabs()).toEqual([]);
            tab('knowledge-sources').dispatchEvent(new Event('dragenter', { bubbles: true }));
            fixture().detectChanges();
            expect(tab('knowledge-sources').classList).not.toContain('tab-spring-loading');
            await waitForSpringLoad();
            await restOnTab('key-value-tables');

            expect(TestBed.inject(Router).url).toBe('/storage/files');
        });
    });
});
