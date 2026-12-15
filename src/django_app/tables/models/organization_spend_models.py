from django.db import models
from src.shared.spend import SpendSource


class OrganizationSpend(models.Model):
    """An organisation's USD spend on LLM calls on one UTC day, from one spend source.

    The live totals are counted in Redis by the spend ledger; the spend job copies each
    day's per-source totals here (a saved day never goes down), and re-seeds Redis from these rows
    after a Redis wipe. Written only by that job, never through the API.
    """

    org = models.ForeignKey(
        "rbac.Organization",
        on_delete=models.CASCADE,
        related_name="spend_days",
    )
    day = models.DateField()
    source = models.CharField(
        max_length=32, choices=[(source.value, source.value) for source in SpendSource]
    )
    spent_usd = models.DecimalField(max_digits=16, decimal_places=6)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["org", "day", "source"], name="organization_spend_unique_org_day_source"
            ),
        ]
        # The re-seed sums every organisation's days of the current periods.
        indexes = [models.Index(fields=["day"], name="organization_spend_day_idx")]

    def __str__(self) -> str:
        return f"{self.org_id}:{self.day}:{self.source}"
