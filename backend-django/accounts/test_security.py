"""Uji regresi keamanan akun: batas percobaan OTP paralel, throttle login, hash kata sandi."""
from django.contrib.auth.hashers import identify_hasher
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from accounts.netutils import get_client_ip
from accounts.otp_registration import OTP_MAX_ATTEMPTS, _otp_digest


class OtpAttemptLimitTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def test_correct_code_is_rejected_after_max_wrong_attempts(self):
        challenge_id = "challenge-sec-1"
        cache.set(
            f"asura:registration-otp:challenge:{challenge_id}",
            {
                "role": "GENERAL", "channel": "email", "destination": "otp.sec@example.com", "name": "Otp Sec",
                "username": None, "digest": _otp_digest(challenge_id, "123456"), "attempts": 0,
            },
            timeout=300,
        )
        for _ in range(OTP_MAX_ATTEMPTS):
            res = self.client.post("/api/accounts/register/otp/verify/", {"challenge_id": challenge_id, "code": "000000"}, format="json")
            self.assertEqual(res.status_code, 400)
        res = self.client.post("/api/accounts/register/otp/verify/", {"challenge_id": challenge_id, "code": "123456"}, format="json")
        self.assertEqual(res.status_code, 400)


class LoginThrottleTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def test_repeated_failures_for_same_ip_and_identifier_are_throttled_but_others_are_not(self):
        for _ in range(8):
            res = self.client.post("/api/accounts/login/", {"identifier": "nobody@example.com", "password": "salah-banget"}, format="json")
            self.assertEqual(res.status_code, 401)
        blocked = self.client.post("/api/accounts/login/", {"identifier": "nobody@example.com", "password": "salah-banget"}, format="json")
        self.assertEqual(blocked.status_code, 429)
        other = self.client.post("/api/accounts/login/", {"identifier": "lain@example.com", "password": "salah-banget"}, format="json")
        self.assertEqual(other.status_code, 401)


class ClientIpTests(TestCase):
    def test_uses_last_trusted_hop_not_spoofable_first_entry(self):
        from django.test import RequestFactory

        req = RequestFactory().get("/", HTTP_X_FORWARDED_FOR="6.6.6.6, 203.0.113.9", REMOTE_ADDR="10.0.0.1")
        self.assertEqual(get_client_ip(req), "203.0.113.9")


class HardenPasswordsCommandTests(TestCase):
    def test_plaintext_passwords_are_hashed_and_still_log_in(self):
        user = User.objects.create(id="u-sec-3", nama="Plain", role="GENERAL", email="plain.sec@example.com", username="plainsec", password="rahasia-lama-123")
        call_command("harden_passwords")
        user.refresh_from_db()
        identify_hasher(user.password)
        res = APIClient().post("/api/accounts/login/", {"identifier": "plainsec", "password": "rahasia-lama-123"}, format="json")
        self.assertEqual(res.status_code, 200)


from django.test import TestCase as _TC


class MePayloadSiaFlagTests(_TC):
    def test_new_student_is_flagged_unsynced_until_sia_data_exists(self):
        from accounts.models import Department, Faculty, Student, User
        from accounts.views import _build_me_payload

        fak = Faculty.objects.create(nama_fakultas="Sains dan Teknologi")
        prodi = Department.objects.create(nama_prodi="Informatika", fakultas=fak)
        user = User.objects.create(
            nama="Tes Mahasiswa", email="tes@student.uin-suka.ac.id", nip_nim="23100000001", role="STUDENT"
        )
        stu = Student.objects.create(
            nim="23100000001", user=user, fakultas=fak, prodi=prodi, tahun_akademik="2026/2027", tahun_masuk=2023
        )
        # Data perkiraan bawaan ASURA (IPK/SKS terisi) tetap dianggap BELUM sinkron.
        stu.ipk_kumulatif = 3.72
        stu.total_sks_lulus = 114
        stu.save()
        self.assertFalse(_build_me_payload(user)["profile"]["sia_synced"])
        from django.utils import timezone

        stu.sia_synced_at = timezone.now()
        stu.save()
        self.assertTrue(_build_me_payload(user)["profile"]["sia_synced"])
