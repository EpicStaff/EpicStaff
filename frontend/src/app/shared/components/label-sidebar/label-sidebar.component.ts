import { DialogModule } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import {
    ChangeDetectionStrategy,
    Component,
    computed,
    ElementRef,
    HostBinding,
    inject,
    input,
    OnInit,
    output,
    signal,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';
import { HasPermissionDirective, ResizableSidebarDirective } from '@shared/directives';
import { ActionCode, getLabelColorOption, LabelColor, LabelDto, LabelTreeNode, ResourceCode } from '@shared/models';
import { LABELS_STORE, SidebarWidthService } from '@shared/services';
import { escapeHtml, extractHttpErrorMessage } from '@shared/utils';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';
import { ConfirmationDialogService } from '../cofirm-dialog';
import { LabelColorPickerComponent } from '../label-color-picker/label-color-picker.component';
import { SidebarToggleButtonComponent } from '../sidebar-toggle-button/sidebar-toggle-button.component';

interface FlatLabelNode {
    node: LabelTreeNode;
    depth: number;
}

/**
 * Reusable label branches sidebar. Consumers must provide the LABELS_STORE
 * injection token (see @shared/services/labels-store.token). Feature-specific
 * wording, permissions, and delete-confirmation caution copy are passed in
 * as inputs. A labelDeleted output is emitted so parents can trigger any
 * post-delete side effects (e.g. refreshing their item list).
 */

@Component({
    selector: 'app-label-sidebar',
    imports: [
        FormsModule,
        DialogModule,
        AppSvgIconComponent,
        SidebarToggleButtonComponent,
        LabelColorPickerComponent,
        MatTooltipModule,
        HasPermissionDirective,
        ResizableSidebarDirective,
    ],
    templateUrl: './label-sidebar.component.html',
    styleUrls: ['./label-sidebar.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class LabelSidebarComponent implements OnInit {
    // Wording
    readonly allItemsLabel = input<string>('All Items');
    // Optional callback that returns caution HTML for the delete confirmation
    // dialog. Return undefined for no caution row.
    readonly deleteCaution = input<((node: LabelTreeNode) => string | undefined) | null>(null);
    // Delete confirmation message (HTML). Falls back to a generic message
    // if not provided.
    readonly deleteMessage = input<((node: LabelTreeNode) => string) | null>(null);
    // Permission ResourceCode used to gate add/edit/delete buttons.
    readonly resourceCode = input<ResourceCode>(ResourceCode.Flows);
    // Labels that nobody may change here (e.g. a catalog's): filtering only, no add/rename/delete and no dragging.
    readonly readonly = input<boolean>(false);

    closeSidebar = output<void>();
    labelDeleted = output<number>();

    private readonly labelsStorage = inject(LABELS_STORE);
    private readonly confirmationDialog = inject(ConfirmationDialogService);
    private readonly el = inject(ElementRef);
    private readonly sidebarWidthService = inject(SidebarWidthService);
    private readonly permissions = inject(PermissionsService);

    readonly storageKey = input.required<string>();
    /** Whether the sidebar is open, for its toggle. The page slides it shut (SidebarSlideComponent) without destroying it. */
    readonly open = input<boolean>(true);

    protected readonly sidebarWidth = computed(() => this.sidebarWidthService.getWidth(this.storageKey())());

    @HostBinding('style.width.px')
    get hostWidth(): number {
        return this.sidebarWidth();
    }

    protected get hostElement(): HTMLElement {
        return this.el.nativeElement;
    }

    readonly labelTree = this.labelsStorage.labelTree;
    readonly activeLabelFilter = this.labelsStorage.activeLabelFilter;

    readonly expandedNodes = signal<Set<number>>(new Set());
    readonly addingRootLabel = signal<boolean>(false);
    readonly addingChildOf = signal<number | null>(null);
    readonly editingLabelId = signal<number | null>(null);

    readonly newLabelNameValue = signal<string>('');
    readonly editingLabelNameValue = signal<string>('');

    readonly newLabelColor = signal<LabelColor>(LabelColor.Default);
    readonly editingLabelColor = signal<LabelColor>(LabelColor.Default);

    readonly newLabelError = signal<string>('');
    readonly renameLabelError = signal<string>('');

    readonly flatTree = computed<FlatLabelNode[]>(() => {
        const result: FlatLabelNode[] = [];
        const flatten = (nodes: LabelTreeNode[], depth: number) => {
            for (const node of nodes) {
                result.push({ node, depth });
                if (this.isExpanded(node.id) && node.children.length > 0) {
                    flatten(node.children, depth + 1);
                }
            }
        };
        flatten(this.labelTree(), 0);
        return result;
    });

    readonly draggingLabelId = signal<number | null>(null);
    readonly canDragLabel = computed<boolean>(
        () => !this.readonly() && this.permissions.can(this.resourceCode(), ActionCode.Update)
    );

    ngOnInit(): void {
        this.labelsStorage.loadLabels().subscribe();
    }

    toggleExpand(id: number): void {
        this.expandedNodes.update((set) => {
            const next = new Set(set);
            if (next.has(id)) {
                next.delete(id);
            } else {
                next.add(id);
            }
            return next;
        });
    }

    isExpanded(id: number): boolean {
        return this.expandedNodes().has(id);
    }

    selectAll(): void {
        this.labelsStorage.setActiveLabelFilter('all');
    }

    selectUnlabeled(): void {
        this.labelsStorage.setActiveLabelFilter('unlabeled');
    }

    selectLabel(id: number): void {
        this.labelsStorage.setActiveLabelFilter(id);
    }

    startAddRootLabel(): void {
        this.cancelRename();
        this.addingRootLabel.set(true);
        this.addingChildOf.set(null);
        this.newLabelNameValue.set('');
        this.newLabelError.set('');
    }

    cancelAddLabel(): void {
        this.addingRootLabel.set(false);
        this.addingChildOf.set(null);
        this.newLabelNameValue.set('');
        this.newLabelColor.set(LabelColor.Default);
        this.newLabelError.set('');
    }

    startAddChildLabel(parentId: number): void {
        this.cancelRename();
        this.addingChildOf.set(parentId);
        this.addingRootLabel.set(false);
        this.newLabelNameValue.set('');
        this.newLabelError.set('');
        this.expandedNodes.update((s) => new Set([...s, parentId]));
        this.scrollChildAddRowIntoView();
    }

    confirmAddLabel(): void {
        const name = this.newLabelNameValue().trim();
        if (!name) {
            this.cancelAddLabel();
            return;
        }
        this.newLabelError.set('');
        const parentId = this.addingChildOf();
        this.labelsStorage.createLabel(name, parentId ?? undefined, this.newLabelColor()).subscribe({
            next: () => {
                this.cancelAddLabel();
            },
            error: (err) => {
                this.newLabelError.set(this.parseCreateError(err));
            },
        });
    }

    onNewLabelInput(): void {
        if (this.newLabelError()) {
            this.newLabelError.set('');
        }
    }

    startRename(label: LabelDto): void {
        this.cancelAddLabel();
        this.editingLabelId.set(label.id);
        this.editingLabelNameValue.set(label.name);
        this.renameLabelError.set('');
        this.scrollRenameRowIntoView();
        this.editingLabelColor.set(label.metadata?.color ?? LabelColor.Default);
    }

    cancelRename(): void {
        this.editingLabelId.set(null);
        this.editingLabelNameValue.set('');
        this.editingLabelColor.set(LabelColor.Default);
        this.renameLabelError.set('');
    }

    confirmRename(id: number): void {
        const name = this.editingLabelNameValue().trim();
        if (!name) {
            this.cancelRename();
            return;
        }
        this.renameLabelError.set('');
        this.labelsStorage.renameLabel(id, name, this.editingLabelColor()).subscribe({
            next: () => {
                this.cancelRename();
            },
            error: (err) => {
                this.renameLabelError.set(this.parseCreateError(err));
            },
        });
    }

    onRenameLabelInput(): void {
        if (this.renameLabelError()) {
            this.renameLabelError.set('');
        }
    }

    openDeleteDialog(label: LabelTreeNode): void {
        const cautionFn = this.deleteCaution();
        const messageFn = this.deleteMessage();
        const caution = cautionFn ? cautionFn(label) : undefined;
        const message = messageFn
            ? messageFn(label)
            : `Are you sure you want to delete <strong>${escapeHtml(label.name)}</strong> label?`;

        this.confirmationDialog
            .confirm({
                title: 'Delete labels',
                message,
                confirmText: 'Delete',
                type: 'danger',
                caution,
            })
            .subscribe((result) => {
                if (result === true) {
                    this.labelsStorage.deleteLabel(label.id).subscribe({
                        next: () => {
                            this.labelDeleted.emit(label.id);
                        },
                        error: (err) => {
                            console.error('Error deleting label', err);
                        },
                    });
                }
            });
    }

    getLabelIconColor(node: LabelTreeNode): string {
        const color = node.metadata?.color;
        return getLabelColorOption(color).circleBg;
    }

    getIndentPadding(depth: number): string {
        return `${depth * 1.2 + 1}rem`;
    }

    onLabelDragStart(event: DragEvent, node: LabelTreeNode): void {
        if (!event.dataTransfer) return;
        event.dataTransfer.effectAllowed = 'copy';
        event.dataTransfer.setData('application/x-label-id', String(node.id));
        event.dataTransfer.setData('text/plain', node.name);
        this.draggingLabelId.set(node.id);
    }

    onLabelDragEnd(): void {
        this.draggingLabelId.set(null);
    }

    private scrollChildAddRowIntoView(): void {
        setTimeout(() => {
            const input = this.el.nativeElement.querySelector('.add-label-row.child-add input') as HTMLElement;
            if (input) input.scrollIntoView({ block: 'nearest', inline: 'start' });
        }, 0);
    }

    private scrollRenameRowIntoView(): void {
        setTimeout(() => {
            const input = this.el.nativeElement.querySelector('.rename-input') as HTMLElement;
            if (input) input.scrollIntoView({ block: 'nearest', inline: 'start' });
        }, 0);
    }

    private parseCreateError(err: HttpErrorResponse): string {
        const msg = extractHttpErrorMessage(err, '');
        if (
            msg.includes('Top-level label with this name already exists') ||
            msg.includes('name, parent must make a unique set')
        ) {
            return 'This label name already exists. Please try another name.';
        }
        return 'Failed to save label. Please try again.';
    }

    protected readonly ActionCode = ActionCode;
}
