import os
import re
from typing import Dict, Any, List
from django.conf import settings
_TITLE_SMALL_WORDS = {"dan", "ke", "di", "untuk", "dengan", "yang", "dari", "pada", "atau", "serta"}
_GENERIC_TITLE_RE = re.compile(r"(keterangan\s+lainnya|custom|surat\s+umum|^surat\s*$)", re.IGNORECASE)


def normalize_letter_title(text: Any) -> str:
    """Ubah ungkapan bebas (mis. 'buatkan surat permohonan kunjungan industri ke google')
    menjadi judul surat singkat ('Surat Permohonan Kunjungan Industri'). Kosong jika terlalu generik."""
    s = str(text or "").strip()
    if not s:
        return ""
    s = re.sub(r"\(?\bCUSTOM[-_ ]?[A-Z]*\b\)?", "", s, flags=re.IGNORECASE)
    if _GENERIC_TITLE_RE.search(s):
        return ""
    # "mau buat surat izin ..." -> mulai dari kata "surat" agar kata pembuka tidak ikut jadi judul.
    _m_surat = re.search(r"\bsurat\s+\S", s, flags=re.IGNORECASE)
    if _m_surat:
        s = s[_m_surat.start():]
    s = re.sub(
        r"^(tolong\s+|mohon\s+)?(buatkan|buat|bikinkan|bikin|susunkan|saya\s+(ingin|mau|butuh|perlu)(\s+membuat)?|aku\s+(ingin|mau|butuh)(\s+membuat)?)\s+(sebuah\s+)?",
        "",
        s.strip(),
        flags=re.IGNORECASE,
    )
    s = re.split(r"\s+(?:ke|kepada|untuk|di|pada|yang|dengan|dari|tanggal|guna|agar|supaya)\s+|[,.;\n]", s, maxsplit=1)[0].strip()
    s = re.sub(r"\s+", " ", s).strip(" -:()")
    if len(s) < 3:
        return ""
    if not re.match(r"(?i)^surat\b", s):
        s = f"Surat {s}"
    words = s.split(" ")
    titled = [
        w.lower() if (i > 0 and w.lower() in _TITLE_SMALL_WORDS) else (w if w.isupper() and len(w) > 1 else w[:1].upper() + w[1:].lower())
        for i, w in enumerate(words)
    ]
    title = " ".join(titled)
    if len(title) > 120:
        # Potong di batas kata, bukan di tengah kata (mis. "Interaktif" jadi "Interak").
        title = title[:120].rsplit(" ", 1)[0]
    return title


def derive_custom_title(payload: Dict[str, Any], fallback_text: Any = "", default: str = "Surat Pribadi") -> str:
    """Judul surat custom mengikuti keperluan: judul_surat -> keperluan_surat -> permintaan awal."""
    payload = payload or {}
    for candidate in (payload.get("judul_surat"), payload.get("keperluan_surat"), fallback_text):
        t = normalize_letter_title(candidate)
        if t:
            return t
    return default


_DASH_TRANSLATION = {
    0x2010: "-", 0x2011: "-", 0x2012: "-", 0x2013: "-", 0x2014: "-", 0x2212: "-",
    0x00AD: None, 0x200B: None, 0x200C: None, 0x200D: None, 0xFEFF: None,
    0x25A0: None, 0x25A1: None, 0xFFFD: None,
}


def sanitize_pdf_text(text: Any) -> str:
    """Ganti tanda hubung/karakter khusus yang tampil sebagai kotak di PDF."""
    return str(text or "").translate(_DASH_TRANSLATION)


def ground_letter_to_facts(draft: str, facts: str, api_key: str = "") -> str:
    """Pemeriksaan kedua: buang klaim yang tidak ada dasarnya pada fakta pengguna.

    Bila LLM gagal atau hasilnya kosong, draf asli dikembalikan (tidak memblokir penerbitan).
    """
    draft = str(draft or "").strip()
    facts = str(facts or "").strip()
    if not draft or not facts:
        return draft
    try:
        from .llm_client import generate_llm_response, has_any_llm_api_key

        if not has_any_llm_api_key(gemini_api_key_override=api_key or None):
            return draft
        resp = generate_llm_response(
            system_instruction=(
                "Kamu editor yang menjaga kejujuran isi surat. Tugasmu: periksa DRAF terhadap FAKTA dari pengguna. "
                "Hapus atau tulis ulang setiap kalimat yang menyebut pengalaman, proyek, workshop, keahlian, alat/software, "
                "prestasi, agenda, tenggat, kontak, nama, atau detail lain yang TIDAK ada di FAKTA. "
                "Pertahankan nada sopan dan struktur surat. Jangan menambah detail baru. "
                "Keluarkan hanya isi surat hasil revisi, tanpa komentar, tanpa markdown, tanpa salam pembuka atau penutup tanda tangan."
            ),
            prompt=f"FAKTA dari pengguna:\n{facts}\n\nDRAF:\n{draft}\n\nIsi surat hasil revisi:",
            temperature=0.0,
            timeout=20.0,
            want_json=False,
            gemini_api_key_override=api_key or None,
            gemini_models=[
                getattr(settings, "GEMINI_MODEL_NAME", None),
                "gemini-2.5-flash",
                "gemini-2.0-flash",
            ],
        )
        out = (getattr(resp, "text", "") or "").strip()
        # Hasil terlalu pendek (<25% draf) dianggap gagal; pakai draf asli.
        if out and len(out) >= 0.25 * len(draft):
            return out
    except Exception:
        pass
    return draft


def _strip_redundant_header_footer(text: str) -> str:
    text = sanitize_pdf_text(text)
    lines = []
    for raw in str(text or "").splitlines():
        s = raw.strip()
        if not s:
            lines.append("")
            continue
        # Buang baris kop/nomor/tanggal/blok TTD ganda yang sudah dirender template PDF
        if re.match(r"^(Nomor\s*:|Perihal\s*:|Yogyakarta,\s*\d+|Hormat\s+(saya|kami)\s*,?|Kepada\s+Yth|Yth\.?\s|Pemohon\s*,?|NIM\.?\s*[:.]?\s*[A-Z0-9]+)", s, flags=re.IGNORECASE):
            continue
        lines.append(raw.rstrip())
    cleaned = "\n".join(lines).strip()
    return re.sub(r"\n{3,}", "\n\n", cleaned)
def generate_custom_letter_body(
    student,
    payload_data: Dict[str, Any] = None,
    user_prompt_context: str = "",
    history_messages: List[Dict[str, str]] = None,
    kode_surat: str = "CUSTOM-UMUM",
) -> str:
    payload = payload_data or {}
    kode = str(kode_surat or payload.get("kode_surat") or "CUSTOM-UMUM").upper()
    is_sakit = kode == "CUSTOM-SAKIT" or "sakit" in str(payload.get("judul_surat") or user_prompt_context).lower()
    requester_user = getattr(student, "user", None) or student
    nama_mhs = getattr(requester_user, "nama", "Pemohon")
    nim_mhs = getattr(student, "nim", None) or (
        getattr(requester_user, "nip_nim", "-")
        if getattr(requester_user, "role", "") != "GENERAL"
        else ""
    )
    id_label = "NIM" if getattr(student, "nim", None) else "NIP"
    prodi_mhs = getattr(getattr(student, "prodi", None), "nama_prodi", "")
    identity_line = f"{id_label} : {nim_mhs}\n" if nim_mhs else ""
    program_line = f"Program Studi : {prodi_mhs}\n" if getattr(student, "nim", None) else ""
    identity_context = f"Nama: {nama_mhs}"
    if nim_mhs:
        identity_context += f", {id_label}: {nim_mhs}"
    if prodi_mhs and getattr(student, "nim", None):
        identity_context += f", Prodi: {prodi_mhs}"
    judul = str(
        payload.get("judul_surat")
        or payload.get("perihal")
        or ("Surat Izin Sakit" if is_sakit else "Surat Pribadi")
    ).strip()
    tujuan = str(
        payload.get("dosen_tujuan")
        or payload.get("instansi_tujuan")
        or payload.get("nama_instansi_tujuan")
        or payload.get("penerima")
        or payload.get("tujuan")
        or ""
    ).strip()
    kegiatan = str(
        payload.get("mata_kuliah_kegiatan")
        or payload.get("mata_kuliah")
        or payload.get("kegiatan")
        or ""
    ).strip()
    tanggal_izin = str(payload.get("tanggal_izin") or payload.get("tanggal") or "hari ini").strip()
    keperluan = str(
        payload.get("keperluan_surat")
        or payload.get("alasan")
        or payload.get("keterangan")
        or payload.get("isi_surat")
        or user_prompt_context
        or ""
    ).strip()
    lampiran = str(payload.get("_lampiran_konteks") or "").strip()
    lampiran_block = (
        "\nINFORMASI DARI LAMPIRAN PEMOHON (gunakan fakta nama acara, tanggal, tempat apa adanya; "
        "jangan mengarang di luar ini):\n" + lampiran[:3500] + "\n"
        if lampiran
        else ""
    )
    hist_text = ""
    if history_messages:
        hist_text = "\n".join(
            f"{m.get('sender', 'user')}: {m.get('text', '')}"
            for m in history_messages[-8:]
            if m.get("text")
        )
    api_key = (
        getattr(settings, "GEMINI_API_KEY", None)
        or os.environ.get("GEMINI_API_KEY")
        or os.environ.get("GOOGLE_API_KEY")
        or ""
    ).strip()
    if is_sakit:
        system_instruction = (
            "Kamu menulis ISI BADAN SURAT IZIN SAKIT mahasiswa kepada dosen/pengampu kegiatan.\n"
            "ATURAN WAJIB:\n"
            "1. Sudut pandang ORANG PERTAMA ('Saya yang bertanda tangan di bawah ini...'), BUKAN pihak ketiga ('mahasiswa bersangkutan' atau 'kami sampaikan').\n"
            "2. Cantumkan hanya identitas pemohon yang tersedia; jangan mengarang NIM atau Program Studi.\n"
            "3. Jelaskan secara sopan bahwa pemohon memohon izin tidak dapat mengikuti perkuliahan/kegiatan yang disebutkan karena sakit.\n"
            "4. JANGAN tulis tanggal di atas, JANGAN tulis 'Kepada Yth.' (karena sudah diletakkan di kiri atas template), dan JANGAN tulis blok 'Hormat saya' / tanda tangan di bawah.\n"
            "5. Bebas emoji dan tanpa simbol markdown (** atau `)."
        )
        prompt = (
            f"Pemohon: {identity_context}\n"
            f"Ditujukan kepada: {tujuan or 'Bapak/Ibu Dosen Pengampu'}\n"
            f"Mata Kuliah / Kegiatan: {kegiatan or keperluan or 'Perkuliahan'}\n"
            f"Waktu Izin: {tanggal_izin}\n"
            f"Konteks chat:\n{hist_text}\n{lampiran_block}\n"
            "Tulis isi badan surat izin sakit yang rapi dan sopan:"
        )
    else:
        system_instruction = (
            "Kamu menulis ISI BADAN SURAT PRIBADI / NON-FORMAL.\n"
            "ATURAN WAJIB:\n"
            "1. INI SURAT NON-FORMAL PRIBADI: DILARANG mencantumkan NIM, Nomor Surat, Fakultas, Program Studi, atau istilah birokrasi kampus ('kelengkapan administratif', 'mahasiswa bersangkutan', 'menjadi periksa').\n"
            "2. Gunakan sudut pandang orang pertama ('Saya' / 'Aku') yang natural, hangat, dan terstruktur rapi dalam 2-3 paragraf sesuai tujuan surat.\n"
            "3. JANGAN tulis tanggal di atas, JANGAN tulis 'Yth.' di atas (sudah ada di kiri atas template), dan JANGAN tulis 'Hormat saya' / nama di bawah (sudah ada di blok TTD template).\n"
            "4. DILARANG menulis placeholder dalam kurung siku seperti [tanggal acara] atau [nama]; jika informasi tidak tersedia, tulis kalimat tanpa menyebutnya dan jangan mengarang tanggal atau nama.\n"
            "5. Bebas emoji dan tanpa simbol markdown (** atau `).\n"
            "6. ATURAN PALING PENTING: gunakan HANYA fakta yang tertulis di Maksud/Isi dan konteks chat. DILARANG KERAS menambah pengalaman kerja, proyek, workshop, keahlian, alat/software (misalnya Figma, Adobe, Sketch), prestasi, nama orang, agenda, batas waktu konfirmasi, kontak, atau rangkaian acara yang tidak disebut pengguna. Contoh salah: menulis 'agenda rapat membahas evaluasi' bila agenda tidak disebut; menulis 'menguasai Figma' bila tidak disebut.\n"
            "6b. Bila fakta sedikit, tulis surat PENDEK (maksimal 2 paragraf, 4-6 kalimat) yang hanya mengulang fakta tersebut dengan bahasa sopan. Surat pendek yang jujur lebih baik daripada surat panjang yang mengarang.\n"
            "7. Jangan menulis salam pembuka atau penerima ('Kepada Yth.', 'Yth.', 'Dengan hormat kepada...') karena sudah ada di template; mulai langsung dari isi surat."
        )
        prompt = (
            f"Nama Pengirim: {nama_mhs}\n"
            f"Judul / Perihal: {judul}\n"
            f"Penerima: {tujuan or '-'}\n"
            f"Maksud / Isi: {keperluan or judul}\n"
            f"Konteks chat:\n{hist_text}\n{lampiran_block}\n"
            "Tulis isi badan surat non-formal singkat (4-6 kalimat), hanya berdasarkan fakta di atas, tanpa menambah detail baru:"
        )
    try:
        from .llm_client import generate_llm_response, has_any_llm_api_key

        if has_any_llm_api_key(gemini_api_key_override=api_key or None):
            resp = generate_llm_response(
                system_instruction=system_instruction,
                prompt=prompt,
                temperature=0.2,
                timeout=25.0,
                want_json=False,
                gemini_api_key_override=api_key or None,
                gemini_models=[
                    getattr(settings, "GEMINI_MODEL_NAME", None),
                    "gemini-2.5-flash",
                    "gemini-2.0-flash",
                    "gemini-1.5-flash",
                ],
            )
            raw_out = (getattr(resp, "text", "") or "").strip()
            if raw_out and "fakultas teknik" not in raw_out.lower() and "mahasiswa bersangkutan" not in raw_out.lower():
                cleaned = re.sub(r"\*\*(.*?)\*\*", r"\1", raw_out).replace("`", "")
                if not is_sakit:
                    facts = f"Perihal: {judul}\nPenerima: {tujuan or '-'}\nMaksud: {keperluan or judul}\nKonteks chat:\n{hist_text}\n{lampiran_block}"
                    cleaned = ground_letter_to_facts(cleaned, facts, api_key)
                return _strip_redundant_header_footer(cleaned)
    except Exception:
        pass
    # Fallback terstruktur & rapi jika API Gemini sedang sibuk
    if is_sakit:
        mk_line = f" pada mata kuliah/kegiatan {kegiatan}" if kegiatan else " pada kegiatan perkuliahan"
        return (
            f"Dengan hormat,\n\n"
            f"Saya yang bertanda tangan di bawah ini:\n"
            f"Nama : {nama_mhs}\n"
            f"{identity_line}"
            f"{program_line}\n"
            f"Dengan ini memohon izin untuk tidak dapat mengikuti kegiatan{mk_line} pada {tanggal_izin} "
            f"dikarenakan kondisi kesehatan yang sedang kurang baik (sakit) dan memerlukan waktu istirahat untuk pemulihan.\n\n"
            f"Demikian surat izin ini saya sampaikan dengan sebenar-benarnya. Atas perhatian dan pengertian Bapak/Ibu, saya ucapkan terima kasih."
        )
    low_all = f"{judul} {keperluan}".lower()
    if "cinta" in low_all or "pacar" in low_all or "kencan" in low_all:
        target_name = tujuan or "Kamu"
        return (
            f"Halo {target_name},\n\n"
            f"Melalui surat singkat ini, saya ingin menyampaikan perasaan yang selama ini saya simpan. "
            f"{keperluan if keperluan else 'Setiap waktu dan obrolan bersamamu selalu meninggalkan kesan yang berarti bagi saya.'}\n\n"
            f"Besar harapan saya kita bisa saling mengenal lebih dekat dan melangkah bersama ke depannya."
        )
    isi = keperluan.strip() if keperluan else ""
    if isi and isi[-1] not in ".!?":
        isi += "."
    is_izin = "izin" in judul.lower()
    pembuka = (
        f"Saya yang bertanda tangan di bawah ini, {nama_mhs}, dengan ini memohon "
        f"{judul[0].lower() + judul[1:] if judul else 'izin'}."
        if is_izin
        else f"Saya yang bertanda tangan di bawah ini, {nama_mhs}, menyampaikan {judul[0].lower() + judul[1:] if judul else 'surat ini'}."
    )
    alasan = f"\n\n{isi}" if isi else ""
    penutup = (
        "Demikian surat ini saya sampaikan. Atas perhatian dan pengertian Bapak/Ibu, "
        "saya ucapkan terima kasih."
    )
    return f"Dengan hormat,\n\n{pembuka}{alasan}\n\n{penutup}"

