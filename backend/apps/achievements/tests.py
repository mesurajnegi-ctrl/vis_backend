from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO
import json
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models import Sum
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from openpyxl import load_workbook
from rest_framework.test import APIClient

from apps.bookings.models import Booking
from apps.payments.models import PaymentOrder
from apps.payments.views._shared import reconcile_payment_order
from apps.properties.models import Property, Room
from apps.users.models import AdminAuditLog, KYC

from apps.achievements.models import (
    AchievementPoint,
    BookingReward,
    LeaderboardControl,
    PoliceVerification,
    PoliceVerificationOwnerProfile,
)
from apps.achievements.services import (
    award_booking_cancellation,
    calculate_booking_cashback,
    complete_police_verification,
    _has_age_details,
    police_verification_missing_fields,
    recalculate_achievement_points,
)


class PoliceVerificationAgeDetailsTests(SimpleTestCase):
    def test_age_modes_require_complete_valid_values(self):
        today = timezone.localdate()
        self.assertTrue(_has_age_details({
            "age_entry_mode": "date_of_birth",
            "date_of_birth": date(today.year - 20, 1, 1).isoformat(),
        }))
        self.assertFalse(_has_age_details({
            "age_entry_mode": "date_of_birth",
            "date_of_birth": (today + timedelta(days=1)).isoformat(),
        }))
        self.assertFalse(_has_age_details({
            "age_entry_mode": "date_of_birth",
            "date_of_birth": date(today.year - 150, 1, 1).isoformat(),
        }))
        self.assertTrue(_has_age_details({
            "age_entry_mode": "year_of_birth",
            "year_of_birth": str(today.year - 149),
        }))
        self.assertFalse(_has_age_details({
            "age_entry_mode": "year_of_birth",
            "year_of_birth": str(today.year),
        }))
        self.assertTrue(_has_age_details({"year_of_birth": "2000"}))
        self.assertTrue(_has_age_details({"family_year_of_birth": "2010"}, "family_"))
        self.assertTrue(_has_age_details({
            "age_entry_mode": "age",
            "age_years": "0",
            "age_months": "11",
        }))
        self.assertTrue(_has_age_details({
            "age_entry_mode": "age",
            "age_years": "10",
            "age_months": "12",
        }))
        self.assertFalse(_has_age_details({
            "age_entry_mode": "age",
            "age_years": "150",
        }))
        self.assertFalse(_has_age_details({
            "family_age_entry_mode": "age",
            "family_age_years": "10",
            "family_age_months": "12",
        }, "family_"))

    def test_age_range_requires_both_bounds_in_order(self):
        self.assertTrue(_has_age_details({
            "age_entry_mode": "range",
            "age_range_from": "20",
            "age_range_to": "35",
        }))
        self.assertFalse(_has_age_details({
            "age_entry_mode": "range",
            "age_range_from": "20",
        }))
        self.assertFalse(_has_age_details({
            "age_entry_mode": "range",
            "age_range_from": "35",
            "age_range_to": "20",
        }))
        self.assertFalse(_has_age_details({
            "age_entry_mode": "range",
            "age_range_from": "20",
            "age_range_to": "150",
        }))

    def test_only_indian_addresses_require_the_police_hierarchy(self):
        india_missing = police_verification_missing_fields(
            {"address": {"country": "भारत", "village": "Pune"}},
            {},
        )
        foreign_missing = police_verification_missing_fields(
            {"address": {"country": "Nepal", "village": "Kathmandu"}},
            {},
        )
        self.assertIn("owner.address.state", india_missing)
        self.assertNotIn("owner.address.state", foreign_missing)


class AchievementPointTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(
            name="Renter",
            email="renter@example.test",
            phone="9000000001",
            password="test-password",
        )
        self.owner = User.objects.create_user(
            name="Owner",
            email="owner@example.test",
            phone="9000000002",
            password="test-password",
        )
        self.owner.role = "owner"
        self.owner.save(update_fields=["role"])
        self.property = Property.objects.create(owner=self.owner, house_name="Test House")
        self.room = Room.objects.create(
            property=self.property,
            room_number="A-1",
            room_type="single",
            capacity=1,
        )
        self.booking = Booking.objects.create(
            user=self.user,
            room=self.room,
            start_date=timezone.localdate(),
            end_date=timezone.localdate() + timedelta(days=30),
            total_amount=Decimal("1000.00"),
        )

    def test_room_publish_reward_is_once_per_room(self):
        self.assertEqual(
            AchievementPoint.objects.filter(user=self.owner, event_type="room_published").count(),
            1,
        )
        self.room.save()
        self.room.is_active = False
        self.room.save(update_fields=["is_active"])
        self.room.is_active = True
        self.room.save(update_fields=["is_active"])
        self.assertEqual(
            AchievementPoint.objects.filter(user=self.owner, event_type="room_published").count(),
            1,
        )

    def test_booking_confirmation_rewards_both_parties_once(self):
        self.booking.status = "confirmed"
        self.booking.save(update_fields=["status"])
        self.booking.save(update_fields=["status"])
        self.assertEqual(
            AchievementPoint.objects.filter(
                booking=self.booking,
                event_type="booking_success",
            ).count(),
            2,
        )
        self.assertEqual(self.user.achievement_points.get().points, 50)
        self.assertEqual(
            self.owner.achievement_points.get(event_type="booking_success").points,
            50,
        )

    def test_plan_cashback_ranges_and_booking_reward_idempotency(self):
        self.assertEqual(calculate_booking_cashback("free"), Decimal("0.00"))
        self.assertEqual(calculate_booking_cashback("plus"), Decimal("5.00"))

        standard = calculate_booking_cashback("standard")
        premium = calculate_booking_cashback("premium")
        self.assertGreaterEqual(standard, Decimal("2.00"))
        self.assertLessEqual(standard, Decimal("3.00"))
        self.assertGreaterEqual(premium, Decimal("6.00"))
        self.assertLessEqual(premium, Decimal("10.00"))

        self.room.image_plan = "premium"
        self.room.save(update_fields=["image_plan"])
        self.booking.status = "confirmed"
        self.booking.save(update_fields=["status"])
        self.booking.save(update_fields=["status"])

        rewards = BookingReward.objects.filter(booking=self.booking)
        self.assertEqual(rewards.count(), 2)
        self.assertEqual(rewards.filter(user=self.user).count(), 1)
        self.assertEqual(rewards.filter(user=self.owner).count(), 1)
        self.assertEqual(rewards.filter(status="available").count(), 2)

    def test_cancellation_penalty_is_user_only_and_limited_to_15_days(self):
        award_booking_cancellation(self.booking)
        self.assertEqual(self.user.achievement_points.get().points, -60)
        self.assertFalse(
            self.owner.achievement_points.filter(
                event_type="booking_cancellation",
            ).exists(),
        )

        old_booking = Booking.objects.create(
            user=self.user,
            room=self.room,
            start_date=timezone.localdate(),
            end_date=timezone.localdate() + timedelta(days=30),
        )
        Booking.objects.filter(pk=old_booking.pk).update(
            created_at=timezone.now() - timedelta(days=16),
        )
        old_booking.refresh_from_db()
        award_booking_cancellation(old_booking)
        self.assertFalse(
            AchievementPoint.objects.filter(booking=old_booking).exists(),
        )

    def test_police_verification_payment_rewards_both_parties_once(self):
        PoliceVerification.objects.create(
            user=self.user,
            booking=self.booking,
            amount=Decimal("200.00"),
        )
        order = PaymentOrder.objects.create(
            user=self.user,
            booking=self.booking,
            police_verification=verification,
            provider_order_id="verification-test-order",
            amount=verification.amount,
            status="paid",
            paid_at=timezone.now(),
        )
        self.booking.status = "confirmed"
        self.booking.save(update_fields=["status"])
        room_tenants_before_payment = self.room.current_tenants
        self.assertTrue(
            reconcile_payment_order(
                order,
                {
                    "order_id": order.provider_order_id,
                    "order_amount": str(order.amount),
                    "order_currency": order.currency,
                    "order_status": "PAID",
                },
            )
        )
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.status, "confirmed")
        self.room.refresh_from_db()
        self.assertEqual(self.room.current_tenants, room_tenants_before_payment)
        complete_police_verification(order)
        complete_police_verification(order)
        self.assertEqual(
            AchievementPoint.objects.filter(
                police_verification=verification,
                event_type="police_verification",
            ).count(),
            2,
        )
        self.assertEqual(
            set(
                AchievementPoint.objects.filter(
                    police_verification=verification,
                    event_type="police_verification",
                ).values_list("points", flat=True)
            ),
            {100},
        )
        verification.refresh_from_db()
        self.assertEqual(verification.status, "paid")

    @override_settings(POLICE_VERIFICATION_BOOKED_FEE=Decimal("89.00"))
    def test_user_can_apply_for_verification_on_a_confirmed_booking(self):
        self.booking.status = "confirmed"
        self.booking.save(update_fields=["status"])
        client = APIClient()
        client.force_authenticate(self.user)
        owner_address = {
            "house_number": "10",
            "street": "Main Road",
            "country": "India",
            "state": "Uttarakhand",
            "district": "Tehri",
            "police_station": "Town",
            "pincode": "249001",
        }
        save_response = client.put(
            "/api/achievements/police-verifications/forms/",
            {
                "booking_id": self.booking.id,
                "owner_data": {
                    "first_name": "Owner",
                    "last_name": "Person",
                    "email": self.owner.email,
                    "mobile": self.owner.phone,
                    "occupation": "Landlord",
                    "address": owner_address,
                },
                "tenant_data": {
                    "first_name": "Renter",
                    "last_name": "Person",
                    "mobile": self.user.phone,
                    "relation_type": "Father",
                    "relative_name": "Parent",
                    "occupation": "Student",
                    "tenancy_purpose": "1",
                    "gender": "Unknown",
                    "date_of_birth": "2000-01-01",
                    "family_first_name": "Family",
                    "family_relation": "Mother",
                    "family_year_of_birth": "2010",
                    "family_mobile": "9000000099",
                    "address_verification_document": "Passport",
                    "present_address": owner_address,
                    "permanent_address": owner_address,
                    "criminal_record": False,
                    "information_true": True,
                },
            },
            format="json",
        )
        self.assertEqual(save_response.status_code, 200)
        verification = PoliceVerification.objects.get(booking=self.booking)
        verification.address_document_key = "users/1/police-verification/address-proof.pdf"
        verification.save(update_fields=["address_document_key"])

        first_response = client.post(
            "/api/achievements/police-verifications/",
            {"booking_id": self.booking.id},
            format="json",
        )
        self.assertEqual(first_response.status_code, 201)
        self.assertEqual(first_response.data["amount"], "89.00")

        repeated_response = client.post(
            "/api/achievements/police-verifications/",
            {"booking_id": self.booking.id},
            format="json",
        )
        self.assertEqual(repeated_response.status_code, 201)
        self.assertEqual(repeated_response.data["id"], first_response.data["id"])

        summary_response = client.get("/api/achievements/")
        self.assertEqual(summary_response.status_code, 200)
        self.assertEqual(summary_response.data["total_points"], 50)
        self.assertEqual(
            summary_response.data["event_totals"]["booking_success"],
            1,
        )
        self.assertEqual(summary_response.data["history_total"], 1)

        LeaderboardControl.objects.update_or_create(
            pk=1,
            defaults={"user_leaderboard_enabled": True},
        )
        leaderboard_response = client.get("/api/achievements/leaderboard/")
        self.assertEqual(leaderboard_response.status_code, 200)
        self.assertEqual(leaderboard_response.data[0]["name"], "Renter")
        self.assertTrue(leaderboard_response.data[0]["is_current_user"])

    def test_user_and_owner_leaderboards_are_available_by_default(self):
        client = APIClient()
        client.force_authenticate(self.user)

        control_response = client.get("/api/achievements/leaderboard-control/")
        self.assertEqual(control_response.status_code, 200)
        self.assertTrue(control_response.data["user_leaderboard_enabled"])
        self.assertTrue(control_response.data["owner_leaderboard_enabled"])
        self.assertEqual(
            client.get("/api/achievements/leaderboard/").status_code,
            200,
        )
        client.force_authenticate(self.owner)
        owner_control_response = client.get("/api/achievements/leaderboard-control/")
        self.assertTrue(owner_control_response.data["owner_leaderboard_enabled"])
        self.assertEqual(
            client.get("/api/achievements/leaderboard/").status_code,
            200,
        )

    def test_admin_can_toggle_only_user_leaderboard_and_change_is_audited(self):
        User = get_user_model()
        admin = User.objects.create_user(
            name="Admin",
            email="admin@example.test",
            phone="9000000003",
            password="test-password",
        )
        admin.role = "admin"
        admin.is_staff = True
        admin.save(update_fields=["role", "is_staff"])
        client = APIClient()
        client.force_authenticate(self.user)

        denied_response = client.patch(
            "/api/achievements/admin/leaderboard-control/",
            {"user_leaderboard_enabled": True},
            format="json",
        )
        self.assertEqual(denied_response.status_code, 403)

        client.force_authenticate(admin)
        enabled_response = client.patch(
            "/api/achievements/admin/leaderboard-control/",
            {"user_leaderboard_enabled": True},
            format="json",
        )
        self.assertEqual(enabled_response.status_code, 200)
        self.assertTrue(enabled_response.data["user_leaderboard_enabled"])
        self.assertTrue(enabled_response.data["owner_leaderboard_enabled"])
        self.assertEqual(
            client.patch(
                "/api/achievements/admin/leaderboard-control/",
                {"user_leaderboard_enabled": "false"},
                format="json",
            ).status_code,
            400,
        )

        client.force_authenticate(self.user)
        self.assertEqual(
            client.get("/api/achievements/leaderboard/").status_code,
            200,
        )
        client.force_authenticate(admin)
        client.patch(
            "/api/achievements/admin/leaderboard-control/",
            {"user_leaderboard_enabled": False},
            format="json",
        )
        client.force_authenticate(self.user)
        self.assertEqual(
            client.get("/api/achievements/leaderboard/").status_code,
            403,
        )
        audit_changes = list(
            AdminAuditLog.objects.filter(
                action="leaderboard_user_access_updated",
                target_type="leaderboard_control",
            )
            .order_by("id")
            .values_list("changes", flat=True)
        )
        self.assertEqual(
            audit_changes,
            [
                {"user_leaderboard_enabled": {"before": True, "after": False}},
            ],
        )
        self.assertTrue(
            LeaderboardControl.objects.get(pk=1).user_leaderboard_enabled is False,
        )

    def test_admin_recalculates_user_and_owner_points_idempotently(self):
        User = get_user_model()
        admin = User.objects.create_user(
            name="Admin",
            email="points-admin@example.test",
            phone="9000000004",
            password="test-password",
        )
        admin.role = "admin"
        admin.is_staff = True
        admin.save(update_fields=["role", "is_staff"])

        Booking.objects.filter(pk=self.booking.pk).update(status="confirmed")
        cancelled_booking = Booking.objects.create(
            user=self.user,
            room=self.room,
            start_date=timezone.localdate(),
            end_date=timezone.localdate() + timedelta(days=30),
        )
        Booking.objects.filter(pk=cancelled_booking.pk).update(status="cancelled")
        verification = PoliceVerification.objects.create(
            user=self.user,
            booking=self.booking,
            amount=Decimal("125.00"),
            status="paid",
            paid_at=timezone.now(),
        )
        AchievementPoint.objects.all().delete()

        client = APIClient()
        client.force_authenticate(self.user)
        self.assertEqual(
            client.post(
                "/api/achievements/admin/recalculate-points/",
                {"role": "user"},
                format="json",
            ).status_code,
            403,
        )

        client.force_authenticate(admin)
        user_response = client.post(
            "/api/achievements/admin/recalculate-points/",
            {"role": "user"},
            format="json",
        )
        self.assertEqual(user_response.status_code, 200)
        self.assertEqual(user_response.data, {"role": "user", "points_created": 3})
        self.assertEqual(
            AchievementPoint.objects.filter(user=self.user).aggregate(total=Sum("points"))["total"],
            90,
        )
        self.assertFalse(AchievementPoint.objects.filter(user=self.owner).exists())
        self.assertFalse(BookingReward.objects.exists())

        owner_response = client.post(
            "/api/achievements/admin/recalculate-points/",
            {"role": "owner"},
            format="json",
        )
        self.assertEqual(owner_response.status_code, 200)
        self.assertEqual(owner_response.data, {"role": "owner", "points_created": 3})
        self.assertEqual(
            AchievementPoint.objects.filter(user=self.owner).aggregate(total=Sum("points"))["total"],
            180,
        )

        repeated_response = client.post(
            "/api/achievements/admin/recalculate-points/",
            {"role": "user"},
            format="json",
        )
        self.assertEqual(repeated_response.status_code, 200)
        self.assertEqual(repeated_response.data["points_created"], 0)

        client.force_authenticate(self.user)
        self.assertEqual(
            client.get("/api/achievements/leaderboard/").data[0]["points"],
            90,
        )
        client.force_authenticate(self.owner)
        self.assertEqual(
            client.get("/api/achievements/leaderboard/").data[0]["points"],
            180,
        )


@override_settings(
    POLICE_VERIFICATION_BOOKED_FEE=Decimal("89.00"),
    POLICE_VERIFICATION_STANDALONE_FEE=Decimal("109.00"),
    CASHFREE_CLIENT_ID="test-client",
    CASHFREE_CLIENT_SECRET="test-secret",
)
class PoliceVerificationFormApiTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(
            name="Renter",
            email="renter@example.test",
            phone="9000000001",
            password="test-password",
        )
        self.owner = User.objects.create_user(
            name="Owner",
            email="owner@example.test",
            phone="9000000002",
            password="test-password",
        )
        self.owner.role = "owner"
        self.owner.save(update_fields=["role"])
        self.property = Property.objects.create(
            owner=self.owner,
            house_name="Police Form House",
        )
        self.room = Room.objects.create(
            property=self.property,
            room_number="B-1",
            room_type="single",
            capacity=2,
        )
        self.booking = Booking.objects.create(
            user=self.user,
            room=self.room,
            start_date=timezone.localdate(),
            end_date=timezone.localdate() + timedelta(days=30),
            status="confirmed",
            total_amount=Decimal("1000.00"),
        )
        self.owner_data = {
            "first_name": "Property",
            "email": self.owner.email,
            "mobile": self.owner.phone,
            "occupation": "Landlord",
            "address": {
                "country": "India",
                "state": "Uttarakhand",
                "district": "Tehri",
                "village": "Town",
                "police_station": "Town",
            },
        }
        self.tenant_data = {
            "first_name": "Renter",
            "relation_type": "Father",
            "relative_name": "Parent Name",
            "occupation": "Student",
            "tenancy_purpose": "1",
            "year_of_birth": "2000",
            "family_first_name": "Family",
            "family_relation": "Mother",
            "family_year_of_birth": "2010",
            "present_address": {
                "country": "India",
                "state": "Uttarakhand",
                "district": "Tehri",
                "village": "Town",
                "police_station": "Town",
            },
            "permanent_address": {
                "country": "India",
                "state": "Uttarakhand",
                "district": "Pauri",
                "village": "Village",
                "police_station": "City",
            },
            "criminal_record": False,
            "information_true": True,
        }

    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_owner_property_form_uses_account_details_and_reference_defaults(self):
        response = self._client(self.owner).get(
            "/api/achievements/police-verifications/owner-properties/",
        )
        self.assertEqual(response.status_code, 200)
        form_data = response.data[0]["form_data"]
        self.assertEqual(form_data["first_name"], "Owner")
        self.assertEqual(form_data["email"], self.owner.email)
        self.assertEqual(form_data["mobile_country_code"], "91")
        self.assertEqual(form_data["mobile"], self.owner.phone)
        self.assertEqual(form_data["landline_country_code"], "91")
        self.assertEqual(form_data["address"]["country"], "India")

    def test_booking_forms_are_private_and_owner_details_are_shared_read_only(self):
        first_client = self._client(self.user)
        save_response = first_client.put(
            "/api/achievements/police-verifications/forms/",
            {
                "booking_id": self.booking.id,
                "tenant_data": self.tenant_data,
                "owner_data": self.owner_data,
            },
            format="json",
        )
        self.assertEqual(save_response.status_code, 200)
        self.assertFalse(save_response.data["owner_data_editable"])
        self.assertEqual(save_response["Cache-Control"], "private, no-store")
        owner_profile = PoliceVerificationOwnerProfile.objects.get(property=self.property)
        self.assertEqual(owner_profile.owner, self.owner)
        self.assertEqual(owner_profile.phone_number, f"91{self.owner.phone}")
        owner_search = self._client(self.owner).get(
            "/api/achievements/police-verifications/owner-profiles/",
            {"q": self.owner.phone},
        )
        self.assertEqual(
            [profile["id"] for profile in owner_search.data],
            [owner_profile.id],
        )
        self.assertTrue(owner_search.data[0]["connected"])
        owner_email_search = self._client(self.owner).get(
            "/api/achievements/police-verifications/owner-profiles/",
            {"q": self.owner.email},
        )
        self.assertEqual(
            [profile["id"] for profile in owner_email_search.data],
            [owner_profile.id],
        )
        renter_edit = first_client.put(
            "/api/achievements/police-verifications/forms/",
            {
                "booking_id": self.booking.id,
                "tenant_data": {**self.tenant_data, "first_name": "Edited"},
            },
            format="json",
        )
        self.assertEqual(renter_edit.status_code, 200)
        self.assertEqual(renter_edit.data["tenant_data"]["first_name"], "Edited")
        self.assertEqual(
            PoliceVerificationOwnerProfile.objects.filter(property=self.property).count(),
            1,
        )

        User = get_user_model()
        other_user = User.objects.create_user(
            name="Other renter",
            email="other-renter@example.test",
            phone="9000000004",
            password="test-password",
        )
        other_booking = Booking.objects.create(
            user=other_user,
            room=self.room,
            start_date=timezone.localdate(),
            end_date=timezone.localdate() + timedelta(days=30),
            status="confirmed",
            total_amount=Decimal("1000.00"),
        )
        other_client = self._client(other_user)
        other_form = other_client.get(
            "/api/achievements/police-verifications/forms/",
            {"booking_id": other_booking.id},
        )
        self.assertEqual(other_form.status_code, 200)
        self.assertEqual(
            other_form.data["owner_data"],
            {
                **self.owner_data,
                "mobile_country_code": "91",
                "landline_country_code": "91",
            },
        )
        self.assertEqual(other_form.data["tenant_data"], {})

        forbidden_form = other_client.get(
            "/api/achievements/police-verifications/forms/",
            {"booking_id": self.booking.id},
        )
        self.assertEqual(forbidden_form.status_code, 404)
        owner_edit_attempt = other_client.put(
            "/api/achievements/police-verifications/forms/",
            {
                "booking_id": other_booking.id,
                "tenant_data": {},
                "owner_data": self.owner_data,
            },
            format="json",
        )
        self.assertEqual(owner_edit_attempt.status_code, 409)
        self.booking.status = "cancelled"
        self.booking.save(update_fields=["status"])
        saved_bookings = first_client.get(
            "/api/achievements/police-verifications/forms/",
        )
        self.assertIn(
            self.booking.id,
            [booking["id"] for booking in saved_bookings.data["bookings"]],
        )

    def test_saving_renter_form_without_owner_data_captures_property_owner(self):
        response = self._client(self.user).put(
            "/api/achievements/police-verifications/forms/",
            {
                "booking_id": self.booking.id,
                "tenant_data": self.tenant_data,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        profile = PoliceVerificationOwnerProfile.objects.get(property=self.property)
        self.assertEqual(profile.owner, self.owner)
        self.assertEqual(profile.phone_number, f"91{self.owner.phone}")
        self.assertEqual(profile.form_data["mobile"], self.owner.phone)
        self.assertEqual(response.data["owner_data"]["email"], self.owner.email)

    def test_partial_renter_owner_data_keeps_property_owner_contact_details(self):
        response = self._client(self.user).put(
            "/api/achievements/police-verifications/forms/",
            {
                "booking_id": self.booking.id,
                "tenant_data": self.tenant_data,
                "owner_data": {"first_name": "", "email": "", "mobile": ""},
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        profile = PoliceVerificationOwnerProfile.objects.get(property=self.property)
        self.assertEqual(profile.form_data["first_name"], "Owner")
        self.assertEqual(profile.form_data["email"], self.owner.email)
        self.assertEqual(profile.form_data["mobile"], self.owner.phone)

    def test_renter_form_applies_reference_defaults_and_rejects_invalid_phone_fields(self):
        client = self._client(self.user)
        response = client.put(
            "/api/achievements/police-verifications/forms/",
            {"booking_id": self.booking.id, "tenant_data": self.tenant_data},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        tenant_data = response.data["tenant_data"]
        self.assertEqual(tenant_data["mobile_country_code"], "91")
        self.assertEqual(tenant_data["landline_country_code"], "91")
        self.assertEqual(tenant_data["present_address"]["country"], "India")
        self.assertEqual(tenant_data["permanent_address"]["country"], "India")

        invalid_response = client.put(
            "/api/achievements/police-verifications/forms/",
            {
                "booking_id": self.booking.id,
                "tenant_data": {**self.tenant_data, "mobile": "12345"},
            },
            format="json",
        )
        self.assertEqual(invalid_response.status_code, 400)

    def test_owner_form_rejects_values_outside_reference_field_limits(self):
        client = self._client(self.owner)
        invalid_forms = (
            {**self.owner_data, "first_name": "A"},
            {**self.owner_data, "mobile": "900000000"},
            {
                **self.owner_data,
                "address": {**self.owner_data["address"], "pincode": "12345"},
            },
        )
        for form_data in invalid_forms:
            with self.subTest(form_data=form_data):
                response = client.put(
                    f"/api/achievements/police-verifications/owner-properties/{self.property.id}/",
                    {"form_data": form_data},
                    format="json",
                )
                self.assertEqual(response.status_code, 400)
        self.assertFalse(
            PoliceVerificationOwnerProfile.objects.filter(property=self.property).exists()
        )

    def test_owner_form_clears_india_locations_for_foreign_addresses(self):
        form_data = {
            **self.owner_data,
            "address": {
                **self.owner_data["address"],
                "country": "Nepal",
                "state": "Bagmati",
                "district": "Kathmandu",
                "police_station": "Ward 1",
            },
        }
        response = self._client(self.owner).put(
            f"/api/achievements/police-verifications/owner-properties/{self.property.id}/",
            {"form_data": form_data},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        address = response.data["form_data"]["address"]
        self.assertEqual(address["country"], "Nepal")
        self.assertEqual(address["state"], "")
        self.assertEqual(address["district"], "")
        self.assertEqual(address["police_station"], "")

    def test_owner_can_update_shared_profile_and_admin_can_search_and_edit_renter_data(self):
        renter_client = self._client(self.user)
        renter_client.put(
            "/api/achievements/police-verifications/forms/",
            {
                "booking_id": self.booking.id,
                "tenant_data": self.tenant_data,
                "owner_data": self.owner_data,
            },
            format="json",
        )
        updated_owner = {**self.owner_data, "mobile": "9000000099"}
        owner_response = self._client(self.owner).put(
            f"/api/achievements/police-verifications/owner-properties/{self.property.id}/",
            {"form_data": updated_owner},
            format="json",
        )
        self.assertEqual(owner_response.status_code, 200)
        self.assertEqual(owner_response.data["form_data"]["mobile"], "9000000099")

        second_property = Property.objects.create(
            owner=self.owner,
            house_name="Second police form house",
        )
        owner_client = self._client(self.owner)
        second_profile = owner_client.put(
            f"/api/achievements/police-verifications/owner-properties/{second_property.id}/",
            {"form_data": self.owner_data},
            format="json",
        )
        self.assertEqual(second_profile.status_code, 200)
        owner_client.put(
            f"/api/achievements/police-verifications/owner-properties/{second_property.id}/",
            {"form_data": {**self.owner_data, "first_name": "Updated second owner"}},
            format="json",
        )
        self.assertEqual(
            PoliceVerificationOwnerProfile.objects.filter(owner=self.owner).count(),
            2,
        )
        self.assertEqual(
            PoliceVerificationOwnerProfile.objects.filter(property=self.property).count(),
            1,
        )
        self.assertEqual(
            PoliceVerificationOwnerProfile.objects.filter(property=second_property).count(),
            1,
        )

        User = get_user_model()
        admin = User.objects.create_user(
            name="Admin",
            email="admin@example.test",
            phone="9000000005",
            password="test-password",
        )
        admin.role = "admin"
        admin.is_staff = True
        admin.save(update_fields=["role", "is_staff"])
        admin_client = self._client(admin)
        self.assertEqual(
            renter_client.get("/api/achievements/admin/police-verifications/").status_code,
            403,
        )
        untrusted_admin = User.objects.create_user(
            name="Untrusted admin",
            email="untrusted-admin@example.test",
            phone="9000000006",
            password="test-password",
        )
        untrusted_admin.role = "admin"
        untrusted_admin.save(update_fields=["role"])
        self.assertEqual(
            self._client(untrusted_admin).get(
                "/api/achievements/admin/police-verifications/",
            ).status_code,
            403,
        )
        search_response = admin_client.get(
            "/api/achievements/admin/police-verifications/",
            {"q": "renter@example.test"},
        )
        self.assertEqual(search_response.status_code, 200)
        self.assertEqual(len(search_response.data["results"]), 1)
        verification_id = search_response.data["results"][0]["id"]

        updated_tenant = {**self.tenant_data, "first_name": "Updated"}
        update_response = admin_client.patch(
            f"/api/achievements/admin/police-verifications/{verification_id}/",
            {
                "tenant_data": updated_tenant,
                "owner_data": updated_owner,
            },
            format="json",
        )
        self.assertEqual(update_response.status_code, 200)
        self.assertTrue(
            AdminAuditLog.objects.filter(
                action="police_verification_form_updated",
                target_id=verification_id,
            ).exists()
        )
        renter_form = renter_client.get(
            "/api/achievements/police-verifications/forms/",
            {"booking_id": self.booking.id},
        )
        self.assertEqual(renter_form.data["tenant_data"]["first_name"], "Updated")
        self.assertEqual(renter_form.data["owner_data"]["mobile"], "9000000099")

    def test_renter_cannot_overwrite_existing_owner_profile_after_property_owner_changes(self):
        profile = PoliceVerificationOwnerProfile.objects.create(
            property=self.property,
            owner=self.owner,
            form_data=self.owner_data,
        )
        User = get_user_model()
        new_owner = User.objects.create_user(
            name="New owner",
            email="new-owner@example.test",
            phone="9000000013",
            password="test-password",
        )
        new_owner.role = "owner"
        new_owner.save(update_fields=["role"])
        self.property.owner = new_owner
        self.property.save(update_fields=["owner"])

        response = self._client(self.user).put(
            "/api/achievements/police-verifications/forms/",
            {
                "booking_id": self.booking.id,
                "tenant_data": self.tenant_data,
                "owner_data": {**self.owner_data, "first_name": "Renter edited"},
            },
            format="json",
        )

        self.assertEqual(response.status_code, 409)
        profile.refresh_from_db()
        self.assertEqual(profile.form_data, self.owner_data)

    def test_payment_application_requires_complete_form(self):
        client = self._client(self.user)
        client.put(
            "/api/achievements/police-verifications/forms/",
            {
                "booking_id": self.booking.id,
                "tenant_data": {},
                "owner_data": self.owner_data,
            },
            format="json",
        )
        response = client.post(
            "/api/achievements/police-verifications/",
            {"booking_id": self.booking.id},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("tenant.first_name", response.data["missing_fields"])

        client.put(
            "/api/achievements/police-verifications/forms/",
            {
                "booking_id": self.booking.id,
                "tenant_data": self.tenant_data,
            },
            format="json",
        )
        ready_response = client.post(
            "/api/achievements/police-verifications/",
            {"booking_id": self.booking.id},
            format="json",
        )
        self.assertEqual(ready_response.status_code, 400)
        self.assertIn("tenant.address_document_file", ready_response.data["missing_fields"])

        verification = PoliceVerification.objects.get(booking=self.booking)
        verification.address_document_key = "users/1/police-verification/address-proof.pdf"
        verification.address_document_name = "address-proof.pdf"
        verification.address_document_content_type = "application/pdf"
        verification.address_document_size = 100
        verification.save(
            update_fields=[
                "address_document_key",
                "address_document_name",
                "address_document_content_type",
                "address_document_size",
            ]
        )
        ready_response = client.post(
            "/api/achievements/police-verifications/",
            {"booking_id": self.booking.id},
            format="json",
        )
        self.assertEqual(ready_response.status_code, 201)
        self.assertEqual(ready_response.data["amount"], "89.00")

    def test_required_fields_follow_form_and_cover_conditional_sections(self):
        self.assertEqual(
            police_verification_missing_fields(self.owner_data, self.tenant_data),
            [],
        )

        commercial_tenant = {
            **self.tenant_data,
            "tenancy_purpose": "2",
            "criminal_record": True,
        }
        missing = police_verification_missing_fields(
            self.owner_data,
            commercial_tenant,
        )
        self.assertIn("tenant.details", missing)
        self.assertIn("tenant.criminal_record_details", missing)

        completed_tenant = {
            **commercial_tenant,
            "details": "Retail clothing shop",
            "criminal_record_details": "Details of the recorded case",
        }
        self.assertEqual(
            police_verification_missing_fields(self.owner_data, completed_tenant),
            [],
        )

    def test_checkout_endpoint_rejects_an_incomplete_saved_form(self):
        KYC.objects.create(user=self.owner, status="verified")
        client = self._client(self.user)
        client.put(
            "/api/achievements/police-verifications/forms/",
            {
                "booking_id": self.booking.id,
                "tenant_data": {},
                "owner_data": self.owner_data,
            },
            format="json",
        )
        verification = PoliceVerification.objects.get(booking=self.booking)
        response = client.post(
            "/api/payments/checkout/",
            {"police_verification_id": verification.id},
            format="json",
        )
        self.assertEqual(response.status_code, 409)

        client.put(
            "/api/achievements/police-verifications/forms/",
            {
                "booking_id": self.booking.id,
                "tenant_data": self.tenant_data,
            },
            format="json",
        )
        response = client.post(
            "/api/payments/checkout/",
            {"police_verification_id": verification.id},
            format="json",
        )
        self.assertEqual(response.status_code, 409)
        self.assertIn("tenant.address_document_file", response.data["missing_fields"])

    def test_standalone_application_uses_109_fee_and_creates_bookingless_checkout(self):
        client = self._client(self.user)
        active_booking_response = client.put(
            "/api/achievements/police-verifications/forms/",
            {
                "standalone": True,
                "tenant_data": self.tenant_data,
                "owner_data": self.owner_data,
            },
            format="json",
        )
        self.assertEqual(active_booking_response.status_code, 409)

        self.booking.status = "cancelled"
        self.booking.save(update_fields=["status"])
        save_response = client.put(
            "/api/achievements/police-verifications/forms/",
            {
                "standalone": True,
                "tenant_data": self.tenant_data,
                "owner_data": self.owner_data,
            },
            format="json",
        )
        self.assertEqual(save_response.status_code, 200)
        self.assertTrue(save_response.data["standalone"])
        self.assertIsNone(save_response.data["booking"])
        self.assertEqual(save_response.data["amount"], "109.00")

        verification = PoliceVerification.objects.get(pk=save_response.data["verification_id"])
        verification.address_document_key = "users/1/police-verification/address-proof.pdf"
        verification.address_document_name = "address-proof.pdf"
        verification.address_document_content_type = "application/pdf"
        verification.address_document_size = 100
        verification.save(
            update_fields=[
                "address_document_key",
                "address_document_name",
                "address_document_content_type",
                "address_document_size",
            ]
        )
        application_response = client.post(
            "/api/achievements/police-verifications/",
            {"verification_id": save_response.data["verification_id"]},
            format="json",
        )
        self.assertEqual(application_response.status_code, 201)
        self.assertEqual(application_response.data["amount"], "109.00")
        self.assertTrue(application_response.data["standalone"])

        User = get_user_model()
        other_user = User.objects.create_user(
            name="Other renter",
            email="other-renter@example.test",
            phone="9000000011",
            password="test-password",
        )
        other_client = self._client(other_user)
        private_form = other_client.get(
            "/api/achievements/police-verifications/forms/",
            {"verification_id": application_response.data["id"]},
        )
        self.assertEqual(private_form.status_code, 404)
        private_checkout = other_client.post(
            "/api/payments/checkout/",
            {"police_verification_id": application_response.data["id"]},
            format="json",
        )
        self.assertEqual(private_checkout.status_code, 404)

        admin = User.objects.create_user(
            name="Trusted admin",
            email="trusted-admin@example.test",
            phone="9000000012",
            password="test-password",
        )
        admin.role = "admin"
        admin.is_staff = True
        admin.save(update_fields=["role", "is_staff"])
        admin_records = self._client(admin).get(
            "/api/achievements/admin/police-verifications/",
            {"q": self.user.email},
        )
        self.assertEqual(admin_records.status_code, 200)
        self.assertIsNone(admin_records.data["results"][0]["booking_id"])

        order_id = (
            f"rooista_pv{application_response.data['id']}_"
            f"verification_{application_response.data['id']}_1"
        )
        provider_response = MagicMock()
        provider_response.__enter__.return_value.read.return_value = json.dumps(
            {
                "order_id": order_id,
                "order_amount": 109,
                "order_currency": "INR",
                "payment_session_id": "test-payment-session",
            }
        ).encode()
        with patch(
            "apps.payments.views.user_views.urllib.request.urlopen",
            return_value=provider_response,
        ):
            checkout_response = client.post(
                "/api/payments/checkout/",
                {"police_verification_id": application_response.data["id"]},
                format="json",
            )
        self.assertEqual(checkout_response.status_code, 201)
        order = PaymentOrder.objects.get(provider_order_id=order_id)
        self.assertIsNone(order.booking_id)
        self.assertEqual(order.amount, Decimal("109.00"))

    def test_standalone_payment_rewards_only_the_applicant(self):
        verification = PoliceVerification.objects.create(
            user=self.user,
            booking=None,
            tenant_data=self.tenant_data,
            owner_data=self.owner_data,
            amount=Decimal("109.00"),
        )
        order = PaymentOrder.objects.create(
            user=self.user,
            booking=None,
            police_verification=verification,
            provider_order_id="standalone-verification-order",
            amount=verification.amount,
        )
        self.assertTrue(
            reconcile_payment_order(
                order,
                {
                    "order_id": order.provider_order_id,
                    "order_amount": "109.00",
                    "order_currency": order.currency,
                    "order_status": "PAID",
                },
            )
        )
        complete_police_verification(order)
        complete_police_verification(order)
        self.assertEqual(
            AchievementPoint.objects.filter(
                police_verification=verification,
                user=self.user,
            ).count(),
            1,
        )
        self.assertFalse(
            AchievementPoint.objects.filter(
                police_verification=verification,
                user=self.owner,
            ).exists()
        )

    def test_owner_can_search_and_connect_private_phone_profile(self):
        client = self._client(self.owner)
        draft_post = client.post(
            "/api/achievements/police-verifications/owner-profiles/",
            {
                "form_data": {
                    **self.owner_data,
                    "mobile": "9000000002",
                },
            },
            format="json",
        )
        self.assertEqual(draft_post.status_code, 405)
        saved = PoliceVerificationOwnerProfile.objects.create(
            owner=self.owner,
            form_data={**self.owner_data, "mobile": self.owner.phone},
            phone_number=self.owner.phone,
        )

        search = client.get(
            "/api/achievements/police-verifications/owner-profiles/",
            {"phone": "90000 00002"},
        )
        self.assertEqual(search.status_code, 200)
        self.assertEqual([profile["id"] for profile in search.data], [saved.id])
        self.assertFalse(search.data[0]["connected"])

        User = get_user_model()
        another_owner = User.objects.create_user(
            name="Another owner",
            email="another-owner@example.test",
            phone="9000000010",
            password="test-password",
        )
        another_owner.role = "owner"
        another_owner.save(update_fields=["role"])
        foreign_property = Property.objects.create(
            owner=another_owner,
            house_name="Another owner's property",
        )
        foreign_link = client.post(
            f"/api/achievements/police-verifications/owner-profiles/{saved.id}/link/",
            {"property_id": foreign_property.id},
            format="json",
        )
        self.assertEqual(foreign_link.status_code, 404)

        linked = client.post(
            f"/api/achievements/police-verifications/owner-profiles/{saved.id}/link/",
            {
                "property_id": self.property.id,
                "form_data": {
                    **self.owner_data,
                    "mobile": self.owner.phone,
                    "first_name": "Integrated",
                },
            },
            format="json",
        )
        self.assertEqual(linked.status_code, 200)
        self.assertTrue(linked.data["connected"])
        self.assertEqual(linked.data["property_id"], self.property.id)
        self.assertEqual(linked.data["form_data"]["first_name"], "Integrated")
        property_status = client.get(
            "/api/achievements/police-verifications/owner-properties/",
        )
        self.assertTrue(property_status.data[0]["connected"])

        renter_search = self._client(self.user).get(
            "/api/achievements/police-verifications/owner-profiles/",
            {"phone": "9000000002"},
        )
        self.assertEqual(renter_search.status_code, 403)

    def test_address_proof_upload_is_private_validated_and_owned_by_the_renter(self):
        verification = PoliceVerification.objects.create(
            user=self.user,
            booking=self.booking,
            tenant_data={},
            owner_data={},
            amount=Decimal("89.00"),
        )
        client = self._client(self.user)
        proof = SimpleUploadedFile(
            "address-proof.pdf",
            b"%PDF-1.7\naddress proof",
            content_type="application/pdf",
        )
        with (
            patch(
                "apps.achievements.police_verification_documents.upload_user_kyc",
                return_value="users/1/police-verification/address-proof.pdf",
            ) as upload_document,
            patch(
                "apps.achievements.police_verification_documents.user_kyc_url",
                return_value="https://private.example.test/signed",
            ) as signed_url,
        ):
            upload_response = client.post(
                f"/api/achievements/police-verifications/forms/{verification.id}/document/",
                {"file": proof},
                format="multipart",
            )
            self.assertEqual(upload_response.status_code, 200)
            self.assertEqual(upload_response.data["name"], "address-proof.pdf")
            self.assertEqual(upload_response["Cache-Control"], "private, no-store")
            upload_document.assert_called_once()

            download_response = client.get(
                f"/api/achievements/police-verifications/forms/{verification.id}/document/",
            )
        self.assertEqual(download_response.status_code, 200)
        self.assertEqual(download_response.data["download_url"], "https://private.example.test/signed")
        self.assertEqual(download_response["Cache-Control"], "private, no-store")
        signed_url.assert_called_once_with("users/1/police-verification/address-proof.pdf")

        verification.refresh_from_db()
        self.assertEqual(verification.address_document_content_type, "application/pdf")
        self.assertEqual(verification.address_document_size, len(b"%PDF-1.7\naddress proof"))
        saved_form = client.get(
            "/api/achievements/police-verifications/forms/",
            {"booking_id": self.booking.id},
        )
        self.assertEqual(
            saved_form.data["address_document"],
            {
                "name": "address-proof.pdf",
                "content_type": "application/pdf",
                "size": len(b"%PDF-1.7\naddress proof"),
            },
        )

        invalid_proof = SimpleUploadedFile(
            "spoofed.pdf",
            b"not a PDF",
            content_type="application/pdf",
        )
        with patch(
            "apps.achievements.police_verification_documents.upload_user_kyc",
        ) as upload_document:
            invalid_response = client.post(
                f"/api/achievements/police-verifications/forms/{verification.id}/document/",
                {"file": invalid_proof},
                format="multipart",
            )
        self.assertEqual(invalid_response.status_code, 400)
        upload_document.assert_not_called()

    def test_renter_cannot_download_another_users_address_proof(self):
        verification = PoliceVerification.objects.create(
            user=self.user,
            booking=self.booking,
            tenant_data={},
            owner_data={},
            address_document_key="users/1/private.pdf",
            address_document_name="private.pdf",
            address_document_content_type="application/pdf",
            address_document_size=100,
            amount=Decimal("89.00"),
        )
        other_user = get_user_model().objects.create_user(
            name="Other renter",
            email="other-document@example.test",
            phone="9000000097",
            password="test-password",
        )
        response = self._client(other_user).get(
            f"/api/achievements/police-verifications/forms/{verification.id}/document/",
        )
        self.assertEqual(response.status_code, 404)

    def test_admin_can_download_forms_without_payment_or_document_contents(self):
        verification = PoliceVerification.objects.create(
            user=self.user,
            booking=self.booking,
            tenant_data=self.tenant_data,
            owner_data=self.owner_data,
            address_document_key="users/1/private.pdf",
            address_document_name="address-proof.pdf",
            address_document_content_type="application/pdf",
            address_document_size=100,
            amount=Decimal("89.00"),
        )
        PoliceVerificationOwnerProfile.objects.create(
            property=self.property,
            owner=self.owner,
            form_data=self.owner_data,
        )
        admin = get_user_model().objects.create_user(
            name="Export admin",
            email="export-admin@example.test",
            phone="9000000098",
            password="test-password",
        )
        admin.role = "admin"
        admin.is_staff = True
        admin.save(update_fields=["role", "is_staff"])

        response = self._client(admin).get(
            "/api/achievements/admin/police-verifications/export/",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        self.assertEqual(response["Cache-Control"], "private, no-store")
        workbook = load_workbook(BytesIO(response.content), read_only=True)
        self.assertEqual(
            workbook.sheetnames,
            ["Applications", "Owner form fields", "Renter form fields"],
        )
        applications = workbook["Applications"]
        headers = next(applications.iter_rows(values_only=True))
        self.assertIn("Applicant email", headers)
        self.assertNotIn("Amount", headers)
        owner_values = list(workbook["Owner form fields"].iter_rows(values_only=True))
        renter_values = list(workbook["Renter form fields"].iter_rows(values_only=True))
        self.assertIn((verification.id, "first_name", "Property"), owner_values)
        self.assertIn((verification.id, "first_name", "Renter"), renter_values)
        self.assertIn(
            (verification.id, "uploaded_address_document.file_name", "address-proof.pdf"),
            renter_values,
        )
        self.assertNotIn(
            "users/1/private.pdf",
            [row[2] for row in renter_values],
        )
        workbook.close()
        self.assertEqual(
            self._client(self.user).get(
                "/api/achievements/admin/police-verifications/export/",
            ).status_code,
            403,
        )
