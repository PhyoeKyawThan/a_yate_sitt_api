from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from catalog.management.commands.seed_demo import seed_catalog
from catalog.models import Category
from operations.models import RestaurantProfile
from tables_qr.models import PhysicalTable
from users.models import CustomerProfile, User


class Command(BaseCommand):
    help = "Initialize the private demo schema once, with no development passwords or real data."

    def handle(self, *args, **options):
        if not settings.CLIENT_DEMO or settings.DEBUG or connection.vendor != "postgresql":
            raise CommandError("Use the isolated PostgreSQL demo settings.")
        with connection.cursor() as cursor:
            # Session pooling is required for the startup lock and restricted search path.
            cursor.execute("SELECT pg_advisory_lock(187415961)")
            try:
                cursor.execute("SELECT current_schema(), current_user")
                if cursor.fetchone() != ("ays_demo", "ays_demo"):
                    raise CommandError("Use a dedicated ays_demo role and schema.")
                call_command("migrate", interactive=False, verbosity=0)
                self.provision()
            finally:
                cursor.execute("SELECT pg_advisory_unlock(187415961)")
        self.stdout.write("Client demo ready.")

    @transaction.atomic
    def provision(self):
        if not User.objects.exists():
            if Category.objects.exists() or RestaurantProfile.objects.exists() or PhysicalTable.objects.exists():
                raise CommandError("Refusing to seed a partially populated demo.")
            seed_catalog()
            RestaurantProfile.objects.create(name="A Yate Sit · Demo", address="UCSY", receipt_prefix="DEMO")
            for number in range(1, 7):
                PhysicalTable.objects.create(label=f"T{number:02d}", capacity=4)
            for role, password in settings.DEMO_PASSWORDS.items():
                customer = role == User.Role.CUSTOMER
                user = User.objects.create_user(
                    email=f"{role.lower()}@demo.example", password=password, role=role,
                    full_name=f"Demo {role.title()}", email_verified=True, is_staff=role == User.Role.ADMIN,
                    phone="+950900000000" if customer else "",
                )
                if customer:
                    CustomerProfile.objects.create(
                        user=user, approval_status=CustomerProfile.ApprovalStatus.APPROVED,
                        default_address="Sample address, UCSY", approved_at=timezone.now(),
                    )
            return
        for role, password in settings.DEMO_PASSWORDS.items():
            account = User.objects.filter(email=f"{role.lower()}@demo.example", role=role).first()
            if not account:
                raise CommandError("Expected demo accounts missing. Refusing to overwrite existing data.")
            if not account.check_password(password):
                account.set_password(password)
                account.save(update_fields=["password"])
