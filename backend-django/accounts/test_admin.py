from django.test import TestCase
from django.core.management import call_command
from django.core.management.base import CommandError
from rest_framework.test import APIClient

from accounts.management.commands.seed_master_data import _upsert_user
from accounts.models import AdminAuditEvent, Department, Faculty, Lecturer, Student, User
from accounts.provenance import backfill_deterministic_seed_accounts
from surat.models import (
    AdminLifecycleStatus,
    ChatThread,
    SuratAuditLog,
    SuratEligibilityAttempt,
    SuratRequest,
    SuratStatus,
    SuratType,
)


class AdminDashboardApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create(
            id="admin-account",
            nama="CMS Admin",
            password="!",
            role="ADMIN",
            google_sub="admin-google-sub",
        )
        self.general = User.objects.create(
            id="general-account",
            nama="General Account",
            password="!",
            role="GENERAL",
        )
        self.faculty = Faculty.objects.create(id="F1", nama_fakultas="Faculty One")
        self.other_faculty = Faculty.objects.create(id="F2", nama_fakultas="Faculty Two")
        self.department = Department.objects.create(id="P1", fakultas=self.faculty, nama_prodi="Program One")
        self.other_department = Department.objects.create(
            id="P2", fakultas=self.other_faculty, nama_prodi="Program Two"
        )
        self.lecturer_user = User.objects.create(
            id="lecturer-account",
            nama="Lecturer One",
            password="!",
            nip_nim="1001",
            role="LECTURER",
        )
        self.lecturer = Lecturer.objects.create(
            id="L1",
            user=self.lecturer_user,
            fakultas=self.faculty,
            prodi=self.department,
            jabatan_struktural=["Dekan"],
        )
        self.other_lecturer_user = User.objects.create(
            id="lecturer-account-2",
            nama="Lecturer Two",
            password="!",
            nip_nim="1002",
            role="LECTURER",
        )
        self.other_lecturer = Lecturer.objects.create(
            id="L2",
            user=self.other_lecturer_user,
            fakultas=self.other_faculty,
            prodi=self.other_department,
        )

    def authenticate(self, user):
        self.client.force_authenticate(user=user)

    def test_non_admin_cannot_read_or_change_cms_data(self):
        self.authenticate(self.general)

        self.assertEqual(self.client.get("/api/accounts/admin/overview/").status_code, 403)
        self.assertEqual(
            self.client.patch("/api/accounts/admin/faculty-signatories/F1/", {"lecturer_id": "L1"}).status_code,
            403,
        )
        self.lecturer_user.refresh_from_db()
        self.assertEqual(self.lecturer_user.nama, "Lecturer One")

    def test_admin_can_change_lecturer_and_assign_only_same_faculty_signatory(self):
        self.authenticate(self.admin)

        response = self.client.patch(
            "/api/accounts/admin/lecturers/L1/",
            {"name": "New Lecturer Name", "title": "Dekan Fakultas"},
        )
        self.assertEqual(response.status_code, 200)
        self.lecturer_user.refresh_from_db()
        self.lecturer.refresh_from_db()
        self.assertEqual(self.lecturer_user.nama, "New Lecturer Name")
        self.assertEqual(self.lecturer.jabatan_struktural, ["Dekan Fakultas"])

        wrong_faculty = self.client.patch(
            "/api/accounts/admin/faculty-signatories/F1/",
            {"lecturer_id": self.other_lecturer.pk},
        )
        self.assertEqual(wrong_faculty.status_code, 400)
        self.faculty.refresh_from_db()
        self.assertIsNone(self.faculty.dekan_id)

        assigned = self.client.patch(
            "/api/accounts/admin/faculty-signatories/F1/",
            {"lecturer_id": self.lecturer.pk},
        )
        self.assertEqual(assigned.status_code, 200)
        self.faculty.refresh_from_db()
        self.assertEqual(self.faculty.dekan_id, self.lecturer.pk)

    def test_admin_can_manage_users_without_changing_role_or_deleting_history(self):
        self.authenticate(self.admin)
        created = self.client.post(
            "/api/accounts/admin/registrations/",
            {"name": "Managed User", "email": "managed@example.test"},
            format="json",
        )
        self.assertEqual(created.status_code, 201)
        managed = User.objects.get(pk=created.data["id"])
        self.assertEqual(managed.role, "GENERAL")
        self.assertEqual(managed.account_origin, User.AccountOrigin.ADMIN_CREATED)
        self.assertEqual(managed.password, "!")

        role_change = self.client.patch(
            f"/api/accounts/admin/users/{managed.pk}/",
            {"role": "ADMIN"},
            format="json",
        )
        self.assertEqual(role_change.status_code, 200)
        managed.refresh_from_db()
        self.assertEqual(managed.role, "ADMIN")
        revert = self.client.patch(
            f"/api/accounts/admin/users/{managed.pk}/",
            {"role": "GENERAL"},
            format="json",
        )
        self.assertEqual(revert.status_code, 200)
        managed.refresh_from_db()
        self.assertEqual(managed.role, "GENERAL")

        letter_type = SuratType.objects.create(
            kode_surat="USER-KEEP",
            nama_surat="Keep user reference",
            kategori="Surat",
        )
        request = SuratRequest.objects.create(account_user=managed, kode_surat=letter_type)
        # Menonaktifkan akun = PATCH is_active=false (DELETE kini hapus permanen dan wajib konfirmasi).
        deactivated = self.client.patch(
            f"/api/accounts/admin/users/{managed.pk}/",
            {"is_active": False, "reason": "Akun tidak lagi digunakan"},
            format="json",
        )
        self.assertEqual(deactivated.status_code, 200, getattr(deactivated, "data", None))
        managed.refresh_from_db()
        self.assertFalse(managed.is_active)
        self.assertEqual(SuratRequest.objects.get(pk=request.pk).account_user_id, managed.pk)
        self.assertTrue(AdminAuditEvent.objects.filter(target_id=managed.pk, action="USER_DEACTIVATED").exists())

        from accounts.authentication import CustomJWTAuthentication

        self.assertIsNone(CustomJWTAuthentication().get_user({"user_id": managed.pk}))

    def test_patch_google_linked_account_ignores_disabled_email_field_payload(self):
        self.authenticate(self.admin)
        linked_user = User.objects.create(
            id="google-linked-user",
            nama="Google Linked User",
            email="linked@example.test",
            password="!",
            role="GENERAL",
            google_sub="google-linked-sub",
        )

        # FormData.get("email") returns null when the disabled input is omitted.
        response = self.client.patch(
            f"/api/accounts/admin/users/{linked_user.pk}/",
            {"name": "Updated Linked User", "email": None},
            format="json",
        )

        self.assertEqual(response.status_code, 200, response.data)
        linked_user.refresh_from_db()
        self.assertEqual(linked_user.nama, "Updated Linked User")
        self.assertEqual(linked_user.email, "linked@example.test")

    def test_admin_can_create_and_deactivate_lecturer_without_deleting_profile(self):
        self.authenticate(self.admin)
        response = self.client.post(
            "/api/accounts/admin/lecturers/",
            {
                "name": "New Lecturer",
                "nip_nim": "9001",
                "title": "Koordinator",
                "faculty_id": self.faculty.pk,
                "department_id": self.department.pk,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        lecturer = Lecturer.objects.get(pk=response.data["id"])
        self.assertEqual(lecturer.user.account_origin, User.AccountOrigin.ADMIN_CREATED)

        self.client.patch(
            f"/api/accounts/admin/faculty-signatories/{self.faculty.pk}/",
            {"dean_id": lecturer.pk},
            format="json",
        )
        response = self.client.delete(
            f"/api/accounts/admin/lecturers/{lecturer.pk}/",
            {"reason": "Penugasan dosen berakhir"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        lecturer.refresh_from_db()
        lecturer.user.refresh_from_db()
        self.faculty.refresh_from_db()
        self.assertFalse(lecturer.user.is_active)
        self.assertIsNone(self.faculty.dekan_id)
        self.assertTrue(Lecturer.objects.filter(pk=lecturer.pk).exists())
        event = AdminAuditEvent.objects.get(target_id=lecturer.pk, action="LECTURER_DEACTIVATED")
        self.assertEqual(event.metadata["faculty_signatory_ids"], [self.faculty.pk])

    def test_letter_lifecycle_requires_reason_and_keeps_original_issuance(self):
        self.authenticate(self.admin)
        letter_type = SuratType.objects.create(
            kode_surat="LIFECYCLE",
            nama_surat="Lifecycle test",
            kategori="Surat",
        )
        request = SuratRequest.objects.create(
            account_user=self.general,
            kode_surat=letter_type,
            status=SuratStatus.SENT,
            nomor_surat_resmi="ASURA-TEST-9",
        )
        url = f"/api/accounts/admin/surat/{request.pk}/lifecycle/"
        missing_reason = self.client.patch(url, {"action": "VOID"}, format="json")
        self.assertEqual(missing_reason.status_code, 400)

        voided = self.client.patch(
            url,
            {"action": "VOID", "reason": "Diterbitkan pada akun yang salah"},
            format="json",
        )
        self.assertEqual(voided.status_code, 200)
        request.refresh_from_db()
        self.assertEqual(request.status, SuratStatus.SENT)
        self.assertEqual(request.nomor_surat_resmi, "ASURA-TEST-9")
        self.assertEqual(request.admin_lifecycle_status, AdminLifecycleStatus.VOIDED)
        self.assertTrue(SuratAuditLog.objects.filter(surat_request=request, action__startswith="VOID:").exists())
        self.assertTrue(AdminAuditEvent.objects.filter(target_id=str(request.pk), action="ADMIN_VOID").exists())

    def test_admin_can_set_all_faculty_signatory_roles_and_program_head(self):
        self.authenticate(self.admin)
        response = self.client.patch(
            f"/api/accounts/admin/faculty-signatories/{self.faculty.pk}/",
            {"dean_id": self.lecturer.pk, "vice_dean_1_id": self.lecturer.pk},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.faculty.refresh_from_db()
        self.assertEqual(self.faculty.dekan_id, self.lecturer.pk)
        self.assertEqual(self.faculty.wadek_1_id, self.lecturer.pk)
        head_response = self.client.patch(
            f"/api/accounts/admin/department-signatories/{self.department.pk}/",
            {"lecturer_id": self.lecturer.pk},
            format="json",
        )
        self.assertEqual(head_response.status_code, 200)
        self.department.refresh_from_db()
        self.assertEqual(self.department.kaprodi_id, self.lecturer.pk)


    def test_registration_api_exposes_explicit_account_provenance(self):
        self.general.account_origin = User.AccountOrigin.APP_REGISTRATION
        self.general.save(update_fields=["account_origin"])
        self.other_lecturer_user.account_origin = User.AccountOrigin.SEED_IMPORT
        self.other_lecturer_user.save(update_fields=["account_origin"])
        legacy = User.objects.create(
            id="legacy-unknown",
            nama="Legacy Account",
            password="!",
            role="GENERAL",
        )

        self.authenticate(self.admin)
        response = self.client.get("/api/accounts/admin/registrations/")

        self.assertEqual(response.status_code, 200)
        origins = {row["id"]: row["account_origin"] for row in response.data}
        self.assertEqual(origins[self.general.pk], User.AccountOrigin.APP_REGISTRATION)
        self.assertEqual(origins[self.other_lecturer_user.pk], User.AccountOrigin.SEED_IMPORT)
        self.assertEqual(origins[legacy.pk], User.AccountOrigin.UNKNOWN)

    def test_admin_data_rows_include_associated_account_provenance(self):
        self.other_lecturer_user.account_origin = User.AccountOrigin.SEED_IMPORT
        self.other_lecturer_user.save(update_fields=["account_origin"])
        self.general.account_origin = User.AccountOrigin.APP_REGISTRATION
        self.general.save(update_fields=["account_origin"])
        letter_type = SuratType.objects.create(
            kode_surat="ORIGIN-TEST",
            nama_surat="Provenance Letter",
            kategori="Surat",
        )
        request = SuratRequest.objects.create(
            account_user=self.general,
            kode_surat=letter_type,
            status=SuratStatus.APPROVED,
            nomor_surat_resmi="ASURA-TEST-1",
        )
        SuratEligibilityAttempt.objects.create(
            user=self.general,
            kode_surat=letter_type.pk,
            reason="Not eligible.",
        )

        self.authenticate(self.admin)
        lecturer_response = self.client.get("/api/accounts/admin/lecturers/")
        signatory_response = self.client.get("/api/accounts/admin/faculty-signatories/")
        history_response = self.client.get("/api/accounts/admin/surat/history/")
        denial_response = self.client.get("/api/accounts/admin/eligibility-denials/")

        lecturer_rows = {row["id"]: row for row in lecturer_response.data}
        signatory_rows = {row["id"]: row for row in signatory_response.data["lecturers"]}
        self.assertEqual(lecturer_rows[self.other_lecturer.pk]["account_origin"], User.AccountOrigin.SEED_IMPORT)
        self.assertEqual(signatory_rows[self.other_lecturer.pk]["account_origin"], User.AccountOrigin.SEED_IMPORT)
        self.assertEqual(history_response.data[0]["id"], request.pk)
        self.assertEqual(history_response.data[0]["account_origin"], User.AccountOrigin.APP_REGISTRATION)
        self.assertEqual(denial_response.data[0]["account_origin"], User.AccountOrigin.APP_REGISTRATION)

    def test_seed_import_marks_new_records_without_reclassifying_legacy_or_app_accounts(self):
        created = _upsert_user("SEED-1003", "Seed Lecturer", "LECTURER")
        legacy = User.objects.create(
            id="legacy-seed-unknown",
            nama="Legacy Seed Candidate",
            password="!",
            role="STUDENT",
            nip_nim="SEED-1004",
        )
        app_created = User.objects.create(
            id="app-seed-candidate",
            nama="App Account",
            password="!",
            role="STUDENT",
            nip_nim="SEED-1005",
            account_origin=User.AccountOrigin.APP_REGISTRATION,
        )

        _upsert_user("SEED-1004", "Updated Seed Name", "STUDENT")
        _upsert_user("SEED-1005", "App Account Updated", "STUDENT")

        created.refresh_from_db()
        legacy.refresh_from_db()
        app_created.refresh_from_db()
        self.assertEqual(created.account_origin, User.AccountOrigin.SEED_IMPORT)
        self.assertEqual(legacy.account_origin, User.AccountOrigin.UNKNOWN)
        self.assertEqual(app_created.account_origin, User.AccountOrigin.APP_REGISTRATION)

    def test_provenance_backfill_only_marks_exact_seed_fingerprints(self):
        seed_user = User.objects.create(
            id="U-9002",
            nama="Legacy Seed Candidate",
            password="!",
            role="GENERAL",
            nip_nim="9002",
        )
        Lecturer.objects.create(
            id="L-9002",
            user=seed_user,
            fakultas=self.faculty,
            prodi=self.department,
        )
        ambiguous = User.objects.create(
            id="old-9003",
            nama="Legacy Account",
            password="!",
            role="STUDENT",
            nip_nim="9003",
        )
        registered = User.objects.create(
            id="U-9004",
            nama="App account",
            password="!",
            role="GENERAL",
            nip_nim="9004",
            account_origin=User.AccountOrigin.APP_REGISTRATION,
        )
        Student.objects.create(
            nim="9004",
            user=registered,
            fakultas=self.faculty,
            prodi=self.department,
            tahun_akademik="2026/2027",
            tahun_masuk=2026,
        )

        self.assertEqual(backfill_deterministic_seed_accounts(), 1)
        seed_user.refresh_from_db()
        ambiguous.refresh_from_db()
        registered.refresh_from_db()
        self.assertEqual(seed_user.account_origin, User.AccountOrigin.SEED_IMPORT)
        self.assertEqual(ambiguous.account_origin, User.AccountOrigin.UNKNOWN)
        self.assertEqual(registered.account_origin, User.AccountOrigin.APP_REGISTRATION)

    def test_denials_are_reported_separately_from_issued_letters(self):
        self.authenticate(self.admin)
        letter_type = SuratType.objects.create(
            kode_surat="TEST",
            nama_surat="Test Letter",
            kategori="Surat",
        )
        ChatThread.objects.create(user=self.general)
        SuratEligibilityAttempt.objects.create(
            user=self.general,
            kode_surat=letter_type.pk,
            reason="Academic status is not verified.",
        )

        denials = self.client.get("/api/accounts/admin/eligibility-denials/")
        issued = self.client.get("/api/accounts/admin/surat/issued/")
        history = self.client.get("/api/accounts/admin/surat/history/")
        overview = self.client.get("/api/accounts/admin/overview/")

        self.assertEqual(denials.status_code, 200)
        self.assertEqual(len(denials.data), 1)
        self.assertEqual(denials.data[0]["status"], "ELIGIBILITY_DENIED")
        self.assertFalse(denials.data[0]["issued"])
        self.assertEqual(issued.data, [])
        self.assertEqual(history.data, [])
        self.assertEqual(overview.data["eligibility_denied_7d"], 1)
        self.assertEqual(overview.data["chat_threads_7d"], 1)
        self.assertEqual(SuratRequest.objects.count(), 0)

    def test_admin_provisioning_requires_an_existing_google_linked_account(self):
        self.general.google_sub = "verified-google-sub"
        self.general.email = "general@example.com"
        self.general.save(update_fields=["google_sub", "email"])

        call_command("provision_asura_admin", email="general@example.com")

        self.general.refresh_from_db()
        self.assertEqual(self.general.role, "ADMIN")

    def test_admin_provisioning_rejects_an_unlinked_account(self):
        self.general.email = "general@example.com"
        self.general.save(update_fields=["email"])
        with self.assertRaises(CommandError):
            call_command("provision_asura_admin", email="general@example.com")

        self.general.refresh_from_db()
        self.assertEqual(self.general.role, "GENERAL")
