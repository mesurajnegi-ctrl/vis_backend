from datetime import timedelta

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.bookings.models import Booking
from apps.properties.models import Property, PropertyLocation, Room
from apps.users.models import KYC, User


class RoomDiscoveryAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            name="Renter",
            email="renter@example.com",
            phone="9000000001",
            password="password",
        )
        owner = User.objects.create_user(
            name="Owner",
            email="owner@example.com",
            phone="9000000002",
            password="password",
        )
        KYC.objects.create(user=owner, status="verified")
        property_obj = Property.objects.create(owner=owner, house_name="Test House", house_number="1")
        self.room = Room.objects.create(
            property=property_obj,
			room_number="ROOM-1",
            room_type="single",
            capacity=1,
            monthly_rent=10000,
            deposit=10000,
        )

        start = timezone.localdate()
        Booking.objects.create(
            user=self.user,
            room=self.room,
            start_date=start,
            end_date=start + timedelta(days=30),
            requested_move_in_at=timezone.now() + timedelta(days=3),
        )
        self.client.force_authenticate(self.user)

    def test_scheduled_rooms_are_visible_to_authenticated_users(self):
        response = self.client.get("/api/rooms/upcoming/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertTrue(response.data["results"][0]["is_scheduled"])
        self.assertFalse(response.data["results"][0]["is_available"])

    def test_public_room_search_excludes_scheduled_rooms(self):
        response = self.client.get("/api/rooms/?search=Test%20House&min_price=9000&max_price=11000")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 0)

        response = self.client.get("/api/rooms/?min_price=11000")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 0)

    def test_upcoming_room_move_in_date_filter(self):
        scheduled_date = (timezone.localdate() + timedelta(days=3)).isoformat()

        response = self.client.get(f"/api/rooms/upcoming/?move_in_from={scheduled_date}&move_in_to={scheduled_date}")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertTrue(response.data["results"][0]["is_scheduled"])

    def test_cancelled_booking_releases_room_for_rendering(self):
        booking = self.room.bookings.first()
        booking.status = "confirmed"
        booking.save(update_fields=["status"])

        cancel_response = self.client.post(f"/api/bookings/{booking.id}/cancel/")
        self.assertEqual(cancel_response.status_code, 200)

        room_response = self.client.get(f"/api/rooms/{self.room.id}/")
        self.assertEqual(room_response.status_code, 200)
        self.assertTrue(room_response.data["is_available"])

from datetime import date, timedelta

from django.urls import reverse
from rest_framework.test import APITestCase

from apps.bookings.models import Booking
from apps.properties.models import Property, Room
from apps.users.models import KYC, User


class PublicRoomApiTests(APITestCase):
	def setUp(self):
		self.owner = User.objects.create_user(
			name="Verified Owner",
			email="owner@example.com",
			phone="9876543210",
			password="strong-password",
		)
		KYC.objects.create(user=self.owner, status="verified")
		self.property = Property.objects.create(
			owner=self.owner,
			house_name="Central House",
			house_number="12A",
		)
		self.room = Room.objects.create(
			property=self.property,
			room_number="ROOM-2",
			room_type="single",
			capacity=1,
			monthly_rent="14000.00",
			deposit="14000.00",
		)

	def test_room_detail_returns_room_without_property_room_list(self):
		response = self.client.get(reverse("room-detail", kwargs={"room_id": self.room.id}))

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.data["id"], self.room.id)
		self.assertEqual(response.data["property_name"], "Central House")
		self.assertEqual(response.data["house_number"], "12A")

	def test_anonymous_room_list_and_detail_return_saved_property_coordinates(self):
		PropertyLocation.objects.create(
			property=self.property,
			address="Campus Road",
			area="Srikot",
			city="Srinagar Garhwal",
			state="Uttarakhand",
			pincode="246174",
			latitude="30.284900",
			longitude="78.981100",
		)

		list_response = self.client.get(reverse("room-list"))
		detail_response = self.client.get(reverse("room-detail", kwargs={"room_id": self.room.id}))

		self.assertEqual(list_response.status_code, 200)
		self.assertEqual(detail_response.status_code, 200)
		expected_location = {
			"latitude": "30.284900",
			"longitude": "78.981100",
		}
		self.assertEqual(
			{key: list_response.data["results"][0]["location"][key] for key in expected_location},
			expected_location,
		)
		self.assertEqual(
			{key: detail_response.data["location"][key] for key in expected_location},
			expected_location,
		)

	def test_unverified_owner_room_remains_public_for_rendering(self):
		self.owner.owner_kyc.status = "pending"
		self.owner.owner_kyc.save(update_fields=["status"])

		response = self.client.get(reverse("room-detail", kwargs={"room_id": self.room.id}))

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.data["id"], self.room.id)

	def test_room_list_uses_requested_page_size(self):
		for index in range(13):
			Room.objects.create(
				property=self.property,
				room_number=f"ROOM-{index + 3}",
				room_type="single",
				capacity=1,
				monthly_rent=f"{14000 + index}.00",
				deposit="14000.00",
			)

		response = self.client.get(reverse("room-list") + "?page_size=12")

		self.assertEqual(response.status_code, 200)
		self.assertEqual(len(response.data["results"]), 12)

	def test_room_list_defaults_to_numeric_room_number_order(self):
		Room.objects.create(
			property=self.property,
			room_number="ROOM-10",
			room_type="single",
			capacity=1,
			monthly_rent="14000.00",
			deposit="14000.00",
		)
		Room.objects.create(
			property=self.property,
			room_number="ROOM-2",
			room_type="single",
			capacity=1,
			monthly_rent="14000.00",
			deposit="14000.00",
		)

		response = self.client.get(reverse("room-list"))

		self.assertEqual(response.status_code, 200)
		self.assertEqual(
			[room["room_number"] for room in response.data["results"]],
			["ROOM-2", "ROOM-2", "ROOM-10"],
		)

	def test_room_list_returns_trimmed_public_payload(self):
		response = self.client.get(reverse("room-list") + "?page_size=12")

		self.assertEqual(response.status_code, 200)
		self.assertIn("property_name", response.data["results"][0])
		self.assertIn("location", response.data["results"][0])
		self.assertIn("images", response.data["results"][0])
		self.assertIn("average_rating", response.data["results"][0])
		self.assertNotIn("reviews", response.data["results"][0])
		self.assertNotIn("billable_services", response.data["results"][0])
		self.assertNotIn("rules", response.data["results"][0])
		self.assertNotIn("contact", response.data["results"][0])

	def test_full_rooms_are_not_rendered_or_openable_for_booking(self):
		Booking.objects.create(
			user=self.owner,
			room=self.room,
			start_date=date.today() + timedelta(days=1),
			end_date=date.today() + timedelta(days=5),
			status="confirmed",
		)
		self.room.status = "full"
		self.room.current_tenants = 1
		self.room.save(update_fields=["status", "current_tenants"])

		response = self.client.get(reverse("room-list") + "?page_size=12")

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.data["count"], 0)

		detail_response = self.client.get(reverse("room-detail", kwargs={"room_id": self.room.id}))
		self.assertEqual(detail_response.status_code, 404)

	def test_room_list_does_not_render_unavailable_rooms(self):
		response = self.client.get(reverse("room-list") + "?availability=unavailable")

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.data["count"], 0)


class OwnerOnboardingRoomTests(APITestCase):
	def setUp(self):
		self.owner = User.objects.create_user(
			name="Onboarding Owner",
			email="onboarding@example.com",
			phone="9123456789",
			password="strong-password",
		)
		self.kyc = KYC.objects.create(user=self.owner, status="verified")
		self.property = Property.objects.create(
			owner=self.owner,
			house_name="Onboarding House",
			house_number="22B",
		)
		self.client.force_authenticate(user=self.owner)

	@override_settings(
		CLOUDFLARE_R2_PUBLIC_URL="https://cdn.example.com",
		CLOUDFLARE_R2_ROOM_PUBLIC_URL="https://cdn.example.com",
	)
	def test_verified_owner_can_create_room_with_location_and_amenities(self):
		self.owner.role = "owner"
		self.owner.save(update_fields=["role"])

		response = self.client.post(
			f"/api/properties/{self.property.id}/add-room/",
			{
				"room_number": "ROOM-ONBOARDING",
				"room_type": "single",
				"capacity": 1,
				"monthly_rent": "16000.00",
				"deposit": "16000.00",
				"amenities": ["WiFi", "Attached Bathroom", "Study Table"],
				"images": ["https://cdn.example.com/onboarding-room.jpg"],
				"location": {
					"address": "12 Market Road",
					"area": "Koramangala",
					"city": "Srinagar Garhwal",
					"state": "Uttarakhand",
					"pincode": "246174",
				},
			},
			format="json",
		)

		self.assertEqual(response.status_code, 201, response.data)
		room = Room.objects.get(property=self.property)
		self.assertEqual(room.amenities, ["WiFi", "Attached Bathroom", "Study Table"])
		self.property.refresh_from_db()
		self.assertEqual(self.property.location.city, "Srinagar Garhwal")

	def test_pending_owner_cannot_create_room(self):
		self.kyc.status = "pending"
		self.kyc.save(update_fields=["status"])

		response = self.client.post(
			f"/api/properties/{self.property.id}/add-room/",
			{
				"room_type": "single",
				"capacity": 1,
				"deposit": "10000.00",
			},
			format="json",
		)

		self.assertEqual(response.status_code, 403)
