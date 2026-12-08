"""Uji regresi keamanan: escape HTML surat, blokir fetch jarak jauh PDF, batas lampiran, verifikasi surat batal."""
import io
import os
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from accounts.models import Department, Faculty, Student, User
from surat.models import SuratRequest, SuratStatus, SuratType, TteSignature
from surat.services.pdf_generator_safe import (
    clean_letter_body_text,
    generate_and_save_official_pdf,
    safe_pdf_link_callback,
)


class PdfHtmlInjectionTests(SimpleTestCase):
    def test_body_text_is_escaped_but_bold_markup_still_works(self):
        out = clean_letter_body_text("<script>alert(1)</script> **tebal** & lain")
        self.assertNotIn("<script>", out)
        self.assertIn("&lt;script&gt;", out)
        self.assertIn("<b>tebal</b>", out)
        self.assertIn("&amp; lain", out)

    def test_link_callback_blocks_remote_and_allows_data_uri(self):
        data_uri = "data:image/png;base64,AAAA"
        self.assertEqual(safe_pdf_link_callback(data_uri), data_uri)
        for evil in ("http://evil.example/x.png", "https://169.254.169.254/latest/meta-data", "file:///etc/passwd", "/etc/passwd"):
            self.assertTrue(safe_pdf_link_callback(evil).startswith("data:image/gif"), evil)

    def test_user_supplied_fields_are_escaped_in_official_pdf_html(self):
        captured = []
        import xhtml2pdf.pisa as pisa_mod

        orig = pisa_mod.CreatePDF

        def _spy(html_doc, *args, **kwargs):
            captured.append((html_doc, kwargs))
            return orig(html_doc, *args, **kwargs)

        ctx = {
            "id": 9921,
            "surat_request_id": 9921,
            "kode_surat": "SK-MK",
            "nomor_surat": "777/Un.02/TST/KM.00.4/12/2026",
            "nama_surat": "Surat Keterangan Masih Kuliah",
            "nama_mahasiswa": "<img src='http://evil.example/p.png'>Evil",
            "nim": "23106050099",
            "program_studi": "Informatika",
            "fakultas": "Sains dan Teknologi",
            "semester_aktif": "7",
            "tahun_akademik": "2026/2027",
            "final_approved_content": "Isi <iframe src='http://evil.example'></iframe> aman.",
            "signature_mode": "barcode",
            "qr_verification_code": "https://example.test/surat/verify/qr9921/",
            "nama_penandatangan": "Prof. <b>Dekan</b>",
            "nip_penandatangan": "197501012000032001",
            "jabatan_penandatangan": "Dekan Fakultas Sains dan Teknologi",
        }
        gen_dir = os.path.join(settings.BASE_DIR, "media", "generated_pdf")
        paths = [os.path.join(gen_dir, "surat_9921.pdf"), os.path.join(gen_dir, "surat_777_Un.02_TST_KM.00.4_12_2026.pdf")]
        try:
            with patch("xhtml2pdf.pisa.CreatePDF", side_effect=_spy):
                generate_and_save_official_pdf(ctx)
            html_doc, kwargs = captured[0]
            self.assertNotIn("<img src='http://evil.example", html_doc)
            self.assertNotIn("<iframe", html_doc)
            self.assertNotIn("<b>Dekan</b>", html_doc)
            self.assertIn("&lt;img", html_doc)
            self.assertIs(kwargs.get("link_callback"), safe_pdf_link_callback)
        finally:
            for p in paths:
                if os.path.exists(p):
                    os.remove(p)


class ChatAttachmentLimitTests(TestCase):
    def setUp(self):
        from surat.models import ChatThread

        self.client = APIClient()
        self.user = User.objects.create(id="u-sec-1", nama="Umum Uji", role="GENERAL", email="umum.sec@example.com", password="!")
        self.thread = ChatThread.objects.create(user=self.user)
        self.client.force_authenticate(user=self.user)
        self.url = f"/api/surat/chat/{self.thread.id}/"

    def _file(self, name, ctype, size=10):
        from django.core.files.uploadedfile import SimpleUploadedFile

        return SimpleUploadedFile(name, b"x" * size, content_type=ctype)

    def test_rejects_too_many_attachments(self):
        files = [self._file(f"a{i}.pdf", "application/pdf") for i in range(6)]
        res = self.client.post(self.url, {"message": "halo", "attachments": files}, format="multipart")
        self.assertEqual(res.status_code, 400)

    def test_rejects_executable_or_wrong_type(self):
        res = self.client.post(self.url, {"message": "halo", "attachments": [self._file("evil.exe", "application/octet-stream")]}, format="multipart")
        self.assertEqual(res.status_code, 400)

    def test_rejects_oversized_attachment(self):
        big = self._file("big.pdf", "application/pdf", size=11 * 1024 * 1024)
        res = self.client.post(self.url, {"message": "halo", "attachments": [big]}, format="multipart")
        self.assertEqual(res.status_code, 400)

    def test_rejects_overlong_message(self):
        res = self.client.post(self.url, {"message": "a" * 4001}, format="json")
        self.assertEqual(res.status_code, 400)


class VerifyVoidedLetterTests(TestCase):
    def test_voided_letter_is_reported_as_revoked(self):
        from surat.services.campus_catalog import ensure_campus_surat_types

        ensure_campus_surat_types(force=True)
        faculty = Faculty.objects.create(id="FST-SEC", nama_fakultas="Fakultas Sains dan Teknologi")
        dept = Department.objects.create(id="FST-IF-SEC", fakultas=faculty, nama_prodi="Informatika")
        user = User.objects.create(id="u-sec-2", nama="Mhs Uji", nip_nim="23106050098", role="STUDENT", email="mhs.sec@student.uin-suka.ac.id", password="!")
        student = Student.objects.create(user=user, nim="23106050098", fakultas=faculty, prodi=dept, semester_aktif=5, tahun_akademik="2026/2027", tahun_masuk=2023)
        req = SuratRequest.objects.create(
            student=student,
            kode_surat=SuratType.objects.get(kode_surat="SK-MK"),
            nomor_surat_resmi="001/TST",
            final_approved_content="Isi.",
            status=SuratStatus.APPROVED,
        )
        TteSignature.objects.create(surat_request=req, hash_document="h", token="tok-valid")
        client = APIClient()
        ok = client.get("/api/surat/verify/tok-valid/")
        self.assertEqual(ok.data["status"], "VALID")
        req.admin_lifecycle_status = "VOIDED"
        req.save(update_fields=["admin_lifecycle_status"])
        res = client.get("/api/surat/verify/tok-valid/")
        self.assertEqual(res.data["status"], "REVOKED")


class LecturerPrivacyTests(TestCase):
    def test_lecturer_does_not_get_chat_excerpt_or_attachment_text_of_others(self):
        from rest_framework.test import APIRequestFactory
        from surat.serializers import SuratRequestDetailSerializer
        from types import SimpleNamespace

        owner = SimpleNamespace(pk="owner-1")
        viewer = SimpleNamespace(pk="lec-1", role="LECTURER")
        req_obj = SimpleNamespace(account_user_id="owner-1", requester_lecturer=None)
        ser = SuratRequestDetailSerializer()
        ser._context = {"request": SimpleNamespace(user=viewer)}
        base = {"user_prompt_context": "pesan mahasiswa", "payload_data": {"keperluan": "x", "_lampiran_konteks": "isi poster"}}
        from rest_framework import serializers as drf
        with patch.object(drf.ModelSerializer, "to_representation", return_value=dict(base)):
            out = ser.to_representation(req_obj)
        self.assertIsNone(out["user_prompt_context"])
        self.assertNotIn("_lampiran_konteks", out["payload_data"])
        self.assertEqual(out["payload_data"]["keperluan"], "x")
