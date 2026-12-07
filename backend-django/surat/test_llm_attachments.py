from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from surat.services import llm_client


def _resp(text):
    return SimpleNamespace(
        status_code=200,
        json=lambda: {"choices": [{"message": {"content": text}}]},
        text=text,
    )


class GroqImageAttachmentTests(SimpleTestCase):
    def test_image_is_read_by_vision_model_and_passed_as_text(self):
        calls = []

        def fake_post(url, headers=None, json=None, timeout=None):
            calls.append(json)
            if "llama-4" in json["model"]:
                return _resp("Seminar Nasional AI, 12 Desember 2026, Aula UIN Sunan Kalijaga")
            return _resp("ok")

        image = {"name": "poster.jpg", "mime_type": "image/jpeg", "bytes": b"\xff\xd8fakejpeg"}
        with patch.object(llm_client.requests, "post", side_effect=fake_post):
            result = llm_client._call_openai_compatible_once(
                provider="groq",
                base_url="https://api.groq.com/openai/v1",
                api_key="k",
                models=["openai/gpt-oss-120b"],
                system_instruction="sys",
                prompt="Buatkan surat izin",
                temperature=0.2,
                timeout=20,
                want_json=False,
                json_schema=None,
                attachments=[image],
            )

        self.assertEqual(result.text, "ok")
        main_call = calls[-1]
        self.assertEqual(main_call["model"], "openai/gpt-oss-120b")
        user_content = main_call["messages"][-1]["content"]
        self.assertIsInstance(user_content, str)  # teks biasa, bukan image_url
        self.assertIn("Seminar Nasional AI", user_content)
        self.assertIn("ISI LAMPIRAN GAMBAR 'poster.jpg'", user_content)

    def test_vision_failure_falls_back_without_breaking(self):
        def fake_post(url, headers=None, json=None, timeout=None):
            if "llama-4" in json["model"]:
                return SimpleNamespace(status_code=404, json=lambda: {}, text="no model")
            return _resp("ok")

        image = {"name": "poster.jpg", "mime_type": "image/jpeg", "bytes": b"\xff\xd8x"}
        with patch.object(llm_client.requests, "post", side_effect=fake_post):
            result = llm_client._call_openai_compatible_once(
                provider="groq", base_url="https://api.groq.com/openai/v1", api_key="k",
                models=["openai/gpt-oss-120b"], system_instruction="", prompt="halo",
                temperature=0.2, timeout=20, want_json=False, json_schema=None, attachments=[image],
            )
        self.assertEqual(result.text, "ok")


class AttachmentContextInLetterTests(SimpleTestCase):
    def test_attachment_notes_reach_custom_letter_prompt(self):
        from surat.services import custom_letter_ai

        captured = {}

        def fake_generate(**kwargs):
            captured["prompt"] = kwargs["prompt"]
            return SimpleNamespace(text="Saya mohon izin mengikuti Seminar Nasional AI pada 12 Desember 2026.")

        student = SimpleNamespace(user=SimpleNamespace(nama="Akun Tes", role="GENERAL", nip_nim="x"))
        payload = {
            "judul_surat": "Surat Izin Tidak Masuk Kuliah",
            "instansi_tujuan": "Bapak Agung Fatwanto",
            "keperluan_surat": "Tidak masuk kuliah karena mengikuti acara pada poster",
            "_lampiran_konteks": "[ISI LAMPIRAN GAMBAR 'poster.png']:\nSEMINAR NASIONAL AI, Sabtu 12 Desember 2026, Aula UIN",
        }
        with patch("surat.services.llm_client.generate_llm_response", side_effect=fake_generate), \
             patch("surat.services.llm_client.has_any_llm_api_key", return_value=True):
            body = custom_letter_ai.generate_custom_letter_body(student, payload_data=payload, kode_surat="CUSTOM-UMUM")

        self.assertIn("SEMINAR NASIONAL AI", captured["prompt"])
        self.assertIn("INFORMASI DARI LAMPIRAN", captured["prompt"])
        self.assertIn("Seminar Nasional AI", body)

    def test_describe_attachments_as_text_reads_pdf_text(self):
        from surat.services.llm_client import describe_attachments_as_text

        with patch.object(llm_client, "_extract_attachment_material", return_value=("[ISI LAMPIRAN PDF 'a.pdf']:\nUndangan rapat", [])):
            self.assertIn("Undangan rapat", describe_attachments_as_text([object()]))
