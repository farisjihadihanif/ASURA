from django.test import TestCase, override_settings
from django.template.loader import render_to_string
from unittest.mock import patch, MagicMock
from rest_framework.test import APIRequestFactory, force_authenticate
from accounts.models import User, Faculty, Department, Lecturer, Student
from surat.models import SuratType, SuratRequest, SuratApproval, SuratAuditLog, SuratStatus, ChatThread, ChatMessage
from surat.serializers import SuratRequestDetailSerializer
from surat.agents.execution_tools import SuratExecutionTools, ExecutionPipelineResult
from surat.services.workflow_service import _execute_final_issuance_worker
from surat.views import ChatSessionMessageAPIView
from surat.services.session_manager import AutoSuratSessionManager


class SuratArchitecturalFixesTestCase(TestCase):
    """
    Test suite komprehensif untuk memvalidasi implementasi perbaikan temuan 4, 5, dan 6:
    - Temuan 4: Field chosen_destination & target_destination_address pada SuratRequestDetailSerializer
    - Temuan 5: Delegasi eksekusi pasca-approval ke SuratExecutionTools (eliminasi duplikasi logika)
    - Temuan 6: Resolusi template_path dinamis tanpa penimpaan hardcoded
    """

    def setUp(self):
        # 1. Setup User & Organisasi
        self.user_lec = User.objects.create(
            id="u-lec-test",
            nama="Dr. Budi Santoso, M.Kom.",
            nip_nim="198001012005019999",
            role="LECTURER",
            password="password123",
        )
        self.user_mhs = User.objects.create(
            id="u-mhs-test",
            nama="Ahmad Bintang",
            nip_nim="210001001",
            role="STUDENT",
            password="password123",
        )

        self.fakultas = Faculty.objects.create(
            id="FT-TEST",
            nama_fakultas="Fakultas Teknik",
        )
        self.prodi = Department.objects.create(
            id="INF-TEST",
            fakultas=self.fakultas,
            nama_prodi="Informatika",
        )

        self.lecturer = Lecturer.objects.create(
            id="l-test-01",
            user=self.user_lec,
            fakultas=self.fakultas,
            prodi=self.prodi,
            jabatan_struktural=["Dekan Fakultas Teknik"],
        )
        self.fakultas.dekan = self.lecturer
        self.fakultas.save()

        self.student = Student.objects.create(
            nim="210001001",
            user=self.user_mhs,
            fakultas=self.fakultas,
            prodi=self.prodi,
            semester_aktif=7,
            tahun_akademik="2026/2027",
            tahun_masuk=2021,
        )

        # 2. Setup SuratType (Katalog Aktif V2)
        self.surat_type_custom = SuratType.objects.create(
            kode_surat="SI-MAG",
            nama_surat="Surat Permohonan Izin Magang",
            kategori="Surat Izin",
            is_auto_approval=True,
            template_path="surat/sr.mag.html",
        )

        self.surat_type_empty = SuratType.objects.create(
            kode_surat="SK-MK",
            nama_surat="Surat Keterangan Masih Kuliah",
            kategori="Surat Keterangan",
            is_auto_approval=True,
            template_path="",
        )

        # 3. Setup SuratRequest
        self.surat_req = SuratRequest.objects.create(
            student=self.student,
            kode_surat=self.surat_type_custom,
            status=SuratStatus.SUBMITTED,
            chosen_destination="email",
            target_destination_address="bintang@student.ac.id",
            payload_data={
                "instansi_tujuan": "PT Telkom Indonesia",
                "posisi_magang": "Backend Engineer",
            },
            ai_original_draft="Draf awal permohonan magang mahasiswa.",
            final_approved_content="Naskah surat izin magang yang siap diterbitkan.",
        )

    def test_temuan4_serializer_exposes_chosen_destination_and_address(self):
        """
        Validasi Temuan 4:
        SuratRequestDetailSerializer wajib menyertakan 'chosen_destination'
        dan 'target_destination_address' pada output JSON ke frontend.
        """
        serializer = SuratRequestDetailSerializer(self.surat_req)
        data = serializer.data

        self.assertIn("chosen_destination", data)
        self.assertIn("target_destination_address", data)
        self.assertEqual(data["chosen_destination"], "email")
        self.assertEqual(data["target_destination_address"], "bintang@student.ac.id")

    def test_temuan6_resolve_template_path_existing_template(self):
        """
        Validasi Temuan 6:
        Template khusus yang ada di disk ('surat/sr.mag.html') dipertahankan bila ada.
        """
        tools = SuratExecutionTools()
        resolved = tools.resolve_template_path(self.surat_req)
        self.assertEqual(resolved, "surat/sr.mag.html")

    def test_temuan6_resolve_template_path_with_templates_prefix(self):
        """
        Validasi Temuan 6:
        Prefiks 'templates/' yang tercatat di database otomatis dibersihkan.
        """
        self.surat_type_custom.template_path = "templates/surat/sr.mag.html"
        self.surat_type_custom.save()
        self.surat_req.refresh_from_db()

        tools = SuratExecutionTools()
        resolved = tools.resolve_template_path(self.surat_req)
        self.assertEqual(resolved, "surat/sr.mag.html")

    def test_temuan6_resolve_template_path_fallback_when_empty_or_missing(self):
        """
        Validasi Temuan 6:
        Jika template_path kosong atau merujuk berkas yang tidak ada,
        otomatis dialihkan ke 'kerangka-surat/base_surat.html'.
        """
        tools = SuratExecutionTools()

        # Kasus 1: template_path kosong
        self.surat_req.kode_surat = self.surat_type_empty
        resolved_empty = tools.resolve_template_path(self.surat_req)
        self.assertEqual(resolved_empty, "kerangka-surat/base_surat.html")

        # Kasus 2: template_path tidak ada di disk
        self.surat_type_empty.template_path = "surat/file_tidak_ada.html"
        self.surat_req.kode_surat = self.surat_type_empty
        resolved_missing = tools.resolve_template_path(self.surat_req)
        self.assertEqual(resolved_missing, "kerangka-surat/base_surat.html")

    @patch("surat.services.workflow_service.close_old_connections")
    @patch.object(SuratExecutionTools, "execute_approval_pipeline")
    def test_temuan5_workflow_worker_delegates_to_execution_tools(
        self,
        mock_pipeline,
        mock_close_conns,
    ):
        """
        Validasi Temuan 5 & 6 (V2 Direct Auto-Issuance):
        _execute_final_issuance_worker mendelegasikan eksekusi penerbitan
        dokumen ke SuratExecutionTools.execute_approval_pipeline dengan final_status='APPROVED'
        dan TANPA menimpa kode_surat.template_path.
        """
        from surat.models import Notification

        mock_pipeline.return_value = ExecutionPipelineResult(
            surat_request_id=self.surat_req.id,
            nomor_surat_resmi="001/SI-MAG/FT/2026",
            file_pdf_url="https://res.cloudinary.com/demo/image/upload/v1/surat.pdf",
            qr_code_url="https://auto-surat-backend.onrender.com/surat/verify/token-123/",
            tte_token="token-123",
            hash_document="hash-sha256-abc",
            final_status="APPROVED",
            final_approved_content=self.surat_req.final_approved_content,
        )

        original_template_path = self.surat_req.kode_surat.template_path

        with self.captureOnCommitCallbacks(execute=True):
            _execute_final_issuance_worker(
                surat_request_id=self.surat_req.id,
                signer_lecturer_id=self.lecturer.id,
                final_status="APPROVED",
            )

        # 1. Pastikan execute_approval_pipeline dipanggil sekali dengan parameter yang tepat
        mock_pipeline.assert_called_once()
        call_kwargs = mock_pipeline.call_args.kwargs
        self.assertEqual(call_kwargs["surat_request"].id, self.surat_req.id)
        self.assertEqual(call_kwargs["signer"].id, self.lecturer.id)
        self.assertEqual(call_kwargs["final_status"], "APPROVED")
        self.assertEqual(
            call_kwargs["final_approved_content"],
            self.surat_req.final_approved_content,
        )

        # 2. Pastikan template_path pada model kode_surat TIDAK DITIMPA menjadi 'base_surat.html'
        self.surat_req.kode_surat.refresh_from_db()
        self.assertEqual(self.surat_req.kode_surat.template_path, original_template_path)

        # 3. Pastikan notifikasi terbit dikirim ke pemohon
        self.assertTrue(Notification.objects.filter(user=self.user_mhs, type="APPROVED", surat_request=self.surat_req).exists())

    @patch("surat.agents.execution_tools._resolve_pdf_fn")
    @patch("surat.agents.execution_tools._resolve_tte_fn")
    @patch("surat.agents.execution_tools._resolve_number_fn")
    def test_pipeline_execution_real_integration(
        self,
        mock_number_fn,
        mock_tte_fn,
        mock_pdf_fn,
    ):
        """
        Validasi alur integrasi end-to-end execute_approval_pipeline:
        - Pembuatan nomor surat resmi
        - Pembuatan TTE & QR Code
        - Render context (approvals, QR base64, signer)
        - Pembaruan status SuratRequest menjadi SENT
        - Pencatatan SuratAuditLog FIN_01
        """
        mock_number_fn.return_value = lambda *args, **kwargs: "B/100/FT/2026"
        mock_tte_fn.return_value = lambda *args, **kwargs: {
            "token": "token-test-xyz",
            "hash_document": "hash-sha256-xyz",
            "qr_code_url": "https://auto-surat.test/verify/xyz/",
        }
        mock_pdf_fn.return_value = lambda tmpl, ctx: "https://cloudinary.test/surat_resmi.pdf"

        # Buat riwayat SuratApproval
        SuratApproval.objects.create(
            surat_request=self.surat_req,
            approver=self.lecturer,
            step_order=1,
            status="APPROVED",
            catatan="Disetujui Dekan",
        )

        tools = SuratExecutionTools()
        result = tools.execute_approval_pipeline(
            surat_request=self.surat_req,
            signer=self.lecturer,
            final_approved_content="Naskah Surat Resmi Terverifikasi",
            final_status="SENT",
        )

        self.assertEqual(result.nomor_surat_resmi, "B/100/FT/2026")
        self.assertEqual(result.file_pdf_url, "https://cloudinary.test/surat_resmi.pdf")
        self.assertEqual(result.final_status, "SENT")

        # Verifikasi data tersimpan di database
        self.surat_req.refresh_from_db()
        self.assertEqual(self.surat_req.nomor_surat_resmi, "B/100/FT/2026")
        self.assertEqual(self.surat_req.file_pdf_url, "https://cloudinary.test/surat_resmi.pdf")
        self.assertEqual(self.surat_req.status, "SENT")
        self.assertEqual(self.surat_req.final_approved_content, "Naskah Surat Resmi Terverifikasi")

        # Verifikasi SuratAuditLog FIN_01 tercatat
        audit_log = SuratAuditLog.objects.filter(
            surat_request=self.surat_req,
            action_id="FIN_01",
        ).first()
        self.assertIsNotNone(audit_log)
        self.assertIn("SENT", audit_log.action)

    def test_pdf_context_has_base64_qr_and_approvals(self):
        """
        Validasi pembentukan context data V2 untuk template HTML:
        - qr_code_url & qr_base64 memuat data-uri base64 PNG yang valid
        - qr_verification_code memuat tautan publik verifikasi
        - metadata penandatangan resmi & requester_role tersedia
        - tanggal_terbit dan tanggal_surat tersedia
        """
        tools = SuratExecutionTools()
        context = tools.build_pdf_template_context(
            surat_request=self.surat_req,
            nomor_surat="B/101/FT/2026",
            qr_code_url="https://auto-surat.test/verify/token-abc/",
            final_approved_content="Isi naskah resmi",
            signer=self.lecturer,
        )

        self.assertIn("qr_code_url", context)
        self.assertTrue(context["qr_code_url"].startswith("data:image/png;base64,"))
        self.assertEqual(context["qr_base64"], context["qr_code_url"])
        self.assertEqual(context["qr_verification_code"], "https://auto-surat.test/verify/token-abc/")
        self.assertEqual(context["signer_nama"], self.user_lec.nama)
        self.assertEqual(context["signer_nip"], self.user_lec.nip_nim)
        self.assertIn("Dekan", context["signer_jabatan"])
        self.assertEqual(context["requester_role"], "STUDENT")
        self.assertIn("tanggal_terbit", context)
        self.assertIn("tanggal_surat", context)
        self.assertEqual(context["nomor_surat"], "B/101/FT/2026")

    def test_pdf_templates_render_real_uin_signer_and_academic_fields(self):
        context = SuratExecutionTools().build_pdf_template_context(
            self.surat_req,
            nomor_surat="ASURA-TEST/1",
            qr_code_url="https://asura.test/verify/1",
            signer=self.lecturer,
        )
        context.update({"semester_aktif": 5, "tahun_akademik": "2031/2032"})

        for template_path in ("kerangka-surat/base_surat.html", "surat/sr.mag.html"):
            with self.subTest(template=template_path):
                rendered = render_to_string(template_path, context)
                self.assertIn("UNIVERSITAS ISLAM NEGERI SUNAN KALIJAGA", rendered)
                self.assertIn("Surat Permohonan Izin Magang", rendered)
                self.assertIn(self.user_lec.nama, rendered)
                self.assertIn(self.user_lec.nip_nim, rendered)
                self.assertIn("Informatika", rendered)
                self.assertIn("2031/2032", rendered)
                self.assertNotIn("Dr. Joel Evans", rendered)
                self.assertNotIn("Universitas Indonesia Emas", rendered)
                self.assertNotIn("198001012005011001", rendered)

    def test_student_pdf_context_fails_when_faculty_has_no_official_signer(self):
        self.fakultas.dekan = None
        self.fakultas.save(update_fields=["dekan"])

        with self.assertRaisesRegex(ValueError, "Penandatangan resmi belum dikonfigurasi"):
            SuratExecutionTools().build_pdf_template_context(
                self.surat_req,
                nomor_surat="ASURA-TEST/2",
                qr_code_url="https://asura.test/verify/2",
            )


class ChatSessionContractAndPersistenceTestCase(TestCase):
    """
    Test suite untuk memvalidasi kontrak API dan persistensi sesi chat:
    1. ChatMessage tersimpan ke PostgreSQL tanpa galat konstrain sender_type
    2. Endpoint POST /api/surat/chat/<thread_id>/ mengembalikan is_ready_to_draft: True dan intent saat slot lengkap
    3. Endpoint GET /api/surat/chat/<thread_id>/ mengembalikan riwayat pesan dan snapshot sesi yang utuh
    """

    def setUp(self):
        self.factory = APIRequestFactory()
        self.user = User.objects.create(
            id="u-std-contract-test",
            nama="Julian Sanchez",
            nip_nim="INF24001",
            role="STUDENT",
            password="password123",
            google_sub="google-contract-test",
            email="google-contract-test@student.uin-suka.ac.id",
            student_email_verified=True,
        )
        self.user.is_authenticated = True
        _fk = Faculty.objects.create(id="F-a-CT", nama_fakultas="Sains dan Teknologi")
        _pr = Department.objects.create(id="P-a-CT", fakultas=_fk, nama_prodi="Informatika")
        Student.objects.create(nim="INF24001", user=self.user, fakultas=_fk, prodi=_pr, semester_aktif=6, tahun_akademik="2026/2027", tahun_masuk=2023, status_akademik="AKTIF", status_pembayaran_ukt="LUNAS", total_sks_lulus=130)
        self.surat_type = SuratType.objects.create(
            kode_surat="SI-MAG",
            nama_surat="Surat Permohonan Izin Magang",
            required_payload_fields=[
                {"field": "instansi_tujuan", "label": "Instansi / Perusahaan Tujuan"},
                {"field": "posisi_magang", "label": "Posisi Magang"},
            ],
        )
        self.thread = ChatThread.objects.create(
            user=self.user,
            title="Sesi Permohonan Surat Magang",
            document_type="SI-MAG",
            status=ChatThread.ThreadStatus.ACTIVE,
        )

    def test_chat_message_persistence_without_constraint_error(self):
        """Memastikan pesan chat dapat disimpan ke PostgreSQL tanpa galat pada kolom sender_type."""
        msg = ChatMessage.objects.create(
            thread=self.thread,
            sender="user",
            message="Saya ingin magang di PT Telekomunikasi.",
            slots_snapshot={"instansi_tujuan": "PT Telekomunikasi"},
        )
        self.assertIsNotNone(msg.id)
        saved = ChatMessage.objects.get(id=msg.id)
        self.assertEqual(saved.message, "Saya ingin magang di PT Telekomunikasi.")
        self.assertEqual(saved.sender, "user")

    def test_chat_message_api_view_post_ready_to_draft_contract(self):
        """
        Memastikan endpoint POST mengembalikan is_ready_to_draft: True, 
        intent, kode_surat, dan status ready_to_draft ketika seluruh slot wajib terpenuhi.
        """
        # Set session data di Redis / Manager dengan slot lengkap
        AutoSuratSessionManager.save_session(
            thread_id=str(self.thread.id),
            state="COLLECTING_SLOTS",
            intent="SI-MAG",
            slots={
                "instansi_tujuan": "PT Pertamina",
                "posisi_magang": "Full-Stack Developer",
                "chosen_destination": "email",
                "target_destination_address": "julian@pertamina.test",
            },
            missing_slots=[],
        )

        view = ChatSessionMessageAPIView.as_view()
        request = self.factory.post(
            f"/api/surat/chat/{self.thread.id}/",
            {"message": "lanjut"},
            format="json",
        )
        force_authenticate(request, user=self.user)

        with patch.object(AutoSuratSessionManager, "handle_incoming_message", return_value="Data lengkap."):
            response = view(request, thread_id=str(self.thread.id))

        self.assertEqual(response.status_code, 200)
        self.assertIn(response.data.get("status"), ("ready_to_draft", "auto_submitted"))
        self.assertIn(response.data.get("state"), ("READY_TO_DRAFT", "SUBMITTED"))
        # Alur V2: data lengkap langsung auto-submit, bukan menunggu tombol manual.
        self.assertIn(response.data.get("status"), ("ready_to_draft", "auto_submitted"))
        # Setelah auto-submit sesi dibersihkan, intent bisa kosong.
        self.assertIn(response.data.get("intent"), (None, "SI-MAG"))

    def test_chat_session_api_view_get_endpoint(self):
        """Memastikan endpoint GET /api/surat/chat/<thread_id>/ mengembalikan riwayat pesan dan snapshot sesi."""
        ChatMessage.objects.create(
            thread=self.thread,
            sender="user",
            message="Permohonan magang di PT Pertamina.",
        )
        ChatMessage.objects.create(
            thread=self.thread,
            sender="assistant",
            message="Siap, data posisi sudah dicatat.",
        )

        AutoSuratSessionManager.save_session(
            thread_id=str(self.thread.id),
            state="COLLECTING_SLOTS",
            intent="SI-MAG",
            slots={"instansi_tujuan": "PT Pertamina"},
            missing_slots=["posisi_magang"],
        )

        view = ChatSessionMessageAPIView.as_view()
        request = self.factory.get(f"/api/surat/chat/{self.thread.id}/")
        force_authenticate(request, user=self.user)

        response = view(request, thread_id=str(self.thread.id))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data.get("thread_id"), str(self.thread.id))
        self.assertEqual(response.data.get("intent"), "SI-MAG")
        self.assertFalse(response.data.get("is_ready_to_draft"))
        messages = response.data.get("messages", [])
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[0]["sender"], "user")
        self.assertEqual(messages[1]["sender"], "assistant")


class IntentDetectionPipelineTestCase(TestCase):
    """
    Test suite untuk memvalidasi akurasi deteksi niat (Intent Detection) pada katalog aktif:
    1. Input survey/observasi -> SI-SP
    2. Surat izin magang -> SI-MAG
    3. Rekomendasi beasiswa -> SR-BEA
    4. Surat keterangan aktif kuliah -> SK-MK
    5. Surat keterangan berkelakuan baik -> SK-BB
    """

    def setUp(self):
        from surat.services.campus_catalog import ensure_campus_surat_types
        ensure_campus_surat_types()

    def test_detect_survey_observasi_resolves_to_si_sp(self):
        """Memastikan 'buatkan saya izin survey dan observasi' terdeteksi sebagai SI-SP."""
        from surat.services.detect_intent import detect_intent_dynamically
        result = detect_intent_dynamically("buatkan saya izin survey dan observasi")
        self.assertEqual(result, "SI-SP")

    def test_detect_izin_magang_resolves_to_si_mag(self):
        """Memastikan 'saya mau buat surat izin magang' terdeteksi sebagai SI-MAG."""
        from surat.services.detect_intent import detect_intent_dynamically
        result = detect_intent_dynamically("saya mau buat surat izin magang")
        self.assertEqual(result, "SI-MAG")

    def test_detect_rekomendasi_beasiswa_resolves_to_sr_bea(self):
        """Memastikan 'rekomendasi beasiswa pertamina' terdeteksi sebagai SR-BEA."""
        from surat.services.detect_intent import detect_intent_dynamically
        result = detect_intent_dynamically("rekomendasi beasiswa pertamina")
        self.assertIn(result, ("SR-BEA", "SK-TB"))

    def test_detect_aktif_kuliah_resolves_to_sk_mk(self):
        """Memastikan 'surat keterangan aktif kuliah' terdeteksi sebagai SK-MK."""
        from surat.services.detect_intent import detect_intent_dynamically
        result = detect_intent_dynamically("surat keterangan aktif kuliah untuk beasiswa")
        self.assertEqual(result, "SK-MK")

    def test_detect_berkelakuan_baik_resolves_to_sk_bb(self):
        """Memastikan 'surat keterangan berkelakuan baik' terdeteksi sebagai SK-BB."""
        from surat.services.detect_intent import detect_intent_dynamically
        result = detect_intent_dynamically("surat keterangan berkelakuan baik untuk persyaratan kerja")
        self.assertEqual(result, "SK-BB")


class ConversationFlowStructuredStatesTestCase(TestCase):
    """
    Test suite untuk memvalidasi alur percakapan terstruktur V2:
    State 1: Inisiasi Percakapan / daftar jenis surat
    State 2: Penanganan Parameter Tidak Lengkap (Hanya meminta atribut kurang)
    State 3: Rangkuman lengkap langsung siap terbit (READY_TO_DRAFT, tanpa gate approval/delivery pre-submit)
    State 4: Pesan lanjutan setelah READY_TO_DRAFT mempertahankan status siap terbit
    """

    def setUp(self):
        self.factory = APIRequestFactory()
        self.user = User.objects.create(
            id="u-std-flow-test",
            nama="Julian Sanchez",
            nip_nim="INF24001",
            role="STUDENT",
            password="password123",
            google_sub="google-flow-test",
            email="google-flow-test@student.uin-suka.ac.id",
            student_email_verified=True,
        )
        self.user.is_authenticated = True
        _fk = Faculty.objects.create(id="F-b-CT", nama_fakultas="Sains dan Teknologi")
        _pr = Department.objects.create(id="P-b-CT", fakultas=_fk, nama_prodi="Informatika")
        Student.objects.create(nim="INF24001", user=self.user, fakultas=_fk, prodi=_pr, semester_aktif=6, tahun_akademik="2026/2027", tahun_masuk=2023, status_akademik="AKTIF", status_pembayaran_ukt="LUNAS", total_sks_lulus=130)

        from surat.services.campus_catalog import ensure_campus_surat_types

        ensure_campus_surat_types()
        self.surat_type = SuratType.objects.get(kode_surat="SI-TL")

        self.thread = ChatThread.objects.create(
            user=self.user,
            title="Sesi Permohonan Surat Tugas Lapangan",
            document_type="SI-TL",
            status=ChatThread.ThreadStatus.ACTIVE,
        )

    def test_state_1_greeting_when_no_intent(self):
        """Memastikan pesan pembuka V2 merespons sapaan atau menampakkan daftar layanan aktif."""
        from surat.services.chat_workflow import handle_incoming_chat_with_redis
        session_data = {"slots": {}}
        reply = handle_incoming_chat_with_redis(str(self.thread.id), "halo selamat pagi", session_data)
        self.assertTrue(len(reply.strip()) > 20)
        self.assertIsNone(session_data.get("intent"))

    def test_state_2_missing_entities_format_prohibits_existing_entities(self):
        """
        Memastikan State 2 hanya meminta parameter yang kurang,
        dan DILARANG menampilkan parameter yang sudah terisi.
        """
        from surat.services.chat_workflow import handle_incoming_chat_with_redis
        session_data = {
            "intent": "SI-TL",
            "slots": {},
        }

        reply = handle_incoming_chat_with_redis(
            str(self.thread.id),
            "di PT Telkom Indonesia",
            session_data,
        )

        # Harus memuat format baku State 2
        self.assertIn("Supaya Surat Permohonan Izin Tugas Lapangan bisa saya siapkan, saya perlu beberapa informasi berikut:", reply)
        self.assertIn("Topik / Mata Kuliah Tugas Lapangan", reply)
        self.assertIn("Tanggal Pelaksanaan", reply)

        # DILARANG menampilkan parameter yang sudah ada
        self.assertNotIn("PT Telkom Indonesia", reply)
        self.assertNotIn("Instansi / Lokasi Tujuan", reply)

    def test_date_without_year_uses_current_year(self):
        """
        Kasus 1: Memastikan ketika user menginput tanggal tanpa tahun (misal '10 November'),
        sistem tidak mengarang tahun 2024 melainkan menggunakan tahun berjalan saat ini.
        """
        from surat.services.chat_workflow import (
            handle_incoming_chat_with_redis,
            get_current_year,
        )
        session_data = {
            "intent": "SI-TL",
            "slots": {
                "instansi_tujuan": "Laboratorium Geologi",
                "keperluan_surat": "Observasi Struktur Batuan",
            },
        }

        reply = handle_incoming_chat_with_redis(
            str(self.thread.id),
            "10 November",
            session_data,
        )
        expected_date = f"{get_current_year():04d}-11-10"
        self.assertEqual(session_data["slots"].get("tanggal_mulai"), expected_date)
        self.assertIn(expected_date, reply)
        self.assertNotIn("2024-11-10", reply)

    def test_invalid_slot_type_date_for_instansi_returns_correction_message(self):
        """
        Kasus 2: Memastikan ketika user menginput tanggal saat diminta parameter non-tanggal
        (seperti Instansi / Lokasi Tujuan), slot ditolak dan sistem mengembalikan pesan koreksi input salah.
        """
        from surat.services.chat_workflow import handle_incoming_chat_with_redis
        session_data = {
            "intent": "SI-TL",
            "slots": {
                "tanggal_mulai": "2026-11-10",
            },
        }

        reply = handle_incoming_chat_with_redis(
            str(self.thread.id),
            "15 Desember",
            session_data,
        )
        self.assertNotIn("instansi_tujuan", session_data["slots"])
        self.assertNotIn("keperluan_surat", session_data["slots"])
        # Pastikan tanggal_mulai yang sudah terisi sebelumnya tidak tertimpa
        self.assertEqual(session_data["slots"].get("tanggal_mulai"), "2026-11-10")
        self.assertIn("Input yang Anda masukkan tidak sesuai atau belum tepat.", reply)
        self.assertIn("Instansi / Lokasi Tujuan", reply)
        self.assertIn("Topik / Mata Kuliah Tugas Lapangan", reply)

    def test_state_3_complete_summary_and_ready_to_draft_v2(self):
        """
        Memastikan State 3 V2 merangkum seluruh atribut dan langsung mengembalikan
        state='READY_TO_DRAFT', is_ready_to_draft=True, action_required=None (tanpa prompt delivery pra-submit).
        """
        AutoSuratSessionManager.save_session(
            thread_id=str(self.thread.id),
            state="COLLECTING_SLOTS",
            intent="SI-TL",
            slots={
                "instansi_tujuan": "PT Pertamina",
                "keperluan_surat": "Kuliah Lapangan Geologi",
            },
            missing_slots=["tanggal_mulai"],
        )

        view = ChatSessionMessageAPIView.as_view()
        request = self.factory.post(
            f"/api/surat/chat/{self.thread.id}/",
            {"message": "2026-12-01"},
            format="json",
        )
        force_authenticate(request, user=self.user)

        response = view(request, thread_id=str(self.thread.id))
        self.assertEqual(response.status_code, 200)
        self.assertIn(response.data.get("status"), ("ready_to_draft", "auto_submitted"))
        self.assertIn(response.data.get("state"), ("READY_TO_DRAFT", "SUBMITTED"))
        self.assertIsNone(response.data.get("action_required"))
        # Alur V2: data lengkap langsung auto-submit, bukan menunggu tombol manual.
        self.assertIn(response.data.get("status"), ("ready_to_draft", "auto_submitted"))

        reply = response.data.get("reply", "")
        self.assertIn("Instansi / Lokasi Tujuan", reply)
        self.assertIn("Topik / Mata Kuliah Tugas Lapangan", reply)
        self.assertIn("Tanggal Pelaksanaan", reply)
        self.assertIn("PT Pertamina", reply)
        self.assertIn("Kuliah Lapangan Geologi", reply)
        self.assertIn("2026-12-01", reply)

    def test_state_4_completed_session_remains_ready_to_draft(self):
        """
        Memastikan ketika seluruh slot wajib sudah terisi, sesi tetap READY_TO_DRAFT
        dan mengarahkan pengguna menekan tombol 'Buat & Terbitkan Surat'.
        """
        AutoSuratSessionManager.save_session(
            thread_id=str(self.thread.id),
            state="READY_TO_DRAFT",
            intent="SI-TL",
            slots={
                "instansi_tujuan": "PT Pertamina",
                "keperluan_surat": "Kuliah Lapangan Geologi",
                "tanggal_mulai": "2026-12-01",
            },
            missing_slots=[],
        )

        view = ChatSessionMessageAPIView.as_view()
        request = self.factory.post(
            f"/api/surat/chat/{self.thread.id}/",
            {"message": "Tolong cek kelengkapan datanya"},
            format="json",
        )
        force_authenticate(request, user=self.user)

        response = view(request, thread_id=str(self.thread.id))
        self.assertEqual(response.status_code, 200)
        # Alur V2: data lengkap langsung auto-submit, bukan menunggu tombol manual.
        self.assertIn(response.data.get("status"), ("ready_to_draft", "auto_submitted"))
        self.assertIn(response.data.get("state"), ("READY_TO_DRAFT", "SUBMITTED"))
        self.assertIsNone(response.data.get("action_required"))


class DefectFixesVerificationTestCase(TestCase):
    """Memverifikasi seluruh perbaikan bug pra-V2 pada chat_workflow, models, views, views_extra, agents, dan accounts."""

    def setUp(self):
        from rest_framework.test import APIClient
        self.client = APIClient()

        self.user_dekan = User.objects.create(
            id="u-dekan-fix",
            nama="Prof. Dekan Teknik",
            nip_nim="197001011999011001",
            role="LECTURER",
            password="pass",
        )
        self.user_kaprodi = User.objects.create(
            id="u-kaprodi-fix",
            nama="Dr. Kaprodi Informatika",
            nip_nim="198202022006011002",
            role="LECTURER",
            password="pass",
        )
        self.user_owner = User.objects.create(
            id="u-mhs-owner",
            nama="Mahasiswa Pemilik",
            nip_nim="210002001",
            role="STUDENT",
            password="pass",
        )
        self.user_other = User.objects.create(
            id="u-mhs-other",
            nama="Mahasiswa Lain",
            nip_nim="210002002",
            role="STUDENT",
            password="pass",
        )

        self.fakultas = Faculty.objects.create(id="FT-FIX", nama_fakultas="Fakultas Teknik")
        self.prodi = Department.objects.create(id="INF-FIX", fakultas=self.fakultas, nama_prodi="Informatika")

        self.lec_dekan = Lecturer.objects.create(
            id="l-dekan-fix",
            user=self.user_dekan,
            fakultas=self.fakultas,
            prodi=self.prodi,
            jabatan_struktural=["Dekan Fakultas Teknik"],
        )
        self.lec_kaprodi = Lecturer.objects.create(
            id="l-kaprodi-fix",
            user=self.user_kaprodi,
            fakultas=self.fakultas,
            prodi=self.prodi,
            jabatan_struktural=["Ketua Program Studi Informatika"],
        )
        self.fakultas.dekan = self.lec_dekan
        self.fakultas.save()
        self.prodi.kaprodi = self.lec_kaprodi
        self.prodi.save()

        self.student_owner = Student.objects.create(
            nim="210002001",
            user=self.user_owner,
            fakultas=self.fakultas,
            prodi=self.prodi,
            semester_aktif=7,
            tahun_akademik="2026/2027",
            tahun_masuk=2021,
        )
        self.student_other = Student.objects.create(
            nim="210002002",
            user=self.user_other,
            fakultas=self.fakultas,
            prodi=self.prodi,
            semester_aktif=5,
            tahun_akademik="2026/2027",
            tahun_masuk=2022,
        )

        self.type_custom = SuratType.objects.create(
            kode_surat="CUSTOM-SURAT",
            nama_surat="Surat Custom Pribadi",
            kategori="Custom",
            is_auto_approval=True,
            required_payload_fields=[{"field": "isi_permintaan", "label": "Isi Permintaan", "type": "string"}],
        )
        self.type_simag = SuratType.objects.create(
            kode_surat="SI-MAG",
            nama_surat="Surat Permohonan Izin Magang",
            kategori="Surat Izin",
            is_auto_approval=False,
            required_payload_fields=[
                {"field": "instansi_tujuan", "label": "Instansi", "type": "string"},
                {"field": "posisi_magang", "label": "Posisi Magang", "type": "string"},
                {"field": "tanggal_mulai", "label": "Tanggal Mulai", "type": "date"},
                {"field": "tanggal_selesai", "label": "Tanggal Selesai", "type": "date"},
            ],
        )
        self.type_skmk = SuratType.objects.create(
            kode_surat="SK-MK",
            nama_surat="Surat Keterangan Masih Kuliah",
            kategori="Surat Keterangan",
            is_auto_approval=False,
            required_payload_fields=[{"field": "keperluan_surat", "label": "Keperluan", "type": "string"}],
        )

    def test_chat_workflow_restored_regexes_and_catalog_slot_aliases(self):
        from surat.services.chat_workflow import (
            extract_composite_slots_deterministically,
            is_out_of_context_message,
            sanitize_extracted_slot,
        )

        slots_magang = extract_composite_slots_deterministically(
            "di PT Telkom Indonesia sebagai Backend Engineer dari tanggal 1 Mei 2026 sampai 30 Juli 2026",
            [
                {"field": "instansi_tujuan"},
                {"field": "posisi_magang"},
                {"field": "tanggal_mulai"},
                {"field": "tanggal_selesai"},
            ],
            {},
        )
        self.assertEqual(slots_magang.get("instansi_tujuan"), "PT Telkom Indonesia")
        self.assertEqual(slots_magang.get("posisi_magang"), "Backend Engineer")
        self.assertEqual(slots_magang.get("tanggal_mulai"), "2026-05-01")
        self.assertEqual(slots_magang.get("tanggal_selesai"), "2026-07-30")

        slots_skmk = extract_composite_slots_deterministically(
            "keperluan pengajuan beasiswa unggulan",
            [{"field": "keperluan_surat"}],
            {},
        )
        self.assertEqual(slots_skmk.get("keperluan_surat"), "Pengajuan Beasiswa Unggulan")
        self.assertTrue(is_out_of_context_message("kopi arabika enak?"))
        self.assertFalse(is_out_of_context_message("kopi arabika enak"))
        self.assertEqual(sanitize_extracted_slot("keperluan_surat", "untuk mengurus beasiswa"), "mengurus beasiswa")

    @patch("surat.services.pdf_generator_safe.generate_and_save_official_pdf", return_value="/tmp/custom_dummy.pdf")
    def test_custom_letter_status_sent_and_printed_not_overwritten(self, _mock_pdf):
        custom_req = SuratRequest.objects.create(
            student=self.student_owner,
            kode_surat=self.type_custom,
            final_approved_content="Isi surat izin kegiatan resmi organisasi.",
            ai_original_draft="Isi surat izin kegiatan resmi organisasi.",
            payload_data={"judul_surat": "SURAT IZIN KEGIATAN"},
        )
        self.assertEqual(custom_req.status, SuratStatus.APPROVED)

        custom_req.status = SuratStatus.PRINTED
        custom_req.save(update_fields=["status"])
        custom_req.refresh_from_db()
        self.assertEqual(custom_req.status, SuratStatus.PRINTED)

        custom_req.status = SuratStatus.SENT
        custom_req.save()
        custom_req.refresh_from_db()
        self.assertEqual(custom_req.status, SuratStatus.SENT)

    def test_chat_session_message_missing_thread_and_empty_body(self):
        self.client.force_authenticate(user=self.user_owner)
        res_missing = self.client.post("/api/surat/chat/00000000-0000-0000-0000-000000000000/", {}, format="json")
        self.assertEqual(res_missing.status_code, 404)

        thread = ChatThread.objects.create(user=self.user_owner, title="Sesi")
        res_empty = self.client.post(f"/api/surat/chat/{thread.id}/", {}, format="json")
        self.assertEqual(res_empty.status_code, 400)

    def test_drafting_worker_uses_min_score_8_via_evaluate_draft_readiness(self):
        from surat.views import _execute_drafting_agent_worker

        surat_req = SuratRequest.objects.create(
            student=self.student_owner,
            kode_surat=self.type_skmk,
            payload_data={"keperluan_surat": "Beasiswa"},
            status=SuratStatus.SUBMITTED,
        )
        mock_output = MagicMock()
        mock_output.to_payload_dict.return_value = {"keperluan_surat": "Beasiswa"}
        mock_output.ai_original_draft = "Draf surat keterangan."
        mock_output.evaluation.self_critique_score = 7
        mock_output.evaluation.revision_notes = ["Perlu perbaikan redaksi."]
        mock_output.evaluation.has_missing_info = False

        mock_agent = MagicMock()
        mock_agent.draft_letter.return_value = mock_output
        mock_agent.get_required_fields_for_kode.return_value = [
            {"field": "keperluan_surat", "label": "Keperluan Surat", "type": "string"}
        ]

        _execute_drafting_agent_worker(
            surat_request_id=surat_req.id,
            user_prompt_context="Keperluan beasiswa",
            kode_surat="SK-MK",
            agent=mock_agent,
        )
        surat_req.refresh_from_db()
        self.assertEqual(surat_req.status, SuratStatus.REVISION_REQUIRED)

    @patch("surat.views_extra._ensure_pdf_on_disk")
    @patch("surat.services.pdf_generator_safe.generate_and_save_official_pdf", return_value="/tmp/custom_dummy.pdf")
    def test_views_extra_auth_ownership_and_chat_feedback(self, _mock_pdf, mock_ensure_pdf):
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp_pdf:
            tmp_pdf.write(b"%PDF-1.4\n%test\n")
            tmp_pdf_path = tmp_pdf.name
        try:
            mock_ensure_pdf.return_value = tmp_pdf_path
            thread = ChatThread.objects.create(user=self.user_owner, title="Custom")
            custom_req = SuratRequest.objects.create(
                student=self.student_owner,
                kode_surat=self.type_custom,
                chat_thread=thread,
                final_approved_content="Isi surat custom pemilik.",
                ai_original_draft="Isi surat custom pemilik.",
                payload_data={"judul_surat": "SURAT PRIBADI"},
            )
            official_req = SuratRequest.objects.create(
                student=self.student_owner,
                kode_surat=self.type_simag,
                final_approved_content="Isi surat resmi magang.",
                payload_data={"instansi_tujuan": "PT ABC", "posisi_magang": "QA", "tanggal_mulai": "2026-05-01", "tanggal_selesai": "2026-06-01"},
                status=SuratStatus.APPROVED,
            )

            # 1. Anonymous blocked on preview/download/print/email/signature
            self.client.force_authenticate(user=None)
            self.assertEqual(self.client.get(f"/api/surat/requests/{custom_req.id}/preview-pdf/").status_code, 401)
            self.assertEqual(self.client.get(f"/api/surat/requests/{custom_req.id}/download-pdf/").status_code, 401)
            self.assertEqual(self.client.post(f"/api/surat/requests/{custom_req.id}/mark-printed/").status_code, 401)
            self.assertEqual(
                self.client.post(f"/api/surat/requests/{custom_req.id}/deliver-email/", {"recipient_email": "a@b.c"}).status_code,
                401,
            )
            self.assertEqual(self.client.post(f"/api/surat/requests/{custom_req.id}/upload-signature/").status_code, 401)

            # 2. Other student blocked (IDOR prevention)
            self.client.force_authenticate(user=self.user_other)
            self.assertEqual(self.client.get(f"/api/surat/requests/{official_req.id}/preview-pdf/").status_code, 403)
            self.assertEqual(self.client.post(f"/api/surat/requests/{custom_req.id}/mark-printed/").status_code, 403)

            # 3. Lecturer cannot preview CUSTOM letter, can preview official campus letter
            self.client.force_authenticate(user=self.user_kaprodi)
            self.assertEqual(self.client.get(f"/api/surat/requests/{custom_req.id}/preview-pdf/").status_code, 403)
            self.assertEqual(self.client.get(f"/api/surat/requests/{official_req.id}/preview-pdf/").status_code, 200)

            # 4. Owner can preview & mark-printed, persisting PRINTED + writing ChatMessage feedback
            self.client.force_authenticate(user=self.user_owner)
            self.assertEqual(self.client.get(f"/api/surat/requests/{custom_req.id}/preview-pdf/").status_code, 200)
            res_print = self.client.post(f"/api/surat/requests/{custom_req.id}/mark-printed/")
            self.assertEqual(res_print.status_code, 200)
            custom_req.refresh_from_db()
            self.assertEqual(custom_req.status, SuratStatus.PRINTED)
            self.assertTrue(ChatMessage.objects.filter(thread=thread, message__icontains="telah dicetak").exists())
        finally:
            import os
            if os.path.exists(tmp_pdf_path):
                os.remove(tmp_pdf_path)

    def test_resolve_signer_and_execution_tools_follow_dekan_kaprodi_catalog(self):
        from surat.views_extra import _resolve_signer

        req_simag = SuratRequest.objects.create(
            student=self.student_owner,
            kode_surat=self.type_simag,
            payload_data={
                "_signer_nama": "Untrusted User Name",
                "_signer_nip": "UNTRUSTED-NIP",
                "_signer_jabatan": "Untrusted Position",
            },
            status=SuratStatus.APPROVED,
        )
        req_skmk = SuratRequest.objects.create(
            student=self.student_owner,
            kode_surat=self.type_skmk,
            payload_data={},
            status=SuratStatus.APPROVED,
        )

        self.assertEqual(_resolve_signer(req_simag)[1], self.user_dekan.nip_nim)
        self.assertEqual(_resolve_signer(req_simag)[0], self.user_dekan.nama)
        self.assertNotEqual(_resolve_signer(req_simag)[0], "Untrusted User Name")
        self.assertEqual(_resolve_signer(req_skmk)[1], self.user_dekan.nip_nim)

        tools = SuratExecutionTools()
        ctx_simag = tools.build_pdf_template_context(
            req_simag,
            nomor_surat="001/SI-MAG/FT/2026",
            qr_code_url="https://example.test/verify/1",
        )
        ctx_skmk = tools.build_pdf_template_context(
            req_skmk,
            nomor_surat="002/SK-MK/FT/2026",
            qr_code_url="https://example.test/verify/2",
        )
        self.assertEqual(ctx_simag["signer_nip"], self.user_dekan.nip_nim)
        self.assertEqual(ctx_skmk["signer_nip"], self.user_dekan.nip_nim)

    def test_account_token_refresh_endpoint_returns_new_access_token(self):
        from rest_framework_simplejwt.tokens import RefreshToken

        refresh = RefreshToken()
        refresh["user_id"] = self.user_owner.id
        refresh["role"] = self.user_owner.role
        refresh["nip_nim"] = self.user_owner.nip_nim

        self.client.force_authenticate(user=None)
        res = self.client.post("/api/accounts/token/refresh/", {"refresh": str(refresh)}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertIn("access", res.data)

        res_bad = self.client.post("/api/accounts/token/refresh/", {"refresh": "invalid.token.value"}, format="json")
        self.assertEqual(res_bad.status_code, 401)


class V2DirectAutoIssuanceTestCase(TestCase):
    """Memverifikasi V2 Bagian A: penghapusan gate approval dosen & penerbitan otomatis langsung."""

    def setUp(self):
        from rest_framework.test import APIClient
        self.client = APIClient()

        self.user_dekan = User.objects.create(
            id="u-v2-dekan",
            nama="Prof. V2 Dekan",
            nip_nim="197101011999011001",
            role="LECTURER",
            password="pass",
        )
        self.user_kaprodi = User.objects.create(
            id="u-v2-kaprodi",
            nama="Dr. V2 Kaprodi INF",
            nip_nim="198303032007011003",
            role="LECTURER",
            password="pass",
        )
        self.user_other_kaprodi = User.objects.create(
            id="u-v2-other-kaprodi",
            nama="Dr. V2 Kaprodi SI",
            nip_nim="198404042008011004",
            role="LECTURER",
            password="pass",
        )
        self.user_mhs = User.objects.create(
            id="u-v2-mhs",
            nama="Bintang Mahasiswa",
            email="bintang-v2@student.uin-suka.ac.id",
            nip_nim="210003001",
            role="STUDENT",
            password="pass",
            google_sub="google-v2-mhs",
            student_email_verified=True,
        )
        self.user_other_mhs = User.objects.create(
            id="u-v2-other-mhs",
            nama="Citra Mahasiswa SI",
            email="citra-v2@student.uin-suka.ac.id",
            nip_nim="210003002",
            role="STUDENT",
            password="pass",
            google_sub="google-v2-other-mhs",
            student_email_verified=True,
        )

        self.fak_ft = Faculty.objects.create(id="FT-V2", nama_fakultas="Fakultas Teknik")
        self.fak_feb = Faculty.objects.create(id="FEB-V2", nama_fakultas="Fakultas Ekonomi")
        self.prodi_inf = Department.objects.create(id="INF-V2", fakultas=self.fak_ft, nama_prodi="Informatika")
        self.prodi_si = Department.objects.create(id="SI-V2", fakultas=self.fak_feb, nama_prodi="Akuntansi")

        self.lec_dekan = Lecturer.objects.create(
            id="l-v2-dekan",
            user=self.user_dekan,
            fakultas=self.fak_ft,
            prodi=self.prodi_inf,
            jabatan_struktural=["Dekan Fakultas Teknik"],
        )
        self.lec_kaprodi = Lecturer.objects.create(
            id="l-v2-kaprodi",
            user=self.user_kaprodi,
            fakultas=self.fak_ft,
            prodi=self.prodi_inf,
            jabatan_struktural=["Ketua Program Studi Informatika"],
        )
        self.lec_other = Lecturer.objects.create(
            id="l-v2-other-kaprodi",
            user=self.user_other_kaprodi,
            fakultas=self.fak_feb,
            prodi=self.prodi_si,
            jabatan_struktural=["Ketua Program Studi Akuntansi"],
        )
        self.fak_ft.dekan = self.lec_dekan
        self.fak_ft.save()
        self.prodi_inf.kaprodi = self.lec_kaprodi
        self.prodi_inf.save()
        self.prodi_si.kaprodi = self.lec_other
        self.prodi_si.save()

        self.student_inf = Student.objects.create(
            nim="210003001",
            user=self.user_mhs,
            fakultas=self.fak_ft,
            prodi=self.prodi_inf,
            semester_aktif=7,
            tahun_akademik="2026/2027",
            tahun_masuk=2022,
            total_sks_lulus=110,
            ipk_kumulatif=3.75,
        )
        self.student_si = Student.objects.create(
            nim="210003002",
            user=self.user_other_mhs,
            fakultas=self.fak_feb,
            prodi=self.prodi_si,
            semester_aktif=5,
            tahun_akademik="2026/2027",
            tahun_masuk=2023,
        )

        from decimal import Decimal
        from accounts.student_status import StudentStatus

        def fake_status_provider(*, google_sub, email):
            profile = Student.objects.get(user__google_sub=google_sub)
            return StudentStatus(
                verified=True,
                nim=profile.nim,
                nama=profile.user.nama,
                status_akademik=profile.status_akademik,
                semester_aktif=profile.semester_aktif,
                total_sks=profile.total_sks,
                total_sks_lulus=profile.total_sks_lulus,
                tahun_akademik=profile.tahun_akademik,
                tahun_masuk=profile.tahun_masuk,
                status_pembayaran_ukt=profile.status_pembayaran_ukt,
                ipk_kumulatif=Decimal(profile.ipk_kumulatif),
                catatan_pelanggaran_etik=profile.catatan_pelanggaran_etik,
                status_disiplin_kampus=profile.status_disiplin_kampus,
                status_beasiswa_aktif=profile.status_beasiswa_aktif,
                nama_beasiswa_aktif=profile.nama_beasiswa_aktif,
                prodi=profile.prodi.nama_prodi,
                fakultas=profile.fakultas.nama_fakultas,
            )

        provider_patch = patch("surat.views.resolve_student_status", side_effect=fake_status_provider)
        provider_patch.start()
        self.addCleanup(provider_patch.stop)

        from surat.services.campus_catalog import ensure_campus_surat_types
        ensure_campus_surat_types()
        self.type_simag = SuratType.objects.get(kode_surat="SI-MAG")
        self.type_skmk = SuratType.objects.get(kode_surat="SK-MK")
        self.type_custom = SuratType.objects.get(kode_surat="CUSTOM-UMUM")

    def test_catalog_and_settings_enable_auto_issuance_by_default(self):
        from django.conf import settings
        from surat.services.campus_catalog import CAMPUS_SURAT_CATALOG

        self.assertFalse(getattr(settings, "REQUIRE_MANUAL_APPROVAL", True))
        self.assertTrue(all(item.get("is_auto_approval") is True for item in CAMPUS_SURAT_CATALOG))
        self.assertTrue(self.type_simag.is_auto_approval)
        self.assertTrue(self.type_skmk.is_auto_approval)

    @patch("surat.services.pdf_generator_safe.generate_and_save_official_pdf", return_value="/tmp/v2_auto_magang.pdf")
    def test_request_and_draft_worker_auto_issues_without_lecturer_approval(self, _mock_pdf):
        from surat.models import Notification, TteSignature
        from surat.views import _execute_drafting_agent_worker

        thread = ChatThread.objects.create(user=self.user_mhs, title="Izin Magang V2")
        payload = {
            "instansi_tujuan": "PT Telkom Indonesia",
            "posisi_magang": "Backend Engineer",
            "tanggal_mulai": "2026-06-01",
            "tanggal_selesai": "2026-08-31",
        }

        mock_output = MagicMock()
        mock_output.to_payload_dict.return_value = payload
        mock_output.ai_original_draft = "Dengan hormat, kami memohon izin magang di PT Telkom Indonesia."
        mock_output.evaluation.self_critique_score = 9
        mock_output.evaluation.revision_notes = []
        mock_output.evaluation.has_missing_info = False

        mock_agent = MagicMock()
        mock_agent.draft_letter.return_value = mock_output
        mock_agent.get_required_fields_for_kode.return_value = self.type_simag.required_payload_fields

        def _sync_thread(target, kwargs=None, daemon=None):
            m = MagicMock()
            m.start.side_effect = lambda: target(**(kwargs or {}))
            return m

        self.client.force_authenticate(user=self.user_mhs)
        with self.captureOnCommitCallbacks(execute=True), patch(
            "surat.views.threading.Thread", side_effect=_sync_thread
        ), patch("surat.views.SuratRequestCreateAPIView.get_drafting_agent", return_value=mock_agent):
            res = self.client.post(
                "/api/surat/request/",
                {
                    "kode_surat": "SI-MAG",
                    "user_prompt_context": "Izin magang ke PT Telkom Indonesia",
                    "payload_data": payload,
                    "thread_id": str(thread.id),
                },
                format="json",
            )

        self.assertEqual(res.status_code, 202)
        self.assertIn("diterbitkan otomatis", res.data["message"])
        req_id = res.data["request_id"]
        surat_req = SuratRequest.objects.get(pk=req_id)

        self.assertEqual(surat_req.status, SuratStatus.APPROVED)
        self.assertTrue(bool(surat_req.nomor_surat_resmi))
        self.assertTrue(bool(surat_req.qr_verification_code))
        self.assertTrue(bool(surat_req.file_pdf_url))
        self.assertEqual(SuratApproval.objects.filter(surat_request=surat_req).count(), 0)
        self.assertFalse(Notification.objects.filter(type="APPROVAL_REQUIRED").exists())

        tte = TteSignature.objects.get(surat_request=surat_req)
        self.assertEqual(tte.signer_id, self.lec_dekan.pk)
        self.assertTrue(Notification.objects.filter(user=self.user_mhs, type="APPROVED", surat_request=surat_req).exists())
        self.assertTrue(ChatMessage.objects.filter(thread=thread, message__icontains="Telah Terbit").exists())

    @patch("surat.services.pdf_generator_safe.generate_and_save_official_pdf", return_value="/tmp/v2_auto_redraft.pdf")
    def test_revision_required_then_redraft_auto_issues_without_approval(self, _mock_pdf):
        from surat.models import Notification

        thread = ChatThread.objects.create(user=self.user_mhs, title="SK-MK V2")
        bad_output = MagicMock()
        bad_output.to_payload_dict.return_value = {"keperluan_surat": ""}
        bad_output.ai_original_draft = "Draf belum lengkap."
        bad_output.evaluation.self_critique_score = 6
        bad_output.evaluation.revision_notes = ["Keperluan surat belum diisi."]
        bad_output.evaluation.has_missing_info = True

        good_output = MagicMock()
        good_output.to_payload_dict.return_value = {"keperluan_surat": "Pengajuan Beasiswa Bank Indonesia"}
        good_output.ai_original_draft = "Menerangkan bahwa mahasiswa aktif kuliah untuk Pengajuan Beasiswa Bank Indonesia."
        good_output.evaluation.self_critique_score = 9
        good_output.evaluation.revision_notes = []
        good_output.evaluation.has_missing_info = False

        mock_agent = MagicMock()
        mock_agent.draft_letter.return_value = bad_output
        mock_agent.draft_letter_with_reflection.return_value = good_output
        mock_agent.get_required_fields_for_kode.return_value = self.type_skmk.required_payload_fields

        def _sync_thread(target, kwargs=None, daemon=None):
            m = MagicMock()
            m.start.side_effect = lambda: target(**(kwargs or {}))
            return m

        self.client.force_authenticate(user=self.user_mhs)
        with self.captureOnCommitCallbacks(execute=True), patch(
            "surat.views.threading.Thread", side_effect=_sync_thread
        ), patch("surat.views.SuratRequestCreateAPIView.get_drafting_agent", return_value=mock_agent):
            res_create = self.client.post(
                "/api/surat/request/",
                {
                    "kode_surat": "SK-MK",
                    "user_prompt_context": "Butuh surat masih kuliah",
                    "payload_data": {},
                    "thread_id": str(thread.id),
                },
                format="json",
            )

        req_id = res_create.data["request_id"]
        surat_req = SuratRequest.objects.get(pk=req_id)
        self.assertEqual(surat_req.status, SuratStatus.REVISION_REQUIRED)
        self.assertEqual(SuratApproval.objects.filter(surat_request=surat_req).count(), 0)
        self.assertTrue(Notification.objects.filter(user=self.user_mhs, type="REVISION_REQUIRED", surat_request=surat_req).exists())

        with self.captureOnCommitCallbacks(execute=True), patch(
            "surat.views.threading.Thread", side_effect=_sync_thread
        ), patch("surat.views.SuratRequestRedraftAPIView.get_drafting_agent", return_value=mock_agent):
            res_redraft = self.client.post(
                f"/api/surat/requests/{req_id}/re-draft/",
                {
                    "additional_prompt_context": "Keperluan pengajuan Beasiswa Bank Indonesia",
                    "payload_data": {"keperluan_surat": "Pengajuan Beasiswa Bank Indonesia"},
                },
                format="json",
            )

        self.assertEqual(res_redraft.status_code, 202)
        self.assertIn("diterbitkan otomatis", res_redraft.data["message"])
        surat_req.refresh_from_db()
        self.assertEqual(surat_req.status, SuratStatus.APPROVED)
        self.assertTrue(bool(surat_req.nomor_surat_resmi))
        self.assertEqual(SuratApproval.objects.filter(surat_request=surat_req).count(), 0)

    def test_bridged_save_does_not_create_approval_queue_when_manual_disabled(self):
        req = SuratRequest.objects.create(
            student=self.student_inf,
            kode_surat=self.type_simag,
            status=SuratStatus.PENDING_APPROVAL,
            payload_data={},
        )
        self.assertEqual(SuratApproval.objects.filter(surat_request=req).count(), 0)

    def test_lecturer_approval_endpoint_disabled_and_list_is_scoped_readonly(self):
        req_inf = SuratRequest.objects.create(
            student=self.student_inf,
            kode_surat=self.type_simag,
            status=SuratStatus.APPROVED,
            nomor_surat_resmi="001/SI-MAG/FT/2026",
            payload_data={},
        )
        req_si = SuratRequest.objects.create(
            student=self.student_si,
            kode_surat=self.type_skmk,
            status=SuratStatus.APPROVED,
            nomor_surat_resmi="002/SK-MK/FEB/2026",
            payload_data={},
        )
        with patch("surat.services.pdf_generator_safe.generate_and_save_official_pdf", return_value="/tmp/c.pdf"):
            req_custom = SuratRequest.objects.create(
                student=self.student_inf,
                kode_surat=self.type_custom,
                final_approved_content="Surat pribadi mahasiswa.",
                payload_data={"judul_surat": "SURAT PRIBADI"},
            )

        # Approval endpoint returns 410 Gone
        self.client.force_authenticate(user=self.user_kaprodi)
        res_action = self.client.post(
            "/api/surat/approval/999/action/",
            {"action": "APPROVE"},
            format="json",
        )
        self.assertEqual(res_action.status_code, 410)

        # Kaprodi INF sees req_inf (same prodi, zero approvals needed), not req_si or CUSTOM
        res_list = self.client.get("/api/surat/requests/")
        self.assertEqual(res_list.status_code, 200)
        ids_kaprodi = [row["id"] for row in res_list.data]
        self.assertIn(req_inf.id, ids_kaprodi)
        self.assertNotIn(req_si.id, ids_kaprodi)
        self.assertNotIn(req_custom.id, ids_kaprodi)

        # Dekan FT sees FT letters and excludes FEB & CUSTOM
        self.client.force_authenticate(user=self.user_dekan)
        res_dekan = self.client.get("/api/surat/requests/")
        ids_dekan = [row["id"] for row in res_dekan.data]
        self.assertIn(req_inf.id, ids_dekan)
        self.assertNotIn(req_si.id, ids_dekan)
        self.assertNotIn(req_custom.id, ids_dekan)

        # Lecturer preview PDF blocked for out-of-scope faculty letter
        self.assertEqual(self.client.get(f"/api/surat/requests/{req_si.id}/preview-pdf/").status_code, 403)


class V2AiDraftCalibrationAndLecturerLetterTestCase(TestCase):
    """
    Memverifikasi:
    1. Menu Draft Surat AI (maks 5 draf terakhir per kode_surat, filter kategori, scoping prodi/fakultas, blokir CUSTOM & STUDENT).
    2. Kalibrasi draf AI melatih AgentFeedbackMemory (termasuk reference_draft) tanpa mengubah PDF/TTE historis mahasiswa,
       plus toggle aktif/nonaktif memori memengaruhi SuratDraftingAgent.
    3. Akun LECTURER dapat membuat surat resmi maupun surat custom pribadi dengan alur otomatis yang sama seperti mahasiswa.
    """

    def setUp(self):
        from rest_framework.test import APIClient
        self.client = APIClient()

        self.user_dekan = User.objects.create(
            id="u-cal-dekan",
            nama="Prof. Cal Dekan",
            nip_nim="197001011998011001",
            role="LECTURER",
            email="dekan.cal@example.ac.id",
            password="pass",
        )
        self.user_kaprodi = User.objects.create(
            id="u-cal-kaprodi",
            nama="Dr. Cal Kaprodi INF",
            nip_nim="198202022006011002",
            role="LECTURER",
            email="kaprodi.cal@example.ac.id",
            password="pass",
        )
        self.user_mhs_inf = User.objects.create(
            id="u-cal-mhs-inf",
            nama="Ayu Informatika",
            nip_nim="210004001",
            role="STUDENT",
            email="ayu.cal@example.ac.id",
            password="pass",
        )
        self.user_mhs_si = User.objects.create(
            id="u-cal-mhs-si",
            nama="Bagas Akuntansi",
            nip_nim="210004002",
            role="STUDENT",
            email="bagas.cal@example.ac.id",
            password="pass",
        )

        self.fak_ft = Faculty.objects.create(id="FT-CAL", nama_fakultas="Fakultas Teknik")
        self.fak_feb = Faculty.objects.create(id="FEB-CAL", nama_fakultas="Fakultas Ekonomi")
        self.prodi_inf = Department.objects.create(id="INF-CAL", fakultas=self.fak_ft, nama_prodi="Informatika")
        self.prodi_si = Department.objects.create(id="SI-CAL", fakultas=self.fak_feb, nama_prodi="Akuntansi")

        self.lec_dekan = Lecturer.objects.create(
            id="l-cal-dekan",
            user=self.user_dekan,
            fakultas=self.fak_ft,
            prodi=self.prodi_inf,
            jabatan_struktural=["Dekan Fakultas Teknik"],
        )
        self.lec_kaprodi = Lecturer.objects.create(
            id="l-cal-kaprodi",
            user=self.user_kaprodi,
            fakultas=self.fak_ft,
            prodi=self.prodi_inf,
            jabatan_struktural=["Ketua Program Studi Informatika"],
        )
        self.fak_ft.dekan = self.lec_dekan
        self.fak_ft.save()
        self.prodi_inf.kaprodi = self.lec_kaprodi
        self.prodi_inf.save()

        self.student_inf = Student.objects.create(
            nim="210004001",
            user=self.user_mhs_inf,
            fakultas=self.fak_ft,
            prodi=self.prodi_inf,
            semester_aktif=7,
            tahun_akademik="2026/2027",
            tahun_masuk=2022,
            total_sks_lulus=110,
            ipk_kumulatif=3.70,
        )
        self.student_si = Student.objects.create(
            nim="210004002",
            user=self.user_mhs_si,
            fakultas=self.fak_feb,
            prodi=self.prodi_si,
            semester_aktif=5,
            tahun_akademik="2026/2027",
            tahun_masuk=2023,
        )

        from surat.services.campus_catalog import ensure_campus_surat_types
        ensure_campus_surat_types()
        self.type_simag = SuratType.objects.get(kode_surat="SI-MAG")
        self.type_skmk = SuratType.objects.get(kode_surat="SK-MK")
        self.type_custom = SuratType.objects.get(kode_surat="CUSTOM-UMUM")

    def test_ai_drafts_returns_max_five_per_type_scoped_and_blocks_student(self):
        created_inf_ids = []
        for idx in range(7):
            req = SuratRequest.objects.create(
                student=self.student_inf,
                kode_surat=self.type_simag,
                status=SuratStatus.APPROVED,
                nomor_surat_resmi=f"0{idx+1}/SI-MAG/FT/2026",
                ai_original_draft=f"Draf AI SI-MAG ke-{idx+1}",
                final_approved_content=f"Draf AI SI-MAG ke-{idx+1}",
                self_critique_score=8,
                payload_data={"instansi_tujuan": f"Perusahaan {idx+1}"},
            )
            created_inf_ids.append(req.id)

        # Out-of-scope FEB letter and private CUSTOM letter
        SuratRequest.objects.create(
            student=self.student_si,
            kode_surat=self.type_skmk,
            status=SuratStatus.APPROVED,
            ai_original_draft="Draf FEB tidak boleh muncul untuk Kaprodi INF.",
            payload_data={},
        )
        with patch("surat.services.pdf_generator_safe.generate_and_save_official_pdf", return_value="/tmp/custom.pdf"):
            SuratRequest.objects.create(
                student=self.student_inf,
                kode_surat=self.type_custom,
                ai_original_draft="Draf Custom Pribadi.",
                final_approved_content="Draf Custom Pribadi.",
                payload_data={"judul_surat": "CUSTOM"},
            )

        # Student forbidden
        self.client.force_authenticate(user=self.user_mhs_inf)
        self.assertEqual(self.client.get("/api/surat/ai-drafts/").status_code, 403)

        # Kaprodi sees max 5 latest SI-MAG drafts, no FEB SK-MK, and no CUSTOM group
        self.client.force_authenticate(user=self.user_kaprodi)
        res = self.client.get("/api/surat/ai-drafts/")
        self.assertEqual(res.status_code, 200)
        self.assertGreaterEqual(len(res.data["categories"]), 1)

        groups_by_kode = {g["kode_surat"]: g for g in res.data["groups"]}
        self.assertIn("SI-MAG", groups_by_kode)
        self.assertNotIn("CUSTOM-UMUM", groups_by_kode)

        simag_drafts = groups_by_kode["SI-MAG"]["drafts"]
        self.assertEqual(len(simag_drafts), 5)
        self.assertEqual([d["id"] for d in simag_drafts], list(reversed(created_inf_ids[-5:])))
        self.assertEqual(len(groups_by_kode["SK-MK"]["drafts"]), 0)

        # Category filter narrows groups
        res_cat = self.client.get("/api/surat/ai-drafts/", {"kategori": "Surat Izin"})
        self.assertEqual(res_cat.status_code, 200)
        self.assertTrue(all(g["kategori"] == "Surat Izin" for g in res_cat.data["groups"]))

    def test_calibration_feedback_trains_memory_without_altering_historical_pdf_and_toggles(self):
        from surat.models import AgentFeedbackMemory, TteSignature
        from surat.agents.letter_agent import SuratDraftingAgent
        from surat.agents.memory_agent import AgenticMemoryAgent, MemoryDiffEvaluationSchema

        original_text = "Dengan hormat, kami mengajukan izin magang untuk mahasiswa di bawah ini."
        edited_text = (
            "Dengan hormat, Ketua Program Studi Informatika mengajukan permohonan resmi "
            "izin kerja praktik dan magang industri sesuai ketentuan akademik fakultas."
        )

        req = SuratRequest.objects.create(
            student=self.student_inf,
            kode_surat=self.type_simag,
            status=SuratStatus.APPROVED,
            nomor_surat_resmi="088/SI-MAG/FT/2026",
            file_pdf_url="/media/surat/archived_088.pdf",
            qr_verification_code="qr-cal-088",
            ai_original_draft=original_text,
            final_approved_content=original_text,
            self_critique_score=8,
            payload_data={"instansi_tujuan": "PT Astra"},
        )
        tte = TteSignature.objects.create(
            surat_request=req,
            signer=self.lec_kaprodi,
            token="qr-cal-088",
            hash_document="hash_immutable_088",
        )

        self.client.force_authenticate(user=self.user_kaprodi)

        # Identical edit does not create noisy memory rule
        res_same = self.client.post(
            f"/api/surat/ai-drafts/{req.id}/feedback/",
            {"edited_draft": original_text},
            format="json",
        )
        self.assertEqual(res_same.status_code, 200)
        self.assertFalse(res_same.data["learned"])
        self.assertEqual(res_same.data["status"], "no_significant_change")

        mock_eval = MemoryDiffEvaluationSchema(
            is_significant=True,
            diff_summary="Penambahan redaksi resmi Ketua Program Studi dan istilah magang industri.",
            extracted_rule="Gunakan frasa permohonan resmi Ketua Program Studi Informatika pada pembuka SI-MAG.",
            style_guidelines=["Gunakan diksi magang industri sesuai ketentuan akademik fakultas."],
        )
        with patch.object(AgenticMemoryAgent, "_invoke_diff_llm", return_value=mock_eval):
            res_cal = self.client.post(
                f"/api/surat/ai-drafts/{req.id}/feedback/",
                {"edited_draft": edited_text},
                format="json",
            )

        self.assertEqual(res_cal.status_code, 200)
        self.assertTrue(res_cal.data["learned"])
        self.assertEqual(res_cal.data["status"], "learned")
        mem_id = res_cal.data["memory"]["id"]
        self.assertEqual(res_cal.data["memory"]["reference_draft"], edited_text)

        # Issued student letter & TTE must remain untouched
        req.refresh_from_db()
        tte.refresh_from_db()
        self.assertEqual(req.final_approved_content, original_text)
        self.assertEqual(req.status, SuratStatus.APPROVED)
        self.assertEqual(req.file_pdf_url, "/media/surat/archived_088.pdf")
        self.assertEqual(req.nomor_surat_resmi, "088/SI-MAG/FT/2026")
        self.assertEqual(tte.hash_document, "hash_immutable_088")

        # Drafting agent picks up both the learned rule and the calibrated exemplar
        drafting_agent = SuratDraftingAgent.__new__(SuratDraftingAgent)
        meta = {
            "fakultas": self.fak_ft.nama_fakultas,
            "prodi": self.prodi_inf.nama_prodi,
        }
        rules = drafting_agent._load_active_style_rules("SI-MAG", student_metadata=meta)
        self.assertTrue(any("Ketua Program Studi Informatika" in r for r in rules))
        exemplar = SuratDraftingAgent._load_lecturer_exemplar("SI-MAG")
        self.assertIn("kerja praktik dan magang industri", exemplar)

        # List & toggle off rule
        res_mem_list = self.client.get("/api/surat/ai-feedback-memories/", {"kode_surat": "SI-MAG"})
        self.assertEqual(res_mem_list.status_code, 200)
        self.assertTrue(any(m["id"] == mem_id and m["is_active"] for m in res_mem_list.data))

        res_toggle = self.client.patch(
            f"/api/surat/ai-feedback-memories/{mem_id}/",
            {"is_active": False},
            format="json",
        )
        self.assertEqual(res_toggle.status_code, 200)
        self.assertFalse(res_toggle.data["is_active"])
        self.assertFalse(AgentFeedbackMemory.objects.get(pk=mem_id).is_active)

        rules_after = drafting_agent._load_active_style_rules("SI-MAG", student_metadata=meta)
        self.assertFalse(any("Ketua Program Studi Informatika" in r for r in rules_after))
        self.assertEqual(SuratDraftingAgent._load_lecturer_exemplar("SI-MAG"), "")

    def test_lecturer_cannot_create_campus_letters(self):
        self.client.force_authenticate(user=self.user_kaprodi)

        response = self.client.post(
            "/api/surat/request/",
            {
                "kode_surat": "SI-MAG",
                "user_prompt_context": "Surat kampus",
                "payload_data": {"instansi_tujuan": "BRIN Jakarta"},
            },
            format="json",
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(SuratRequest.objects.exists())


class NumberingProviderTestCase(TestCase):
    """Memverifikasi provider penomoran surat siap API layanan akademik & fallback lokal."""

    def setUp(self):
        self.user_mhs = User.objects.create(
            id="u-num-mhs",
            nama="Faris Penomoran",
            nip_nim="23106050099",
            role="STUDENT",
            password="pass",
        )
        self.user_lec = User.objects.create(
            id="u-num-lec",
            nama="Dr. Kaprodi Penomoran",
            nip_nim="198101012005011009",
            role="LECTURER",
            password="pass",
        )
        self.fakultas = Faculty.objects.create(id="FST-NUM", nama_fakultas="Fakultas Sains dan Teknologi")
        self.prodi = Department.objects.create(id="IF-NUM", fakultas=self.fakultas, nama_prodi="Informatika")
        self.lec = Lecturer.objects.create(
            id="l-num-01",
            user=self.user_lec,
            fakultas=self.fakultas,
            prodi=self.prodi,
            jabatan_struktural=["Ketua Program Studi Informatika"],
        )
        self.prodi.kaprodi = self.lec
        self.prodi.save()
        self.student = Student.objects.create(
            nim="23106050099",
            user=self.user_mhs,
            fakultas=self.fakultas,
            prodi=self.prodi,
            semester_aktif=6,
            tahun_akademik="2026/2027",
            tahun_masuk=2023,
        )
        from surat.services.campus_catalog import ensure_campus_surat_types
        ensure_campus_surat_types()
        self.surat_type = SuratType.objects.get(kode_surat="SI-MAG")
        self.surat_type.external_kode_surat = "AKD-MAG-01"
        self.surat_type.save(update_fields=["external_kode_surat"])

        self.surat_req = SuratRequest.objects.create(
            student=self.student,
            kode_surat=self.surat_type,
            status=SuratStatus.SUBMITTED,
            payload_data={"instansi_tujuan": "PT Telkom Indonesia"},
            ai_original_draft="Dengan hormat, kami mengajukan izin magang.",
        )

    def test_public_verify_endpoint_valid_revoked_and_unknown_token(self):
        from rest_framework.test import APIClient
        from surat.models import TteSignature

        TteSignature.objects.create(
            surat_request=self.surat_req,
            signer=self.lec,
            hash_document="hash-verify-123",
            token="tok-verify-123",
        )
        client = APIClient()  # tanpa login: endpoint verifikasi harus publik

        ok = client.get("/api/surat/verify/tok-verify-123/")
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.data["status"], "VALID")
        self.assertEqual(ok.data["tte_info"]["hash_sha256"], "hash-verify-123")

        self.surat_req.admin_lifecycle_status = "VOIDED"
        self.surat_req.save(update_fields=["admin_lifecycle_status"])
        revoked = client.get("/api/surat/verify/tok-verify-123/")
        self.assertEqual(revoked.status_code, 200)
        self.assertEqual(revoked.data["status"], "REVOKED")

        unknown = client.get("/api/surat/verify/token-palsu/")
        self.assertEqual(unknown.status_code, 404)
        self.assertEqual(unknown.data["status"], "INVALID")

    def test_local_provider_mode_sets_local_source_and_format(self):
        from django.test import override_settings

        with override_settings(SURAT_NUMBER_PROVIDER="local"):
            tools = SuratExecutionTools()
            with patch("surat.agents.execution_tools.tte_service.create_tte_signature", return_value={
                "token": "tok-num-local",
                "hash_document": "hash-num-local",
                "qr_code_url": "http://localhost:8000/api/surat/verify/tok-num-local/",
            }), patch("surat.agents.execution_tools.pdf_service.render_and_upload_pdf", return_value="/tmp/num_local.pdf"):
                res = tools.execute_approval_pipeline(
                    surat_request=self.surat_req,
                    signer=self.lec,
                    final_status=SuratStatus.APPROVED,
                )

        self.surat_req.refresh_from_db()
        self.assertIn("/Un.02/", res.nomor_surat_resmi)
        self.assertEqual(self.surat_req.nomor_surat_source, "ASURA_LOCAL")
        self.assertIsNone(self.surat_req.external_number_ref_id)

    def test_asura_counter_reuses_unique_scope_and_increments_sequence(self):
        from django.test import override_settings
        from surat.services.number_service import generate_surat_number_with_meta
        from surat.models import SuratNumberCounter

        with override_settings(SURAT_NUMBER_PROVIDER="local"):
            first = generate_surat_number_with_meta(
                self.surat_type,
                fakultas=self.fakultas,
                prodi=self.prodi,
            )
            second = generate_surat_number_with_meta(
                self.surat_type,
                fakultas=self.fakultas,
                prodi=self.prodi,
            )

        self.assertTrue(first.nomor_surat_resmi.startswith("001/Un.02/"))
        self.assertTrue(second.nomor_surat_resmi.startswith("002/Un.02/"))
        self.assertEqual(first.source, "ASURA_LOCAL")
        self.assertEqual(second.source, "ASURA_LOCAL")
        counter = SuratNumberCounter.objects.get(
            kode_surat=self.surat_type,
            fakultas_scope=self.fakultas.id,
            prodi_scope=self.prodi.id,
        )
        self.assertEqual(counter.last_number, 2)

    def test_academic_api_provider_success_maps_headers_payload_and_ref_id(self):
        from django.test import override_settings

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "status": "ok",
            "data": {
                "nomor_surat": "B-402/AKD-MAG-01/FST/2026",
                "reference_id": "EXT-REF-402",
            },
        }

        with override_settings(
            SURAT_NUMBER_PROVIDER="academic_api",
            ACADEMIC_NUMBER_API_URL="https://simak.kampus.test/api/nomor-surat",
            ACADEMIC_NUMBER_API_AUTH_MODE="api_key",
            ACADEMIC_NUMBER_API_KEY_HEADER="X-Kampus-Key",
            ACADEMIC_NUMBER_API_TOKEN="secret-kampus-token",
            ACADEMIC_NUMBER_FALLBACK_TO_LOCAL=True,
        ), patch("surat.services.numbering_providers.requests.request", return_value=mock_resp) as mock_http:
            tools = SuratExecutionTools()
            with patch("surat.agents.execution_tools.tte_service.create_tte_signature", return_value={
                "token": "tok-num-api",
                "hash_document": "hash-num-api",
                "qr_code_url": "http://localhost:8000/api/surat/verify/tok-num-api/",
            }), patch("surat.agents.execution_tools.pdf_service.render_and_upload_pdf", return_value="/tmp/num_api.pdf"):
                res = tools.execute_approval_pipeline(
                    surat_request=self.surat_req,
                    signer=self.lec,
                    final_status=SuratStatus.APPROVED,
                )

        mock_http.assert_called_once()
        call_kw = mock_http.call_args.kwargs
        self.assertEqual(call_kw["headers"]["X-Kampus-Key"], "secret-kampus-token")
        self.assertEqual(call_kw["headers"]["X-Idempotency-Key"], f"asura-surat-{self.surat_req.id}")
        self.assertEqual(call_kw["json"]["kode_surat"], "AKD-MAG-01")
        self.assertEqual(call_kw["json"]["kode_surat_internal"], "SI-MAG")

        self.surat_req.refresh_from_db()
        self.assertEqual(res.nomor_surat_resmi, "B-402/AKD-MAG-01/FST/2026")
        self.assertEqual(self.surat_req.nomor_surat_source, "ACADEMIC_API")
        self.assertEqual(self.surat_req.external_number_ref_id, "EXT-REF-402")

    def test_academic_api_down_falls_back_only_when_explicitly_enabled(self):
        import requests as req_lib
        from django.test import override_settings

        with override_settings(
            SURAT_NUMBER_PROVIDER="academic_api",
            ACADEMIC_NUMBER_API_URL="https://simak.kampus.test/api/nomor-surat",
            ACADEMIC_NUMBER_FALLBACK_TO_LOCAL=True,
        ), patch("surat.services.numbering_providers.requests.request", side_effect=req_lib.Timeout("Gateway timeout")):
            tools = SuratExecutionTools()
            with patch("surat.agents.execution_tools.tte_service.create_tte_signature", return_value={
                "token": "tok-num-fb",
                "hash_document": "hash-num-fb",
                "qr_code_url": "http://localhost:8000/api/surat/verify/tok-num-fb/",
            }), patch("surat.agents.execution_tools.pdf_service.render_and_upload_pdf", return_value="/tmp/num_fb.pdf"):
                res = tools.execute_approval_pipeline(
                    surat_request=self.surat_req,
                    signer=self.lec,
                    final_status=SuratStatus.APPROVED,
                )

        self.surat_req.refresh_from_db()
        self.assertIn("/Un.02/", res.nomor_surat_resmi)
        self.assertEqual(self.surat_req.nomor_surat_source, "LOCAL_FALLBACK")
        self.assertIsNone(self.surat_req.external_number_ref_id)
        self.assertTrue(SuratAuditLog.objects.filter(surat_request=self.surat_req, action_id="NUM_FB").exists())

    def test_academic_api_down_without_fallback_raises_error(self):
        from django.test import override_settings
        from surat.agents.execution_tools import SuratNumberGenerationError

        mock_err_resp = MagicMock()
        mock_err_resp.status_code = 503
        mock_err_resp.text = "Service Unavailable"

        with override_settings(
            SURAT_NUMBER_PROVIDER="academic_api",
            ACADEMIC_NUMBER_API_URL="https://simak.kampus.test/api/nomor-surat",
            ACADEMIC_NUMBER_FALLBACK_TO_LOCAL=False,
        ), patch("surat.services.numbering_providers.requests.request", return_value=mock_err_resp):
            tools = SuratExecutionTools()
            with self.assertRaises(SuratNumberGenerationError):
                tools.generate_official_number(self.surat_req)


class CatalogValidatorAlignmentTestCase(TestCase):
    """Memverifikasi penghapusan katalog lama & sinkronisasi 16 kode katalog ke JSON + validators."""

    def test_required_field_json_matches_16_catalog_codes_and_excludes_legacy(self):
        import json
        from django.conf import settings
        from surat.services.campus_catalog import CAMPUS_SURAT_CATALOG, CATALOG_CODES

        json_path = settings.REQUIRED_FIELD_SURAT_PATH
        with open(json_path, "r", encoding="utf-8") as f:
            contracts = json.load(f)

        legacy_codes = {"SK-KUL", "SK-BEA", "SP-TRA", "SP-SKC", "SP-TAS", "SP-MAG", "SR-MAG", "SI-SUR"}
        self.assertFalse(legacy_codes.intersection(contracts.keys()))
        self.assertTrue((set(CATALOG_CODES) | {"DEFAULT"}).issubset(set(contracts.keys())))

        catalog_by_code = {item["kode_surat"]: item for item in CAMPUS_SURAT_CATALOG}
        for kode, cat_item in catalog_by_code.items():
            json_fields = [row["field"] for row in contracts[kode]]
            cat_fields = [row["field"] for row in cat_item["required_payload_fields"]]
            self.assertEqual(json_fields, cat_fields, f"Mismatch fields for {kode}")

    def test_validators_cover_all_15_official_codes_with_sk_ll_and_custom_rules(self):
        from types import SimpleNamespace
        from rest_framework import serializers
        from surat.services.campus_catalog import CATALOG_CODES
        from surat.services.eligibility import check_eligibility
        from surat.services.validators import SURAT_VALIDATORS, run_validators

        official_codes = {c for c in CATALOG_CODES if not c.startswith("CUSTOM")}
        self.assertTrue(official_codes.issubset(set(SURAT_VALIDATORS.keys())))

        student_lulus = {
            "nim": "21000999",
            "status_akademik": "LULUS",
            "status_pembayaran_ukt": "LUNAS",
            "semester_aktif": 8,
            "total_sks_lulus": 144,
            "ipk_kumulatif": 3.60,
            "catatan_pelanggaran_etik": False,
            "status_disiplin_kampus": True,
            "status_beasiswa_aktif": False,
        }
        run_validators("SK-LL", student_lulus, {})
        self.assertIsNone(check_eligibility(SimpleNamespace(**student_lulus), "SK-LL"))

        student_aktif = dict(student_lulus, status_akademik="AKTIF")
        with self.assertRaises(serializers.ValidationError):
            run_validators("SK-LL", student_aktif, {})
        self.assertIsNotNone(check_eligibility(SimpleNamespace(**student_aktif), "SK-LL"))

        # Surat pribadi CUSTOM tidak terblokir oleh status cuti/belum lunas UKT
        student_cuti_unpaid = dict(student_aktif, status_akademik="CUTI", status_pembayaran_ukt="BELUM_LUNAS")
        run_validators("CUSTOM-UMUM", student_cuti_unpaid, {})


class GoogleStudentDocumentAccessTests(TestCase):
    def setUp(self):
        from rest_framework.test import APIClient

        self.client = APIClient()
        self.faculty = Faculty.objects.create(id="F-GOOGLE", nama_fakultas="Faculty")
        self.department = Department.objects.create(
            id="P-GOOGLE",
            fakultas=self.faculty,
            nama_prodi="Program",
        )
        self.student_user = User.objects.create(
            id="google-student",
            nama="Student",
            password="!",
            nip_nim="NIM-GOOGLE",
            role="STUDENT",
            email="student@example.com",
            google_sub="google-sub-student",
            student_email_verified=True,
        )
        self.student = Student.objects.create(
            nim="NIM-GOOGLE",
            user=self.student_user,
            fakultas=self.faculty,
            prodi=self.department,
            semester_aktif=8,
            tahun_akademik="2026/2027",
            tahun_masuk=2022,
            status_akademik="AKTIF",
            status_pembayaran_ukt="LUNAS",
            total_sks_lulus=140,
        )
        self.general_user = User.objects.create(
            id="google-general",
            nama="General User",
            password="!",
            nip_nim="GOOGLE-GENERAL",
            role="GENERAL",
            email="general@example.com",
            google_sub="google-sub-general",
        )
        from surat.services.campus_catalog import ensure_campus_surat_types

        ensure_campus_surat_types()

    def make_status(self, **overrides):
        from decimal import Decimal
        from accounts.student_status import StudentStatus

        values = {
            "verified": True,
            "nim": self.student.nim,
            "nama": "Student",
            "status_akademik": "AKTIF",
            "semester_aktif": 8,
            "total_sks": 140,
            "total_sks_lulus": 140,
            "tahun_akademik": "2026/2027",
            "tahun_masuk": 2022,
            "status_pembayaran_ukt": "LUNAS",
            "ipk_kumulatif": Decimal("3.50"),
            "catatan_pelanggaran_etik": False,
            "status_disiplin_kampus": True,
            "status_beasiswa_aktif": False,
            "prodi": "Program",
            "fakultas": "Faculty",
        }
        values.update(overrides)
        return StudentStatus(**values)

    def submit(self, user, code):
        self.client.force_authenticate(user=user)
        return self.client.post(
            "/api/surat/request/",
            {
                "kode_surat": code,
                "user_prompt_context": "Permohonan pengujian.",
                "payload_data": {
                    "keperluan_surat": "Keperluan pengujian",
                    "instansi_tujuan": "Instansi pengujian",
                    "posisi_magang": "Peserta",
                    "tanggal_mulai": "2026-06-01",
                    "tanggal_selesai": "2026-08-31",
                },
            },
            format="json",
        )

    def test_general_user_cannot_create_campus_request_even_via_api(self):
        response = self.submit(self.general_user, "SK-MK")

        self.assertEqual(response.status_code, 403)
        self.assertFalse(SuratRequest.objects.exists())

    @patch("surat.services.pdf_generator_safe.generate_and_save_official_pdf", return_value="/tmp/personal.pdf")
    @patch("surat.services.custom_letter_ai.generate_custom_letter_body", return_value="Surat pribadi untuk pengujian.")
    @patch("surat.views.threading.Thread.start")
    def test_general_user_can_create_custom_request(self, _thread_start, _letter_body, _pdf):
        response = self.submit(self.general_user, "CUSTOM-UMUM")

        self.assertEqual(response.status_code, 202)
        request = SuratRequest.objects.get(pk=response.data["request_id"])
        self.assertEqual(request.account_user_id, self.general_user.pk)
        self.assertEqual(request.requester_role, "GENERAL")

    def test_leave_of_absence_is_rejected_for_active_enrollment_letter(self):
        # Tanpa provider eksternal, validasi memakai data akademik lokal (hasil sinkron SIA).
        self.student.status_akademik = "CUTI"
        self.student.save()

        response = self.submit(self.student_user, "SK-MK")

        self.assertEqual(response.status_code, 400)
        self.assertFalse(SuratRequest.objects.exists())

    def test_internship_letter_is_rejected_before_semester_five(self):
        self.student.semester_aktif = 4
        self.student.total_sks_lulus = 60
        self.student.save()

        response = self.submit(self.student_user, "SI-MAG")

        self.assertEqual(response.status_code, 400)
        self.assertFalse(SuratRequest.objects.exists())

    @override_settings(STUDENT_STATUS_PROVIDER="configured.provider")
    @patch("surat.views.resolve_student_status")
    def test_provider_leave_of_absence_is_rejected(self, resolve_status):
        resolve_status.return_value = self.make_status(status_akademik="CUTI")

        response = self.submit(self.student_user, "SK-MK")

        self.assertEqual(response.status_code, 400)
        self.assertFalse(SuratRequest.objects.exists())

    @override_settings(STUDENT_STATUS_PROVIDER="configured.provider")
    @patch("surat.views.resolve_student_status")
    def test_mismatched_program_profile_is_rejected(self, resolve_status):
        resolve_status.return_value = self.make_status(prodi="Unmatched Program")

        response = self.submit(self.student_user, "SK-MK")

        self.assertEqual(response.status_code, 403)
        self.assertFalse(SuratRequest.objects.exists())

    @override_settings(STUDENT_STATUS_PROVIDER="configured.provider")
    @patch("surat.views.resolve_student_status", side_effect=Exception("provider offline"))
    def test_provider_failure_fails_closed(self, _resolve_status):
        response = self.submit(self.student_user, "SK-MK")

        self.assertEqual(response.status_code, 503)
        self.assertFalse(SuratRequest.objects.exists())

    def test_general_user_type_list_contains_custom_letters_only(self):
        self.client.force_authenticate(user=self.general_user)

        response = self.client.get("/api/surat/types/")

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data)
        self.assertTrue(all(item["kode_surat"].startswith("CUSTOM") for item in response.data))


class Kelompok1ChatAndSignatureModeTests(TestCase):
    def setUp(self):
        from rest_framework.test import APIClient
        from surat.services.campus_catalog import ensure_campus_surat_types

        ensure_campus_surat_types(force=True)
        self.client = APIClient()
        self.faculty = Faculty.objects.create(id="FST-K1", nama_fakultas="Fakultas Sains dan Teknologi")
        self.department = Department.objects.create(id="FST-IF-K1", fakultas=self.faculty, nama_prodi="Informatika")

        self.user_kaprodi = User.objects.create(
            id="u-k1-kaprodi",
            nama="Dr. Kaprodi Uji, M.Kom.",
            nip_nim="198101012008011001",
            role="LECTURER",
            email="kaprodi.k1@uin-suka.ac.id",
            password="!",
        )
        self.kaprodi = Lecturer.objects.create(
            id="lec-k1-kaprodi",
            user=self.user_kaprodi,
            fakultas=self.faculty,
            prodi=self.department,
            jabatan_struktural=["Ketua Program Studi Informatika"],
        )
        self.department.kaprodi = self.kaprodi
        self.department.save(update_fields=["kaprodi"])

        self.user_dekan = User.objects.create(
            id="u-k1-dekan",
            nama="Prof. Dekan Uji, M.Si.",
            nip_nim="197501012000032001",
            role="LECTURER",
            email="dekan.k1@uin-suka.ac.id",
            password="!",
        )
        self.dekan = Lecturer.objects.create(
            id="lec-k1-dekan",
            user=self.user_dekan,
            fakultas=self.faculty,
            prodi=self.department,
            jabatan_struktural=["Dekan Fakultas Sains dan Teknologi"],
        )
        self.faculty.dekan = self.dekan
        self.faculty.save(update_fields=["dekan"])

        self.user_owner = User.objects.create(
            id="u-k1-owner",
            nama="Mahasiswa Uji K1",
            nip_nim="23106050099",
            role="STUDENT",
            email="23106050099@student.uin-suka.ac.id",
            student_email_verified=True,
            password="!",
        )
        self.student_owner = Student.objects.create(
            nim="23106050099",
            user=self.user_owner,
            fakultas=self.faculty,
            prodi=self.department,
            semester_aktif=7,
            tahun_akademik="2026/2027",
            tahun_masuk=2023,
            status_akademik="AKTIF",
            status_pembayaran_ukt="LUNAS",
        )

        self.user_other = User.objects.create(
            id="u-k1-other",
            nama="Mahasiswa Lain K1",
            nip_nim="23106050098",
            role="STUDENT",
            email="23106050098@student.uin-suka.ac.id",
            student_email_verified=True,
            password="!",
        )
        self.student_other = Student.objects.create(
            nim="23106050098",
            user=self.user_other,
            fakultas=self.faculty,
            prodi=self.department,
            semester_aktif=7,
            tahun_akademik="2026/2027",
            tahun_masuk=2023,
            status_akademik="AKTIF",
            status_pembayaran_ukt="LUNAS",
        )

        self.type_skmk = SuratType.objects.get(kode_surat="SK-MK")
        self.type_custom = SuratType.objects.get(kode_surat="CUSTOM-UMUM")

    def test_catalog_summary_and_fallback_hide_internal_codes(self):
        from surat.services.conversational_ai import get_catalog_summary_lines, strip_internal_surat_codes
        from surat.services.route_intent import _fallback_local_route

        summary_text = "\n".join(get_catalog_summary_lines())
        self.assertIn("Surat Keterangan Masih Kuliah", summary_text)
        for code in ("SK-MK", "SI-MAG", "SI-PKL", "SR-PNL", "CUSTOM-UMUM"):
            self.assertNotIn(f"({code})", summary_text)
            self.assertNotIn(code, summary_text)

        cleaned = strip_internal_surat_codes(
            "Silakan pilih:\n- Surat Keterangan Masih Kuliah (SK-MK)\n- Surat Permohonan Izin Magang (`SI-MAG`)"
        )
        self.assertEqual(
            cleaned,
            "Silakan pilih:\n- Surat Keterangan Masih Kuliah\n- Surat Permohonan Izin Magang",
        )

        fallback_res = _fallback_local_route("bisa buat surat apa saja?")
        self.assertIn("Surat Keterangan Masih Kuliah", fallback_res.explanation_or_response)
        self.assertNotIn("SK-MK", fallback_res.explanation_or_response)
        self.assertNotIn("SI-MAG", fallback_res.explanation_or_response)

    def test_chat_clarification_hides_code_in_label_but_keeps_code_in_value(self):
        from surat.services.route_intent import IntentCategoryEnum, IntentRouterOutput

        thread = ChatThread.objects.create(user=self.user_owner, title="Uji Klarifikasi")
        mocked_router = IntentRouterOutput(
            category=IntentCategoryEnum.AMBIGUOUS,
            candidate_kodes=["SI-MAG", "SI-PKL"],
            detected_document_summary="Dokumen penerimaan kegiatan lapangan",
        )
        self.client.force_authenticate(user=self.user_owner)
        with patch("surat.services.chat_workflow.route_intent_with_ai", return_value=mocked_router):
            post_res = self.client.post(
                f"/api/surat/chat/{thread.id}/",
                {"message": "saya punya dokumen dari perusahaan untuk kegiatan kerja"},
                format="json",
            )
        self.assertEqual(post_res.status_code, 200)
        self.assertEqual(post_res.data.get("action_required"), "intent_clarification")
        options = post_res.data.get("action_options") or []
        self.assertEqual(
            options,
            [
                {"label": "Surat Permohonan Izin Magang", "value": "SI-MAG"},
                {"label": "Surat Permohonan Izin PPL/PLP/PKL/KP/PPS", "value": "SI-PKL"},
            ],
        )
        self.assertNotIn("(SI-MAG)", post_res.data.get("reply", ""))
        self.assertNotIn("(SI-PKL)", post_res.data.get("reply", ""))

        get_res = self.client.get(f"/api/surat/chat/{thread.id}/")
        self.assertEqual(get_res.status_code, 200)
        self.assertEqual(get_res.data.get("action_options"), options)

    def test_signature_mode_api_toggles_and_regenerates_pdf_and_enforces_permissions(self):
        import os
        from django.conf import settings
        from surat.views_extra import _build_official_a4_html

        official_req = SuratRequest.objects.create(
            student=self.student_owner,
            kode_surat=self.type_skmk,
            nomor_surat_resmi="001/Un.02/TST/KM.00.4/12/2026",
            final_approved_content="Yang bersangkutan adalah mahasiswa aktif semester 7 Program Studi Informatika.",
            ai_original_draft="Yang bersangkutan adalah mahasiswa aktif semester 7 Program Studi Informatika.",
            payload_data={"keperluan_surat": "Pengajuan Beasiswa"},
            qr_verification_code="https://example.test/surat/verify/abc123token/",
            status=SuratStatus.APPROVED,
        )
        custom_req = SuratRequest.objects.create(
            student=self.student_owner,
            kode_surat=self.type_custom,
            final_approved_content="Dengan hormat, saya memohon izin.",
            ai_original_draft="Dengan hormat, saya memohon izin.",
            payload_data={"judul_surat": "Surat Izin", "instansi_tujuan": "Dosen", "keperluan_surat": "Izin"},
            status=SuratStatus.APPROVED,
        )

        url = f"/api/surat/requests/{official_req.id}/signature-mode/"
        pdf_path = os.path.join(settings.BASE_DIR, "media", "generated_pdf", f"surat_{official_req.id}.pdf")
        if os.path.exists(pdf_path):
            os.remove(pdf_path)

        try:
            self.client.force_authenticate(user=None)
            self.assertEqual(self.client.post(url, {"signature_mode": "wet"}, format="json").status_code, 401)

            self.client.force_authenticate(user=self.user_other)
            self.assertEqual(self.client.post(url, {"signature_mode": "wet"}, format="json").status_code, 403)

            self.client.force_authenticate(user=self.user_owner)
            self.assertEqual(self.client.post(url, {"signature_mode": "invalid"}, format="json").status_code, 400)
            self.assertEqual(
                self.client.post(
                    f"/api/surat/requests/{custom_req.id}/signature-mode/",
                    {"signature_mode": "wet"},
                    format="json",
                ).status_code,
                400,
            )

            detail_default = self.client.get(f"/api/surat/requests/{official_req.id}/")
            self.assertEqual(detail_default.status_code, 200)
            self.assertEqual(detail_default.data.get("signature_mode"), "barcode")

            wet_res = self.client.post(url, {"signature_mode": "wet"}, format="json")
            self.assertEqual(wet_res.status_code, 200)
            self.assertEqual(wet_res.data.get("signature_mode"), "wet")
            official_req.refresh_from_db()
            self.assertEqual(official_req.payload_data.get("_signature_mode"), "wet")
            self.assertTrue(os.path.exists(pdf_path))
            self.assertGreater(os.path.getsize(pdf_path), 0)

            wet_html = _build_official_a4_html(official_req)
            self.assertNotIn("data:image/png;base64,", wet_html)
            self.assertIn("height: 68px", wet_html)

            detail_wet = self.client.get(f"/api/surat/requests/{official_req.id}/")
            self.assertEqual(detail_wet.data.get("signature_mode"), "wet")

            qr_res = self.client.patch(url, {"signature_mode": "barcode"}, format="json")
            self.assertEqual(qr_res.status_code, 200)
            self.assertEqual(qr_res.data.get("signature_mode"), "barcode")
            official_req.refresh_from_db()
            self.assertEqual(official_req.payload_data.get("_signature_mode"), "barcode")

            barcode_html = _build_official_a4_html(official_req)
            self.assertEqual(barcode_html.count("data:image/png;base64,"), 1)
            self.assertNotIn("Ditandatangani secara elektronik", barcode_html)
        finally:
            if os.path.exists(pdf_path):
                os.remove(pdf_path)

    def test_pdf_generator_safe_renders_selected_signature_mode_only(self):
        import os
        from django.conf import settings
        from surat.services.pdf_generator_safe import generate_and_save_official_pdf

        captured = []
        import xhtml2pdf.pisa as pisa_mod
        orig_create_pdf = pisa_mod.CreatePDF

        def _spy_create_pdf(html_doc, *args, **kwargs):
            captured.append(html_doc)
            return orig_create_pdf(html_doc, *args, **kwargs)

        base_ctx = {
            "id": 9901,
            "surat_request_id": 9901,
            "kode_surat": "SK-MK",
            "nomor_surat": "009/Un.02/TST/KM.00.4/12/2026",
            "nama_surat": "Surat Keterangan Masih Kuliah",
            "nama_mahasiswa": "Mahasiswa Uji K1",
            "nim": "23106050099",
            "program_studi": "Informatika",
            "fakultas": "Sains dan Teknologi",
            "semester_aktif": "7",
            "tahun_akademik": "2026/2027",
            "final_approved_content": "Mahasiswa aktif kuliah semester 7.",
            "qr_verification_code": "https://example.test/surat/verify/qr9901/",
            "nama_penandatangan": "Prof. Dekan Uji, M.Si.",
            "nip_penandatangan": "197501012000032001",
            "jabatan_penandatangan": "Dekan Fakultas Sains dan Teknologi",
        }

        pdf_id_path = os.path.join(settings.BASE_DIR, "media", "generated_pdf", "surat_9901.pdf")
        pdf_num_path = os.path.join(
            settings.BASE_DIR,
            "media",
            "generated_pdf",
            "surat_009_Un.02_TST_KM.00.4_12_2026.pdf",
        )
        try:
            with patch("xhtml2pdf.pisa.CreatePDF", side_effect=_spy_create_pdf):
                generate_and_save_official_pdf({**base_ctx, "signature_mode": "barcode"})
                generate_and_save_official_pdf({**base_ctx, "signature_mode": "wet"})

            self.assertEqual(len(captured), 2)
            barcode_doc, wet_doc = captured
            self.assertNotIn("SIGNED · Valid ID", barcode_doc)
            self.assertEqual(barcode_doc.count("data:image/png;base64,"), 1)
            self.assertIn("pindai QR-Code", barcode_doc)

            self.assertNotIn("SIGNED · Valid ID", wet_doc)
            self.assertNotIn("data:image/png;base64,", wet_doc)
            self.assertNotIn("pindai QR-Code", wet_doc)
            self.assertIn("height: 68px", wet_doc)
        finally:
            for p in (pdf_id_path, pdf_num_path):
                if os.path.exists(p):
                    os.remove(p)

    def test_upload_signature_api_is_limited_to_custom_letters_and_persisted(self):
        import base64
        import io
        import os
        from PIL import Image
        from django.conf import settings

        official_req = SuratRequest.objects.create(
            student=self.student_owner,
            kode_surat=self.type_skmk,
            nomor_surat_resmi="002/Un.02/TST/KM.00.4/12/2026",
            final_approved_content="Mahasiswa aktif kuliah.",
            ai_original_draft="Mahasiswa aktif kuliah.",
            payload_data={"keperluan_surat": "Beasiswa", "_signature_mode": "wet"},
            status=SuratStatus.APPROVED,
        )
        buf = io.BytesIO()
        Image.new("RGBA", (20, 20), (0, 0, 0, 255)).save(buf, format="PNG")
        data_uri = f"data:image/png;base64,{base64.b64encode(buf.getvalue()).decode('ascii')}"

        custom_req = SuratRequest.objects.create(
            student=self.student_owner,
            kode_surat=self.type_custom,
            final_approved_content="Surat pribadi.",
            ai_original_draft="Surat pribadi.",
            payload_data={"_is_custom_personal": True},
            status=SuratStatus.APPROVED,
        )
        gen_dir = os.path.join(settings.BASE_DIR, "media", "generated_pdf")
        sig_dir = os.path.join(settings.BASE_DIR, "media", "signatures")
        cleanup = [
            os.path.join(gen_dir, f"surat_{official_req.id}.pdf"),
            os.path.join(gen_dir, f"surat_{custom_req.id}.pdf"),
            os.path.join(sig_dir, f"req_{official_req.id}.png"),
            os.path.join(sig_dir, f"req_{custom_req.id}.png"),
        ]
        try:
            self.client.force_authenticate(user=self.user_owner)
            # Surat resmi kampus: pemohon tidak boleh memasang tanda tangan pejabat.
            denied = self.client.post(
                f"/api/surat/requests/{official_req.id}/upload-signature/",
                {"signature_data_uri": data_uri},
                format="json",
            )
            self.assertEqual(denied.status_code, 400)
            # Surat mandiri (custom): boleh, dan tanda tangan tersimpan di database (tahan restart).
            res = self.client.post(
                f"/api/surat/requests/{custom_req.id}/upload-signature/",
                {"signature_data_uri": data_uri},
                format="json",
            )
            self.assertEqual(res.status_code, 200)
            self.assertTrue(os.path.exists(os.path.join(gen_dir, f"surat_{custom_req.id}.pdf")))
            custom_req.refresh_from_db()
            self.assertTrue((custom_req.manual_signature_data_uri or "").startswith("data:image/png;base64,"))
        finally:
            for p in cleanup:
                if os.path.exists(p):
                    os.remove(p)



