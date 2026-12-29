from getpass import getpass

from django.contrib.auth import get_user_model, password_validation
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Create the initial verified salon Owner account."

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True)
        parser.add_argument("--email", required=True)
        parser.add_argument("--mobile-number", required=True)

    def handle(self, *args, **options):
        User = get_user_model()
        username = options["username"].strip()
        email = options["email"].strip()
        mobile = options["mobile_number"].strip()
        if User.objects.filter(username__iexact=username).exists():
            raise CommandError("That username is already in use.")
        if User.objects.filter(email__iexact=email).exists():
            raise CommandError("That email address is already in use.")
        if User.objects.filter(mobile_number=mobile).exists():
            raise CommandError("That mobile number is already in use.")

        password = getpass("Password: ")
        confirmation = getpass("Password (again): ")
        if password != confirmation:
            raise CommandError("The passwords did not match.")
        try:
            password_validation.validate_password(password)
        except ValidationError as exc:
            raise CommandError(str(exc)) from exc

        User.objects.create_user(
            username=username,
            email=email,
            mobile_number=mobile,
            password=password,
            role=User.Role.OWNER,
            is_active=True,
            is_email_verified=True,
            is_staff=True,
        )
        self.stdout.write(self.style.SUCCESS(f"Created Owner account: {username}"))
