from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.contrib.auth import get_user_model
from apps.users.models import KYC
from apps.properties.models import Property
User = get_user_model()

class Command(BaseCommand):
    help = "Create or update the Neon test admin and owner accounts and verify property owners"

    def _get_or_create_user(self, *, name, email, phone, password, role, is_staff=False, is_superuser=False):
        user, created = User.objects.get_or_create(
            email=email,
            defaults={"name": name, "phone": phone, "role": role},
        )
        user.name = name
        user.phone = phone
        user.role = role
        user.is_active = True
        user.is_staff = is_staff
        user.is_superuser = is_superuser
        user.set_password(password)
        user.save()
        action = "Created" if created else "Updated"
        self.stdout.write(self.style.SUCCESS(f"{action} {role}: {email}"))
        return user

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("This test-account setup command is disabled outside development.")

        self.stdout.write(self.style.SUCCESS('=' * 70))
        self.stdout.write(self.style.SUCCESS('SETTING UP VERIFIED OWNERS FOR TESTING'))
        self.stdout.write(self.style.SUCCESS('=' * 70))

        self._get_or_create_user(
            name="Rooista Admin",
            email="admin@rooista.local",
            phone="9000000001",
            password="AdminPass123!",
            role="admin",
            is_staff=True,
            is_superuser=True,
        )
        owner = self._get_or_create_user(
            name="Rooista Owner",
            email="owner@rooista.local",
            phone="9000000002",
            password="OwnerPass123!",
            role="owner",
        )
        KYC.objects.update_or_create(
            user=owner,
            defaults={"status": "verified"},
        )

        properties = Property.objects.all()

        if not properties.exists():
            self.stdout.write(self.style.ERROR('\n✗ No properties found in database.'))
            return

        self.stdout.write(f'\nFound {properties.count()} properties\n')

        # Create verified KYC for every existing property owner using current fields.
        verified_count = 0
        for prop in properties:
            owner = prop.owner
            
            # Check if KYC already exists
            if hasattr(owner, 'owner_kyc'):
                kyc = owner.owner_kyc
                if kyc.status == 'verified':
                    self.stdout.write(f'  ✓ {owner.name} - KYC already verified')
                    verified_count += 1
                    continue
                else:
                    kyc.status = 'verified'
                    kyc.save()
                    self.stdout.write(self.style.SUCCESS(f'  ✓ {owner.name} - KYC updated to verified'))
                    verified_count += 1
            else:
                kyc = KYC.objects.create(
                    user=owner,
                    status='verified',
                )
                self.stdout.write(self.style.SUCCESS(f'  ✓ {owner.name} - New KYC created and verified'))
                verified_count += 1

        self.stdout.write('\n' + self.style.SUCCESS('=' * 70))
        self.stdout.write(self.style.SUCCESS(f'✓ SETUP COMPLETE: {verified_count} owners verified'))
        self.stdout.write(self.style.SUCCESS('=' * 70))
        self.stdout.write('\nYou can now access:')
        for prop in Property.objects.all()[:3]:
            rooms = prop.rooms.all()
            if rooms.exists():
                first_room = rooms.first()
                frontend_url = settings.FRONTEND_URL.rstrip("/")
                self.stdout.write(f'  → {frontend_url}/house-render/{prop.id}/room/{first_room.id}')
