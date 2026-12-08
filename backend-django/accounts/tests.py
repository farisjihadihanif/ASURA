from decimal import Decimal
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import requests
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from .google_auth import _cache_key, _pkce_challenge
from .models import Course, Department, Faculty, Lecturer, Student, StudentCourse, User
from .student_status import (
    LocalDemoStudentStatusProvider,
    StudentStatus,
    StudentStatusProviderUnavailable,
)


@override_settings(
    DEBUG=True,
    GOOGLE_OAUTH_CLIENT_ID="test-client-id",
    GOOGLE_OAUTH_CLIENT_SECRET="test-client-secret",
    GOOGLE_OAUTH_REDIRECT_URI="http://localhost:8000/api/accounts/google/callback/",
    GOOGLE_OAUTH_FRONTEND_URL="http://localhost:5173/auth/google/callback",
    STUDENT_STATUS_PROVIDER="",
)
class GoogleOAuthTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def begin_login(self):
        response = self.client.get("/api/accounts/google/login/")
        self.assertEqual(response.status_code, 302)
        params = parse_qs(urlparse(response["Location"]).query)
        return params, self.client.session

    def finish_login(self, params, session, claims):
        response_body = {"id_token": "mock-google-id-token"}
        with patch("accounts.google_auth.requests.post") as post, patch(
            "accounts.google_auth._verify_google_id_token", return_value=claims
        ):
            post.return_value.status_code = 200
            post.return_value.raise_for_status.return_value = None
            post.return_value.json.return_value = response_body
            return self.client.get(
                "/api/accounts/google/callback/",
                {"code": "mock-authorization-code", "state": params["state"][0]},
            )

    def test_oauth_start_uses_state_nonce_and_pkce(self):
        params, session = self.begin_login()
        stored = session["google_oauth_state"]

        self.assertEqual(params["state"], [stored["state"]])
        self.assertEqual(params["nonce"], [stored["nonce"]])
        self.assertEqual(params["code_challenge_method"], ["S256"])
        self.assertNotEqual(params["code_challenge"][0], stored["verifier"])

    def test_verified_google_user_is_created_as_general_without_student_provider(self):
        params, session = self.begin_login()
        response = self.finish_login(
            params,
            session,
            {
                "iss": "https://accounts.google.com",
                "sub": "google-user-001",
                "email": "general@example.com",
                "email_verified": True,
                "name": "General User",
                "nonce": session["google_oauth_state"]["nonce"],
            },
        )

        self.assertEqual(response.status_code, 302)
        # Akun Google baru wajib verifikasi OTP email: belum ada token maupun akun sebelum OTP dikonfirmasi.
        self.assertIn("otp_challenge=", response["Location"])
        self.assertIn("role=GENERAL", response["Location"])
        self.assertNotIn("access=", response["Location"])
        self.assertFalse(User.objects.filter(google_sub="google-user-001").exists())

    def test_unverified_email_is_rejected(self):
        params, session = self.begin_login()
        response = self.finish_login(
            params,
            session,
            {
                "iss": "https://accounts.google.com",
                "sub": "unverified-user",
                "email": "unverified@example.com",
                "email_verified": False,
                "nonce": session["google_oauth_state"]["nonce"],
            },
        )

        self.assertIn("error=oauth_identity_invalid", response["Location"])
        self.assertFalse(User.objects.filter(google_sub="unverified-user").exists())

    def test_state_mismatch_is_rejected_before_code_exchange(self):
        self.begin_login()
        with patch("accounts.google_auth.requests.post") as post:
            response = self.client.get(
                "/api/accounts/google/callback/",
                {"code": "unused-code", "state": "attacker-state"},
            )

        self.assertIn("error=oauth_state_invalid", response["Location"])
        post.assert_not_called()

    def test_token_exchange_failure_returns_safe_diagnostic_code(self):
        params, _session = self.begin_login()
        secret_like_error = "private-token-response-never-log-this"
        with patch(
            "accounts.google_auth.requests.post",
            side_effect=requests.Timeout(secret_like_error),
        ), patch("accounts.google_auth.logger.error") as log_error:
            response = self.client.get(
                "/api/accounts/google/callback/",
                {"code": "private-authorization-code", "state": params["state"][0]},
            )

        self.assertIn("error=oauth_token_exchange_failed", response["Location"])
        logged_text = " ".join(str(arg) for call in log_error.call_args_list for arg in call.args)
        self.assertNotIn(secret_like_error, logged_text)
        self.assertNotIn("private-authorization-code", logged_text)

    def test_authoritatively_verified_student_google_identity_is_linked(self):
        faculty = Faculty.objects.create(id="F1", nama_fakultas="Faculty")
        department = Department.objects.create(id="P1", fakultas=faculty, nama_prodi="Program")
        old_user = User.objects.create(
            id="old-student",
            nama="Student",
            password="!",
            nip_nim="NIM-1",
            role="STUDENT",
            email="student@example.com",
            student_email_verified=True,
        )
        Student.objects.create(
            nim="NIM-1",
            user=old_user,
            fakultas=faculty,
            prodi=department,
            tahun_akademik="2026/2027",
            tahun_masuk=2022,
        )
        params, session = self.begin_login()
        status_data = StudentStatus(
            verified=True,
            nim="NIM-1",
            nama="Verified Student",
            status_akademik="CUTI",
            semester_aktif=4,
            total_sks=80,
            total_sks_lulus=60,
            tahun_akademik="2026/2027",
            tahun_masuk=2022,
            status_pembayaran_ukt="BELUM_LUNAS",
            ipk_kumulatif=Decimal("3.10"),
            catatan_pelanggaran_etik=False,
            status_disiplin_kampus=True,
            status_beasiswa_aktif=False,
            prodi="Program",
            fakultas="Faculty",
        )
        claims = {
            "iss": "https://accounts.google.com",
            "sub": "google-student-001",
            "email": "student@example.com",
            "email_verified": True,
            "name": "Verified Student",
            "nonce": session["google_oauth_state"]["nonce"],
        }
        with patch("accounts.google_auth.resolve_student_status", return_value=status_data):
            response = self.finish_login(params, session, claims)

        self.assertEqual(response.status_code, 302)
        user = User.objects.get(google_sub="google-student-001")
        self.assertEqual(user.role, "STUDENT")
        self.assertEqual(user.nama, "Student")  # nama akun yang sudah ada tidak ditimpa dari Google
        self.assertEqual(user.account_origin, User.AccountOrigin.UNKNOWN)
        self.assertEqual(Student.objects.get(nim="NIM-1").user_id, user.pk)

    def test_existing_student_role_survives_temporary_provider_unavailability(self):
        faculty = Faculty.objects.create(id="F2", nama_fakultas="Faculty")
        department = Department.objects.create(id="P2", fakultas=faculty, nama_prodi="Program")
        user = User.objects.create(
            id="existing-google-student",
            nama="Student",
            password="!",
            nip_nim="NIM-2",
            role="STUDENT",
            email="student@example.com",
            google_sub="google-student-002",
        )
        Student.objects.create(
            nim="NIM-2",
            user=user,
            fakultas=faculty,
            prodi=department,
            tahun_akademik="2026/2027",
            tahun_masuk=2022,
        )
        params, session = self.begin_login()
        claims = {
            "iss": "https://accounts.google.com",
            "sub": "google-student-002",
            "email": "student@example.com",
            "email_verified": True,
            "name": "Student",
            "nonce": session["google_oauth_state"]["nonce"],
        }
        with patch(
            "accounts.google_auth.resolve_student_status",
            side_effect=StudentStatusProviderUnavailable("temporarily unavailable"),
        ):
            self.finish_login(params, session, claims)

        user.refresh_from_db()
        self.assertEqual(user.role, "STUDENT")


@override_settings(
    DEBUG=True,
    LOCAL_STUDENT_DEMO_MODE=True,
    STUDENT_STATUS_PROVIDER="accounts.student_status.LocalDemoStudentStatusProvider",
)
class LocalDemoGoogleStudentLinkTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.faculty = Faculty.objects.create(id="F-LOCAL", nama_fakultas="Demo Faculty")
        self.department = Department.objects.create(
            id="P-LOCAL",
            fakultas=self.faculty,
            nama_prodi="Demo Program",
        )
        self.student_user = User.objects.create(
            id="seed-student",
            nama="Seeded Student",
            password="!",
            nip_nim="NIM-LOCAL",
            role="STUDENT",
        )
        self.student = Student.objects.create(
            nim="NIM-LOCAL",
            user=self.student_user,
            fakultas=self.faculty,
            prodi=self.department,
            semester_aktif=6,
            tahun_akademik="2026/2027",
            tahun_masuk=2023,
            status_akademik="AKTIF",
            status_pembayaran_ukt="LUNAS",
            total_sks=80,
            total_sks_lulus=60,
            ipk_kumulatif=Decimal("3.25"),
        )
        self.lecturer_user = User.objects.create(
            id="seed-lecturer",
            nama="Demo Lecturer",
            password="!",
            nip_nim="NIP-LOCAL",
            role="LECTURER",
        )
        self.lecturer = Lecturer.objects.create(
            id="LECTURER-LOCAL",
            user=self.lecturer_user,
            fakultas=self.faculty,
            prodi=self.department,
        )
        self.course = Course.objects.create(
            kode_matkul="DEMO101",
            nama_matkul="Demo Course",
            sks=3,
            prodi=self.department,
        )
        StudentCourse.objects.create(
            student=self.student,
            course=self.course,
            lecturer=self.lecturer,
            semester_taken=1,
            tahun_akademik="2023/2024",
            status_krs="LULUS",
            ip=Decimal("3.50"),
        )
        self.google_user = User.objects.create(
            id="google-local-user",
            nama="Google User",
            password="!",
            nip_nim="GOOGLE-LOCAL",
            role="GENERAL",
            email="unrelated.personal@example.com",
            google_sub="google-sub-local",
        )
        self.client.force_authenticate(user=self.google_user)

    def test_demo_link_endpoint_is_permanently_disabled_and_does_not_move_seed_profile(self):
        response = self.client.post(
            "/api/accounts/google/student-link/",
            {"nim": "NIM-LOCAL"},
            format="json",
        )

        self.assertEqual(response.status_code, 410)
        self.google_user.refresh_from_db()
        self.student.refresh_from_db()
        self.student_user.refresh_from_db()
        self.assertEqual(self.google_user.role, "GENERAL")
        self.assertEqual(self.student.user_id, self.student_user.pk)
        self.assertEqual(self.student_user.role, "STUDENT")
        self.assertTrue(self.student_user.password.startswith("!"))

        data = LocalDemoStudentStatusProvider().get_student_status(
            google_sub=self.google_user.google_sub,
            email=self.google_user.email,
        )
        self.assertIsNone(data)

    def test_link_does_not_infer_student_status_from_email_domain(self):
        response = self.client.post(
            "/api/accounts/google/student-link/",
            {"nim": "NOT-IN-SEED"},
            format="json",
        )

        self.assertEqual(response.status_code, 410)
        self.google_user.refresh_from_db()
        self.assertEqual(self.google_user.role, "GENERAL")

    def test_demo_provider_reads_live_seed_status_including_leave(self):
        self.student.status_akademik = "CUTI"
        self.student.save(update_fields=["status_akademik"])
        self.client.post(
            "/api/accounts/google/student-link/",
            {"nim": "NIM-LOCAL"},
            format="json",
        )

        data = LocalDemoStudentStatusProvider().get_student_status(
            google_sub=self.google_user.google_sub,
            email=self.google_user.email,
        )
        self.assertIsNone(data)

    @override_settings(LOCAL_STUDENT_DEMO_MODE=False)
    def test_link_endpoint_is_disabled_without_explicit_demo_opt_in(self):
        response = self.client.post(
            "/api/accounts/google/student-link/",
            {"nim": "NIM-LOCAL"},
            format="json",
        )

        self.assertEqual(response.status_code, 410)
        self.assertEqual(self.student.user_id, self.student_user.pk)

    @override_settings(DEBUG=False)
    def test_demo_provider_fails_closed_outside_debug(self):
        self.client.post(
            "/api/accounts/google/student-link/",
            {"nim": "NIM-LOCAL"},
            format="json",
        )

        data = LocalDemoStudentStatusProvider().get_student_status(
            google_sub=self.google_user.google_sub,
            email=self.google_user.email,
        )
        self.assertIsNone(data)


@override_settings(
    DEBUG=True,
    GOOGLE_OAUTH_CLIENT_ID="test-client-id",
    GOOGLE_OAUTH_CLIENT_SECRET="test-client-secret",
    GOOGLE_OAUTH_DESKTOP_REDIRECT_URI="http://localhost:8000/api/accounts/google/desktop/callback/",
    STUDENT_STATUS_PROVIDER="",
)
class GoogleDesktopOAuthTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.verifier = "desktop-verifier-for-test-0123456789abcdefg"
        self.challenge = _pkce_challenge(self.verifier)

    def start_login(self):
        response = self.client.post(
            "/api/accounts/google/desktop/start/",
            {"code_challenge": self.challenge},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        params = parse_qs(urlparse(response.data["authorization_url"]).query)
        return response.data["state"], params

    def test_start_creates_google_pkce_flow_and_trusted_redirect(self):
        state, params = self.start_login()

        flow = cache.get(_cache_key("desktop-flow", state))
        self.assertEqual(params["state"], [state])
        self.assertEqual(
            params["redirect_uri"],
            ["http://localhost:8000/api/accounts/google/desktop/callback/"],
        )
        self.assertEqual(params["code_challenge"], [_pkce_challenge(flow["google_verifier"])])
        self.assertEqual(params["code_challenge_method"], ["S256"])
        self.assertEqual(flow["desktop_challenge"], self.challenge)

    def test_callback_returns_one_time_ticket_in_fragment_not_tokens(self):
        state, _params = self.start_login()
        flow = cache.get(_cache_key("desktop-flow", state))
        claims = {
            "iss": "https://accounts.google.com",
            "sub": "student-domain-only",
            "email": "student@students.uin-suka.ac.id",
            "email_verified": True,
            "name": "Student",
            "nonce": flow["nonce"],
        }
        with patch("accounts.google_auth.requests.post") as post, patch(
            "accounts.google_auth._verify_google_id_token",
            return_value=claims,
        ):
            post.return_value.status_code = 200
            post.return_value.raise_for_status.return_value = None
            post.return_value.json.return_value = {"id_token": "mock-id-token"}
            callback = self.client.get(
                "/api/accounts/google/desktop/callback/",
                {"code": "mock-code", "state": state},
            )

        self.assertTrue(callback["Location"].startswith("asura://auth/callback#"))
        fragment = parse_qs(urlparse(callback["Location"]).fragment)
        self.assertEqual(fragment["state"], [state])
        self.assertNotIn("access", fragment)
        self.assertNotIn("refresh", fragment)
        self.assertEqual(
            post.call_args.kwargs["data"]["redirect_uri"],
            "http://localhost:8000/api/accounts/google/desktop/callback/",
        )

        exchanged = self.client.post(
            "/api/accounts/google/desktop/exchange/",
            {"ticket": fragment["ticket"][0], "code_verifier": self.verifier},
            format="json",
        )
        self.assertEqual(exchanged.status_code, 200)
        self.assertTrue(exchanged.data["otp_required"])
        self.assertEqual(exchanged.data["role"], "GENERAL")
        self.assertEqual(exchanged.data["email"], claims["email"])
        self.assertNotIn("access", exchanged.data)

        replay = self.client.post(
            "/api/accounts/google/desktop/exchange/",
            {"ticket": fragment["ticket"][0], "code_verifier": self.verifier},
            format="json",
        )
        self.assertEqual(replay.status_code, 400)

    def test_ticket_rejects_wrong_pkce_verifier_without_consuming_ticket(self):
        state, _params = self.start_login()
        flow = cache.get(_cache_key("desktop-flow", state))
        claims = {
            "iss": "https://accounts.google.com",
            "sub": "google-user-pkce",
            "email": "general@example.com",
            "email_verified": True,
            "nonce": flow["nonce"],
        }
        with patch("accounts.google_auth.requests.post") as post, patch(
            "accounts.google_auth._verify_google_id_token",
            return_value=claims,
        ):
            post.return_value.status_code = 200
            post.return_value.raise_for_status.return_value = None
            post.return_value.json.return_value = {"id_token": "mock-id-token"}
            callback = self.client.get(
                "/api/accounts/google/desktop/callback/",
                {"code": "mock-code", "state": state},
            )

        ticket = parse_qs(urlparse(callback["Location"]).fragment)["ticket"][0]
        rejected = self.client.post(
            "/api/accounts/google/desktop/exchange/",
            {"ticket": ticket, "code_verifier": "wrong-verifier-012345678901234567890"},
            format="json",
        )
        self.assertEqual(rejected.status_code, 400)

        accepted = self.client.post(
            "/api/accounts/google/desktop/exchange/",
            {"ticket": ticket, "code_verifier": self.verifier},
            format="json",
        )
        self.assertEqual(accepted.status_code, 200)

    def test_desktop_callback_rejects_unknown_state_without_token_exchange(self):
        with patch("accounts.google_auth.requests.post") as post:
            response = self.client.get(
                "/api/accounts/google/desktop/callback/",
                {"code": "mock-code", "state": "unknown-state"},
            )

        self.assertIn("error=oauth_state_invalid", response["Location"])
        post.assert_not_called()


class KnownDefaultPasswordTests(TestCase):
    def test_seed_default_password_is_rejected_but_custom_password_works(self):
        from django.contrib.auth.hashers import make_password
        from accounts.backends import CustomUserAuthBackend

        User.objects.create(
            id="u-default-pw", nama="Dosen Seed", role="LECTURER",
            email="dosen.seed@example.com", password=make_password("asura123"),
        )
        User.objects.create(
            id="u-custom-pw", nama="Dosen Aman", role="LECTURER",
            email="dosen.aman@example.com", password=make_password("Rahasia-Kuat-77"),
        )
        backend = CustomUserAuthBackend()
        self.assertIsNone(backend.authenticate(None, username="dosen.seed@example.com", password="asura123"))
        self.assertIsNotNone(backend.authenticate(None, username="dosen.aman@example.com", password="Rahasia-Kuat-77"))
