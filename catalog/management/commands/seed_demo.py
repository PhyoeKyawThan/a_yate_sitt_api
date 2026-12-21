from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from catalog.models import Category, DietaryTag, MenuItem, ModifierGroup, ModifierOption, VariantGroup, VariantOption
from common.utils import hash_token, new_token
from operations.models import RestaurantProfile
from tables_qr.models import PhysicalTable, TableQRToken
from users.models import CustomerProfile, User


class Command(BaseCommand):
    help = "Seed local development and browser-test data. Never use in production."

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("Demo seeding is available only when DJANGO_DEBUG=True.")

        accounts = {
            "admin@ayatesit.local": ("Admin User", User.Role.ADMIN, "AdminPass123!", True),
            "cashier@ayatesit.local": ("Cashier User", User.Role.CASHIER, "CashierPass123!", True),
            "kitchen@ayatesit.local": ("Kitchen User", User.Role.KITCHEN, "KitchenPass123!", True),
            "customer@ayatesit.local": ("Delivery Customer", User.Role.CUSTOMER, "CustomerPass123!", True),
        }
        for email, (full_name, role, password, verified) in accounts.items():
            user, _ = User.objects.update_or_create(
                email=email,
                defaults={
                    "full_name": full_name,
                    "role": role,
                    "email_verified": verified,
                    "is_active": True,
                    "is_staff": role == User.Role.ADMIN,
                    "phone": "+950900000000" if role == User.Role.CUSTOMER else "",
                },
            )
            user.set_password(password)
            user.save(update_fields=("password",))

        customer = User.objects.get(email="customer@ayatesit.local")
        CustomerProfile.objects.update_or_create(
            user=customer,
            defaults={
                "approval_status": CustomerProfile.ApprovalStatus.APPROVED,
                "default_address": "123 Bahan Road, Yangon",
                "approved_at": timezone.now(),
            },
        )
        for email, verified in (("pending@ayatesit.local", True), ("unverified@ayatesit.local", False)):
            pending, _ = User.objects.update_or_create(
                email=email,
                defaults={
                    "full_name": email.split("@")[0].title(),
                    "role": User.Role.CUSTOMER,
                    "email_verified": verified,
                    "is_active": True,
                    "phone": "+950900000001",
                },
            )
            pending.set_password("CustomerPass123!")
            pending.save(update_fields=("password",))
            CustomerProfile.objects.get_or_create(user=pending)

        RestaurantProfile.objects.update_or_create(
            pk=1,
            defaults={
                "name": "A Yate Sit",
                "name_mm": "အရိပ်စစ်",
                "phone": "+950900000000",
                "address": "Yangon, Myanmar",
                "currency": "MMK",
                "receipt_prefix": "AYS",
            },
        )

        categories = {}
        for order, (name, name_mm, description, description_mm) in enumerate(
            (
                ("Rice", "ထမင်း", "Rice plates and rice sets", "ထမင်းစာနှင့် ထမင်းပုံစံများ"),
                ("Noodles", "ခေါက်ဆွဲ", "Burmese noodle favourites", "မြန်မာခေါက်ဆွဲပုံစံများ"),
                ("Curries", "ဟင်းသီးဟင်းရွက်", "Traditional curries", "ရိုးရာင်းမျဉ်းကျေးဇာတ်များ"),
                ("Snacks", "အစား", "Light snacks and sides", "အစားအသား၊ အသီးအရွက်နှင့် ဘဲဥပြား"),
                ("Drinks", "သောက်သုံးမှု", "Hot and cold drinks", "ရေနွေးကြီးနှင့် ရေအေး"),
            )
        ):
            category, _ = Category.objects.update_or_create(
                name=name,
                defaults={
                    "name_mm": name_mm,
                    "description": description,
                    "description_mm": description_mm,
                    "display_order": order,
                    "is_active": True,
                },
            )
            categories[name] = category

        spicy, _ = DietaryTag.objects.update_or_create(name="Spicy", defaults={"name_mm": "အစပ်ရည်"})
        vegetarian, _ = DietaryTag.objects.update_or_create(name="Vegetarian", defaults={"name_mm": "အသီးအရွက်"})

        item_specs = (
            ("Chicken Rice", "ကြက်သားထမင်း", "Rice", 5000, "Rice", "Flavourful chicken rice", "အရသာရှိတဲ့ ကြက်သားထမင်း", 60, [spicy]),
            ("Beef Noodles", "အမဲသားခေါက်ဆွဲ", "Noodles", 4500, "Noodles", "Wheat noodles with beef", "အမဲသားနှင့် ဂျုံခေါက်ဆွဲ", 50, []),
            ("Mohinga", "မုန့်ဟင်းခါး", "Noodles", 3500, "Noodles", "Classic fish noodle soup", "အမှောင် ငါးဟင်းခါးမုန့်ဟင်း", 45, []),
            ("Chicken Curry", "ကြက်သားချဉ်", "Curries", 3500, "Curries", "Burmese chicken curry", "မြန်မာ့ကြက်သားချဉ်", 40, []),
            ("Potato Curry", "အာလူးချဉ်", "Curries", 1800, "Curries", "Comforting potato curry", "အာလူးချဉ်ပူပူနှင့် မုန့်ညီပုံစံ", 40, [vegetarian]),
            ("Vegetable Fritters", "အာလူးကြော်", "Snacks", 1500, "Snacks", "Crispy vegetable fritters", "အရသာရှိတဲ့ အာလူးကြော်ပလာတာ", 35, [vegetarian]),
            ("Milk Tea", "ဒူးမွှေး", "Drinks", 1200, "Drinks", "Sweet milk tea", "အချိုမီးနွေးကြီး", 80, []),
            ("Lime Soda", "သံပုရာရည်", "Drinks", 1800, "Drinks", "Refreshing lime soda", "စိမ့်စိမ့်လေး သံပုရာရည်", 60, []),
        )
        for order, spec in enumerate(item_specs):
            name, name_mm, category_name, price, _, description, description_mm, stock, tags = spec
            item, _ = MenuItem.objects.update_or_create(
                name=name,
                defaults={
                    "category": categories[category_name],
                    "name_mm": name_mm,
                    "description": description,
                    "description_mm": description_mm,
                    "base_price": price,
                    "currency": "MMK",
                    "stock_quantity": stock,
                    "track_stock": True,
                    "is_available": True,
                    "is_active": True,
                    "available_channels": ["DINE_IN_QR", "PICKUP", "DELIVERY"],
                    "display_order": order,
                },
            )
            item.dietary_tags.set(tags)

        chicken = MenuItem.objects.get(name="Chicken Rice")
        portion, _ = VariantGroup.objects.get_or_create(menu_item=chicken, name="Portion", defaults={"name_mm": "အရွယ်အစား", "required": True})
        for name, delta, name_mm in (("Regular", 0, "သာမန်"), ("Large", 1500, "ကြီး")):
            VariantOption.objects.update_or_create(group=portion, name=name, defaults={"name_mm": name_mm, "price_delta": delta})
        extras, _ = ModifierGroup.objects.get_or_create(
            menu_item=chicken,
            name="Extras",
            defaults={"name_mm": "ထပ်ထည့်မှု", "required": False, "min_selections": 0, "max_selections": 2},
        )
        for name, delta, name_mm in (("Fried egg", 500, "ကြက်ဥကြော်"), ("Extra chicken", 2000, "ကြက်သားထပ်ထည့်")):
            ModifierOption.objects.update_or_create(group=extras, name=name, defaults={"name_mm": name_mm, "price_delta": delta})

        admin = User.objects.get(email="admin@ayatesit.local")
        for label in ("T01", "T02", "T03", "T04", "T05", "T06"):
            table, _ = PhysicalTable.objects.update_or_create(label=label, defaults={"capacity": 4 if label in {"T01", "T02"} else 2, "is_active": True})
            TableQRToken.objects.filter(table=table, revoked_at__isnull=True).update(revoked_at=timezone.now())
            token = new_token()
            TableQRToken.objects.create(table=table, token_hash=hash_token(token), expires_at=timezone.now() + timezone.timedelta(hours=settings.TABLE_QR_HOURS), created_by=admin)
            self.stdout.write(f"{label}: {settings.FRONTEND_BASE_URL}/qr/{token}")

        self.stdout.write(self.style.SUCCESS("Demo catalog, accounts, and table QR codes seeded."))
        for email, (_, _, password, _) in accounts.items():
            self.stdout.write(f"Login: {email} / {password}")
