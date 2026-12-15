from datetime import date, timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand

from apps.bookings.models import Booking
from apps.payments.models import OwnerSettlement, PaymentOrder, PaymentRequest
from apps.properties.models import (
    PaymentDetail,
    Property,
    PropertyContact,
    PropertyLocation,
    Review,
    Room,
    RoomImage,
)
from apps.properties.services.image_plans import get_image_plan
from apps.users.models import KYC, User


OWNER_COUNT = 5
ROOMS_PER_OWNER = 10
ROOM_PLANS = ["free", "standard", "plus", "premium"]
ROOM_TYPES = ["single", "double", "shared"]
DEMO_IMAGE_URL = "https://pub-50470afa83a14326a83c15dc8b227a3f.r2.dev/Rooista_Frontend/hompageImage.webp"


class Command(BaseCommand):
    help = "Create repeatable demo owners, properties, rooms, images, users, and bookings."

    def handle(self, *args, **options):
        owners = [self._get_owner(index) for index in range(1, OWNER_COUNT + 1)]
        renter_one = self._get_user("demo.renter.one@example.com", "Demo Renter One", "9000000001")
        renter_two = self._get_user("demo.renter.two@example.com", "Demo Renter Two", "9000000002")

        for owner_index, owner in enumerate(owners, start=1):
            property_obj = self._get_property(owner, owner_index)
            for room_index in range(1, ROOMS_PER_OWNER + 1):
                self._get_room(property_obj, owner_index, room_index)
            self.stdout.write(f"Seeded owner {owner_index}/{OWNER_COUNT}: {owner.email}")

        self._seed_reviews(renter_one, renter_two)

        first_room = Room.objects.filter(property__owner=owners[0]).order_by("id").first()
        second_room = Room.objects.filter(property__owner=owners[0]).order_by("id")[1]
        third_room = Room.objects.filter(property__owner=owners[1]).order_by("id").first()
        self._create_paid_booking(renter_one, first_room, 1)
        self._create_paid_booking(renter_two, second_room, 2)
        self._create_paid_booking(renter_two, third_room, 3)

        self.stdout.write(self.style.SUCCESS(
            "Demo marketplace ready: 5 verified owners, 5 properties, 50 rooms, 2 demo renters, and renter bookings (1 + 2)."
        ))

    @staticmethod
    def _upsert(model, lookup, defaults):
        try:
            obj = model.objects.get(**lookup)
            changed = False
            for field, value in defaults.items():
                if getattr(obj, field) != value:
                    setattr(obj, field, value)
                    changed = True
            if changed:
                obj.save(update_fields=list(defaults))
        except model.DoesNotExist:
            obj = model.objects.create(**lookup, **defaults)
        return obj

    def _get_owner(self, index):
        owner, _ = User.objects.get_or_create(
            email=f"demo.owner{index}@example.com",
            defaults={
                "name": f"Demo Owner {index}",
                "phone": f"91111111{index:02d}",
                "role": "owner",
            },
        )
        owner.name = f"Demo Owner {index}"
        owner.role = "owner"
        owner.is_active = True
        owner.set_password("DemoOwner123!")
        owner.save(update_fields=["name", "role", "is_active", "password"])
        self._upsert(KYC, {"user": owner}, {
                "role": "owner",
                "status": "verified",
                "kyc_level": "advanced",
                "id_type": "aadhaar",
                "id_number": f"99999999999{index}",
                "id_verified": True,
                "selfie_verified": True,
                "address_verified": True,
                "aadhaar_file": f"https://example.com/demo-kyc/owner-{index}-aadhaar.pdf",
                "selfie_file": f"https://example.com/demo-kyc/owner-{index}-selfie.jpg",
        })
        return owner

    def _get_user(self, email, name, phone):
        user, _ = User.objects.get_or_create(
            email=email,
            defaults={"name": name, "phone": phone, "role": "user"},
        )
        user.name = name
        user.phone = phone
        user.role = "user"
        user.is_active = True
        user.set_password("DemoUser123!")
        user.save(update_fields=["name", "phone", "role", "is_active", "password"])
        return user

    def _get_property(self, owner, owner_index):
        property_obj = self._upsert(Property, {"owner": owner, "house_number": f"DEMO-{owner_index:02d}"}, {
                "house_name": f"Demo Stay House {owner_index}",
                "house_image": DEMO_IMAGE_URL,
        })

        area_prefix = ["Srikot", "Srinagar", "Kirtinagar", "Chamba", "New Tehri"]
        area = area_prefix[(owner_index - 1) % len(area_prefix)]

        self._upsert(PropertyLocation, {"property": property_obj}, {
                "address": f"{owner_index} Demo Avenue, {area}",
                "area": area,
                "city": "Srinagar Garhwal",
                "state": "Uttarakhand",
                "pincode": "246174",
                "latitude": Decimal("30.284900"),
                "longitude": Decimal("78.981100"),
        })
        self._upsert(PropertyContact, {"property": property_obj}, {
                "phone": owner.phone,
                "alternate_phone": f"+91{9000000000 + owner_index}",
        })
        self._upsert(PaymentDetail, {"property": property_obj}, {
                "bank_name": "Demo Bank",
                "branch_name": "Central Branch",
                "account_holder": owner.name,
                "account_number": f"1234567890{owner_index}",
                "ifsc_code": "SBIN0001234",
                "upi_id": f"owner{owner_index}@upi",
        })
        return property_obj

    @staticmethod
    def _room_amenities(room_type, plan_code):
        amenities = ["WiFi", "Power Backup", "Attached Bathroom", "Study Table", "Water Supply"]

        if room_type in {"double", "shared"}:
            amenities.extend(["Air Conditioning", "Wardrobe", "Parking"])

        if room_type == "shared":
            amenities.extend(["CCTV", "Laundry"])

        if plan_code in {"plus", "premium"}:
            amenities.extend(["Housekeeping", "Furnished"])

        return amenities

    @staticmethod
    def _included_services(room_type, plan_code):
        services = ["WiFi", "Power Backup", "Water Supply", "Housekeeping"]

        if room_type == "shared":
            services.append("Common Laundry")

        if plan_code in {"standard", "plus", "premium"}:
            services.append("Maintenance Support")

        return services

    @staticmethod
    def _billable_services(room_type, plan_code):
        services = [
            {"name": "Electricity", "amount": 120, "unit": "unit"},
            {"name": "Water", "amount": 80, "unit": "month"},
            {"name": "Housekeeping", "amount": 150, "unit": "month"},
        ]

        if room_type in {"double", "shared"}:
            services.append({"name": "Parking", "amount": 250, "unit": "month"})

        if plan_code in {"plus", "premium"}:
            services.append({"name": "Internet Booster", "amount": 99, "unit": "month"})

        return services

    @staticmethod
    def _why_love(room_type, plan_code):
        highlights = [
            "Clean, well-lit room with reliable internet for work and study.",
            "Owner responds quickly and helps with move-in coordination.",
            "Safe neighborhood with regular maintenance and backup power.",
        ]

        if room_type == "double":
            highlights.append("Perfect for couples or two working professionals sharing a comfortable setup.")

        if plan_code in {"plus", "premium"}:
            highlights.append("Premium finishes and upgraded furnishing make daily living more comfortable.")

        return highlights

    @staticmethod
    def _rules(room_type):
        return {
            "Visitors": "Visitors allowed before 9 PM with prior notice.",
            "Quiet hours": "Please keep noise low between 10 PM and 7 AM.",
            "Cleaning": "Keep the room tidy and report maintenance issues promptly.",
            "Guest policy": "Only registered guests may stay overnight." if room_type == "shared" else "Overnight guests must be pre-approved by the owner.",
        }

    @staticmethod
    def _gender_preference(room_index):
        options = ["anyone", "female", "male", "anyone"]
        return options[(room_index - 1) % len(options)]

    def _get_room(self, property_obj, owner_index, room_index):
        plan_code = ROOM_PLANS[(room_index - 1) % len(ROOM_PLANS)]
        room_type = ROOM_TYPES[(room_index - 1) % len(ROOM_TYPES)]
        capacity = 2 if room_index % 3 == 0 else 1
        if plan_code == "premium":
            capacity = 3
        room = self._upsert(
            Room,
            {"property": property_obj, "room_number": f"DEMO-{room_index:02d}"},
            {
                "room_number": f"DEMO-{room_index:02d}",
                "room_type": room_type,
                "capacity": capacity,
                "monthly_rent": Decimal(12000 + room_index * 500),
                "deposit": Decimal(12000),
                "maintenance_fee": Decimal(500),
                "image_plan": plan_code,
                "amenities": self._room_amenities(room_type, plan_code),
                "included_services": self._included_services(room_type, plan_code),
                "billable_services": self._billable_services(room_type, plan_code),
                "why_love": self._why_love(room_type, plan_code),
                "rules": self._rules(room_type),
                "gender_preference": self._gender_preference(room_index),
                "status": "available",
                "current_tenants": 0,
            },
        )
        max_images = get_image_plan(plan_code)["max_images"]
        existing_images = list(RoomImage.objects.filter(room=room).order_by("order"))
        if len(existing_images) == max_images and all(image.image.startswith("https://images.unsplash.com/") for image in existing_images):
            return room
        RoomImage.objects.filter(room=room).delete()
        RoomImage.objects.bulk_create([
            RoomImage(
                room=room,
                image=DEMO_IMAGE_URL,
                order=image_index,
            )
            for image_index in range(1, max_images + 1)
        ])
        return room

    def _seed_reviews(self, renter_one, renter_two):
        rooms = Room.objects.select_related("property__owner").order_by("id")
        review_templates = [
            (renter_one, 5, "Lovely stay and super responsive owner", "The room was spotless, exactly as shown in the images, and the owner helped with the check-in smoothly."),
            (renter_two, 4, "Great value for the location", "Location is convenient, amenities are reliable, and the room feels safe and well maintained."),
            (renter_one, 5, "Clean, secure, and easy to book", "I loved the power backup and housekeeping support. It felt like a premium stay at a reasonable price."),
            (renter_two, 4, "Comfortable and practical", "The room had everything I needed for daily living, including good wifi and a quick response from the owner."),
        ]

        for room_index, room in enumerate(rooms, start=1):
            if room_index % 4 != 0:
                continue

            reviewer, rating, title, comment = review_templates[(room_index // 4) % len(review_templates)]
            self._upsert(
                Review,
                {"room": room, "reviewer": reviewer},
                {
                    "rating": rating,
                    "title": title,
                    "comment": comment,
                },
            )

    def _create_paid_booking(self, user, room, seed_number):
        if not room:
            return
        start_date = date.today() + timedelta(days=seed_number)
        end_date = start_date + timedelta(days=30)
        booking = self._upsert(Booking, {"user": user, "room": room, "start_date": start_date}, {
                "end_date": end_date,
                "total_amount": room.monthly_rent + room.deposit + get_image_plan(room.image_plan)["monthly_fixed"],
                "status": "confirmed",
        })
        request = self._upsert(PaymentRequest, {"booking": booking}, {
                "user": user,
                "room": room,
                "amount": booking.total_amount,
                "commission_amount": get_image_plan(room.image_plan)["monthly_fixed"],
                "status": "paid",
                "note": "Seeded demo booking",
        })
        payment_order = self._upsert(PaymentOrder, {"booking": booking}, {
                "user": user,
                "payment_request": request,
                "provider_order_id": f"demo_order_{booking.id}",
                "amount": booking.total_amount,
                "status": "paid",
                "provider_payload": {"demo": True},
        })
        self._upsert(OwnerSettlement, {"payment_order": payment_order}, {
                "owner": room.property.owner,
                "gross_amount": payment_order.amount,
                "commission_amount": request.commission_amount,
                "owner_amount": payment_order.amount - request.commission_amount,
                "status": "ready",
                "provider_payload": {"demo": True},
        })
