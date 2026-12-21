import { _IdGenerator, CdkTrapFocus } from '@angular/cdk/a11y';
import { Dialog } from '@angular/cdk/dialog';
import { Overlay, OverlayModule, OverlayPositionBuilder, OverlayRef } from '@angular/cdk/overlay';
import { TemplatePortal } from '@angular/cdk/portal';
import { NgTemplateOutlet } from '@angular/common';
import {
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    ElementRef,
    forwardRef,
    inject,
    input,
    OnInit,
    output,
    signal,
    TemplateRef,
    ViewChild,
    viewChild,
    ViewContainerRef,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ControlValueAccessor, FormsModule, NG_VALUE_ACCESSOR } from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';
import {
    ActionCode,
    BinnedWebhookTrigger,
    isWebhookTriggerOffline,
    ResourceCode,
    WebhookTriggerAuthKind,
    WebhookTriggerModel,
    webhookTriggerName,
} from '@shared/models';
import { linkOverlayToModalDialog } from '@shared/utils';
import { catchError, EMPTY, filter, startWith, switchMap } from 'rxjs';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { WebhookTriggerService } from '../../services/webhook-trigger/webhook-trigger.service';
import { dialogShellConfig } from '../dialog-shell/dialog-shell.config';
import { WarningNoteComponent } from '../warning-note/warning-note.component';
import {
    WebhookTriggerDialogComponent,
    WebhookTriggerDialogData,
} from '../webhook-trigger-dialog/webhook-trigger-dialog.component';
import { WebhookTriggerOfflineTagComponent } from '../webhook-trigger-offline-tag/webhook-trigger-offline-tag.component';

/** The field's label, which the host draws (the select has none of its own) and links by `ariaLabelledby`. */
export const WEBHOOK_TRIGGER_SELECT_LABEL = 'Webhook Trigger';
/** The help text beside the field's label. */
export const WEBHOOK_TRIGGER_SELECT_HELP = 'Pick an existing webhook trigger, or create a new one.';

@Component({
    selector: 'app-webhook-trigger-select',
    templateUrl: './webhook-trigger-select.component.html',
    styleUrls: ['./webhook-trigger-select.component.scss'],
    imports: [
        FormsModule,
        NgTemplateOutlet,
        OverlayModule,
        CdkTrapFocus,
        WarningNoteComponent,
        MatTooltipModule,
        WebhookTriggerOfflineTagComponent,
    ],
    providers: [
        {
            provide: NG_VALUE_ACCESSOR,
            useExisting: forwardRef(() => WebhookTriggerSelectComponent),
            multi: true,
        },
    ],
    changeDetection: ChangeDetectionStrategy.OnPush,
})
export class WebhookTriggerSelectComponent implements ControlValueAccessor, OnInit {
    private service = inject(WebhookTriggerService);
    private dialog = inject(Dialog);
    private overlay = inject(Overlay);
    private overlayPositionBuilder = inject(OverlayPositionBuilder);
    private vcr = inject(ViewContainerRef);
    private destroyRef = inject(DestroyRef);
    private permissionsService = inject(PermissionsService);

    placeholder = input<string>('Select a trigger');
    disallowedAuthKinds = input<WebhookTriggerAuthKind[]>([]);
    /**
     * Shown for a trigger whose auth kind is disallowed here: under the field when picked (under the host's box with
     * `messagesOutside`), as a tooltip in the list.
     */
    disallowedTriggerMessage = input<string>('This trigger is not supported here.');
    /**
     * The host draws the warnings about the picked trigger (disallowed, in the recycle bin) itself, from
     * `messagesTemplate`, where they do not split a box it draws around the field. Off: they sit under the field.
     * A host that sets it must render `messagesTemplate`, or the warnings are not shown at all.
     */
    readonly messagesOutside = input<boolean>(false);
    /** Readonly mode: renders the current selection as plain text (no dropdown, no create). */
    readonly = input<boolean>(false);
    /**
     * Id of the host's label for the field: the button is named by it and by its own content (the projected content
     * and the picked trigger), e.g. "Webhook Trigger Online invoices". Null: by its content alone.
     */
    readonly ariaLabelledby = input<string | null>(null);

    /** Emits the resolved trigger model (or null when cleared). */
    triggerResolved = output<WebhookTriggerModel | null>();

    triggers = signal<WebhookTriggerModel[]>([]);
    private triggersLoaded = signal<boolean>(false);
    selectedId = signal<number | null>(null);
    /** The selected trigger when it's in the recycle bin: kept, named, and never offered in the list. */
    readonly binnedTrigger = signal<BinnedWebhookTrigger | null>(null);
    searchTerm = signal<string>('');
    open = signal<boolean>(false);
    controlDisabled = signal<boolean>(false);

    /**
     * Listing webhook triggers needs Webhooks:Read. Without it the list is never requested (a 403
     * there makes the app reload the session and closes the node panel); the field then shows the
     * current trigger by id, read-only.
     */
    private readonly canListTriggers = computed(() =>
        this.permissionsService.can(ResourceCode.Webhooks, ActionCode.Read)
    );
    /** No dropdown and no create: explicitly read-only, or the triggers cannot be listed. */
    readonly isReadonlyView = computed(() => this.readonly() || !this.canListTriggers());
    /** Whether the field can be used: opened, picked from, a trigger created. A host's hover and focus look follows it. */
    readonly isInteractive = computed(() => !this.controlDisabled() && !this.isReadonlyView());

    selectedTrigger = computed<WebhookTriggerModel | null>(() => {
        const id = this.selectedId();
        if (id == null) return null;
        return this.triggers().find((t) => t.id === id) ?? null;
    });

    isTriggerDisallowed = (t: WebhookTriggerModel): boolean => {
        const authKind = t.auth?.kind ?? t.auth_kind;
        return authKind != null && this.disallowedAuthKinds().includes(authKind);
    };

    /** A trigger in the list that is switched off, so it gets no requests: marked "Offline" beside its name. */
    protected readonly isTriggerOffline = isWebhookTriggerOffline;
    protected readonly triggerName = webhookTriggerName;
    protected readonly buttonId = inject(_IdGenerator).getId('app-webhook-trigger-select-');
    protected readonly dropdownId = inject(_IdGenerator).getId('webhook-trigger-select-dropdown-');
    protected readonly buttonLabelledBy = computed(() => {
        const labelId = this.ariaLabelledby();
        return labelId ? `${labelId} ${this.buttonId}` : null;
    });

    selectedIsDisallowed = computed<boolean>(() => {
        const t = this.selectedTrigger();
        return t != null && this.isTriggerDisallowed(t);
    });

    filteredTriggers = computed<WebhookTriggerModel[]>(() => {
        const term = this.searchTerm().trim().toLowerCase();
        const list = this.triggers();
        if (!term) return list;
        return list.filter((t) => webhookTriggerName(t).toLowerCase().includes(term));
    });

    readonly selectedIsBinned = computed(() => {
        const binned = this.binnedTrigger();
        // A restored trigger is back in the live list: that wins over an older bin answer.
        return binned != null && binned.id === this.selectedId() && this.selectedTrigger() == null;
    });

    readonly triggerText = computed(() => {
        const trigger = this.selectedTrigger();
        if (trigger) return webhookTriggerName(trigger);
        const binned = this.binnedTrigger();
        if (binned != null && this.selectedIsBinned()) return `${binned.name} (in the recycle bin)`;
        // Not listable, still being looked up, or the lookup failed: the field still holds this id.
        const id = this.selectedId();
        return id != null ? `Webhook trigger #${id}` : this.placeholder();
    });

    private onChange: (value: number | null) => void = () => {};
    private onTouched: () => void = () => {};

    @ViewChild('triggerBtn') triggerBtn!: ElementRef<HTMLButtonElement>;
    /** The warnings about the picked trigger, for a host that sets `messagesOutside`. */
    readonly messagesTemplate = viewChild<TemplateRef<unknown>>('messages');
    @ViewChild('dropdownTemplate') dropdownTemplate!: TemplateRef<unknown>;

    private overlayRef: OverlayRef | null = null;

    ngOnInit(): void {
        if (!this.canListTriggers()) return;
        this.service.changed$
            .pipe(
                startWith(undefined),
                // A newer load cancels the one in flight, so an older list landing late cannot overwrite the
                // newer one (a trigger switched twice in a row would fall back to its first state). A failed
                // load keeps the current list and the later loads.
                switchMap(() => this.service.list().pipe(catchError(() => EMPTY))),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((triggers) => {
                this.triggers.set(triggers);
                this.triggersLoaded.set(true);
                this.resolveMissingSelection();
                this.triggerResolved.emit(this.selectedTrigger());
            });
    }

    /** Moves the keyboard focus to the field's button (a disabled field takes none). */
    focus(): void {
        this.triggerBtn.nativeElement.focus();
    }

    toggle(): void {
        if (!this.isInteractive()) return;
        this.open() ? this.close() : this.openDropdown();
    }

    openDropdown(): void {
        if (this.isReadonlyView()) return;
        if (!this.overlayRef) {
            const positionStrategy = this.overlayPositionBuilder
                .flexibleConnectedTo(this.triggerBtn)
                .withPositions([
                    { originX: 'start', originY: 'bottom', overlayX: 'start', overlayY: 'top', offsetY: 4 },
                    { originX: 'start', originY: 'top', overlayX: 'start', overlayY: 'bottom', offsetY: -4 },
                ])
                .withPush(false);

            this.overlayRef = this.overlay.create({
                positionStrategy,
                scrollStrategy: this.overlay.scrollStrategies.reposition(),
                hasBackdrop: true,
                backdropClass: 'transparent-backdrop',
                width: this.triggerBtn.nativeElement.offsetWidth,
            });
            linkOverlayToModalDialog(this.overlayRef, this.triggerBtn.nativeElement);

            this.overlayRef
                .backdropClick()
                .pipe(takeUntilDestroyed(this.destroyRef))
                .subscribe(() => this.close());
            this.overlayRef
                .keydownEvents()
                .pipe(
                    filter((event) => event.key === 'Escape'),
                    takeUntilDestroyed(this.destroyRef)
                )
                .subscribe(() => this.close());
        }

        const portal = new TemplatePortal(this.dropdownTemplate, this.vcr);
        this.overlayRef.attach(portal);
        this.open.set(true);
    }

    close(): void {
        if (this.overlayRef) this.overlayRef.detach();
        this.searchTerm.set('');
        this.onTouched();
        this.open.set(false);
    }

    onSearchInput(value: string): void {
        this.searchTerm.set(value);
    }

    onSelect(trigger: WebhookTriggerModel): void {
        if (!this.isInteractive()) return;
        if (this.isTriggerDisallowed(trigger)) return;
        const id = trigger.id ?? null;
        this.selectedId.set(id);
        this.onChange(id);
        this.triggerResolved.emit(trigger);
        this.close();
    }

    onCreate(): void {
        if (!this.isInteractive()) return;
        this.close();
        this.dialog
            .open<WebhookTriggerModel | null, WebhookTriggerDialogData>(
                WebhookTriggerDialogComponent,
                dialogShellConfig({ disableClose: true, data: { trigger: null } })
            )
            .closed.pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((created) => {
                if (!created || created.id == null) return;
                // Ensure the newly created trigger is in the local list before selecting.
                this.triggers.update((list) => (list.some((t) => t.id === created.id) ? list : [...list, created]));
                this.selectedId.set(created.id);
                this.onChange(created.id);
                this.triggerResolved.emit(created);
            });
    }

    // --- ControlValueAccessor ---
    writeValue(value: number | null): void {
        if (value == null) {
            this.selectedId.set(null);
        } else {
            this.selectedId.set(value);
        }
        if (this.triggersLoaded()) this.resolveMissingSelection();
        this.triggerResolved.emit(this.selectedTrigger());
    }

    registerOnChange(fn: (value: number | null) => void): void {
        this.onChange = fn;
    }

    registerOnTouched(fn: () => void): void {
        this.onTouched = fn;
    }

    setDisabledState(isDisabled: boolean): void {
        this.controlDisabled.set(isDisabled);
    }

    /**
     * A selected id that isn't a live trigger is either in the recycle bin, where the node keeps
     * its link until a purge, so it's kept and shown as binned; or gone for good, so it's cleared.
     */
    private resolveMissingSelection(): void {
        const id = this.selectedId();
        if (id == null || this.triggers().some((trigger) => trigger.id === id)) return;
        this.service
            .listInRecycleBin()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (binned) => {
                    // A trigger picked meanwhile wins over this late answer.
                    if (this.selectedId() !== id) return;
                    const match = binned.find((trigger) => trigger.id === id) ?? null;
                    this.binnedTrigger.set(match);
                    if (match == null) {
                        this.selectedId.set(null);
                        this.onChange(null);
                    }
                },
                // A failed lookup keeps the id: unlinking the node on a network error would lose data.
                error: () => undefined,
            });
    }
}
