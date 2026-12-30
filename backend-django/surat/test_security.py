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


class DocumentIntegrityTests(TestCase):
    BODY = (
        "Dengan ini menerangkan bahwa Faris Jihadi Hanif Lubis adalah mahasiswa aktif pada semester ini. "
        "Surat ini dibuat untuk keperluan pengajuan beasiswa kampus."
    )

    def _pdf(self, text):
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen import canvas

        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=A4)
        y = 800
        for line in text.split("\n"):
            c.drawString(50, y, line)
            y -= 16
        c.save()
        return buf.getvalue()

    def setUp(self):
        self.faculty = Faculty.objects.create(id="F-INT", nama_fakultas="Sains")
        self.dept = Department.objects.create(id="P-INT", fakultas=self.faculty, nama_prodi="Informatika")
        user = User.objects.create(id="u-int", nama="Faris", role="STUDENT", password="!", nip_nim="N-INT")
        stu = Student.objects.create(nim="N-INT", user=user, fakultas=self.faculty, prodi=self.dept, semester_aktif=5, tahun_masuk=2022, tahun_akademik="2026/2027")
        stype = SuratType.objects.create(kode_surat="SK-MK", nama_surat="SK Masih Kuliah")
        self.req = SuratRequest.objects.create(
            student=stu, kode_surat=stype, status=SuratStatus.APPROVED,
            nomor_surat_resmi="014/Un.02/TST/12/2026", final_approved_content=self.BODY,
        )
        TteSignature.objects.create(surat_request=self.req, hash_document="h", token="tok-int")
        self.client = APIClient()

    def _post(self, raw):
        from django.core.files.uploadedfile import SimpleUploadedFile

        f = SimpleUploadedFile("surat.pdf", raw, content_type="application/pdf")
        return self.client.post("/api/surat/verify/tok-int/document/", {"file": f}, format="multipart")

    def test_original_pdf_matches_even_with_different_line_breaks(self):
        text = "Nomor: 014/Un.02/TST/12/2026\n" + self.BODY.replace(". ", ".\n").replace("adalah ", "adalah\n")
        res = self._post(self._pdf(text))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data["status"], "MATCH", res.data)

    def test_modified_body_is_detected(self):
        text = "Nomor: 014/Un.02/TST/12/2026\n" + self.BODY.replace("beasiswa kampus", "pinjaman bank besar")
        res = self._post(self._pdf(text))
        self.assertEqual(res.data["status"], "MISMATCH")

    def test_changed_number_is_detected(self):
        text = "Nomor: 999/Un.02/TST/12/2026\n" + self.BODY
        res = self._post(self._pdf(text))
        self.assertEqual(res.data["status"], "MISMATCH")
        self.assertFalse(res.data["nomor_match"])

    def test_rejects_non_pdf_and_unknown_token(self):
        self.assertEqual(self._post(b"bukan pdf").status_code, 400)
        from django.core.files.uploadedfile import SimpleUploadedFile

        f = SimpleUploadedFile("a.pdf", b"%PDF-1.4", content_type="application/pdf")
        res = self.client.post("/api/surat/verify/palsu/document/", {"file": f}, format="multipart")
        self.assertEqual(res.status_code, 404)


class DraftingQueueTests(TestCase):
    def test_workers_are_bounded_and_extra_jobs_wait(self):
        import threading
        import time
        from surat import views

        running, peak, lock = [0], [0], threading.Lock()
        done = threading.Event()

        def job(i):
            with lock:
                running[0] += 1
                peak[0] = max(peak[0], running[0])
            time.sleep(0.05)
            with lock:
                running[0] -= 1

        futures = [views._enqueue_drafting(job, i=i) for i in range(views._DRAFTING_MAX_WORKERS * 3)]
        for f in futures:
            f.result(timeout=10)
        self.assertLessEqual(peak[0], views._DRAFTING_MAX_WORKERS)
        self.assertEqual(running[0], 0)

    def test_failing_job_does_not_break_queue(self):
        from surat import views

        def boom():
            raise RuntimeError("x")

        views._enqueue_drafting(boom).result(timeout=5)
        self.assertEqual(views._enqueue_drafting(lambda: 1).result(timeout=5), None)


class DateYearAndIntentTests(TestCase):
    def test_explicit_year_overrides_wrong_llm_year(self):
        from surat.services.chat_workflow import normalize_and_validate_date_slot
        msg = "magang 5 Januari sampai 5 April 2027"
        self.assertEqual(normalize_and_validate_date_slot("2026-01-05", msg), "2027-01-05")
        self.assertEqual(normalize_and_validate_date_slot("2026-04-05", msg), "2027-04-05")

    def test_relative_next_month_keeps_next_year(self):
        from datetime import date
        from unittest import mock
        from surat.services.chat_workflow import normalize_and_validate_date_slot
        with mock.patch("django.utils.timezone.localdate", return_value=date(2026, 12, 8)), \
                mock.patch("surat.services.chat_workflow.get_current_year", return_value=2026):
            out = normalize_and_validate_date_slot("2027-01-01", "mulai bulan depan selama 3 bulan 1 januari")
        self.assertEqual(out, "2027-01-01")

    def test_single_generic_word_does_not_pick_official_letter(self):
        from surat.services.detect_intent import detect_intent_dynamically
        self.assertNotEqual(
            detect_intent_dynamically("buatkan surat maaf karena telat ngumpulin tugas"), "SI-TL"
        )


class CustomLetterAndTteTests(TestCase):
    def test_sanitize_replaces_odd_hyphens(self):
        from surat.services.custom_letter_ai import sanitize_pdf_text
        self.assertEqual(sanitize_pdf_text("semester ke‑7 alat–alat"), "semester ke-7 alat-alat")

    def test_strip_removes_duplicate_salutation(self):
        from surat.services.custom_letter_ai import _strip_redundant_header_footer
        out = _strip_redundant_header_footer("Kepada Yth. Bapak HRD\nYth. Bapak HRD\nSaya melamar posisi desainer.")
        self.assertEqual(out, "Saya melamar posisi desainer.")

    def test_tte_question_gets_fixed_answer(self):
        from surat.services.route_intent import route_intent_with_ai, IntentCategoryEnum
        r = route_intent_with_ai("bagaimana cara verifikasi TTE pada surat?")
        self.assertEqual(r.category, IntentCategoryEnum.GREETING_OR_CHITCHAT)
        self.assertIn("QR Code", r.explanation_or_response)
        self.assertIn("/verify", r.explanation_or_response)
        self.assertIn("Tanda Tangan Elektronik", r.explanation_or_response)

    def test_tte_answer_reaches_chat_user(self):
        from surat.services.route_intent import route_intent_with_ai
        r = route_intent_with_ai("cara verifikasi TTE gimana?")
        self.assertIn("/verify/", r.explanation_or_response)


class GroundingTests(TestCase):
    def test_grounding_returns_draft_when_llm_unavailable(self):
        from unittest import mock
        from surat.services import custom_letter_ai as m
        with mock.patch("surat.services.llm_client.has_any_llm_api_key", return_value=False):
            self.assertEqual(m.ground_letter_to_facts("Saya melamar.", "Maksud: lamaran"), "Saya melamar.")

    def test_grounding_uses_revision_and_rejects_tiny_output(self):
        from unittest import mock
        from types import SimpleNamespace
        from surat.services import custom_letter_ai as m
        draft = "Saya melamar sebagai desainer. Saya menguasai Figma dan Adobe XD dengan baik sekali."
        with mock.patch("surat.services.llm_client.has_any_llm_api_key", return_value=True), \
                mock.patch("surat.services.llm_client.generate_llm_response",
                           return_value=SimpleNamespace(text="Saya melamar sebagai desainer.")):
            self.assertEqual(m.ground_letter_to_facts(draft, "Maksud: lamaran desainer"), "Saya melamar sebagai desainer.")
        with mock.patch("surat.services.llm_client.has_any_llm_api_key", return_value=True), \
                mock.patch("surat.services.llm_client.generate_llm_response",
                           return_value=SimpleNamespace(text="x")):
            self.assertEqual(m.ground_letter_to_facts(draft, "Maksud: lamaran desainer"), draft)


class RecipientExtractionTests(TestCase):
    FIELDS = [{"field": "instansi_tujuan"}, {"field": "judul_surat"}, {"field": "keperluan_surat"}]

    def _extract(self, msg):
        from surat.services.chat_workflow import extract_composite_slots_deterministically
        return extract_composite_slots_deterministically(msg, self.FIELDS, {})

    def test_untuk_bapak_is_recognized_as_recipient(self):
        out = self._extract("buatkan surat undangan rapat himpunan untuk Bapak Agung, hari Senin 14 Desember 2026")
        self.assertEqual(out.get("instansi_tujuan"), "Bapak Agung")

    def test_ke_pak_still_works(self):
        out = self._extract("buat surat izin sakit ke Pak Agung karena demam")
        self.assertEqual(out.get("instansi_tujuan"), "Pak Agung")

    def test_untuk_keperluan_is_not_a_recipient(self):
        out = self._extract("buatkan surat pernyataan untuk keperluan beasiswa")
        self.assertNotIn("instansi_tujuan", out)
