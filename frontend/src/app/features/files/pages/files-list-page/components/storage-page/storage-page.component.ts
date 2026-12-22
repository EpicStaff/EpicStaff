import {
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    effect,
    ElementRef,
    inject,
    signal,
    untracked,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute } from '@angular/router';
import {
    DragDropAreaComponent,
    FetchErrorStateComponent,
    SidebarSlideComponent,
    SpinnerComponent,
} from '@shared/components';
import { STORAGE_SIDEBAR_WIDTH_KEY } from '@shared/constants';
import { ResizableSidebarDirective } from '@shared/directives';
import { SidebarWidthService } from '@shared/services';

import { StorageItem } from '../../../../models/storage.models';
import { FilesSearchService } from '../../../../services/files-search.service';
import { StorageContextActionEvent, StorageTreeFacade } from '../../../../services/storage-tree-facade.service';
import { filterStorageItems } from '../../../../utils/storage-file.utils';
import { StoragePreviewComponent } from './components/storage-preview/storage-preview.component';
import { StorageTreeComponent } from './components/storage-tree/storage-tree.component';

@Component({
    selector: 'app-storage-page',
    imports: [
        StorageTreeComponent,
        StoragePreviewComponent,
        SpinnerComponent,
        DragDropAreaComponent,
        ResizableSidebarDirective,
        SidebarSlideComponent,
        FetchErrorStateComponent,
    ],
    templateUrl: './storage-page.component.html',
    styleUrls: ['./storage-page.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    providers: [StorageTreeFacade],
})
export class StoragePageComponent {
    private readonly storageTree = viewChild(StorageTreeComponent);
    private readonly sidebarEl = viewChild<ElementRef<HTMLElement>>('sidebarEl');

    private destroyRef = inject(DestroyRef);
    private filesSearchService = inject(FilesSearchService);
    private route = inject(ActivatedRoute);
    private readonly sidebarWidthService = inject(SidebarWidthService);

    readonly facade = inject(StorageTreeFacade);

    private pendingDeepLinkPath: string | null = null;

    readonly showSidebar = signal<boolean>(true);

    protected readonly sidebarStorageKey = STORAGE_SIDEBAR_WIDTH_KEY;
    protected readonly sidebarWidth = this.sidebarWidthService.getWidth(STORAGE_SIDEBAR_WIDTH_KEY);

    protected readonly sidebarTargetElement = computed(() => this.sidebarEl()?.nativeElement);

    readonly filteredTreeData = computed(() => {
        const term = this.filesSearchService.searchTerm();
        if (!term.trim()) return this.facade.treeData();
        // Until the whole tree arrives, search what is already loaded.
        return filterStorageItems(this.facade.searchTreeData() ?? this.facade.treeData(), term);
    });

    readonly onOpenCreateFolder = (folderPath: string): void => {
        this.facade.openCreateFolderDialog(folderPath);
    };

    constructor() {
        this.pendingDeepLinkPath = this.route.snapshot.queryParamMap.get('path');

        this.facade.afterTreeLoad = () => {
            if (this.pendingDeepLinkPath) {
                const path = this.pendingDeepLinkPath;
                this.pendingDeepLinkPath = null;
                this.facade.expandAndSelectPath(path);
            }
        };

        this.facade.selectInTree
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((item) => this.storageTree()?.selectItemExternally(item));

        this.facade.renameFailed
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((path) => this.storageTree()?.onRenameFailed(path));

        this.facade.renameInTree.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((item) => {
            this.showSidebar.set(true);
            setTimeout(() => this.storageTree()?.startRenameWhenReady(item));
        });

        this.facade.init({ watchRefreshTick: true });

        effect(() => {
            this.facade.treeData();
            const isSearching = this.filesSearchService.searchTerm().trim().length > 0;
            if (isSearching && this.facade.searchTreeData() === null) {
                untracked(() => this.facade.loadSearchTree());
            }
        });
    }

    toggleSidebar(): void {
        this.showSidebar.update((v) => !v);
    }

    onFileSelect(item: StorageItem): void {
        this.facade.selectedFile.set(item);
    }

    onFolderSelect(item: StorageItem): void {
        this.facade.selectedFile.set(item);
    }

    onPreviewContextAction(event: StorageContextActionEvent): void {
        if (event.action === 'rename') {
            if (!this.showSidebar()) {
                this.showSidebar.set(true);
                setTimeout(() => this.storageTree()?.startRename(event.item));
            } else {
                this.storageTree()?.startRename(event.item);
            }
        } else {
            this.facade.onContextAction(event);
        }
    }
}
