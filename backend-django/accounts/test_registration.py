from unittest.mock import patch
import time

from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from accounts.otp_delivery import OtpDeliveryUnavailable


class OtpRegistrationApiTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

    @patch("accounts.otp_registration.send_registration_otp")
    def test_student_registration_requires_exact_student_domain(self, send_otp):
        response = self.client.post(
            "/api/accounts/register/otp/request/",
            {
                "role": "STUDENT",
                "channel": "email",
                "name": "Student Example",
                "destination": "student@example.com",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        send_otp.assert_not_called()
        self.assertEqual(User.objects.count(), 0)

    @patch("accounts.otp_registration.send_registration_otp")
    def test_public_registration_cannot_assign_admin_role(self, send_otp):
        response = self.client.post(
            "/api/accounts/register/otp/request/",
            {
                "role": "ADMIN",
                "channel": "email",
                "name": "Admin",
                "destination": "admin@example.com",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        send_otp.assert_not_called()
        self.assertEqual(User.objects.count(), 0)

    @patch("accounts.otp_registration.send_registration_otp")
    def test_verified_student_account_is_persisted_and_immediately_available_via_me(self, send_otp):
        request = self.client.post(
            "/api/accounts/register/otp/request/",
            {
                "role": "STUDENT",
                "channel": "email",
                "name": "Student Example",
                "destination": "  12345678901@STUDENT.UIN-SUKA.AC.ID ",
            },
            format="json",
        )

        self.assertEqual(request.status_code, 200)
        self.assertEqual(User.objects.count(), 0)
        send_otp.assert_called_once()
        self.assertEqual(send_otp.call_args.kwargs["recipient"], "12345678901@student.uin-suka.ac.id")
        otp_code = send_otp.call_args.kwargs["code"]
        self.assertNotIn("code", request.data)
        self.assertNotIn(otp_code, str(request.data))

        verify = self.client.post(
            "/api/accounts/register/otp/verify/",
            {"challenge_id": request.data["challenge_id"], "code": otp_code},
            format="json",
        )

        self.assertEqual(verify.status_code, 201)
        self.assertEqual(User.objects.count(), 1)
        user = User.objects.get()
        self.assertEqual(user.role, "STUDENT")
        self.assertTrue(user.student_email_verified)
        self.assertEqual(user.email, "12345678901@student.uin-suka.ac.id")
        self.assertEqual(user.nip_nim, "12345678901")
        self.assertIsNone(user.google_sub)
        self.assertEqual(user.account_origin, User.AccountOrigin.APP_REGISTRATION)

        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {verify.data['access']}")
        me = self.client.get("/api/accounts/me/")
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.data["id"], user.pk)
        self.assertEqual(me.data["role"], "STUDENT")
        self.assertEqual(me.data["email"], user.email)

        repeated = self.client.post(
            "/api/accounts/register/otp/verify/",
            {"challenge_id": request.data["challenge_id"], "code": otp_code},
            format="json",
        )
        self.assertEqual(repeated.status_code, 400)
        self.assertEqual(User.objects.count(), 1)

    @patch("accounts.otp_registration.send_registration_otp")
    def test_general_phone_registration_uses_delivery_provider_and_otp(self, send_otp):
        request = self.client.post(
            "/api/accounts/register/otp/request/",
            {
                "role": "GENERAL",
                "channel": "phone",
                "name": "Phone User",
                "destination": "+6281234567890",
            },
            format="json",
        )
        self.assertEqual(request.status_code, 200)
        send_otp.assert_called_once()
        self.assertEqual(send_otp.call_args.kwargs["channel"], "phone")

        verify = self.client.post(
            "/api/accounts/register/otp/verify/",
            {
                "challenge_id": request.data["challenge_id"],
                "code": send_otp.call_args.kwargs["code"],
            },
            format="json",
        )
        self.assertEqual(verify.status_code, 201)
        self.assertEqual(verify.data["user"]["role"], "GENERAL")
        self.assertEqual(User.objects.get().phone, "+6281234567890")

    @patch("accounts.otp_registration.send_registration_otp")
    def test_inactive_account_cannot_be_reactivated_through_otp_registration(self, send_otp):
        user = User.objects.create(
            id="inactive-user",
            nama="Inactive User",
            email="inactive@example.com",
            role="GENERAL",
            is_active=False,
        )
        request = self.client.post(
            "/api/accounts/register/otp/request/",
            {
                "role": "GENERAL",
                "channel": "email",
                "name": user.nama,
                "destination": user.email,
            },
            format="json",
        )
        verify = self.client.post(
            "/api/accounts/register/otp/verify/",
            {
                "challenge_id": request.data["challenge_id"],
                "code": send_otp.call_args.kwargs["code"],
            },
            format="json",
        )

        self.assertEqual(verify.status_code, 403)
        self.assertNotIn("access", verify.data)
        user.refresh_from_db()
        self.assertFalse(user.is_active)
    @patch(
        "accounts.otp_registration.send_registration_otp",
        side_effect=OtpDeliveryUnavailable("Layanan SMS OTP belum dikonfigurasi."),
    )
    def test_unavailable_delivery_never_returns_success_or_creates_account(self, _send_otp):
        response = self.client.post(
            "/api/accounts/register/otp/request/",
            {
                "role": "GENERAL",
                "channel": "phone",
                "name": "Phone User",
                "destination": "+6281234567890",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 503)
        self.assertNotIn("challenge_id", response.data)
        self.assertEqual(User.objects.count(), 0)

    @patch("accounts.otp_registration.OTP_TTL_SECONDS", 1)
    @patch("accounts.otp_registration.send_registration_otp")
    def test_expired_code_cannot_create_account(self, send_otp):
        request = self.client.post(
            "/api/accounts/register/otp/request/",
            {
                "role": "GENERAL",
                "channel": "email",
                "name": "Expired User",
                "destination": "expired@example.com",
            },
            format="json",
        )
        time.sleep(1.1)

        verify = self.client.post(
            "/api/accounts/register/otp/verify/",
            {
                "challenge_id": request.data["challenge_id"],
                "code": send_otp.call_args.kwargs["code"],
            },
            format="json",
        )
        self.assertEqual(verify.status_code, 400)
        self.assertEqual(User.objects.count(), 0)

    @patch("accounts.otp_registration.send_registration_otp")
    def test_five_invalid_codes_consume_the_challenge(self, send_otp):
        request = self.client.post(
            "/api/accounts/register/otp/request/",
            {
                "role": "GENERAL",
                "channel": "email",
                "name": "Locked User",
                "destination": "locked@example.com",
            },
            format="json",
        )
        wrong_code = "000000" if send_otp.call_args.kwargs["code"] != "000000" else "000001"
        for _ in range(5):
            response = self.client.post(
                "/api/accounts/register/otp/verify/",
                {"challenge_id": request.data["challenge_id"], "code": wrong_code},
                format="json",
            )
        self.assertEqual(response.status_code, 400)

        correct_code = send_otp.call_args.kwargs["code"]
        verify = self.client.post(
            "/api/accounts/register/otp/verify/",
            {"challenge_id": request.data["challenge_id"], "code": correct_code},
            format="json",
        )
        self.assertEqual(verify.status_code, 400)
        self.assertEqual(User.objects.count(), 0)
