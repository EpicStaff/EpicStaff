import { A11yModule } from '@angular/cdk/a11y';
import { FlexibleConnectedPositionStrategy, Overlay, OverlayRef } from '@angular/cdk/overlay';
import { TemplatePortal } from '@angular/cdk/portal';
import { ViewportRuler } from '@angular/cdk/scrolling';
import {
    afterNextRender,
    AfterViewInit,
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    DOCUMENT,
    effect,
    ElementRef,
    inject,
    Injector,
    input,
    output,
    signal,
    TemplateRef,
    ViewChild,
    viewChild,
    ViewContainerRef,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { IPoint } from '@foblex/2d';

import { CREATE_FLOW_TOUR_ANCHORS } from '../../../features/create-flow-tour/create-flow-tour-anchors';
import { GetGraphLightRequest } from '../../../features/flows/models/graph.model';
import {
    CONTEXT_MENU_TAB,
    ContextMenuTab,
    FLOW_GRAPH_CONTEXT_MENU_ITEMS,
    FLOW_GRAPH_CONTEXT_MENU_POSITIONS,
} from '../../core/constants/flow-graph-context-menu.constants';
import { subgraphFlowOptions } from '../../core/helpers/subgraph-flows.util';
import { CreateNodeRequest } from '../../core/models/node-creation.types';
import { FlowGraphCoreMenuComponent } from './flow-graph-core-menu/flow-graph-core-menu.component';
import { FlowsMenuComponent } from './flows-menu/flows-menu.component';

export type { ContextMenuTab };

interface MenuBox {
    top: number;
    left: number;
    width: number;
    height: number;
}

@Component({
    selector: 'app-flow-graph-context-menu',
    templateUrl: './flow-graph-context-menu.component.html',
    styleUrls: ['./flow-graph-context-menu.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    imports: [A11yModule, FlowGraphCoreMenuComponent, FlowsMenuComponent],
})
export class FlowGraphContextMenuComponent implements AfterViewInit {
    public readonly position = input.required<IPoint>();
    public readonly currentFlowId = input<number | null>(null);
    public readonly availableFlows = input<GetGraphLightRequest[]>([]);
    /**
     * When true, the palette is shown but non-selectable — hover and clicks on its items do nothing. The Create Flow
     * tour's `explore-node-palette` step turns this on so the menu stays on screen for orientation without letting a
     * click create a node and skip the next step. Normal use leaves it false.
     */
    public readonly readOnly = input<boolean>(false);
    public readonly nodeSelected = output<CreateNodeRequest>();
    public readonly closed = output<void>();

    @ViewChild('menuTemplate', { static: true })
    private menuTemplate!: TemplateRef<unknown>;
    private readonly searchInput = viewChild<ElementRef<HTMLInputElement>>('searchInput');

    public readonly searchTerm = signal('');
    public readonly selectedMenu = signal<ContextMenuTab>(CONTEXT_MENU_TAB.FLOW_CORE);
    protected readonly otherFlows = computed(() => subgraphFlowOptions(this.availableFlows(), this.currentFlowId()));
    protected readonly visibleTabs = computed(() =>
        FLOW_GRAPH_CONTEXT_MENU_ITEMS.filter(
            (item) => item.type !== CONTEXT_MENU_TAB.FLOWS || this.otherFlows().length > 0
        )
    );
    public readonly menuTab = CONTEXT_MENU_TAB;
    public readonly viewportMargin = 16;
    public readonly overlayPositions = FLOW_GRAPH_CONTEXT_MENU_POSITIONS;
    protected readonly createFlowTourAnchors = CREATE_FLOW_TOUR_ANCHORS;

    private readonly overlay = inject(Overlay);
    private readonly viewportRuler = inject(ViewportRuler);
    private readonly document = inject(DOCUMENT);
    private readonly injector = inject(Injector);
    private readonly viewContainerRef = inject(ViewContainerRef);
    private readonly destroyRef = inject(DestroyRef);

    private overlayRef?: OverlayRef;
    private openedMenu: MenuBox | null = null;

    public ngAfterViewInit(): void {
        this.createOverlay();
        this.initializeEffects();
    }

    public ngOnDestroy(): void {
        this.overlayRef?.dispose();
    }

    public onSelectMenu(type: ContextMenuTab): void {
        this.selectedMenu.set(type);
    }

    public onSearchInput(event: Event): void {
        const input = event.target as HTMLInputElement;
        this.searchTerm.set(input.value);
    }

    public onNodeSelected(event: CreateNodeRequest): void {
        if (this.readOnly()) return;
        this.nodeSelected.emit(event);
    }

    private createOverlay(): void {
        this.overlayRef = this.overlay.create({
            scrollStrategy: this.overlay.scrollStrategies.noop(),
            disposeOnNavigation: true,
            hasBackdrop: true,
            backdropClass: 'cdk-overlay-transparent-backdrop',
        });

        this.overlayRef
            .backdropClick()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.closed.emit());
        this.overlayRef.attach(new TemplatePortal(this.menuTemplate, this.viewContainerRef));
        this.viewportRuler
            .change()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe(() => this.anchorMenu());
        afterNextRender(() => this.searchInput()?.nativeElement.focus(), { injector: this.injector });
    }

    /**
     * Esc belongs to the topmost layer: it closes the menu and does not reach the editor's window-level keymap
     * (canvas multi-select reset, node side panel save-and-close).
     */
    protected onEscape(event: Event): void {
        if (event.defaultPrevented) return;
        event.stopPropagation();
        this.closed.emit();
    }

    private placeMenu(position: IPoint): void {
        const overlayRef = this.overlayRef;
        if (!overlayRef) {
            return;
        }

        overlayRef.updateSize({ maxHeight: undefined });
        overlayRef.updatePositionStrategy(this.createPositionStrategy(position));
        const { top, left, width, height } = overlayRef.overlayElement.getBoundingClientRect();
        this.openedMenu = { top, left, width, height };
        this.anchorMenu();
    }

    private anchorMenu(): void {
        const overlayRef = this.overlayRef;
        const openedMenu = this.openedMenu;
        if (!overlayRef || !openedMenu) {
            return;
        }

        const { clientWidth: viewportWidth, clientHeight: viewportHeight } = this.document.documentElement;
        const top = Math.max(
            this.viewportMargin,
            Math.min(openedMenu.top, viewportHeight - this.viewportMargin - openedMenu.height)
        );
        const left = Math.max(
            this.viewportMargin,
            Math.min(openedMenu.left, viewportWidth - this.viewportMargin - openedMenu.width)
        );
        overlayRef.updateSize({
            maxHeight: Math.min(openedMenu.height, viewportHeight - top - this.viewportMargin),
        });
        overlayRef.updatePositionStrategy(this.overlay.position().global().top(`${top}px`).left(`${left}px`));
    }

    private createPositionStrategy(position: IPoint): FlexibleConnectedPositionStrategy {
        return this.overlay
            .position()
            .flexibleConnectedTo({
                x: position.x,
                y: position.y,
                width: 0,
                height: 0,
            })
            .withPositions([...this.overlayPositions])
            .withPush(true)
            .withViewportMargin(this.viewportMargin);
    }

    private initializeEffects(): void {
        effect(
            () => {
                this.placeMenu(this.position());
            },
            { injector: this.injector }
        );
    }
}
