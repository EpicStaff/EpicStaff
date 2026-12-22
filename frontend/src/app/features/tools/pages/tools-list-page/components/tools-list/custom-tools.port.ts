import { Dialog, DialogRef } from '@angular/cdk/dialog';
import { DestroyRef, inject, Injectable } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { largeDialogShellConfig } from '@shared/components';
import { ActionCode, GetPythonCodeToolRequest, ResourceCode, toSecretIds } from '@shared/models';
import { isSecretCodeLocked, SECRET_CODE_COPY_NEEDS_USE_MESSAGE } from '@shared/utils';
import { Observable } from 'rxjs';

import { InspectResult } from '../../../../../../core/models/review-item.model';
import { StartedTransferJob, TransferJobsService } from '../../../../../../core/services/transfer-jobs.service';
import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { CreateCustomToolDialogComponent } from '../../../../../../user-settings-page/tools/custom-tool-editor/create-custom-tool-dialog/create-custom-tool-dialog.component';
import { BulkDeleteToolsResponse, GetBulkToolUsageItem, GetToolUsage } from '../../../../models/tool-config.model';
import { CustomToolsService } from '../../../../services/custom-tools/custom-tools.service';
import { ToolsEventsService } from '../../../../services/tools-events.service';
import { ToolFilterAdapter } from '../../../../utils/tools-cards.util';
import { ToolKind } from '../tool-card/tool-card.model';
import { ToolsListPort } from './tools-list-port';

@Injectable()
export class CustomToolsPort implements ToolsListPort<GetPythonCodeToolRequest> {
    private readonly service = inject(CustomToolsService);
    private readonly events = inject(ToolsEventsService);
    private readonly transferJobs = inject(TransferJobsService);
    private readonly destroyRef = inject(DestroyRef);
    private readonly permissions = inject(PermissionsService);

    public readonly kind: ToolKind = 'custom';
    public readonly entityLabel = 'custom tool';
    public readonly entityLabelPlural = 'custom tools';

    public readonly filterAdapter: ToolFilterAdapter<GetPythonCodeToolRequest> = {
        idOf: (t) => t.id,
        nameOf: (t) => t.name,
        labelIdsOf: (t) => t.labels ?? [],
        favoriteOf: (t) => t.is_favorite,
        searchableTextOf: (t) => [t.name, t.description],
        updatedAtOf: (t) => t.updated_at,
        builtInOf: (t) => t.built_in,
        fieldTextsOf: (t, labelById) => ({
            name: [t.name],
            description: [t.description],
            label: (t.labels ?? [])
                .map((id) => labelById.get(id))
                .filter(Boolean)
                .flatMap((l) => [l!.name, l!.full_path]),
        }),
    };

    public readonly createdEvent$: Observable<GetPythonCodeToolRequest> = this.events.customToolCreated$;

    public isBuiltIn(t: GetPythonCodeToolRequest): boolean {
        return t.built_in;
    }
    public copyBlockedReason(t: GetPythonCodeToolRequest): string | undefined {
        return isSecretCodeLocked(
            toSecretIds(t.python_code?.secrets),
            this.permissions.can(ResourceCode.Secrets, ActionCode.Use)
        )
            ? SECRET_CODE_COPY_NEEDS_USE_MESSAGE
            : undefined;
    }
    public descriptionOf(t: GetPythonCodeToolRequest): string {
        return t.description;
    }

    public getAll(): Observable<GetPythonCodeToolRequest[]> {
        return this.service.getPythonCodeTools();
    }
    public copy(id: number): Observable<GetPythonCodeToolRequest> {
        return this.service.copyPythonCodeTool(id);
    }
    public startExport(ids: number[]): Observable<StartedTransferJob> {
        return this.transferJobs.startExport('pythonCodeTools', { ids });
    }
    public patchLabels(id: number, labelIds: number[]): Observable<GetPythonCodeToolRequest> {
        return this.service.patchPythonCodeTool(id, { labels: labelIds });
    }
    public delete(id: number): Observable<void> {
        return this.service.deletePythonCodeTool(id);
    }
    public bulkDelete(ids: number[]): Observable<BulkDeleteToolsResponse> {
        return this.service.bulkDeletePythonCodeTool(ids);
    }
    public addFav(id: number): Observable<void> {
        return this.service.addToFavoritesPythonCodeTool(id);
    }
    public delFav(id: number): Observable<void> {
        return this.service.deleteFromFavoritesPythonCodeTool(id);
    }
    public importFile(file: File): Observable<unknown> {
        return this.service.importPythonCodeTool(file);
    }
    public inspectFile(file: File): Observable<InspectResult> {
        return this.service.inspectPythonCodeTool(file);
    }
    public getBulkUsage(ids: number[]): Observable<GetBulkToolUsageItem[]> {
        return this.service.getBulkUsageDetailById(ids);
    }
    public getUsageDetail(id: number): Observable<GetToolUsage> {
        return this.service.getUsageDetailById(id);
    }

    public openConfigureDialog(dialog: Dialog, tool: GetPythonCodeToolRequest): DialogRef<GetPythonCodeToolRequest> {
        return dialog.open<GetPythonCodeToolRequest>(
            CreateCustomToolDialogComponent,
            largeDialogShellConfig({ data: { selectedTool: tool }, autoFocus: false })
        );
    }

    public openCreateDialog(dialog: Dialog): void {
        const ref = dialog.open<GetPythonCodeToolRequest>(CreateCustomToolDialogComponent, largeDialogShellConfig());
        ref.closed.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((result) => {
            if (result) this.events.emitCustomToolCreated(result);
        });
    }
}
