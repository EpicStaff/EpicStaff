import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { hasModifierKey } from '@angular/cdk/keycodes';
import { NgTemplateOutlet } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import {
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    inject,
    OnInit,
    signal,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import {
    AppSvgIconComponent,
    ButtonComponent,
    ConfirmationDialogService,
    CustomInputComponent,
    LoadingSpinnerComponent,
    NumberStepperComponent,
    SelectComponent,
    SelectItem,
    TimePickerComponent,
    TimezoneSelectorComponent,
    ValidationErrorsComponent,
} from '@shared/components';
import { EnterSubmitDirective, ServerErrorsDirective, ServerErrorsRef } from '@shared/directives';
import { notWhitespaceValidator } from '@shared/form-validators';
import {
    CreateOrganizationRequest,
    GetOrganizationResponse,
    OrganizationRetention,
    OrganizationRetentionUpdate,
    RetentionDataType,
} from '@shared/models';
import { extractFieldErrors } from '@shared/utils';
import { catchError, EMPTY, filter, finalize, map, Observable, of, switchMap, tap, throwError } from 'rxjs';

import { ProfileService } from '../../../../services/auth/profile.service';
import { ToastService } from '../../../../services/notifications';
import { SystemInfoService } from '../../../about/services/system-info.service';
import { AdminOrganizationsService } from '../../services/admin/organizations.service';
import { OrganizationsStorageService } from '../../services/admin/organizations-storage.service';
import {
    buildDashboardScheduleUpdate,
    buildRetentionItems,
    buildRetentionUpdate,
    DashboardScheduleMode,
    DEFAULT_DASHBOARD_DAILY_AT,
    describeRetentionLowerings,
    findRetentionLowerings,
    rbacErrorMessage,
    RetentionChoice,
    RetentionField,
    toDashboardScheduleValue,
    toRetentionChoice,
    USE_DEFAULT_RETENTION,
} from '../../utils';
import { AllowedModelsSectionComponent } from '../allowed-models-section/allowed-models-section.component';
import { OrgMembersEditorComponent } from './org-members-editor/org-members-editor.component';

type RetentionUnit = 'unlimited' | 'years' | 'months' | 'days';

const DAYS_PER_UNIT: Record<RetentionUnit, number> = { unlimited: 0, years: 365, months: 30, days: 1 };
const MAX_RETENTION_DAYS = 36_500;
// The stepper's starting value when the user switches from Unlimited to a unit.
const DEFAULT_RETENTION_AMOUNT = 1;

interface RetentionColumnConfig {
    type: RetentionDataType;
    label: string;
    hint?: string;
}

let nextDialogId = 0;

const RETENTION_COLUMNS: RetentionColumnConfig[] = [
    { type: 'sessions', label: 'Sessions' },
    { type: 'audit', label: 'Audit events', hint: 'Changes apply to audit events recorded from now on.' },
    {
        type: 'conversations',
        label: 'Conversations',
        hint: 'Deleted after this long with no new messages; an active thread keeps its full history.',
    },
];

@Component({
    selector: 'app-create-organization-dialog',
    templateUrl: './create-organization-dialog.component.html',
    styleUrls: ['./create-organization-dialog.component.scss'],
    imports: [
        AllowedModelsSectionComponent,
        AppSvgIconComponent,
        ButtonComponent,
        CustomInputComponent,
        EnterSubmitDirective,
        LoadingSpinnerComponent,
        NgTemplateOutlet,
        NumberStepperComponent,
        OrgMembersEditorComponent,
        ReactiveFormsModule,
        SelectComponent,
        ServerErrorsDirective,
        TimePickerComponent,
        TimezoneSelectorComponent,
        ValidationErrorsComponent,
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class CreateOrganizationDialogComponent implements OnInit {
    private destroyRef = inject(DestroyRef);
    private toast = inject(ToastService);
    private dialogRef = inject(DialogRef);
    private confirmation = inject(ConfirmationDialogService);
    private organizationStorage = inject(OrganizationsStorageService);
    // retention is per-organization dialog state, not part of the organization list the storage caches
    private organizationsApi = inject(AdminOrganizationsService);
    private profileService = inject(ProfileService);
    // loaded by the sidenav
    private readonly systemInfo = inject(SystemInfoService).systemInfo;
    private dialogData = inject<GetOrganizationResponse>(DIALOG_DATA, { optional: true });
    private readonly retentionLabelIdPrefix = `organization-retention-label-${nextDialogId++}`;

    readonly isEditMode = !!this.dialogData;
    readonly organizationId = this.dialogData?.id ?? null;
    // the saved name, not the field being edited
    protected readonly organizationName = this.dialogData?.name ?? '';

    private membersEditor = viewChild(OrgMembersEditorComponent);
    // edit mode only, like retention
    private allowedModelsSection = viewChild(AllowedModelsSectionComponent);

    orgNameControl = new FormControl(this.dialogData?.name ?? '', [
        notWhitespaceValidator(),
        Validators.required,
        Validators.minLength(3),
        Validators.maxLength(50),
    ]);
    private isNameInvalid = toSignal(this.orgNameControl.statusChanges.pipe(map(() => this.orgNameControl.invalid)), {
        initialValue: this.orgNameControl.invalid,
    });

    private readonly savedRetentionDays = this.dialogData?.config?.audit_retention_days ?? 0;
    readonly retentionUnit = signal<RetentionUnit>(splitRetentionDays(this.savedRetentionDays).unit);
    readonly retentionAmount = signal(splitRetentionDays(this.savedRetentionDays).amount);
    protected readonly timezoneLabelId = `${this.retentionLabelIdPrefix}-timezone`;
    protected readonly auditVisibilityLabelId = `${this.retentionLabelIdPrefix}-audit-visibility`;
    protected readonly additionalSettingsId = `${this.retentionLabelIdPrefix}-additional-settings`;
    protected readonly isAdditionalSettingsExpanded = signal(false);
    readonly retentionUnitItems: SelectItem<RetentionUnit>[] = [
        { name: 'Unlimited', value: 'unlimited' },
        { name: 'Years', value: 'years' },
        { name: 'Months', value: 'months' },
        { name: 'Days', value: 'days' },
    ];
    readonly maxRetentionAmount = computed(() =>
        Math.floor(MAX_RETENTION_DAYS / (DAYS_PER_UNIT[this.retentionUnit()] || 1))
    );
    // the stepper clamps only on blur, so a typed 0 submitted with Enter or 400 days switched to years is clamped here
    readonly clampedRetentionAmount = computed(() =>
        Math.min(Math.max(this.retentionAmount(), 1), this.maxRetentionAmount())
    );

    // Retention has its own endpoint and its policy can only be read through an existing organization,
    // so the retention days are edit-only; a new organization starts on the instance defaults.
    protected readonly retentionForm = new FormGroup<Record<RetentionField, FormControl<RetentionChoice>>>({
        sessions_days: new FormControl<RetentionChoice>(USE_DEFAULT_RETENTION, { nonNullable: true }),
        audit_days: new FormControl<RetentionChoice>(USE_DEFAULT_RETENTION, { nonNullable: true }),
        conversations_days: new FormControl<RetentionChoice>(USE_DEFAULT_RETENTION, { nonNullable: true }),
    });
    // null is the instance default; kept out of retentionForm, which holds the per-type day choices
    protected readonly timezoneControl = new FormControl<string | null>(null);
    protected readonly timezoneForm = new FormGroup({ timezone: this.timezoneControl });
    protected readonly retentionErrorsRef = new ServerErrorsRef();
    protected readonly retention = signal<OrganizationRetention | null>(null);
    protected readonly isRetentionLoading = signal(false);
    protected readonly retentionColumns = computed(() => {
        const retention = this.retention();
        if (!retention) return [];
        return RETENTION_COLUMNS.map((column) => ({
            ...column,
            labelId: `${this.retentionLabelIdPrefix}-${column.type}`,
            control: this.retentionForm.controls[`${column.type}_days`],
            items: buildRetentionItems(retention, column.type),
        }));
    });

    protected readonly timezoneDefaultLabel = computed(() => {
        // a new organization has no retention to read the zone from
        const timezone = this.retention()?.default_timezone ?? this.systemInfo()?.timezone;
        return timezone ? `Instance default (${timezone})` : 'Instance default';
    });

    protected readonly scheduleLabelId = `${this.retentionLabelIdPrefix}-dashboard-schedule`;
    protected readonly scheduleForm = new FormGroup({
        mode: new FormControl<DashboardScheduleMode>('default', { nonNullable: true }),
        dashboard_refresh_minutes: new FormControl<number | null>(null),
        dashboard_refresh_daily_at: new FormControl(DEFAULT_DASHBOARD_DAILY_AT, { nonNullable: true }),
    });
    protected readonly scheduleErrorsRef = new ServerErrorsRef();
    protected readonly scheduleMode = toSignal(this.scheduleForm.controls.mode.valueChanges, {
        initialValue: this.scheduleForm.controls.mode.value,
    });
    protected readonly scheduleModeItems = computed<SelectItem<DashboardScheduleMode>[]>(() => [
        {
            name: `Default (every ${this.retention()?.dashboard_refresh_policy.default_minutes} minutes)`,
            value: 'default',
        },
        { name: 'Every N minutes', value: 'minutes' },
        { name: 'Every day at', value: 'daily' },
    ]);
    protected readonly scheduleHint = computed(() => {
        const policy = this.retention()?.dashboard_refresh_policy;
        if (this.scheduleMode() === 'minutes' && policy) {
            return `From ${policy.min_minutes} to ${policy.max_minutes} minutes.`;
        }
        if (this.scheduleMode() === 'daily') return 'Updated once a day at this time (UTC).';
        return 'How often the dashboard data of this organization is updated.';
    });

    isSubmitting = signal(false);

    readonly hasInvalidInput = computed(() => this.isNameInvalid() || (this.membersEditor()?.hasInvalidRow() ?? false));
    readonly submitDisabled = computed(() => this.isSubmitting() || this.hasInvalidInput());

    ngOnInit(): void {
        // disableClose keeps a stray backdrop click from losing the form; Escape is asked for, so it cancels.
        // A dropdown that closed on this Escape has taken it.
        this.dialogRef.keydownEvents
            .pipe(
                filter((event) => event.key === 'Escape' && !hasModifierKey(event) && !event.defaultPrevented),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((event) => {
                event.preventDefault();
                this.onCancel();
            });

        if (this.organizationId === null) return;

        this.isRetentionLoading.set(true);
        this.organizationsApi
            .getRetention(this.organizationId)
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                finalize(() => this.isRetentionLoading.set(false))
            )
            .subscribe({
                next: (retention) => this.applyRetention(retention),
                error: (err: HttpErrorResponse) =>
                    this.toast.error(rbacErrorMessage(err, 'Failed to load data retention.')),
            });
    }

    // the stepper emits null while the field is being retyped; it falls back to its min on blur
    setRetentionAmount(amount: number | null): void {
        if (amount !== null) {
            this.retentionAmount.set(amount);
        }
    }

    protected toggleAdditionalSettings(): void {
        this.isAdditionalSettingsExpanded.update((isExpanded) => !isExpanded);
    }

    onCancel(): void {
        this.dialogRef.close();
    }

    onSubmit(): void {
        if (this.orgNameControl.invalid) {
            this.orgNameControl.markAsTouched();
            return;
        }

        const retention = this.retention();
        const daysUpdate = retention ? buildRetentionUpdate(retention, this.retentionForm.getRawValue()) : null;
        // a timezone change lowers nothing, so only the days go through the lowering check
        const lowerings = retention ? findRetentionLowerings(retention, daysUpdate) : [];
        const retentionUpdate = this.withTimezoneChange(daysUpdate);
        const scheduleUpdate = retention
            ? buildDashboardScheduleUpdate(retention, this.scheduleForm.getRawValue())
            : null;
        const update = retentionUpdate || scheduleUpdate ? { ...retentionUpdate, ...scheduleUpdate } : null;
        if (lowerings.length === 0) {
            this.save(update);
            return;
        }

        // blocks Save and Enter while the confirmation is open
        this.isSubmitting.set(true);
        this.confirmation
            .confirm({
                title: 'Lower data retention?',
                message: describeRetentionLowerings(lowerings),
                confirmText: 'Save',
                cancelText: 'Cancel',
                type: 'danger',
            })
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((result) => {
                if (result === true) {
                    this.save(update);
                } else {
                    this.isSubmitting.set(false);
                }
            });
    }

    private save(retentionUpdate: OrganizationRetentionUpdate | null): void {
        this.isSubmitting.set(true);

        const request: CreateOrganizationRequest = {
            name: this.orgNameControl.value!,
            // Unlimited is 0 days per unit, so it sends 0
            audit_retention_days: this.clampedRetentionAmount() * DAYS_PER_UNIT[this.retentionUnit()],
        };
        const orgAction$: Observable<GetOrganizationResponse> = this.isEditMode
            ? this.organizationStorage.updateOrganization(this.organizationId!, request)
            : this.organizationStorage.createOrganization(request);

        orgAction$
            .pipe(
                switchMap((org) => {
                    const isRetentionSaveFailed$ = this.isEditMode
                        ? this.saveRetention(org.id, retentionUpdate).pipe(map(() => false))
                        : this.saveNewOrganizationRetention(org.id, retentionUpdate);
                    return isRetentionSaveFailed$.pipe(
                        map((isRetentionSaveFailed) => ({ org, isRetentionSaveFailed }))
                    );
                }),
                // before the members, like retention: a failure stops the chain while a retry is still safe
                switchMap((saved) =>
                    (this.allowedModelsSection()?.commit(saved.org.id) ?? of(null)).pipe(map(() => saved))
                ),
                switchMap(({ org, isRetentionSaveFailed }) =>
                    (this.membersEditor()?.commit(org.id) ?? of(0)).pipe(
                        map((failures) => ({ failures, isRetentionSaveFailed }))
                    )
                ),
                switchMap((result) => this.profileService.getCurrentUser().pipe(map(() => result))),
                takeUntilDestroyed(this.destroyRef),
                finalize(() => this.isSubmitting.set(false))
            )
            .subscribe({
                next: ({ failures, isRetentionSaveFailed }) => {
                    if (failures === 0 && !isRetentionSaveFailed) {
                        this.toast.success(
                            this.isEditMode
                                ? 'Organization updated successfully.'
                                : 'Organization created successfully.'
                        );
                    }
                    this.dialogRef.close(true);
                },
                error: (err: HttpErrorResponse) => this.toast.error(rbacErrorMessage(err, 'Operation failed.')),
            });
    }

    // A failure stops the chain before the members are committed and keeps the dialog open, like a failed
    // organization update; saving again re-sends the same name, so it is safe to retry. Field errors are shown
    // inline only, like the other ServerErrorsDirective forms; the toast would repeat the raw backend message.
    // The days and timezone errors share retentionErrorsRef; each directive shows the errors of its own controls.
    private saveRetention(
        organizationId: number,
        update: OrganizationRetentionUpdate | null
    ): Observable<OrganizationRetention | null> {
        if (!update) return of(null);

        this.retentionErrorsRef.clear();
        this.scheduleErrorsRef.clear();
        return this.organizationsApi.updateRetention(organizationId, update).pipe(
            tap((retention) => this.applyRetention(retention)),
            catchError((err: HttpErrorResponse) => {
                const fieldErrors = extractFieldErrors(err);
                const retentionErrors = fieldErrors.filter(
                    (error) => error.attr !== null && error.attr in this.retentionForm.controls
                );
                const scheduleErrors = fieldErrors.filter(
                    (error) => error.attr !== null && error.attr in this.scheduleForm.controls
                );
                const timezoneErrors = fieldErrors.filter(
                    (error) => error.attr !== null && error.attr in this.timezoneForm.controls
                );
                const isShownInline =
                    fieldErrors.length > 0 &&
                    retentionErrors.length + timezoneErrors.length + scheduleErrors.length === fieldErrors.length;
                if (isShownInline) {
                    this.retentionErrorsRef.setErrors([...retentionErrors, ...timezoneErrors]);
                    this.scheduleErrorsRef.setErrors(scheduleErrors);
                    // the errors sit in Additional settings, which the user may have collapsed
                    this.isAdditionalSettingsExpanded.set(true);
                    return EMPTY;
                }
                return throwError(() => err);
            })
        );
    }

    // Emits whether the save failed. The organization already exists, so a failed timezone must not keep
    // the dialog open: saving again would create a second organization. The members are still committed
    // and the dialog closes with the error toast.
    private saveNewOrganizationRetention(
        organizationId: number,
        update: OrganizationRetentionUpdate | null
    ): Observable<boolean> {
        if (!update) return of(false);

        return this.organizationsApi.updateRetention(organizationId, update).pipe(
            map(() => false),
            catchError(() => {
                this.toast.error('Organization created, but its retention timezone could not be saved.');
                return of(true);
            })
        );
    }

    private withTimezoneChange(daysUpdate: OrganizationRetentionUpdate | null): OrganizationRetentionUpdate | null {
        const timezone = this.timezoneControl.value;
        if (timezone === (this.retention()?.timezone ?? null)) return daysUpdate;
        return { ...daysUpdate, timezone };
    }

    private applyRetention(retention: OrganizationRetention): void {
        this.retention.set(retention);
        this.timezoneControl.setValue(retention.timezone);
        const policy = retention.retention_policy;
        this.retentionForm.setValue({
            sessions_days: toRetentionChoice(retention.sessions_days, policy.sessions.default_days),
            audit_days: toRetentionChoice(retention.audit_days, policy.audit.default_days),
            conversations_days: toRetentionChoice(retention.conversations_days, policy.conversations.default_days),
        });
        this.scheduleForm.setValue(toDashboardScheduleValue(retention));
    }
}

// The backend stores days only; show them in the largest unit that divides evenly: 730 → 2 years, 90 → 3 months, 45 → 45 days.
function splitRetentionDays(days: number): { unit: RetentionUnit; amount: number } {
    if (days === 0) {
        return { unit: 'unlimited', amount: DEFAULT_RETENTION_AMOUNT };
    }
    if (days % DAYS_PER_UNIT.years === 0) {
        return { unit: 'years', amount: days / DAYS_PER_UNIT.years };
    }
    if (days % DAYS_PER_UNIT.months === 0) {
        return { unit: 'months', amount: days / DAYS_PER_UNIT.months };
    }
    return { unit: 'days', amount: days };
}
