import { CdkTrapFocus } from '@angular/cdk/a11y';
import {
    afterNextRender,
    ChangeDetectionStrategy,
    Component,
    ElementRef,
    EventEmitter,
    inject,
    Injector,
    Input,
    Output,
    viewChild,
} from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AppSvgIconComponent } from '@shared/components';

import { Memory, MemoryType } from '../../models/memory.model';
import { MemoryItemComponent } from './memory-item/memory-item.component';

@Component({
    selector: 'app-memories-sidebar',
    imports: [MemoryItemComponent, AppSvgIconComponent, MatTooltipModule, CdkTrapFocus],
    template: `
        <!-- Memories Sidebar Overlay -->
        @if (isOpen) {
            <div
                class="sidebar-overlay"
                (click)="close.emit()"
            ></div>
        }

        <!-- Memories Sidebar: out of the Tab order while it is slid away, and keeps the focus in while it covers the page.
             Escape is handled here, ahead of the tooltip of the focused control, which would take the first one;
             tabindex -1 keeps the focus in the sidebar when a click lands on its background. -->
        <div
            class="memories-sidebar"
            role="dialog"
            aria-labelledby="session-memories-title"
            tabindex="-1"
            [class.open]="isOpen"
            [attr.inert]="isOpen ? null : ''"
            [cdkTrapFocus]="isOpen"
            (keydown.escape)="closeOnEscape($event)"
        >
            <div class="sidebar-header">
                <h2 id="session-memories-title">Session Memories ({{ memories.length }})</h2>
                <button
                    #closeButton
                    type="button"
                    class="close-button"
                    aria-label="Close"
                    matTooltip="Close"
                    (click)="close.emit()"
                >
                    <app-svg-icon
                        icon="x"
                        size="1rem"
                    />
                </button>
            </div>

            <div class="sidebar-content">
                <div class="memory-filters">
                    <div class="filter-chips">
                        <button
                            type="button"
                            class="filter-chip"
                            [class.active]="activeFilter === 'all'"
                            [attr.aria-pressed]="activeFilter === 'all'"
                            matTooltip="Memory type: All"
                            (click)="setFilter('all')"
                        >
                            All ({{ memories.length }})
                        </button>
                        @if (getMemoriesByType('entity').length > 0) {
                            <button
                                type="button"
                                class="filter-chip"
                                [class.active]="activeFilter === 'entity'"
                                [attr.aria-pressed]="activeFilter === 'entity'"
                                matTooltip="Memory type: Entity"
                                (click)="setFilter('entity')"
                            >
                                Entity ({{ getMemoriesByType('entity').length }})
                            </button>
                        }
                        @if (getMemoriesByType('short_term').length > 0) {
                            <button
                                type="button"
                                class="filter-chip"
                                [class.active]="activeFilter === 'short_term'"
                                [attr.aria-pressed]="activeFilter === 'short_term'"
                                matTooltip="Memory type: Short Term"
                                (click)="setFilter('short_term')"
                            >
                                Short Term ({{ getMemoriesByType('short_term').length }})
                            </button>
                        }
                        @if (getMemoriesByType('long_term').length > 0) {
                            <button
                                type="button"
                                class="filter-chip"
                                [class.active]="activeFilter === 'long_term'"
                                [attr.aria-pressed]="activeFilter === 'long_term'"
                                matTooltip="Memory type: Long Term"
                                (click)="setFilter('long_term')"
                            >
                                Long Term ({{ getMemoriesByType('long_term').length }})
                            </button>
                        }
                        @if (getMemoriesByType('user').length > 0) {
                            <button
                                type="button"
                                class="filter-chip"
                                [class.active]="activeFilter === 'user'"
                                [attr.aria-pressed]="activeFilter === 'user'"
                                matTooltip="Memory type: User"
                                (click)="setFilter('user')"
                            >
                                User ({{ getMemoriesByType('user').length }})
                            </button>
                        }
                    </div>
                </div>

                <div class="memories-list">
                    @for (memory of filteredMemories; track memory.id) {
                        <app-memory-item
                            [memory]="memory"
                            (deleteMemoryEvent)="deleteMemory($event)"
                            (toggleDetailsEvent)="toggleDetails($event)"
                        ></app-memory-item>
                    }
                    @if (filteredMemories.length === 0) {
                        <div class="no-memories">
                            <p>No memories found for the selected filter.</p>
                        </div>
                    }
                </div>
            </div>
        </div>
    `,
    changeDetection: ChangeDetectionStrategy.Eager,
    styles: [
        `
            /* Sidebar Overlay */
            .sidebar-overlay {
                position: fixed;
                top: 0;
                left: 0;
                width: 100%;
                height: 100%;
                background-color: rgba(0, 0, 0, 0.5);
                z-index: 100;
            }

            /* Memories Sidebar */
            .memories-sidebar {
                position: fixed;
                top: 0;
                right: -400px;
                width: 400px;
                height: 100%;
                background-color: var(--gray-900);
                border-left: 1px solid var(--gray-800);
                z-index: 101;
                transition: right 0.3s ease;
                display: flex;
                flex-direction: column;

                &.open {
                    right: 0;
                }
            }

            .sidebar-header {
                display: flex;
                justify-content: space-between;
                align-items: center;
                padding: 16px 20px;
                padding-bottom: 6px;
                h2 {
                    margin: 0;
                    font-size: var(--text-h4-size);
                    font-weight: var(--text-h4-weight);
                    color: var(--white);
                }

                .close-button {
                    background: none;
                    border: none;
                    color: var(--gray-400);
                    cursor: pointer;
                    display: flex;
                    align-items: center;
                    justify-content: center;

                    &:is(:hover, :focus-visible) {
                        color: var(--white);
                    }
                }
            }

            .sidebar-content {
                flex: 1;
                overflow-y: auto;
                padding: 0;
            }

            /* Memory Filters */
            .memory-filters {
                padding: 12px 20px;
                border-bottom: 1px solid var(--gray-800);

                .filter-chips {
                    display: flex;
                    flex-wrap: wrap;
                    gap: 8px;
                }

                .filter-chip {
                    background-color: var(--gray-800);
                    border: none;
                    border-radius: var(--radius-sm);
                    padding: 6px 12px;
                    font-size: 0.8125rem;
                    color: var(--gray-300);
                    cursor: pointer;

                    &:is(:hover, :focus-visible) {
                        background-color: var(--gray-700);
                    }

                    &.active {
                        background-color: var(--accent-color);
                        color: var(--white);
                    }
                }
            }

            /* Memories List */
            .memories-list {
                padding: 16px 20px;

                .no-memories {
                    display: flex;
                    justify-content: center;
                    align-items: center;
                    padding: 40px 0;
                    color: var(--gray-400);
                }
            }
        `,
    ],
})
export class MemoriesSidebarComponent {
    @Input() isOpen = false;
    @Input() memories: Memory[] = [];
    @Output() close = new EventEmitter<void>();
    @Output() deleteMemoryEvent = new EventEmitter<string>();

    private readonly closeButton = viewChild.required<ElementRef<HTMLButtonElement>>('closeButton');

    public activeFilter: MemoryType | 'all' = 'all';
    private expandedMemories: Set<string> = new Set();
    private readonly injector = inject(Injector);

    /** Moves the keyboard focus into the sidebar, for when a control in it went away. */
    focus(): void {
        this.closeButton().nativeElement.focus();
    }

    /** Moves the keyboard focus into the sidebar once it is open: inert until then, it takes no focus. */
    focusWhenOpen(): void {
        afterNextRender(() => this.focus(), { injector: this.injector });
    }

    /** Escape closes the sidebar, unless a control inside it already used this Escape (it marks it handled). */
    closeOnEscape(event: Event): void {
        if (event.defaultPrevented) return;
        event.stopPropagation();
        this.close.emit();
    }

    get filteredMemories(): Memory[] {
        if (this.activeFilter === 'all') {
            return this.memories;
        }
        return this.memories.filter((memory) => memory.payload.type === this.activeFilter);
    }

    // Filter methods
    getMemoriesByType(type: MemoryType): Memory[] {
        return this.memories.filter((memory) => memory.payload.type === type);
    }

    setFilter(filter: MemoryType | 'all'): void {
        this.activeFilter = filter;
    }

    // Details toggle methods
    toggleDetails(memoryId: string): void {
        if (this.expandedMemories.has(memoryId)) {
            this.expandedMemories.delete(memoryId);
        } else {
            this.expandedMemories.add(memoryId);
        }
    }

    isExpanded(memoryId: string): boolean {
        return this.expandedMemories.has(memoryId);
    }

    // Delete memory method
    deleteMemory(memoryId: string): void {
        this.deleteMemoryEvent.emit(memoryId);
    }
}
