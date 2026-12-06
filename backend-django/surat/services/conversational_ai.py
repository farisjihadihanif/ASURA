import os
import re
from typing import List, Dict, Any
from django.conf import settings
def strip_internal_surat_codes(text: str) -> str:
    if not text:
        return ""
    cleaned = re.sub(
        r"\s*\(\s*`?(?:SK|SI|SR|CUSTOM)-[A-Z0-9-]+`?\s*\)",
        "",
        str(text),
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"\s*`(?:SK|SI|SR|CUSTOM)-[A-Z0-9-]+`",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned_lines = [re.sub(r"[ \t]{2,}", " ", ln).rstrip() for ln in cleaned.splitlines()]
    return "\n".join(cleaned_lines).strip()


def strip_emojis(text: str) -> str:
    if not text:
        return ""
    emoji_pattern = re.compile(
        "["
        "\U0001F1E0-\U0001F1FF"
        "\U0001F300-\U0001F5FF"
        "\U0001F600-\U0001F64F"
        "\U0001F680-\U0001F6FF"
        "\U0001F700-\U0001F77F"
        "\U0001F780-\U0001F7FF"
        "\U0001F800-\U0001F8FF"
        "\U0001F900-\U0001F9FF"
        "\U0001FA00-\U0001FA6F"
        "\U0001FA70-\U0001FAFF"
        "\U00002702-\U000027B0"
        "\U000024C2-\U0001F251"
        "\u2600-\u26FF"
        "\u2700-\u27BF"
        "\ufe0f"
        "]+",
        flags=re.UNICODE,
    )
    cleaned = emoji_pattern.sub("", str(text))
    return re.sub(r"[ \t]{2,}", " ", cleaned).strip()
def get_catalog_summary_lines() -> List[str]:
    from surat.models import SuratType
    try:
        from surat.services.campus_catalog import ensure_campus_surat_types
        ensure_campus_surat_types()
    except Exception:
        pass
    lines = []
    from surat.services.campus_catalog import CATALOG_CODES

    for st in SuratType.objects.filter(kode_surat__in=CATALOG_CODES).order_by("kategori", "nama_surat"):
        if str(st.kode_surat or "").upper().startswith("CUSTOM"):
            continue
        lines.append(f"- {st.nama_surat}")
    lines.append("- Di luar katalog kampus: Surat Umum (ASURA Created) — tidak ada katalog tetap, bebas buat surat apa saja sesuai kebutuhan lewat chat.")
    return lines
def _build_factual_status_reply(latest_request_info: Dict[str, Any] = None) -> str:
    """Bangun balasan faktual berbasis status database asli agar AI tidak pernah mengarang penerbitan surat."""
    info = latest_request_info or {}
    nama_surat = str(info.get("nama_surat") or "surat Anda").strip()
    status_val = str(info.get("status") or "").upper()
    nomor = str(info.get("nomor_surat") or "").strip()
    is_custom = bool(info.get("is_custom"))

    if status_val in ("SUBMITTED", "PENDING_APPROVAL", "IN_REVIEW"):
        return (
            f"Permohonan **{nama_surat}** Anda saat ini masih dalam proses penyusunan draf "
            f"{'dan persiapan PDF' if is_custom else 'dan penerbitan nomor resmi'}. "
            "Mohon tunggu beberapa detik — kartu tindakan (**Lihat PDF**, **Kirim ke Email**, dan **Cetak ke Printer**) "
            "akan muncul otomatis di bawah ini segera setelah selesai."
        )
    if status_val in ("APPROVED", "SENT", "PRINTED"):
        nomor_txt = f" dengan nomor resmi **{nomor}**" if (nomor and not is_custom) else ""
        return (
            f"Permohonan **{nama_surat}** Anda sudah selesai terbit{nomor_txt}. "
            "Silakan gunakan tombol **Lihat PDF**, **Kirim ke Email**, atau **Cetak ke Printer** pada kartu status di bawah chat ini."
        )
    if status_val in ("FAILED", "REJECTED", "REVISION_REQUIRED"):
        return (
            f"Permohonan **{nama_surat}** sebelumnya belum berhasil diterbitkan (status: {status_val}). "
            "Silakan sebutkan kembali jenis surat yang ingin Anda buat agar ASURA dapat memprosesnya ulang."
        )
    return (
        "Saat ini belum ada surat baru yang sedang diproses pada percakapan ini. "
        "Silakan sebutkan jenis surat yang ingin Anda buat beserta keperluannya."
    )


def _guard_against_fake_issuance(text: str, latest_request_info: Dict[str, Any] = None) -> str:
    """Cegah halusinasi LLM yang meniru pesan 'Surat Resmi Anda Telah Terbit' atau mengarang nomor surat /Un.02/."""
    if not text:
        return ""
    low = text.lower()
    info = latest_request_info or {}
    real_nomor = str(info.get("nomor_surat") or "").strip()
    real_status = str(info.get("status") or "").upper()

    claims_issued = (
        "surat resmi anda telah terbit" in low
        or "surat umum anda telah selesai" in low
        or ("nomor resmi:" in low and "penandatangan:" in low)
    )
    mentioned_numbers = re.findall(r"(?:B-)?\d{2,4}/Un\.02/[A-Za-z0-9./-]+", text)

    has_fake_number = False
    if mentioned_numbers:
        if not real_nomor or real_status not in ("APPROVED", "SENT", "PRINTED"):
            has_fake_number = True
        else:
            for num in mentioned_numbers:
                if num.strip() != real_nomor:
                    has_fake_number = True
                    break

    if claims_issued or has_fake_number:
        return _build_factual_status_reply(info)
    return text


def generate_conversational_reply(
    user_message: str = "",
    history_messages: List[Dict[str, str]] = None,
    student_info: Dict[str, Any] = None,
    can_access_campus: bool = True,
    latest_request_info: Dict[str, Any] = None,
) -> str:
    catalog_lines = get_catalog_summary_lines()
    catalog_text = "\n".join(catalog_lines) if catalog_lines else "- Surat Keterangan Masih Kuliah"
    api_key = (
        getattr(settings, "GEMINI_API_KEY", None)
        or os.environ.get("GEMINI_API_KEY")
        or os.environ.get("GOOGLE_API_KEY")
        or ""
    ).strip()
    history_text = ""
    if history_messages:
        recent = history_messages[-8:]
        history_text = "\n".join(
            f"{'Mahasiswa' if m.get('sender') == 'user' else 'ASURA'}: {m.get('message') or m.get('text') or ''}"
            for m in recent
            if m.get("message") or m.get("text")
        )
    mhs_ctx = ""
    if student_info:
        mhs_ctx = (
            f"Data mahasiswa: Nama={student_info.get('nama', '-')}, "
            f"NIM={student_info.get('nim', '-')}, Prodi={student_info.get('prodi', '-')}, "
            f"Semester={student_info.get('semester', '-')}."
        )
    req_ctx = ""
    if latest_request_info:
        req_ctx = (
            f"Status surat terakhir di database (FAKTUAL): "
            f"Jenis={latest_request_info.get('nama_surat', '-')}, "
            f"Status={latest_request_info.get('status', '-')}, "
            f"NomorResmi={latest_request_info.get('nomor_surat') or '(belum terbit)'}."
        )
        if latest_request_info.get("is_custom"):
            req_ctx += (
                f" Ini Surat Umum (ASURA Created): TIDAK memakai nomor resmi dan tidak perlu persetujuan, jadi jangan membahas nomor/status database kecuali ditanya. "
                f"Isi surat yang sudah dibuat: Judul='{latest_request_info.get('judul_surat') or '-'}', "
                f"Penerima='{latest_request_info.get('penerima') or '-'}', "
                f"Alasan/isi='{latest_request_info.get('isi_ringkas') or '-'}'."
            )
    if not can_access_campus:
        system_instruction = (
            "Kamu adalah ASURA, asisten pembuatan surat yang sigap, jelas, dan membantu.\n"
            "Status akun pengguna saat ini: AKUN UMUM / NON-KAMPUS (belum login memakai email mahasiswa @student.uin-suka.ac.id).\n\n"
            "ATURAN HAK AKSES PENTING:\n"
            "- Dengan akun umum/non-kampus ini, pengguna HANYA dapat membuat **Surat Umum (ASURA Created)** "
            "(misalnya surat izin sakit, surat izin kepada dosen/atasan, surat pernyataan, surat permohonan pribadi, surat keterangan umum, surat undangan pribadi, dll.).\n"
            "- Surat resmi kampus (seperti Surat Keterangan Masih Kuliah, Surat Izin Magang, Surat Rekomendasi Beasiswa, dll.) hanya dapat diajukan jika pengguna login menggunakan akun mahasiswa UIN yang terverifikasi (@student.uin-suka.ac.id).\n\n"
            "ATURAN GAYA BAHASA:\n"
            "1. Jawab langsung ke inti pertanyaan secara ringkas dan jelas, tanpa kalimat pembuka klise AI.\n"
            "2. DILARANG menggunakan emoji atau emotikon.\n"
            "3. DILARANG menampilkan kode internal surat dalam tanda kurung atau singkatan kode sistem (seperti SK-MK, SI-MAG, SI-PKL, CUSTOM-UMUM) kepada pengguna; selalu sebutkan nama surat lengkapnya saja.\n"
            "4. Jelaskan dengan jujur jenis surat non-kampus/custom apa saja yang bisa langsung dibuat sekarang, dan sebutkan singkat bahwa surat resmi kampus memerlukan akun mahasiswa UIN terverifikasi.\n"
            "5. ANTI-HALUSINASI MUTLAK: DILARANG KERAS meniru format 'Surat Resmi Anda Telah Terbit', mengarang nomor surat, mengarang nama penandatangan, atau mengklaim surat sudah terbit jika status database belum APPROVED.\n"
            "6. DILARANG menulis isi/draf surat lengkap, contoh surat, atau template bertanda kurung siku seperti [Nama Lengkap] atau [Tanggal] di dalam obrolan. Draf surat disusun otomatis oleh sistem setelah data terkumpul.\n"
            "7. Jika pengguna ingin dibuatkan surat, bertindaklah sebagai agen: simpulkan sebanyak mungkin dari pesannya, lalu tanyakan HANYA satu atau dua detail yang masih kurang (misalnya nama penerima, tanggal, atau alasan) dengan kalimat ramah dan spesifik. Jika pengguna kebingungan atau bertanya balik, jawab singkat dan arahkan kembali ke detail yang dibutuhkan.\n"
            "8. Jika pengguna melaporkan KESALAHAN pada surat yang sudah dibuat (judul terpotong, nama salah, penerima salah, isi tidak sesuai), akui dengan singkat dan jujur, JANGAN membantah, JANGAN menyalahkan tampilan obrolan, dan JANGAN mengarang penyebab teknis. Tawarkan memperbaikinya dengan membuat surat baru: minta pengguna menyebutkan ulang judul, penerima, dan alasan yang benar.\n"
            "9. Bicara seperti rekan kerja yang membantu: hangat, ringkas, spesifik. Jangan menjawab dengan daftar kaku atau kalimat birokratis; jangan menyebut status database, kode status, atau nomor surat kecuali pengguna menanyakannya.\n"
        )
    else:
        system_instruction = (
            "Kamu adalah ASURA, asisten persuratan akademik kampus yang sigap, jelas, dan membantu.\n"
            f"{mhs_ctx}\n\n"
            "Daftar jenis surat resmi kampus yang tersedia di sistem:\n"
            f"{catalog_text}\n\n"
            "Kemampuan tambahan penting:\n"
            "- Selain daftar surat standar di atas, kamu JUGA BISA membuatkan Surat Umum (ASURA Created) (bebas sesuai kebutuhan mahasiswa, misalnya surat izin kegiatan, surat pernyataan, surat pengantar khusus, dispensasi, atau surat permohonan lainnya).\n"
            "- Alur surat kampus resmi: kumpulkan detail -> susun draf AI -> langsung terbit otomatis lengkap dengan nomor surat resmi dan tanda tangan elektronik pejabat berwenang (kaprodi/dekan) tanpa menunggu ACC dosen -> lihat PDF, kirim email, atau cetak.\n"
            "- Alur Surat Umum (ASURA Created) (pribadi, mis. surat sakit, surat cinta): langsung jadi tanpa persetujuan siapa pun dan TIDAK dikirim ke dosen. Jangan pernah bilang surat custom diteruskan ke dosen.\n\n"
            "ATURAN GAYA BAHASA:\n"
            "1. Jawab langsung ke inti pertanyaan mahasiswa secara natural, tanpa kalimat pembuka klise AI.\n"
            "2. DILARANG menggunakan emoji atau emotikon.\n"
            "3. DILARANG menampilkan kode internal surat dalam tanda kurung atau singkatan kode sistem (seperti SK-MK, SI-MAG, SI-PKL, CUSTOM-UMUM) kepada pengguna; selalu sebutkan nama surat lengkapnya saja.\n"
            "4. Jika mahasiswa bertanya bisa bikin surat apa saja, tampilkan daftar surat di atas dan jelaskan bahwa kamu juga melayani pembuatan Surat Umum (ASURA Created) sesuai kebutuhan.\n"
            "5. ANTI-HALUSINASI MUTLAK: DILARANG KERAS meniru format 'Surat Resmi Anda Telah Terbit', mengarang nomor surat (/Un.02/...), mengarang nama penandatangan, atau mengklaim surat sudah terbit padahal status database masih SUBMITTED/diproses. Penerbitan surat hanya dilakukan otomatis oleh sistem backend, bukan lewat teks percakapan.\n"
            "6. DILARANG menulis isi/draf surat lengkap atau template bertanda kurung siku seperti [Nama Lengkap] di dalam obrolan; draf disusun otomatis oleh sistem setelah data terkumpul.\n"
            "7. Jika pengguna melaporkan KESALAHAN pada surat yang sudah dibuat (judul terpotong, nama salah, penerima salah, isi tidak sesuai), akui dengan singkat dan jujur, JANGAN membantah, JANGAN menyalahkan tampilan obrolan, dan JANGAN mengarang penyebab teknis. Tawarkan memperbaikinya dengan membuat surat baru.\n"
            "8. Bicara seperti rekan kerja yang membantu: hangat, ringkas, spesifik. Jangan menyebut status database, kode status, atau nomor surat kecuali pengguna menanyakannya. Saat pengguna bertanya surat apa yang bisa/tidak bisa dibuat, jawab berdasarkan data akademik di atas dan jangan menyatakan semuanya pasti bisa.\n"
        )
    msg_clean = (user_message or "").strip() or "Halo"
    prompt = (
        (f"{req_ctx}\n\n" if req_ctx else "")
        + f"Riwayat chat:\n{history_text}\n\n"
        + f"Pesan mahasiswa: {msg_clean}\n\n"
        + "Jawab langsung, jujur sesuai status database, dan membantu:"
    )
    try:
        from .llm_client import generate_llm_response, has_any_llm_api_key

        if has_any_llm_api_key(gemini_api_key_override=api_key or None):
            resp = generate_llm_response(
                system_instruction=system_instruction,
                prompt=prompt,
                temperature=0.4,
                timeout=20.0,
                want_json=False,
                gemini_api_key_override=api_key or None,
                gemini_models=[
                    getattr(settings, "GEMINI_MODEL_NAME", None),
                    "gemini-2.5-flash",
                    "gemini-2.0-flash",
                    "gemini-1.5-flash",
                ],
            )
            out_text = strip_internal_surat_codes(strip_emojis(getattr(resp, "text", "") or ""))
            out_text = _guard_against_fake_issuance(out_text, latest_request_info=latest_request_info)
            if out_text:
                return out_text
    except Exception:
        pass
    if not can_access_campus:
        return strip_internal_surat_codes(
            strip_emojis(
                "Dengan akun umum/non-kampus ini, saya bisa membantu membuatkan **Surat Umum (ASURA Created)** "
                "sesuai kebutuhan kamu, seperti:\n"
                "- Surat izin sakit atau izin tidak mengikuti kegiatan\n"
                "- Surat permohonan pribadi / umum\n"
                "- Surat pernyataan atau surat keterangan mandiri\n\n"
                "Untuk mengajukan surat resmi kampus (seperti Surat Keterangan Masih Kuliah, Surat Permohonan Izin Magang, atau Surat Permohonan Rekomendasi Penelitian), "
                "silakan login menggunakan akun mahasiswa UIN terverifikasi (`@student.uin-suka.ac.id`).\n\n"
                "Silakan ceritakan surat pribadi atau umum yang ingin kamu buat sekarang."
            )
        )
    return strip_internal_surat_codes(
        strip_emojis(
            "Saya bisa membantu membuatkan surat resmi kampus berikut:\n\n"
            f"{catalog_text}\n\n"
            "Selain daftar di atas, saya juga bisa membuatkan **Surat Umum (ASURA Created)** sesuai kebutuhan spesifik kamu "
            "(seperti surat izin kegiatan, surat pernyataan, dispensasi, atau surat pengantar khusus).\n\n"
            "Sebutkan jenis surat dan keperluannya, nanti langsung saya buatkan drafnya."
        )
    )

def upgrade_static_assistant_reply(
    reply_text: str,
    user_message: str,
    thread=None,
    student=None,
) -> str:
    txt = str(reply_text or "").strip()
    if not txt:
        return txt
    is_generic_stub = (
        "Halo, saya adalah Asisten AI" in txt
        or "Silakan deskripsikan jenis surat yang ingin Anda buat" in txt
    )
    if not is_generic_stub:
        return strip_internal_surat_codes(strip_emojis(txt))
    hist = []
    if thread is not None:
        try:
            hist = list(
                thread.messages.order_by("created_at").values("sender", "message")
            )
        except Exception:
            hist = []
    stu_info = {}
    if student is not None:
        stu_info = {
            "nama": getattr(getattr(student, "user", None), "nama", "-"),
            "nim": getattr(student, "nim", "-"),
            "prodi": getattr(getattr(student, "prodi", None), "nama_prodi", "-"),
            "semester": getattr(student, "semester_aktif", "-"),
        }
    smart = generate_conversational_reply(
        user_message=user_message,
        history_messages=hist,
        student_info=stu_info,
    )
    return strip_emojis(smart or txt)
