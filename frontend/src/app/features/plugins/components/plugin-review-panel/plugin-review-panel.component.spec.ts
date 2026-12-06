import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { of } from 'rxjs';

import { PackageReview, PluginApproveRequest } from '../../models/plugin-admin.model';
import {
    buildAccessGrowth,
    buildPackageReview,
    buildSettingNeeded,
    buildUpgradePackageReview,
    buildUpgradeReview,
} from '../../testing/plugin-fixtures';
import { PluginReviewPanelComponent } from './plugin-review-panel.component';

describe('PluginReviewPanelComponent', () => {
    let fixture: ComponentFixture<PluginReviewPanelComponent>;
    let element: HTMLElement;
    let approvals: PluginApproveRequest[];
    let rejections: number;
    const confirmation = { confirm: vi.fn(() => of<boolean | 'close'>(true)) };

    function render(review: PackageReview): void {
        fixture.componentRef.setInput('review', review);
        fixture.detectChanges();
    }

    function approveButton(): HTMLButtonElement {
        return element.querySelector<HTMLButtonElement>('.review__approve button')!;
    }

    function tick(selector: string): void {
        element.querySelector<HTMLInputElement>(`${selector} input[type="checkbox"]`)!.click();
        fixture.detectChanges();
    }

    beforeEach(() => {
        vi.clearAllMocks();
        // The buttons collapse to their icon on overflow, measured with a ResizeObserver; jsdom has none.
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        );
        TestBed.configureTestingModule({
            imports: [PluginReviewPanelComponent],
            providers: [{ provide: ConfirmationDialogService, useValue: confirmation }],
        });
        fixture = TestBed.createComponent(PluginReviewPanelComponent);
        element = fixture.nativeElement as HTMLElement;
        approvals = [];
        rejections = 0;
        fixture.componentInstance.approveRequested.subscribe((request) => approvals.push(request));
        fixture.componentInstance.rejectRequested.subscribe(() => rejections++);
    });

    afterEach(() => vi.unstubAllGlobals());

    it('approves an untrusted package only once it is acknowledged, and forgets that for another package', () => {
        render(buildPackageReview({ trust: 'untrusted', signature: 'absent', signer: null }));

        approveButton().click();
        expect(approvals).toEqual([]);

        tick('.review__acknowledge');
        approveButton().click();
        expect(approvals).toEqual([{ untrusted_acknowledged: true }]);

        render(buildPackageReview({ id: 12, trust: 'untrusted', signature: 'unknown_key' }));
        expect(approveButton().disabled).toBe(true);
    });

    it('upgrades an untrusted version with new access only with both boxes, and sends the reviewed baseline', () => {
        render(buildUpgradePackageReview({ trust: 'untrusted', signature: 'absent', signer: null }));

        tick('.upgrade__acknowledge');
        expect(approveButton().disabled).toBe(true);
        tick('.review__acknowledge');
        approveButton().click();

        expect(approvals).toEqual([
            { untrusted_acknowledged: true, access_growth_acknowledged: true, reviewed_against_package_id: 10 },
        ]);
    });

    it('upgrades only once every needed setting has a valid value, and sends them as typed', async () => {
        render(
            buildUpgradePackageReview({
                access_growth: null,
                upgrade: buildUpgradeReview({
                    settings: {
                        added: ['api_key', 'refresh_minutes'],
                        removed: [],
                        needed: [
                            buildSettingNeeded({ key: 'api_key', type: 'secret', label: 'API key', values: null }),
                            buildSettingNeeded({
                                key: 'refresh_minutes',
                                type: 'integer',
                                label: 'Refresh every',
                                reason: 'invalid',
                                values: null,
                            }),
                        ],
                    },
                }),
            })
        );
        const type = async (key: string, text: string): Promise<void> => {
            const input = element.querySelector<HTMLInputElement>(`[data-setting-key="${key}"] input`)!;
            input.value = text;
            input.dispatchEvent(new Event('input'));
            fixture.detectChanges();
            await fixture.whenStable();
        };
        expect(approveButton().disabled).toBe(true);

        await type('api_key', ' s3cret ');
        await type('refresh_minutes', '1.5');
        expect(approveButton().disabled).toBe(true);

        await type('refresh_minutes', '15');
        approveButton().click();

        expect(approvals).toEqual([
            { reviewed_against_package_id: 10, settings: { api_key: ' s3cret ', refresh_minutes: 15 } },
        ]);
    });

    it('approves a trusted package with no acknowledgement to tick, and sends none', () => {
        render(buildPackageReview());

        expect(element.querySelector('.review__acknowledge input[type="checkbox"]')).toBeNull();
        approveButton().click();

        expect(approvals).toEqual([{}]);
    });

    it('asks for no acknowledgement when the new version needs none, and still sends the reviewed baseline', () => {
        render(
            buildUpgradePackageReview({
                access_growth: buildAccessGrowth({ requires_acknowledgement: false, outbound_hosts: [] }),
            })
        );

        expect(element.querySelector('.upgrade__acknowledge input[type="checkbox"]')).toBeNull();
        approveButton().click();

        expect(approvals).toEqual([{ reviewed_against_package_id: 10 }]);
    });

    it.each<[string, PackageReview]>([
        ['an approved package', buildPackageReview({ review_state: 'approved', approved_at: '2026-10-20T11:00:00Z' })],
        ['an approved upgrade', buildUpgradePackageReview({ review_state: 'approved' })],
    ])('offers no actions and no box to tick for %s', (_case, review) => {
        render(review);

        expect(element.querySelector('.review__actions')).toBeNull();
        expect(element.querySelector('input[type="checkbox"]')).toBeNull();
    });

    it('rejects only when confirmed', () => {
        render(buildPackageReview());
        const rejectButton = Array.from(element.querySelectorAll<HTMLButtonElement>('button')).find(
            (button) => button.textContent?.trim() === 'Reject'
        )!;

        confirmation.confirm.mockReturnValueOnce(of(false));
        rejectButton.click();
        expect(rejections).toBe(0);

        rejectButton.click();
        expect(rejections).toBe(1);
    });

    it('shows no icon whose source is not an image data URL', () => {
        render(buildPackageReview({ icon_data_url: 'https://evil.example/track.svg' }));

        expect(element.querySelector('img')).toBeNull();
    });
});
