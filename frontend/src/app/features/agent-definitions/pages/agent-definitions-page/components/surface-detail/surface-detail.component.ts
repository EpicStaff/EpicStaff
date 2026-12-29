import { ChangeDetectionStrategy, Component, computed, inject, input, output } from '@angular/core';
import { ActionCode, ResourceCode } from '@shared/models';

import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { AgentSurfacePlace } from '../../../../models/agent-definition.model';
import {
    CreateSurfaceRequest,
    PartialUpdateSurfaceRequest,
    Surface,
    SurfaceSaveError,
} from '../../../../models/surface.model';
import { SurfaceCategoryId } from '../../../../models/surface-category.model';
import { SurfaceCardComponent } from '../agent-detail/agent-surfaces-panel/surface-card/surface-card.component';

@Component({
    selector: 'app-surface-detail',
    imports: [SurfaceCardComponent],
    templateUrl: './surface-detail.component.html',
    styleUrls: ['./surface-detail.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SurfaceDetailComponent {
    private readonly permissionService = inject(PermissionsService);

    surface = input<Surface | null>(null);
    isCreating = input<boolean>(false);
    readOnly = input<boolean>(false);
    /** Tools dropped from the explorer are still added while read-only (see SurfaceCardComponent). */
    acceptDrops = input<boolean>(false);
    isShared = input<boolean>(false);
    showMeta = input<boolean>(false);
    /** Shows the projected `app-labels-field` as the card's Labels field. */
    showLabels = input<boolean>(false);
    currentPlace = input<SurfaceCategoryId | null>(null);
    surfacePlaces = input<AgentSurfacePlace[]>([]);
    placesBusy = input<boolean>(false);
    saveError = input<SurfaceSaveError | null>(null);

    readonly canCreateSurfaces = computed(() => this.permissionService.can(ResourceCode.Surfaces, ActionCode.Create));
    readonly canEditSurfaces = computed(() => this.permissionService.can(ResourceCode.Surfaces, ActionCode.Update));
    // Draft flow requires Create; editing an existing surface requires Update.
    readonly cardReadOnly = computed(
        () => this.readOnly() || (this.isCreating() ? !this.canCreateSurfaces() : !this.canEditSurfaces())
    );

    readonly create = output<CreateSurfaceRequest>();
    readonly rename = output<string>();
    readonly surfaceChange = output<PartialUpdateSurfaceRequest>();
    readonly openSource = output<void>();
    readonly detach = output<void>();
    readonly makeShared = output<void>();
    readonly makeAgentSpecificCopy = output<void>();
    readonly setSurfacePlaces = output<AgentSurfacePlace[]>();
    readonly duplicate = output<void>();
    readonly deleteSurface = output<void>();
}
