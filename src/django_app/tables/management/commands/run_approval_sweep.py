from django.core.management.base import BaseCommand
from tables.services.approvals.requests_due_consumer import ApprovalRequestsDueConsumer


class Command(BaseCommand):
    help = "Act on the Human approval requests manager finds due, read from a Redis stream"

    def handle(self, *args, **kwargs):
        ApprovalRequestsDueConsumer.from_settings().run()
