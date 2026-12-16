import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { Component, DestroyRef, inject, OnInit, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { RouterLink } from '@angular/router';
import { AppSvgIconComponent, ButtonComponent } from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';
import { ActionCode, ResourceCode } from '@shared/models';
import { filter, finalize, Observable } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { PluginStoreInstalledRelease, PluginStoreOrganization } from '../../models/plugin-store.model';
import { PluginStoreApiService } from '../../services/plugin-store-api.service';
import { toPluginErrorView } from '../../utils/plugin-error-message.util';
import { PluginStoreAccessFactsComponent } from '../plugin-store-access-facts/plugin-store-access-facts.component';

/** `add`: the organization does not have the plugin; `resume`: it removed it and brings it back. */
export type PluginStoreAddDialogKind = 'add' | 'resume';

export interface PluginStoreAddDialogData {
    kind: PluginStoreAddDialogKind;
    identifier: string;
    pluginName: string;
    organizationName: string;
    /** The release the deployment runs, which the organization gets; `null` when the server sent none. */
    release: PluginStoreInstalledRelease | null;
}

/** The dialog's title element; pass it as `ariaLabelledBy` when opening the dialog. */
export const PLUGIN_STORE_ADD_DIALOG_TITLE_ID = 'plugin-store-add-dialog-title';

/** Where the Roles matrix sets what custom roles may do with a plugin. */
export const ROLES_URL = '/workspace/roles';

interface AddDialogWording {
    title: (pluginName: string, organizationName: string) => string;
    confirmLabel: string;
    request: (api: PluginStoreApiService, identifier: string) => Observable<PluginStoreOrganization>;
    failure: string;
}

const WORDINGS: Readonly<Record<PluginStoreAddDialogKind, AddDialogWording>> = {
    add: {
        title: (pluginName, organizationName) => `Add ${pluginName} to ${organizationName}`,
        confirmLabel: 'Add to organization',
        request: (api, identifier) => api.addToOrganization(identifier),
        failure: "Couldn't add the plugin.",
    },
    resume: {
        title: (pluginName, organizationName) => `Add ${pluginName} back to ${organizationName}`,
        confirmLabel: 'Add back',
        request: (api, identifier) => api.resumeInOrganization(identifier),
        failure: "Couldn't add the plugin back.",
    },
};

/**
 * Adds a plugin to the organization worked in from the Store, or brings back one removed from it, after showing what
 * the organization gets: the version the deployment runs, what it may do there (access, outbound hosts, a database,
 * the review's warnings), and which built-in role gets each of its permissions for people. Custom roles get nothing
 * until someone sets it in the Roles matrix, which it links to for whoever may edit roles. Closes with the plugin in
 * the organization as the server answered it; stays open with the reason when it is refused. A click outside does not
 * close it; Escape, Cancel and the close button do, except while the request is under way. The market's text is shown
 * as text.
 */
@Component({
    selector: 'app-plugin-store-add-dialog',
    imports: [
        AppSvgIconComponent,
        ButtonComponent,
        EnterSubmitDirective,
        MatTooltip,
        PluginStoreAccessFactsComponent,
        RouterLink,
    ],
    templateUrl: './plugin-store-add-dialog.component.html',
    styleUrl: './plugin-store-add-dialog.component.scss',
})
export class PluginStoreAddDialogComponent implements OnInit {
    protected readonly isSubmitting = signal(false);
    protected readonly submitError = signal<string | null>(null);

    protected readonly data = inject<PluginStoreAddDialogData>(DIALOG_DATA);
    protected readonly wording = WORDINGS[this.data.kind];
    protected readonly title = this.wording.title(this.data.pluginName, this.data.organizationName);
    protected readonly titleId = PLUGIN_STORE_ADD_DIALOG_TITLE_ID;
    protected readonly rolesUrl = ROLES_URL;
    /** Only someone who may edit roles is pointed at the Roles matrix. */
    protected readonly canEditRoles = inject(PermissionsService).can(ResourceCode.Roles, ActionCode.Update);

    private readonly dialogRef = inject<DialogRef<PluginStoreOrganization>>(DialogRef);
    private readonly api = inject(PluginStoreApiService);
    private readonly destroyRef = inject(DestroyRef);

    ngOnInit(): void {
        this.dialogRef.keydownEvents
            .pipe(
                filter((event) => event.key === 'Escape'),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe(() => this.close());
    }

    protected confirm(): void {
        if (this.isSubmitting()) return;
        this.isSubmitting.set(true);
        this.submitError.set(null);
        this.wording
            .request(this.api, this.data.identifier)
            .pipe(
                finalize(() => this.isSubmitting.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (organization) => this.dialogRef.close(organization),
                error: (error: unknown) => this.submitError.set(toPluginErrorView(error, this.wording.failure).message),
            });
    }

    protected close(): void {
        if (this.isSubmitting()) return;
        this.dialogRef.close();
    }
}
