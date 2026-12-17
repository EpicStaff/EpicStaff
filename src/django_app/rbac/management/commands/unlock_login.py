from django.core.management.base import BaseCommand, CommandError

from rbac.throttles import LoginAccountThrottle


class Command(BaseCommand):
    help = (
        "Lift the per-account login cap for one email before its window ends. "
        "Usage: python manage.py unlock_login <email>. Anyone can fill an account's cap "
        "with wrong passwords, and a password reset does not empty it. The email does not "
        "need to belong to an account, and the cap keeps counting new attempts afterwards."
    )

    def add_arguments(self, parser):
        parser.add_argument("email", help="Email whose login cap to clear, as typed at login")

    def handle(self, *args, **options):
        try:
            email = LoginAccountThrottle.clear_for_account(options["email"])
        except ValueError:
            raise CommandError("Give a non-empty email.") from None

        self.stdout.write(self.style.SUCCESS(f"Login cap cleared for '{email}'."))
