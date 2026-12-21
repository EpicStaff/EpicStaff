import { _IdGenerator, CdkTrapFocus } from '@angular/cdk/a11y';
import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { hasModifierKey } from '@angular/cdk/keycodes';
import { ConnectedPosition, OverlayModule } from '@angular/cdk/overlay';
import {
    afterNextRender,
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    ElementRef,
    HostListener,
    inject,
    Injector,
    signal,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AppSvgIconComponent, ButtonComponent, DialogShellComponent } from '@shared/components';
import { EnterSubmitDirective, LinkOverlayToModalDialogDirective } from '@shared/directives';

import { StorageItem } from '../../models/storage.models';
import { StorageApiService } from '../../services/storage-api.service';
import { flattenFolderNodes, StorageFolderNode, toFolderNodes } from '../../utils/storage-tree.utils';

export interface CopyToDialogData {
    item: StorageItem;
}

export interface CopyToDialogResult {
    toPath: string;
}

/** The folder list opens under the selector, 4px below it. */
const DROPDOWN_POSITIONS: ConnectedPosition[] = [
    { originX: 'start', originY: 'bottom', overlayX: 'start', overlayY: 'top', offsetY: 4 },
];

@Component({
    selector: 'app-copy-to-dialog',
    imports: [
        FormsModule,
        CdkTrapFocus,
        OverlayModule,
        AppSvgIconComponent,
        ButtonComponent,
        DialogShellComponent,
        MatTooltipModule,
        EnterSubmitDirective,
        LinkOverlayToModalDialogDirective,
    ],
    templateUrl: './copy-to-dialog.component.html',
    styleUrls: ['./copy-to-dialog.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class CopyToDialogComponent {
    private dialogRef = inject(DialogRef<CopyToDialogResult>);
    readonly data: CopyToDialogData = inject(DIALOG_DATA);
    private storageApiService = inject(StorageApiService);
    private destroyRef = inject(DestroyRef);
    private readonly injector = inject(Injector);

    private readonly selectorElRef = viewChild<ElementRef<HTMLButtonElement>>('selectorEl');
    private readonly folderSearchInput = viewChild<ElementRef<HTMLInputElement>>('folderSearchInput');

    readonly searchQuery = signal('');
    readonly selectedPath = signal<string | null>(null);
    readonly rootNodes = signal<StorageFolderNode[]>([]);
    readonly isLoadingRoot = signal(true);
    readonly dropdownOpen = signal(false);
    readonly dropdownMaxHeight = signal(400);
    /** The list is as wide as the selector it opens from. */
    readonly dropdownWidth = signal(0);
    readonly dropdownPositions = DROPDOWN_POSITIONS;
    protected readonly listId = inject(_IdGenerator).getId('copy-to-folder-list-');

    private readonly allNodes = signal<StorageFolderNode[]>([]);

    readonly visibleNodes = computed(() => {
        const query = this.searchQuery().toLowerCase().trim();
        const roots = this.rootNodes();
        if (query) {
            return this.allNodes().filter((n) => n.name.toLowerCase().includes(query));
        }
        return this.buildVisible(roots);
    });

    get selectedFolderLabel(): string {
        const path = this.selectedPath();
        if (path === null) return '';
        return path ? `/${path}` : '/';
    }

    get isValid(): boolean {
        return this.selectedPath() !== null;
    }

    ngOnInit(): void {
        this.loadFolderTree();
    }

    @HostListener('document:click')
    onDocumentClick(): void {
        this.dropdownOpen.set(false);
    }

    toggleDropdown(event: MouseEvent): void {
        event.stopPropagation();
        const opening = !this.dropdownOpen();
        const selector = this.selectorElRef()?.nativeElement;
        if (opening && selector) {
            const rect = selector.getBoundingClientRect();
            this.dropdownMaxHeight.set(Math.max(120, window.innerHeight - rect.bottom - 12));
            this.dropdownWidth.set(rect.width);
        }
        this.dropdownOpen.update((v) => !v);
        if (opening) {
            afterNextRender(() => this.folderSearchInput()?.nativeElement.focus(), { injector: this.injector });
        }
    }

    /**
     * Escape closes only the folder list: while the list is open its overlay is the topmost one, so the dialog's own
     * Escape handling never sees the key.
     */
    onFolderListKeydown(event: KeyboardEvent): void {
        if (event.key !== 'Escape' || hasModifierKey(event)) return;
        event.preventDefault();
        this.dropdownOpen.set(false);
        this.selectorElRef()?.nativeElement.focus();
    }

    /** Right and Left arrows on a folder's name expand and collapse it, as in a tree. */
    onFolderKeydown(event: KeyboardEvent, node: StorageFolderNode): void {
        if (!this.canExpand(node)) return;
        const expand = event.key === 'ArrowRight' && !node.isExpanded;
        const collapse = event.key === 'ArrowLeft' && node.isExpanded;
        if (expand || collapse) {
            event.preventDefault();
            this.toggleExpand(event, node);
        }
    }

    /** Search shows a flat list of matches, so nothing expands while it is on. */
    canExpand(node: StorageFolderNode): boolean {
        return node.hasChildren && !this.searchQuery().trim();
    }

    stopPropagation(event: MouseEvent): void {
        event.stopPropagation();
    }

    toggleExpand(event: Event, node: StorageFolderNode): void {
        event.stopPropagation();
        node.isExpanded = !node.isExpanded;
        this.rootNodes.update((n) => [...n]);
    }

    selectFolder(path: string): void {
        this.selectedPath.set(path);
        this.dropdownOpen.set(false);
        // The picked row leaves with the list; the selector keeps the focus inside the dialog.
        this.selectorElRef()?.nativeElement.focus();
    }

    isSelected(path: string): boolean {
        return this.selectedPath() === path;
    }

    onConfirm(): void {
        if (!this.isValid) return;
        this.dialogRef.close({ toPath: this.selectedPath()! });
    }

    onCancel(): void {
        this.dialogRef.close();
    }

    private loadFolderTree(): void {
        this.storageApiService
            .tree()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (response) => {
                    const roots = toFolderNodes(response.tree.children);
                    this.rootNodes.set(roots);
                    this.allNodes.set(flattenFolderNodes(roots));
                    this.isLoadingRoot.set(false);
                },
                error: () => this.isLoadingRoot.set(false),
            });
    }

    private buildVisible(nodes: StorageFolderNode[]): StorageFolderNode[] {
        const result: StorageFolderNode[] = [];
        for (const node of nodes) {
            result.push(node);
            if (node.isExpanded && node.children.length > 0) {
                result.push(...this.buildVisible(node.children));
            }
        }
        return result;
    }
}
