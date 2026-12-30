import re
from typing import Optional
from surat.models import SuratType
from .campus_catalog import CATALOG_CODES, ensure_campus_surat_types

CATEGORY_WORDS = {"izin", "ijin", "keterangan", "pengantar", "rekomendasi"}

STOP_WORDS = {
    "surat", "dan", "yang", "untuk", "saya", "buatkan", "bikin",
    "mohon", "minta", "tolong", "pengajuan", "permohonan", "keperluan",
    "mau", "ingin", "butuh", "adalah", "di", "ke", "dari", "ini", "itu",
    "keterangan", "izin", "ijin", "pengantar", "rekomendasi",
}

GENERIC_WORDS = {"tugas", "akhir", "mata", "kuliah"}

# Tepat 13 jenis surat resmi autosurat.uin-suka.ac.id + CUSTOM-SAKIT
EXPLICIT_PHRASE_MAPPINGS = [
    # Izin pribadi (tidak hadir/ikut kegiatan) = surat umum, bukan surat kampus resmi.
    (r'\b(izin|ijin|permohonan\s+izin)\s+(untuk\s+)?(tidak|gak|ga|nggak)\s+(hadir|masuk|ikut|mengikuti|berangkat)\b', 'CUSTOM-UMUM'),
    (r'\b(tidak|gak|ga|nggak)\s+(bisa\s+)?(hadir|masuk|ikut|mengikuti)\s+(kuliah|kelas|perkuliahan|mata\s+kuliah|praktikum|rapat)\b', 'CUSTOM-UMUM'),
    (r'\b(masih\s+kuliah|aktif\s+kuliah|kuliah\s+aktif|keterangan\s+aktif|surat\s+aktif|mahasiswa\s+aktif|status\s+aktif)\b', 'SK-MK'),
    (r'\b(berkelakuan\s+baik)\b', 'SK-BB'),
    (r'\b(habis\s+teori)\b', 'SK-HT'),
    (r'\b(tidak\s+sedang\s+menerima\s+beasiswa|tidak\s+menerima\s+beasiswa|bebas\s+beasiswa)\b', 'SK-TB'),
    (r'\b(pindah\s+studi|pindah\s+kuliah|pindah\s+kampus)\b', 'SK-PS'),
    (r'\b(keterangan\s+lulus|skl)\b', 'SK-LL'),
    (r'\b(tugas\s+lapangan)\b', 'SI-TL'),
    (r'\b(ppl|plp|pkl|kerja\s+praktek|kerja\s+praktik|pps)\b', 'SI-PKL'),
    (r'\b(magang|internship)\b', 'SI-MAG'),
    (r'\b(penelitian\s+mata\s+kuliah)\b', 'SI-PMK'),
    (r'\b(studi\s+pendahuluan|observasi|survei|survey)\b', 'SI-SP'),
    (r'\b(penelitian\s+tugas\s+akhir|riset\s+tugas\s+akhir|penelitian\s+skripsi|riset\s+skripsi)\b', 'SI-PTA'),
    (r'\b(rekomendasi\s+penelitian)\b', 'SR-PNL'),
    (r'\b(izin\s+sakit|ijin\s+sakit|tidak\s+masuk\s+kuliah|sakit)\b', 'CUSTOM-SAKIT'),
]


def detect_intent_dynamically(user_message: str) -> Optional[str]:
    if not user_message:
        return None
    ensure_campus_surat_types()
    message_lower = user_message.lower().strip()
    allowed_campus_set = set(CATALOG_CODES)
    surat_types = list(SuratType.objects.filter(kode_surat__in=list(allowed_campus_set) + ["CUSTOM-UMUM", "CUSTOM-SAKIT"]))
    available_kodes = {s.kode_surat for s in surat_types}

    for surat in surat_types:
        if re.search(r'\b' + re.escape(surat.kode_surat.lower()) + r'\b', message_lower):
            return surat.kode_surat

    user_tokens = set(re.findall(r'\b\w+\b', message_lower))
    # Pertanyaan kemampuan/kelayakan ("aku bisa bikin surat keterangan lulus kah?") bukan permintaan membuat surat.
    _cap_markers = {"bisa", "bisakah", "apakah", "boleh", "bolehkah", "dapat", "bisa-bisanya"}
    _strong_verbs = {"buatkan", "bikinkan", "ajukan", "mengajukan", "minta", "butuh", "perlu", "mau", "ingin", "pengen", "pengin", "tolong", "mohon"}
    _asks_capability = bool(user_tokens & _cap_markers) or any(t.endswith("kah") and len(t) > 4 for t in user_tokens)
    if _asks_capability and ("?" in message_lower or any(t.endswith("kah") for t in user_tokens)) and not (user_tokens & _strong_verbs):
        return None
    for pattern, kode in EXPLICIT_PHRASE_MAPPINGS:
        if re.search(pattern, message_lower) and kode in available_kodes:
            return kode

    user_tokens = set(re.findall(r'\b\w+\b', message_lower))
    _req_verbs = {
        "buat", "buatkan", "bikin", "bikinkan", "ajukan", "mengajukan", "minta",
        "butuh", "perlu", "mau", "ingin", "pengen", "pengin", "tolong", "mohon",
    }
    _complaint = {
        "kenapa", "knp", "mengapa", "kok", "lawak", "salah", "bohong", "gimana",
        "bagaimana", "apakah", "bisakah",
    }
    # Pertanyaan/keluhan tanpa kata kerja permintaan bukan permintaan surat: jangan ditebak lewat kemiripan kata.
    if (("?" in message_lower) or (user_tokens & _complaint)) and not (user_tokens & _req_verbs):
        return None
    best_surat = None
    best_score = 0
    for surat in surat_types:
        if surat.kode_surat.startswith("CUSTOM"):
            continue
        nama_tokens = [
            tk for tk in re.findall(r'\w+', surat.nama_surat.lower())
            if tk not in STOP_WORDS and len(tk) > 2
        ]
        # Kata terlalu umum ("tugas", "kuliah") tidak boleh memicu surat resmi sendirian.
        matched = sum(1 for tk in nama_tokens if tk in user_tokens and tk not in GENERIC_WORDS)
        if matched == 0:
            continue
        score = 3 * matched
        if score > best_score:
            best_score = score
            best_surat = surat.kode_surat
    if best_score >= 3 and best_surat:
        return best_surat

    question_words = {"apa", "aja", "saja", "daftar", "list", "tersedia", "jenis", "macam"}
    if user_tokens.intersection(question_words):
        return None

    # Fallback Surat Umum hanya untuk permintaan nyata. Pertanyaan/keluhan ("kenapa kamu bilang...?") bukan permintaan.
    request_verbs = {
        "buat", "buatkan", "bikin", "bikinkan", "ajukan", "mengajukan", "minta",
        "butuh", "perlu", "mau", "ingin", "pengen", "pengin", "tolong", "mohon",
    }
    complaint_words = {
        "kenapa", "knp", "mengapa", "kok", "lawak", "salah", "bohong", "gimana",
        "bagaimana", "apakah", "bisakah", "bisa", "ga", "gak", "nggak", "tidak",
    }
    is_question = "?" in message_lower or bool(user_tokens & complaint_words)
    if (
        "surat" in user_tokens
        and len(user_tokens) >= 3
        and bool(user_tokens & request_verbs)
        and not is_question
        and "CUSTOM-UMUM" in available_kodes
    ):
        return "CUSTOM-UMUM"
    return None
