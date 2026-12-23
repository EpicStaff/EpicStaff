import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { Observable, of, Subject, throwError } from 'rxjs';
import type { Mock } from 'vitest';

import { ToastService } from '../../../../services/notifications';
import {
    clickBackdrop,
    closeResults,
    createFakeDialogRef,
    pressEscape,
} from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { PackageReview, PluginApproveRequest, PluginDetail } from '../../models/plugin-admin.model';
import { PluginsAdminStorageService } from '../../services/plugins-admin-storage.service';
import { buildPluginDetail, buildPluginUpgrade, buildUpgradePackageReview } from '../../testing/plugin-fixtures';
import { PLUGIN_ERROR_MESSAGES } from '../../utils/plugin-error-message.util';
import { PluginReviewDialogComponent, PluginReviewDialogData } from './plugin-review-dialog.component';

describe('PluginReviewDialogComponent', () => {
    let fixture: ComponentFixture<PluginReviewDialogComponent>;
    let element: HTMLElement;
    let storage: {
        getPackageReview: Mock<(packageId: number) => Observable<PackageReview>>;
        approvePackage: Mock<(packageId: number, request: PluginApproveRequest) => Observable<PluginDetail>>;
        rejectPackage: Mock<(packageId: number) => Observable<void>>;
    };
    let dialogRef = createFakeDialogRef();
    const toast = { success: vi.fn(), error: vi.fn() };

    function open(data: PluginReviewDialogData): void {
        TestBed.configureTestingModule({
            imports: [PluginReviewDialogComponent],
            providers: [
                { provide: DIALOG_DATA, useValue: data },
                { provide: DialogRef, useValue: dialogRef },
                { provide: PluginsAdminStorageService, useValue: storage },
                { provide: ToastService, useValue: toast },
                { provide: ConfirmationDialogService, useValue: { confirm: () => of(true) } },
            ],
        });
        fixture = TestBed.createComponent(PluginReviewDialogComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
    }

    function approveButton(): HTMLButtonElement {
        return element.querySelector<HTMLButtonElement>('.review__approve button')!;
    }

    function approveNewVersion(): void {
        element.querySelector<HTMLInputElement>('.upgrade__acknowledge input[type="checkbox"]')!.click();
        fixture.detectChanges();
        approveButton().click();
        fixture.detectChanges();
    }

    beforeEach(() => {
        vi.clearAllMocks();
        dialogRef = createFakeDialogRef();
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        );
        storage = {
            getPackageReview: vi.fn(() => of(buildUpgradePackageReview())),
            approvePackage: vi.fn(() => of(buildPluginDetail({ open_upgrade: buildPluginUpgrade() }))),
            rejectPackage: vi.fn(() => of(undefined)),
        };
    });

    afterEach(() => vi.unstubAllGlobals());

    it('approves the package it was opened for with the body the review asks for, and closes as approved', () => {
        open({ packageId: 12 });

        approveNewVersion();

        expect(storage.approvePackage).toHaveBeenCalledWith(12, {
            access_growth_acknowledged: true,
            reviewed_against_package_id: 10,
        });
        expect(dialogRef.close).toHaveBeenCalledWith({ kind: 'approved', plugin: expect.any(Object) });
    });

    // A stray click must not drop the review; Esc may, but not while a decision is being sent.
    it('closes on Esc when idle and never on a backdrop click', () => {
        open({ packageId: 12 });

        clickBackdrop(dialogRef);
        expect(dialogRef.close).not.toHaveBeenCalled();

        pressEscape(dialogRef);
        expect(closeResults(dialogRef.close)).toEqual([undefined]);
    });

    it('does not close from the close button, Esc or the backdrop while the approval is sent', () => {
        storage.approvePackage.mockReturnValue(new Subject<PluginDetail>());
        open({ packageId: 12 });
        approveNewVersion();

        element.querySelector<HTMLButtonElement>('[data-test="dialog-shell-close-button"] button')!.click();
        pressEscape(dialogRef);
        clickBackdrop(dialogRef);

        expect(dialogRef.close).not.toHaveBeenCalled();
    });

    it('loads the review again when it is outdated, keeps the dialog open and asks for the boxes anew', () => {
        storage.approvePackage.mockReturnValue(
            throwError(
                () =>
                    new HttpErrorResponse({
                        status: 409,
                        error: {
                            type: 'client_error',
                            errors: [
                                { code: 'review_outdated', detail: 'Review outdated.', attr: null, context: null },
                            ],
                        },
                    })
            )
        );
        open({ packageId: 12 });
        expect(storage.getPackageReview).toHaveBeenCalledTimes(1);

        approveNewVersion();

        expect(storage.getPackageReview).toHaveBeenCalledTimes(2);
        expect(dialogRef.close).not.toHaveBeenCalled();
        expect(element.querySelector('[role="alert"]')?.textContent).toContain(PLUGIN_ERROR_MESSAGES.review_outdated);
        expect(approveButton().disabled).toBe(true);
    });

    it('keeps the dialog open on any other refusal, without loading the review again', () => {
        storage.approvePackage.mockReturnValue(
            throwError(
                () =>
                    new HttpErrorResponse({
                        status: 400,
                        error: {
                            type: 'client_error',
                            errors: [
                                {
                                    code: 'invalid_plugin_settings',
                                    detail: 'Choose metric or imperial.',
                                    attr: 'settings.units',
                                    context: null,
                                },
                            ],
                        },
                    })
            )
        );
        open({ packageId: 12 });

        approveNewVersion();

        expect(storage.getPackageReview).toHaveBeenCalledTimes(1);
        expect(dialogRef.close).not.toHaveBeenCalled();
    });

    describe('a beta version', () => {
        function betaNotice(): string | null {
            return element.querySelector('.dialog__beta')?.textContent?.replace(/\s+/g, ' ').trim() ?? null;
        }

        it('says it is a beta version when the market listed it as one', () => {
            open({ review: buildUpgradePackageReview({ version: '0.7.0-beta.1', market_channel: 'beta' }) });

            expect(betaNotice()).toBe(
                'This is a beta version: a pre-release the market offers for testing, which may change before its ' +
                    'stable release.'
            );
        });

        it.each([
            ['a stable version from a market', 'stable' as const],
            ['an upload', null],
        ])('says nothing of beta for %s', (_case, channel) => {
            open({ review: buildUpgradePackageReview({ market_channel: channel }) });

            expect(betaNotice()).toBeNull();
        });

        it('says it of a beta version waiting for review, whose review it loads', () => {
            storage.getPackageReview.mockReturnValue(of(buildUpgradePackageReview({ market_channel: 'beta' })));
            open({ packageId: 12 });

            expect(betaNotice()).not.toBeNull();
        });
    });
});
