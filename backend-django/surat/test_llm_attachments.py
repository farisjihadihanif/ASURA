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
