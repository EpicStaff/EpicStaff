import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { Observable, of, throwError } from 'rxjs';
import type { Mock } from 'vitest';

import { ToastService } from '../../../../services/notifications';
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
    const dialogRef = { close: vi.fn() };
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
});
