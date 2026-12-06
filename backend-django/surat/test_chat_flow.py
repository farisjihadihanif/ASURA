from django.test import SimpleTestCase

from surat.services.chat_workflow import (
    _field_examples,
    _is_explicit_switch_request,
    _is_help_question,
)


class ChatFlowHeuristicsTests(SimpleTestCase):
    def test_field_words_do_not_trigger_letter_switch(self):
        # "beasiswa" dan "sakit" adalah isian, bukan perintah ganti surat.
        self.assertFalse(_is_explicit_switch_request("pengajuan beasiswa prestasi", "SK-TB", "SK-MK"))
        self.assertFalse(_is_explicit_switch_request("beasiswa prestasi", "SK-TB", "SK-MK"))
        self.assertFalse(
            _is_explicit_switch_request("izin tidak mengikuti kelas karena sakit", "CUSTOM-SAKIT", "CUSTOM-UMUM")
        )

    def test_explicit_requests_still_offer_switch(self):
        self.assertTrue(_is_explicit_switch_request("aku mau buat surat izin magang", "SI-MAG", "SK-MK"))
        self.assertTrue(_is_explicit_switch_request("ganti ke surat tidak menerima beasiswa", "SK-TB", "SK-MK"))
        self.assertTrue(_is_explicit_switch_request("SK-TB", "SK-TB", "SK-MK"))
        self.assertFalse(_is_explicit_switch_request("buat surat masih kuliah", "SK-MK", "SK-MK"))

    def test_custom_to_custom_never_switches(self):
        self.assertFalse(_is_explicit_switch_request("buat surat izin sakit", "CUSTOM-SAKIT", "CUSTOM-UMUM"))

    def test_help_questions_are_detected(self):
        self.assertTrue(_is_help_question("contoh nya apa kalau utk sk masih kuliah?"))
        self.assertTrue(_is_help_question("maksudnya gimana?"))
        self.assertFalse(_is_help_question("pengajuan beasiswa prestasi"))
        self.assertFalse(_is_help_question("tunjangan orang tua"))

    def test_examples_come_from_field_description(self):
        item = {
            "field": "keperluan_surat",
            "description": "Tujuan penggunaan Surat (misal pengajuan beasiswa, tunjangan orang tua, BPJS)",
        }
        ex = _field_examples(item, "SK-MK")
        self.assertIn("Pengajuan beasiswa", ex)
        self.assertLessEqual(len(ex), 5)
        self.assertEqual(_field_examples(item, "CUSTOM-UMUM"), [])


import uuid

from django.test import TestCase

from surat.services.campus_catalog import ensure_campus_surat_types
from surat.services.chat_workflow import handle_incoming_chat_with_redis


NO_THREAD = str(uuid.uuid4())


class ChatSlotFlowTests(TestCase):
    def setUp(self):
        ensure_campus_surat_types()

    def _session(self, intent="SK-MK"):
        return {"intent": intent, "slots": {}}

    def test_beasiswa_answer_fills_keperluan_instead_of_asking_to_switch(self):
        session = self._session()
        reply = handle_incoming_chat_with_redis(NO_THREAD, "pengajuan beasiswa prestasi", session)
        self.assertNotIn("Perhatian: Sesi saat ini", reply)
        self.assertFalse(session.get("is_waiting_for_switch_confirmation"))
        self.assertEqual(session["slots"].get("keperluan_surat"), "pengajuan beasiswa prestasi")

    def test_help_question_returns_examples_and_does_not_fill_slot(self):
        session = self._session()
        reply = handle_incoming_chat_with_redis(NO_THREAD, "contoh nya apa kalau utk sk masih kuliah?", session)
        self.assertFalse(session["slots"].get("keperluan_surat"))
        self.assertIn("Contoh isian", reply)
        self.assertIn("Pengajuan beasiswa", session.get("field_suggestions", []))

    def test_explicit_request_for_other_letter_still_asks_to_switch(self):
        session = self._session()
        reply = handle_incoming_chat_with_redis(NO_THREAD, "aku mau buat surat izin magang", session)
        self.assertIn("Perhatian: Sesi saat ini", reply)
        self.assertTrue(session.get("is_waiting_for_switch_confirmation"))

    def test_declining_switch_asks_for_field_again_without_invalid_input_message(self):
        session = self._session()
        handle_incoming_chat_with_redis(NO_THREAD, "aku mau buat surat izin magang", session)
        reply = handle_incoming_chat_with_redis(NO_THREAD, "Tidak", session)
        self.assertIn("peralihan dibatalkan", reply)
        self.assertNotIn("tidak sesuai atau belum tepat", reply)
        self.assertTrue(session.get("field_suggestions"))

    def test_custom_letter_detail_with_sakit_does_not_offer_switch(self):
        session = {"intent": "CUSTOM-UMUM", "slots": {"judul_surat": "Izin Sakit", "instansi_tujuan": "Dosen"}}
        reply = handle_incoming_chat_with_redis(
            NO_THREAD,
            "izin tidak mengikuti kelas karena sakit di matakuliah Perancangan Komputasi Interaktif",
            session,
        )
        self.assertNotIn("Perhatian: Sesi saat ini", reply)
        self.assertTrue(session["slots"].get("keperluan_surat"))


class PersonalAbsenceIntentTests(TestCase):
    def test_izin_tidak_ikut_kuliah_is_custom(self):
        from surat.services.detect_intent import detect_intent_dynamically

        ensure_campus_surat_types()
        msg = "mau buat surat izin tidak mengikuti perkuliahan mata kuliah Perancangan Komputasi Interaktif ke Pak Agung"
        self.assertEqual(detect_intent_dynamically(msg), "CUSTOM-UMUM")


class ComplaintNotIntentTests(TestCase):
    def test_complaint_is_not_a_letter_request(self):
        from surat.services.detect_intent import detect_intent_dynamically

        ensure_campus_surat_types()
        self.assertIsNone(detect_intent_dynamically("trs tadi knpa kamu bilang aku bisa buat smua surat kampus lawak bgt"))
        self.assertIsNone(detect_intent_dynamically("kenapa surat saya tidak bisa dibuat?"))

    def test_real_request_still_custom(self):
        from surat.services.detect_intent import detect_intent_dynamically

        ensure_campus_surat_types()
        self.assertEqual(detect_intent_dynamically("tolong buatkan surat pernyataan untuk bank"), "CUSTOM-UMUM")


class CustomLetterExtractionTests(SimpleTestCase):
    FIELDS = [
        {"field": "judul_surat", "label": "Jenis / Perihal Surat"},
        {"field": "instansi_tujuan", "label": "Tujuan / Penerima Surat"},
        {"field": "keperluan_surat", "label": "Keperluan / Detail Isi Surat"},
    ]
    MSG = (
        "mau buat surat izin tidak mengikuti perkuliahan mata kuliah Perancangan Komputasi "
        "Interaktif ke Pak agung Fatwanto krn aku lagi ada Acara Nation Building Djarum"
    )

    def test_first_message_fills_all_three_slots(self):
        from surat.services.chat_workflow import extract_composite_slots_deterministically

        got = extract_composite_slots_deterministically(self.MSG, self.FIELDS, {})
        self.assertEqual(got["instansi_tujuan"], "Pak Agung Fatwanto")
        self.assertEqual(
            got["judul_surat"],
            "Surat Izin Tidak Mengikuti Perkuliahan Mata Kuliah Perancangan Komputasi Interaktif",
        )
        self.assertIn("sedang ada Acara Nation Building Djarum".lower(), got["keperluan_surat"].lower())
        self.assertTrue(got["keperluan_surat"].lower().startswith("saya sedang") or "saya sedang" in got["keperluan_surat"].lower())

    def test_title_not_cut_mid_word(self):
        from surat.services.custom_letter_ai import normalize_letter_title

        t = normalize_letter_title(self.MSG)
        self.assertTrue(t.endswith("Interaktif"), t)
