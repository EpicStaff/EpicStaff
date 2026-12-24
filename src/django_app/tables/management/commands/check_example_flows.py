from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from tables.services.example_flows.catalog import ExampleCatalogError, load_example_catalog


class Command(BaseCommand):
    help = (
        "Validate the example flows in EXAMPLE_FLOWS_DIR. Reads only the folder, never the "
        "database; an invalid catalog exits 1 with '<slug>: <reason>'."
    )

    def handle(self, *args, **options):
        try:
            catalog = load_example_catalog(Path(settings.EXAMPLE_FLOWS_DIR))
        except ExampleCatalogError as error:
            raise CommandError(str(error)) from error
        self.stdout.write(
            self.style.SUCCESS(f"Example flows are valid: {len(catalog.examples)} example(s).")
        )
