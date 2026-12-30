from surat.services.conversational_ai import generate_conversational_reply
import logging
import re
from typing import Dict, Any, Optional
from surat.models import SuratType, ChatThread
from .detect_intent import detect_intent_dynamically, STOP_WORDS, CATEGORY_WORDS
from .route_intent import route_intent_with_ai, IntentCategoryEnum, IntentRouterOutput
from surat.agents.letter_agent import SuratDraftingAgent

logger = logging.getLogger(__name__)
from surat.agents.prompts import (
    CHAT_GREETING_MESSAGE,
    format_state2_missing_parameters,
    format_state3_complete_summary,
    format_invalid_input_response,
    format_out_of_context_response,
    format_in_flight_out_of_context_response,
    format_ambiguous_intent_clarification,
)


MONTH_MAP = {
    "januari": 1, "jan": 1, "january": 1,
    "februari": 2, "feb": 2, "pebruari": 2, "february": 2,
    "maret": 3, "mar": 3, "march": 3,
    "april": 4, "apr": 4,
    "mei": 5, "may": 5,
    "juni": 6, "jun": 6, "june": 6,
    "juli": 7, "jul": 7, "july": 7,
    "agustus": 8, "agu": 8, "ags": 8, "aug": 8, "august": 8,
    "september": 9, "sep": 9, "sept": 9,
    "oktober": 10, "okt": 10, "oct": 10, "october": 10,
    "november": 11, "nov": 11, "nopember": 11,
    "desember": 12, "des": 12, "dec": 12, "december": 12,
}

DATE_ONLY_WORDS = set(MONTH_MAP.keys()) | {
    "tanggal", "tgl", "bulan", "bln", "tahun", "thn",
    "sampai", "sd", "hingga", "mulai", "selesai", "dari", "ke",
    "hari", "senin", "selasa", "rabu", "kamis", "jumat", "sabtu", "minggu",
}


def get_current_year() -> int:
    from datetime import date as dt_date
    from django.utils import timezone

    try:
        return timezone.localdate().year
    except Exception:
        return dt_date.today().year


def is_pure_date_expression(text: str) -> bool:
    """
    Mendeteksi apakah suatu teks murni merupakan ekspresi tanggal atau angka
    tanpa konteks nama instansi, keperluan, posisi, atau teks deskriptif lainnya.
    """
    if not text or not str(text).strip():
        return False
    cleaned = str(text).strip().lower()

    if re.match(r'^\d{1,4}[/-]\d{1,2}(?:[/-]\d{1,4})?$', cleaned):
        return True

    words = re.findall(r'[a-zA-Z]+', cleaned)
    digits = re.findall(r'\d+', cleaned)

    if len(words) == 0:
        return True

    if all(w in DATE_ONLY_WORDS for w in words) and (
        len(digits) > 0 or any(w in MONTH_MAP for w in words)
    ):
        return True

    return False


def is_out_of_context_message(user_message: str) -> bool:
    """
    Mendeteksi apakah pesan pengguna di tengah sesi jelas-jelas di luar konteks
    administrasi persuratan akademik (misal pertanyaan trivia, hewan, lelucon, dll).
    """
    msg_lower = (user_message or "").strip().lower()
    if not msg_lower:
        return False

    # Daftar kata pemicu topik non-akademik / trivia
    trivia_tokens = [
        "harimau", "singa", "kucing", "anjing", "hewan", "kaki berapa",
        "resep", "masak", "cuaca", "presiden", "ibukota", "siapa nama",
        "lagu", "film", "puisi", "lelucon", "cerita", "jokes", "tebak",
        "berapa kaki", "punya kaki", "kaki berapa", "kenapa langit", "warna langit"
    ]
    if any(tok in msg_lower for tok in trivia_tokens):
        return True

    academic_keywords = {
        "surat", "magang", "kampus", "dosen", "kuliah", "instansi", "perusahaan",
        "pt", "cv", "dinas", "jalan", "alamat", "tanggal", "bulan", "tahun", "tgl",
        "posisi", "keperluan", "skripsi", "tugas akhir", "beasiswa", "skck", "transkrip",
        "lanjut", "batal", "email", "telegram"
    }
    words = set(re.findall(r'\w+', msg_lower))
    if ("?" in user_message or any(w in words for w in ["siapa", "mengapa", "kenapa", "gimana", "berapa"])) and not words.intersection(academic_keywords):
        return True

    return False


def _resolve_year(month: int, day: int, llm_year, explicit_years, current_year: int) -> int:
    """Pilih tahun yang benar: tahun eksplisit pengguna, atau tebakan wajar bila tidak disebut."""
    from datetime import date as dt_date, timedelta

    if explicit_years:
        years = [int(y) for y in explicit_years]
        if llm_year in years:
            return llm_year
        return years[-1]
    try:
        today = dt_date.today()
        try:
            from django.utils import timezone
            today = timezone.localdate()
        except Exception:
            pass
        # Tanggal relatif ("bulan depan") yang jatuh tahun depan: percaya tahun dari model
        # bila masih dalam ~4 bulan ke depan.
        if llm_year == current_year + 1:
            cand = dt_date(llm_year, month, day)
            if today <= cand <= today + timedelta(days=120):
                return llm_year
        # Tanggal tanpa tahun yang sudah lewat jauh (> 6 bulan) berarti tahun depan.
        cand = dt_date(current_year, month, day)
        if cand < today - timedelta(days=180):
            return current_year + 1
    except ValueError:
        pass
    return current_year


def normalize_and_validate_date_slot(
    raw_value: Any,
    user_message: str,
    has_attachments: bool = False,
) -> Optional[str]:
    """
    Memvalidasi dan menormalisasi nilai slot bertipe tanggal ke format YYYY-MM-DD.
    Apabila pengguna tidak menyebutkan tahun 4-digit pada pesannya, tahun otomatis
    mengikuti tahun berjalan saat ini (misal 2026) agar LLM tidak mengarang tahun.
    """
    from datetime import date as dt_date

    if raw_value is None:
        return None
    text = str(raw_value).strip()
    if not text:
        return None

    msg_lower = (user_message or "").lower()
    if not has_attachments:
        has_digit = bool(re.search(r'\d', msg_lower))
        has_month_word = any(w in MONTH_MAP for w in re.findall(r'[a-zA-Z]+', msg_lower))
        if not has_digit and not has_month_word:
            return None

    explicit_years = re.findall(r'\b((?:19|20)\d{2})\b', user_message or "")
    user_specified_year = len(explicit_years) > 0 or has_attachments
    current_year = get_current_year()

    # 1. Format ISO YYYY-MM-DD
    m_iso = re.match(r'^(\d{4})-(\d{1,2})-(\d{1,2})$', text)
    if m_iso:
        year, month, day = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        if not has_attachments:
            year = _resolve_year(month, day, year, explicit_years, current_year)
        try:
            dt_date(year, month, day)
            return f"{year:04d}-{month:02d}-{day:02d}"
        except ValueError:
            return None

    # 2. Format tanggal dengan nama bulan (contoh: "10 November" atau "10 November 2026")
    m_named = re.search(r'\b(\d{1,2})\s+([a-zA-Z]+)(?:\s+(\d{4}))?\b', text)
    if m_named and m_named.group(2).lower() in MONTH_MAP:
        day = int(m_named.group(1))
        month = MONTH_MAP[m_named.group(2).lower()]
        year = int(m_named.group(3)) if (m_named.group(3) and user_specified_year) else _resolve_year(month, day, None, explicit_years, current_year)
        try:
            dt_date(year, month, day)
            return f"{year:04d}-{month:02d}-{day:02d}"
        except ValueError:
            return None

    # 3. Format numerik DD/MM/YYYY atau DD-MM-YYYY atau DD/MM
    m_num = re.search(r'\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b', text)
    if m_num:
        day = int(m_num.group(1))
        month = int(m_num.group(2))
        if m_num.group(3) and user_specified_year:
            year = int(m_num.group(3))
            if year < 100:
                year += 2000
        else:
            year = current_year
        try:
            dt_date(year, month, day)
            return f"{year:04d}-{month:02d}-{day:02d}"
        except ValueError:
            return None

    return None


def validate_and_normalize_slot(
    field_def: Dict[str, Any],
    raw_value: Any,
    user_message: str,
    has_attachments: bool = False,
) -> Optional[str]:
    """
    Memvalidasi kesesuaian tipe antara definisi parameter (date vs string)
    dengan nilai yang diekstrak serta menormalisasi tahun pada tanggal.
    """
    if raw_value is None:
        return None
    field_name = str(field_def.get("field") or "").strip()
    field_type = str(field_def.get("type") or "string").strip().lower()

    cleaned_val = sanitize_extracted_slot(field_name, raw_value)
    if not isinstance(cleaned_val, str):
        cleaned_val = str(cleaned_val).strip()
    else:
        cleaned_val = cleaned_val.strip()

    if not cleaned_val or cleaned_val.lower() in ("null", "none", "tidak disebutkan", "-"):
        return None

    is_date_field = field_type == "date" or field_name.startswith("tanggal_")
    if is_date_field:
        return normalize_and_validate_date_slot(
            cleaned_val,
            user_message=user_message,
            has_attachments=has_attachments,
        )

    if field_name == "judul_surat":
        from .custom_letter_ai import normalize_letter_title

        return normalize_letter_title(cleaned_val) or None

    if is_pure_date_expression(cleaned_val):
        return None
    if not has_attachments and is_pure_date_expression(user_message):
        return None
    if len(cleaned_val) < 2:
        return None

    return cleaned_val


def get_effective_required_fields(surat_type) -> list:
    """
    Mengambil daftar required_fields dari kolom `SuratType.required_payload_fields` di DB.
    Apabila kosong di DB, otomatis mengambil dari kamus `required_field_surat.json`
    melalui `SuratDraftingAgent.get_required_fields_for_kode()` agar slot filling tidak pernah kosong.
    """
    db_fields = getattr(surat_type, "required_payload_fields", None)
    if isinstance(db_fields, list) and len(db_fields) > 0:
        return db_fields
    try:
        agent = SuratDraftingAgent()
        return agent.get_required_fields_for_kode(surat_type.kode_surat)
    except Exception:
        return []


_SWITCH_WORD_RE = re.compile(r"\b(ganti|beralih|pindah|ubah|batalkan)\b")
_REQUEST_VERBS = {
    "buat", "buatkan", "bikin", "bikinkan", "ajukan", "mengajukan", "minta",
    "butuh", "perlu", "mau", "ingin", "pengen", "pengin",
}
_HELP_QUESTION_RE = re.compile(
    r"(\?|\b(contoh(?:nya)?|misal(?:nya)?|maksud(?:nya)?|gimana|bagaimana|bingung|apa\s+(?:aja|saja|ya|itu))\b)"
)


def _is_explicit_switch_request(message: str, detected_kode: str, active_intent: str, new_nama: str = "") -> bool:
    """
    Peralihan jenis surat hanya ditawarkan bila pengguna JELAS meminta surat lain.
    Kata isian seperti "beasiswa" atau "sakit" di tengah pengisian bukan perintah ganti surat.
    """
    low = (message or "").lower()
    active = str(active_intent or "").upper()
    detected = str(detected_kode or "").upper()
    if not detected or detected == active:
        return False
    # Surat mandiri tidak punya peralihan antarjenis custom.
    if active.startswith("CUSTOM") and detected.startswith("CUSTOM"):
        return False
    if re.search(r"\b" + re.escape(detected.lower()) + r"\b", low):
        return True
    if new_nama and new_nama.lower() in low:
        return True
    tokens = set(re.findall(r"\w+", low))
    if "surat" not in tokens:
        return False
    return bool(_SWITCH_WORD_RE.search(low)) or bool(tokens & _REQUEST_VERBS)


def _is_help_question(message: str) -> bool:
    msg = (message or "").strip().lower()
    return bool(msg) and len(msg) <= 140 and bool(_HELP_QUESTION_RE.search(msg))


_FIELD_EXAMPLES = {
    "keperluan_surat": [
        "Pengajuan beasiswa",
        "Tunjangan orang tua / wali",
        "Pengurusan BPJS atau asuransi",
        "Persyaratan administrasi bank",
        "Pembuatan paspor atau visa",
    ],
    "nama_beasiswa": ["LPDP", "Beasiswa Unggulan Kemendikbud", "Beasiswa Bank Indonesia"],
}


def _field_examples(item: dict, kode_surat: str) -> list:
    """Contoh isian untuk satu parameter: diambil dari deskripsi '(misal ...)' lalu dilengkapi daftar baku."""
    field = str(item.get("field") or "")
    if str(kode_surat or "").upper().startswith("CUSTOM"):
        return []
    found = []
    desc = str(item.get("description") or "")
    m = re.search(r"\((?:misal|contoh|mis\.)[^)]*?\s([^)]+)\)", desc, flags=re.I)
    if m:
        found = [p.strip().strip(".") for p in m.group(1).split(",") if p.strip()]
    for ex in _FIELD_EXAMPLES.get(field, []):
        if ex.lower() not in {f.lower() for f in found}:
            found.append(ex)
    return [f[:1].upper() + f[1:] for f in found][:5]


def handle_incoming_chat_with_redis(
    thread_id: str, 
    user_message: str, 
    session_data: dict,
    attachments: Optional[list] = None
) -> str:
    """
    Menangani alur chat menggunakan state di Redis Cache 
    dan mensinkronikannya dengan model ChatThread di PostgreSQL.
    Mendukung deteksi intent multimodal (teks + gambar/dokumen LoA),
    resolusi ambiguitas dengan kandidat tombol, out-of-context guard,
    dan preservasi parameter dokumen tanpa pengulangan.
    """
    cleaned_msg = user_message.strip()
    
    active_intent = session_data.get("intent")
    waiting_confirmation = session_data.get("is_waiting_for_switch_confirmation", False)
    waiting_clarification = session_data.get("is_waiting_for_intent_clarification", False)

    # Ambil instance ChatThread di database untuk update field document_type jika perlu
    thread_obj = ChatThread.objects.filter(id=thread_id).first()

    # 0. Revisi dari dosen: surat terakhir di thread ini berstatus REVISION_REQUIRED
    try:
        from .revision_assistant import find_pending_revision, handle_revision_message

        pending_rev = find_pending_revision(thread_id) if thread_obj else None
        if pending_rev is not None:
            new_kode = detect_intent_dynamically(cleaned_msg)
            if not new_kode or new_kode == pending_rev.kode_surat_id:
                return handle_revision_message(pending_rev, thread_obj, cleaned_msg)
    except Exception:
        logger.exception("Penanganan revisi gagal, lanjut alur biasa")

    # 0b. Revisi surat umum yang baru jadi ("kepadanya ganti jadi Pak Agung", "judulnya kepotong", dst.)
    if (
        thread_obj is not None
        and (not active_intent or str(active_intent).upper().startswith("CUSTOM"))
        and not waiting_confirmation
        and not waiting_clarification
    ):
        try:
            from .custom_letter_revision import revise_latest_custom_letter

            _revised = revise_latest_custom_letter(thread_obj, cleaned_msg)
            if _revised:
                return _revised
        except Exception:
            logger.exception("Revisi surat umum gagal, lanjut alur biasa")

    # 1. Cek apakah sedang menunggu konfirmasi switch intent
    if waiting_confirmation:
        return handle_switch_confirmation_redis(cleaned_msg, thread_id, session_data, thread_obj)

    # 2. Cek apakah sedang menunggu klarifikasi jenis surat (Ambiguity Resolution)
    if waiting_clarification:
        return handle_intent_clarification_choice(cleaned_msg, thread_id, session_data, thread_obj, attachments=attachments)

    # 3. Deteksi intent dari pesan user (Lapis 1 Keyword)
    detected_kode_surat = detect_intent_dynamically(cleaned_msg)

    # 4. KASUS A: Belum ada intent yang terkunci (Sesi baru)
    if not active_intent:
        if detected_kode_surat:
            surat_obj = SuratType.objects.get(kode_surat=detected_kode_surat)
            session_data["intent"] = detected_kode_surat
            if thread_obj:
                thread_obj.document_type = detected_kode_surat
                thread_obj.title = f"Permohonan {surat_obj.nama_surat}"
                thread_obj.save(update_fields=['document_type', 'title', 'updated_at'])
            return process_slot_filling_redis(cleaned_msg, session_data, is_initial_turn=True, attachments=attachments)

        # Lapis 2: AI Multimodal Intent Router (menganalisis teks & lampiran berkas LoA/TOR/PDF)
        router_result = route_intent_with_ai(cleaned_msg, attachments=attachments)

        if router_result.category == IntentCategoryEnum.OFFICIAL_LETTER and router_result.kode_surat:
            final_kode = getattr(router_result.kode_surat, "value", router_result.kode_surat)
            try:
                surat_obj = SuratType.objects.get(kode_surat=final_kode)
                nama_surat = surat_obj.nama_surat
            except SuratType.DoesNotExist:
                nama_surat = final_kode

            session_data["intent"] = final_kode
            if router_result.extracted_parameters:
                cur = session_data.get("slots", {})
                cur.update(router_result.extracted_parameters)
                session_data["slots"] = cur

            if thread_obj:
                thread_obj.document_type = final_kode
                thread_obj.title = f"Permohonan {nama_surat}"
                thread_obj.save(update_fields=['document_type', 'title', 'updated_at'])

            return process_slot_filling_redis(cleaned_msg, session_data, is_initial_turn=True, attachments=attachments)

        elif router_result.category == IntentCategoryEnum.AMBIGUOUS:
            cand_kodes = [getattr(k, "value", k) for k in (router_result.candidate_kodes or []) if k]
            if not cand_kodes:
                # Tanpa kandidat, jangan kunci sesi: tanya balik saja agar user bisa menjawab bebas.
                return (
                    router_result.explanation_or_response
                    if router_result.explanation_or_response and len(router_result.explanation_or_response) > 15
                    else "Aku sudah menerima pesan dan lampiranmu. Surat apa yang ingin kamu buat? "
                         "Contoh: surat izin sakit, surat keterangan masih kuliah, atau surat izin magang."
                )
            session_data["is_waiting_for_intent_clarification"] = True
            session_data["candidate_intents"] = cand_kodes
            session_data["staged_slots"] = router_result.extracted_parameters
            session_data["staged_document_summary"] = router_result.detected_document_summary

            candidate_labels = []
            for c in cand_kodes:
                try:
                    st = SuratType.objects.get(kode_surat=c)
                    candidate_labels.append(st.nama_surat)
                except Exception:
                    candidate_labels.append(c)

            if router_result.explanation_or_response and len(router_result.explanation_or_response) > 15:
                return router_result.explanation_or_response
            return format_ambiguous_intent_clarification(router_result.detected_document_summary, candidate_labels)

        elif router_result.category == IntentCategoryEnum.OUT_OF_CONTEXT and (
            router_result.explanation_or_response and len(router_result.explanation_or_response) > 15
        ):
            return router_result.explanation_or_response

        elif router_result.category in (
            IntentCategoryEnum.GREETING_OR_CHITCHAT,
            IntentCategoryEnum.OUT_OF_CONTEXT,
        ):
            # Jawaban tetap (FAQ verifikasi TTE) dari router dipakai apa adanya, tanpa LLM.
            _faq = router_result.explanation_or_response or ""
            if "/verify/" in _faq:
                return _faq
            try:
                from .conversational_ai import generate_conversational_reply, _build_factual_status_reply

                _latest_req = None
                _latest_req_info = None
                if thread_obj is not None:
                    try:
                        _latest_req = (
                            thread_obj.surat_requests.select_related('kode_surat')
                            .order_by('-created_at')
                            .first()
                        )
                        if _latest_req is not None and _latest_req.status == 'SUBMITTED':
                            try:
                                from surat.views import _recover_stuck_submitted_request
                                _latest_req = _recover_stuck_submitted_request(_latest_req) or _latest_req
                            except Exception:
                                pass
                        if _latest_req is not None:
                            _kode_lr = str(getattr(_latest_req.kode_surat, 'kode_surat', '') or '').upper()
                            _latest_req_info = {
                                'id': _latest_req.id,
                                'kode_surat': _kode_lr,
                                'nama_surat': getattr(_latest_req.kode_surat, 'nama_surat', 'Surat'),
                                'status': _latest_req.status,
                                'nomor_surat': _latest_req.nomor_surat_resmi or '',
                                'is_custom': _kode_lr.startswith('CUSTOM'),
                                'judul_surat': str((_latest_req.payload_data or {}).get('judul_surat') or ''),
                                'penerima': str((_latest_req.payload_data or {}).get('instansi_tujuan') or ''),
                                'isi_ringkas': str((_latest_req.payload_data or {}).get('keperluan_surat') or '')[:200],
                            }
                    except Exception:
                        _latest_req_info = None

                # Jalur deterministik bila pengguna menanyakan status/kelambatan surat yang baru diajukan
                _low_q = cleaned_msg.lower()
                _is_status_ping = any(
                    k in _low_q
                    for k in (
                        'mana surat',
                        'kok lama',
                        'lama bgt',
                        'lama banget',
                        'belum muncul',
                        'blm muncul',
                        'ga muncul',
                        'gak muncul',
                        'ga ada opsi',
                        'gak ada opsi',
                        'mana pdf',
                        'status surat',
                        'suratnya mana',
                        'belum terbit',
                        'blm terbit',
                        'masih loading',
                        'masih proses',
                    )
                )
                if _is_status_ping and _latest_req_info is not None:
                    return _build_factual_status_reply(_latest_req_info)

                _hist = (
                    list(thread_obj.messages.order_by('created_at').values('sender', 'message'))
                    if thread_obj else []
                )
                _stu = {}
                _u = getattr(thread_obj, 'user', None) if thread_obj else None
                _student = getattr(_u, 'student_profile', None)
                _lecturer = getattr(_u, 'lecturer_profile', None)
                if _student:
                    _stu = {
                        'nama': getattr(_u, 'nama', '-'),
                        'nim': getattr(_student, 'nim', '-'),
                        'prodi': getattr(getattr(_student, 'prodi', None), 'nama_prodi', '-'),
                        'semester': getattr(_student, 'semester_aktif', '-'),
                    }
                elif _lecturer:
                    _stu = {
                        'nama': getattr(_u, 'nama', '-'),
                        'nim': getattr(_u, 'nip_nim', '-'),
                        'prodi': getattr(getattr(_lecturer, 'prodi', None), 'nama_prodi', '-'),
                        'semester': ', '.join(getattr(_lecturer, 'jabatan_struktural', None) or []) or 'Dosen',
                    }
                _can_campus = True
                if _u is not None:
                    try:
                        from accounts.student_status import can_access_campus_documents
                        _can_campus = bool(can_access_campus_documents(_u))
                    except Exception:
                        _can_campus = getattr(_u, 'role', '') != 'GENERAL'
                _smart = generate_conversational_reply(
                    user_message=cleaned_msg,
                    history_messages=_hist,
                    student_info=_stu,
                    can_access_campus=_can_campus,
                    latest_request_info=_latest_req_info,
                )
                if _smart:
                    return _smart
            except Exception:
                logger.exception("Balasan percakapan AI gagal, memakai balasan standar")
            if router_result.category == IntentCategoryEnum.OUT_OF_CONTEXT:
                return format_out_of_context_response(cleaned_msg)
            return CHAT_GREETING_MESSAGE

        return format_out_of_context_response(cleaned_msg)

    # 5. KASUS B: Intent sudah terkunci, tapi user mendadak menyebutkan intent BARU
    if detected_kode_surat and detected_kode_surat != active_intent and _is_explicit_switch_request(
        cleaned_msg,
        detected_kode_surat,
        active_intent,
        getattr(SuratType.objects.filter(kode_surat=detected_kode_surat).first(), "nama_surat", ""),
    ):
        old_surat = SuratType.objects.get(kode_surat=active_intent)
        new_surat = SuratType.objects.get(kode_surat=detected_kode_surat)
        
        session_data["pending_intent"] = detected_kode_surat
        session_data["pending_user_message"] = cleaned_msg
        session_data["is_waiting_for_switch_confirmation"] = True
        
        return (
            f"Perhatian: Sesi saat ini sedang memproses **{old_surat.nama_surat}**. "
            f"Apakah Anda ingin membatalkan draf tersebut dan beralih membuat **{new_surat.nama_surat}**?\n\n"
            f"Silakan pilih salah satu opsi di bawah ini:"
        )

    # 6. KASUS C: Lanjutkan proses Slot Filling
    return process_slot_filling_redis(cleaned_msg, session_data, attachments=attachments)


def handle_intent_clarification_choice(
    user_message: str,
    thread_id: str,
    session_data: dict,
    thread_obj: Optional[ChatThread],
    attachments: Optional[list] = None,
) -> str:
    """
    Menangani pemilihan jenis surat ketika sesi dalam status AMBIGUOUS / menunggu klarifikasi.
    Secara otomatis memasukkan parameter yang sudah tersimpan di staged_slots (dari LoA/lampiran)
    sehingga mahasiswa tidak perlu menginput ulang data yang ada di dokumen.
    """
    cleaned = user_message.strip()
    cleaned_lower = cleaned.lower()
    candidate_intents = session_data.get("candidate_intents", [])

    chosen_code = None

    # 1. Cek kecocokan langsung kode surat (misal "SI-MAG", "SI-PKL", "SK-MK")
    for cand in candidate_intents:
        if cleaned.upper() == cand or cand.lower() in cleaned_lower:
            chosen_code = cand
            break

    # 2. Cek kecocokan berdasarkan kata kunci spesifik
    if not chosen_code:
        for cand in candidate_intents:
            try:
                st = SuratType.objects.get(kode_surat=cand)
                st_name_lower = st.nama_surat.lower()
                if "pengantar" in cleaned_lower and "pengantar" in st_name_lower:
                    chosen_code = cand
                    break
                elif "rekomendasi" in cleaned_lower and "rekomendasi" in st_name_lower:
                    chosen_code = cand
                    break
                elif "izin" in cleaned_lower and "izin" in st_name_lower:
                    chosen_code = cand
                    break
                elif "aktif" in cleaned_lower and "aktif" in st_name_lower:
                    chosen_code = cand
                    break
                elif "tidak menerima" in cleaned_lower and "tidak menerima" in st_name_lower:
                    chosen_code = cand
                    break
            except Exception:
                pass

    # 3. Cek pemilihan berdasarkan nomor urut (1, 2, 3)
    if not chosen_code and cleaned.isdigit():
        idx = int(cleaned) - 1
        if 0 <= idx < len(candidate_intents):
            chosen_code = candidate_intents[idx]

    # 4. Jawaban bebas: user mengetik jenis surat langsung (mis. "surat izin sakit"), bukan memilih tombol
    if not chosen_code:
        _free = detect_intent_dynamically(cleaned)
        if _free:
            chosen_code = _free

    if not chosen_code and not candidate_intents:
        # Tidak ada kandidat yang bisa dipilih: lepas status menunggu dan proses sebagai pesan biasa
        session_data["is_waiting_for_intent_clarification"] = False
        session_data["candidate_intents"] = []
        return handle_incoming_chat_with_redis(thread_id, user_message, session_data, attachments)

    if not chosen_code:
        # Jika user mengetik pembatalan
        if cleaned_lower in ["batal", "cancel", "stop", "reset"]:
            session_data["is_waiting_for_intent_clarification"] = False
            session_data["candidate_intents"] = []
            session_data["staged_slots"] = {}
            return "Permohonan surat telah dibatalkan. Silakan sampaikan jenis surat dinas yang Anda butuhkan jika ingin memulai kembali."

        # Ulangi pertanyaan klarifikasi jika pilihan belum jelas
        candidate_labels = []
        for c in candidate_intents:
            try:
                st = SuratType.objects.get(kode_surat=c)
                candidate_labels.append(st.nama_surat)
            except Exception:
                candidate_labels.append(c)
        doc_summary = session_data.get("staged_document_summary")
        return format_ambiguous_intent_clarification(doc_summary, candidate_labels)

    # 4. Kunci intent terpilih dan pindahkan staged_slots ke memori aktif
    session_data["is_waiting_for_intent_clarification"] = False
    session_data["intent"] = chosen_code
    session_data["candidate_intents"] = []

    staged_slots = session_data.pop("staged_slots", {}) or {}
    current_slots = session_data.get("slots", {}) or {}
    for k, v in staged_slots.items():
        if v and not current_slots.get(k):
            current_slots[k] = v
    session_data["slots"] = current_slots

    try:
        surat_obj = SuratType.objects.get(kode_surat=chosen_code)
        nama_surat = surat_obj.nama_surat
    except Exception:
        nama_surat = chosen_code

    if thread_obj:
        thread_obj.document_type = chosen_code
        thread_obj.title = f"Permohonan {nama_surat}"
        thread_obj.save(update_fields=['document_type', 'title', 'updated_at'])

    # Jalankan slot filling dengan memori yang sudah di-stage dari LoA/lampiran
    slot_reply = process_slot_filling_redis(
        user_message="",
        session_data=session_data,
        is_initial_turn=True,
        attachments=attachments,
    )
    return f"Jenis surat dikonfirmasi: **{nama_surat} ({chosen_code})**.\n\n{slot_reply}"



def handle_switch_confirmation_redis(user_message: str, thread_id: str, session_data: dict, thread_obj) -> str:
    message_lower = user_message.strip().lower()
    
    is_confirm_yes = (
        message_lower in ["ya", "y", "beralih", "lanjutkan", "setuju", "ya, beralih surat", "ganti", "ya, ganti surat"]
        or message_lower.startswith("ya")
    )

    if is_confirm_yes:
        old_code = session_data.get("intent")
        new_code = session_data.get("pending_intent")
        pending_msg = session_data.get("pending_user_message") or ""
        
        # Pindahkan intent, reset slot, matikan flag konfirmasi
        session_data["intent"] = new_code
        session_data["pending_intent"] = None
        session_data["pending_user_message"] = None
        session_data["is_waiting_for_switch_confirmation"] = False
        session_data["slots"] = {}  # Reset bersih cicilan data lama
        
        try:
            new_surat_obj = SuratType.objects.get(kode_surat=new_code)
            nama_surat = new_surat_obj.nama_surat
        except SuratType.DoesNotExist:
            nama_surat = new_code or "Surat Baru"
            new_surat_obj = None
        
        # Perbarui juga di tabel ChatThread PostgreSQL
        if thread_obj and new_surat_obj:
            thread_obj.document_type = new_code
            thread_obj.title = f"Permohonan {nama_surat}"
            thread_obj.save(update_fields=['document_type', 'title', 'updated_at'])
            
        slot_reply = process_slot_filling_redis(pending_msg, session_data, is_initial_turn=True)
        return (
            f"Draf sebelumnya ({old_code}) telah dibatalkan. Berhasil beralih ke **{nama_surat}**.\n\n"
            f"{slot_reply}"
        )
    
    else:
        session_data["pending_intent"] = None
        session_data["pending_user_message"] = None
        session_data["is_waiting_for_switch_confirmation"] = False
        
        active_code = session_data.get("intent")
        try:
            active_surat_obj = SuratType.objects.get(kode_surat=active_code)
            nama_surat = active_surat_obj.nama_surat
        except SuratType.DoesNotExist:
            nama_surat = active_code or "Surat Aktif"
            
        slot_reply = process_slot_filling_redis("", session_data, is_initial_turn=True)
        return (
            f"Baik, peralihan dibatalkan. Kita tetap melanjutkan pengisian untuk **{nama_surat}**.\n\n"
            f"{slot_reply}"
        )


def extract_composite_slots_deterministically(
    user_message: str,
    required_fields: list,
    current_slots: dict,
) -> Dict[str, Any]:
    """
    Ekstraksi deterministik berbasis regex untuk menangkap input komposit (multi-slot)
    dalam satu kalimat bahasa Indonesia sehari-hari, sebagai jaring pengaman (safety net)
    pelengkap LLM.
    Mencakup:
    - Tanggal rentang ('dari tanggal X sampai Y', 'tgl X s/d Y')
    - Posisi yang dilamar ('sebagai [posisi]', 'posisi [posisi]')
    - Keperluan surat ('untuk keperluan [keperluan]', 'keperluan [keperluan]')
    - Nama instansi tujuan ('pt [nama]', 'cv [nama]', atau teks pembuka sebelum koma)
    """
    if not user_message or not str(user_message).strip():
        return {}

    msg = str(user_message).strip()
    required_field_keys = {
        str(item.get("field"))
        for item in required_fields
        if isinstance(item, dict) and item.get("field")
    }
    extracted: Dict[str, Any] = {}

    # 1. Rentang Tanggal (Mulai & Selesai)
    date_range_pattern = r'(?:dari\s+)?(?:tanggal\s+|tgl\s+)?(\d{1,2}\s+[a-zA-Z]+(?:\s+\d{4})?|\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?)\s+(?:sampai|hingga|s/d|-)\s+(?:tanggal\s+|tgl\s+)?(\d{1,2}\s+[a-zA-Z]+(?:\s+\d{4})?|\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?)'
    m_range = re.search(date_range_pattern, msg, re.IGNORECASE)
    if m_range:
        start_norm = normalize_and_validate_date_slot(m_range.group(1), msg)
        end_norm = normalize_and_validate_date_slot(m_range.group(2), msg)
        if start_norm and "tanggal_mulai" in required_field_keys:
            extracted["tanggal_mulai"] = start_norm
        if end_norm and "tanggal_selesai" in required_field_keys:
            extracted["tanggal_selesai"] = end_norm

    # 2. Posisi yang Dilamar
    pos_pattern = r'(?:sebagai|posisi|jabatan|role)\s+([a-zA-Z0-9\s/_-]+?)(?=(?:\s+dari|\s+pada|\s+di|\s+untuk|\s+tanggal|\s+tgl|\s+selama|\.|\,|$))'
    m_pos = re.search(pos_pattern, msg, re.IGNORECASE)
    if m_pos:
        raw_pos = m_pos.group(1).strip()
        if len(raw_pos) >= 2 and not is_pure_date_expression(raw_pos):
            norm_pos = " ".join(w.capitalize() for w in raw_pos.split())
            if "posisi_dilamar" in required_field_keys:
                extracted["posisi_dilamar"] = norm_pos
            elif "posisi_magang" in required_field_keys:
                extracted["posisi_magang"] = norm_pos

    # 3. Keperluan Surat
    tujuan_pattern = r'(?:untuk\s+keperluan|keperluan|tujuan|guna|alasan)\s+([a-zA-Z0-9\s/_-]+?)(?=(?:\s+sebagai|\s+posisi|\s+dari|\s+pada|\s+tanggal|\s+tgl|\.|\,|$))'
    m_tujuan = re.search(tujuan_pattern, msg, re.IGNORECASE)
    if m_tujuan:
        raw_tujuan = m_tujuan.group(1).strip()
        if len(raw_tujuan) >= 2 and not is_pure_date_expression(raw_tujuan):
            norm_tujuan = " ".join(w.capitalize() for w in raw_tujuan.split())
            if "tujuan_keperluan" in required_field_keys:
                extracted["tujuan_keperluan"] = norm_tujuan
            elif "keperluan_surat" in required_field_keys:
                extracted["keperluan_surat"] = norm_tujuan
            elif "alasan_pengajuan" in required_field_keys:
                extracted["alasan_pengajuan"] = norm_tujuan
            elif "alasan_pindah" in required_field_keys:
                extracted["alasan_pindah"] = norm_tujuan

    # 3b. Surat umum: penerima ("ke Pak Agung") dan alasan ("karena/krn ...") dari kalimat bebas.
    def _formalize(txt: str) -> str:
        t = re.sub(r"\b(aku|gue|gw|saya)\b", "saya", txt, flags=re.IGNORECASE)
        t = re.sub(r"\bkrn\b", "karena", t, flags=re.IGNORECASE)
        t = re.sub(r"\blagi\b", "sedang", t, flags=re.IGNORECASE)
        return re.sub(r"\s+", " ", t).strip(" .,;")

    if "instansi_tujuan" in required_field_keys and "judul_surat" in required_field_keys:
        m_rcpt = re.search(
            r"\b(?:ke|kepada|untuk|buat)\s+((?:pak|bu|bapak|ibu|dr\.?|prof\.?|kaprodi|dekan|rektor|ketua|kepala)\b[A-Za-z0-9\.\s]+?)"
            r"(?=\s+(?:karena|krn|sebab|dikarenakan|lantaran|untuk|dengan|agar|supaya|tanggal|tgl|pada|hari|dalam|di|matkul|mata\s+kuliah|mk|kelas|alasan|soalnya|krena)\b|\s*[,.;\n(]|$)",
            msg,
            re.IGNORECASE,
        )
        if m_rcpt:
            rcpt = " ".join(w if w.isupper() else w[:1].upper() + w[1:] for w in m_rcpt.group(1).split())
            if len(rcpt) >= 3:
                extracted["instansi_tujuan"] = rcpt
        m_why = re.search(r"\b(?:karena|krn|sebab|dikarenakan|lantaran|alasan(?:nya)?)\s+(.{4,}?)\s*$", msg, re.IGNORECASE | re.DOTALL)
        if m_why and "keperluan_surat" in required_field_keys:
            why = _formalize(m_why.group(1))
            if len(why) >= 4:
                extracted["keperluan_surat"] = why[:1].upper() + why[1:]
        if re.search(r"\bsurat\s+\w+", msg, re.IGNORECASE):
            from .custom_letter_ai import normalize_letter_title

            _t = normalize_letter_title(msg)
            if _t:
                extracted["judul_surat"] = _t

    # 4. Instansi Tujuan
    if "instansi_tujuan" in required_field_keys:
        instansi_pattern = r'^(?:(?:di|ke|pada|kepada)\s+)?((?:pt|cv|ud|yayasan|kantor|dinas|kementerian|badan)\b[a-zA-Z0-9\s\.\-_]+?)(?=(?:\s*,\s*|\s+untuk|\s+sebagai|\s+dari|\s+tanggal|$))'
        m_instansi = re.search(instansi_pattern, msg, re.IGNORECASE)
        instansi_raw = None
        if m_instansi:
            instansi_raw = m_instansi.group(1).strip()
        else:
            # Pola alternatif: Klausa awal sebelum tanda koma pertama
            m_comma = re.match(r'^\s*([^,]+?)\s*,\s*(?:untuk|sebagai|dari|tanggal)', msg, re.IGNORECASE)
            if m_comma:
                cand = m_comma.group(1).strip()
                if not is_pure_date_expression(cand) and len(cand.split()) <= 6:
                    instansi_raw = cand

        if instansi_raw and len(instansi_raw) >= 2 and not is_pure_date_expression(instansi_raw):
            clean_inst = re.sub(r'^(pt|pt\.)\s*', 'PT ', instansi_raw, flags=re.IGNORECASE)
            clean_inst = re.sub(r'^(cv|cv\.)\s*', 'CV ', clean_inst, flags=re.IGNORECASE)
            clean_inst = re.sub(r'^(ud|ud\.)\s*', 'UD ', clean_inst, flags=re.IGNORECASE)
            tokens = clean_inst.split()
            norm_instansi = " ".join(
                tk.upper() if tk.upper() in ("PT", "CV", "UD", "TBK", "BUMN", "BUMD") else tk.capitalize()
                for tk in tokens
            )
            extracted["instansi_tujuan"] = norm_instansi

    return extracted


def process_slot_filling_redis(
    user_message: str, 
    session_data: dict, 
    is_initial_turn: bool = False,
    attachments: Optional[list] = None
) -> str:
    """
    Mengelola slot filling secara fleksibel (mendukung input acak/terbalik serta berkas lampiran)
    serta membersihkan slot menggunakan fungsi sanitizer.
    """
    try:
        surat_type = SuratType.objects.get(kode_surat=session_data.get("intent"))
    except SuratType.DoesNotExist:
        return "Terjadi kesalahan sistem: Jenis surat tidak ditemukan."

    required_fields = get_effective_required_fields(surat_type)
    current_slots = session_data.get("slots", {})
    session_data.pop("field_suggestions", None)

    # Pertanyaan bantuan ("contohnya apa?") dijawab dengan contoh isian, BUKAN dianggap jawaban parameter.
    if not is_initial_turn and not attachments and user_message and _is_help_question(user_message):
        _pending = [
            item for item in required_fields
            if not (item.get("field") in current_slots and bool(current_slots[item.get("field")]))
        ]
        if _pending:
            _item = _pending[0]
            _label = str(_item.get("label") or _item.get("field")).strip()
            _examples = _field_examples(_item, surat_type.kode_surat)
            _desc = str(_item.get("description") or "").strip()
            _lines = [f"Untuk **{_label}** pada {surat_type.nama_surat}, tulis tujuan atau keperluan surat Anda secara singkat."]
            if _desc and not _examples:
                _lines.append(_desc)
            if _examples:
                _lines.append("Contoh isian:\n" + "\n".join(f"- {e}" for e in _examples))
                session_data["field_suggestions"] = _examples
            _lines.append("Silakan ketik salah satu atau tulis keperluan Anda sendiri.")
            return "\n\n".join(_lines)

    main_slots_complete = bool(required_fields) and all(
        item.get("field") in current_slots and bool(current_slots[item.get("field")])
        for item in required_fields
    )

    if main_slots_complete:
        slots_summary = chr(10).join(
            f"- **{str(item.get('label') or item.get('field')).strip()}**: {str(current_slots.get(item.get('field'), '-')).strip()}"
            for item in required_fields
        )
        return (
            f"Seluruh data wajib untuk **{surat_type.nama_surat}** sudah lengkap:"
            + chr(10) * 2
            + slots_summary
            + chr(10) * 2
            + (
                "ASURA langsung menyusun surat Anda secara otomatis."
                if str(surat_type.kode_surat or "").upper().startswith("CUSTOM")
                else "ASURA langsung menyusun draf resmi dan menerbitkan surat Anda secara otomatis."
            )
        )
    # 1. GUNAKAN AI / EXTRACTOR UNTUK MENANGKAP SLOT DARI PESAN BEBAS USER & BERKAS LAMPIRAN
    # Menggunakan SuratDraftingAgent atau fungsi helper ekstraksi slot berstandar LLM
    intent_noise_words = (
        STOP_WORDS
        | CATEGORY_WORDS
        | set(re.findall(r'\w+', surat_type.nama_surat.lower()))
        | set(re.findall(r'\w+', str(surat_type.kode_surat or "").lower()))
        | {
            surat_type.kode_surat.lower(),
            "survei", "survey", "transkip", "transkrip", "skripsi", "riset",
            "membuat", "buat", "buatkan", "bikin", "bikinkan", "mengajukan", "ajukan",
            "mengurus", "urus", "perlu", "pengen", "pengin", "mau", "ingin", "butuh",
            "minta", "tolong", "coba", "dong", "ya", "kak", "min", "asura", "aku",
            "saya", "gue", "gw", "nih", "deh", "sih", "pak", "bu", "mohon", "bantu",
        }
    )
    extra_tokens = [
        tk for tk in re.findall(r'\w+', user_message.lower())
        if tk not in intent_noise_words
    ]
    is_pure_intent_declaration = is_initial_turn and not attachments and len(extra_tokens) == 0

    if is_pure_intent_declaration:
        extracted_data = {}
    else:
        det_slots = (
            extract_composite_slots_deterministically(
                user_message=user_message,
                required_fields=required_fields,
                current_slots=current_slots,
            )
            if user_message
            else {}
        )
        missing_keys = [
            str(item.get("field"))
            for item in required_fields
            if item.get("field") and not current_slots.get(item.get("field"))
        ]
        all_filled_locally = bool(missing_keys) and all(bool(det_slots.get(k)) for k in missing_keys)
        single_missing_short_answer = (
            not is_initial_turn
            and not attachments
            and len(missing_keys) == 1
            and bool(user_message.strip())
            and len(user_message.strip()) <= 160
            and not is_out_of_context_message(user_message)
        )

        if not attachments and all_filled_locally:
            extracted_data = dict(det_slots)
        elif single_missing_short_answer and not det_slots:
            extracted_data = {missing_keys[0]: user_message.strip()}
        else:
            try:
                agent = SuratDraftingAgent()
                extraction_result = agent.extract_slots_from_text(
                    user_prompt_context=user_message,
                    kode_surat=surat_type.kode_surat,
                    required_fields=required_fields,
                    current_slots=None if is_initial_turn else current_slots,
                    attachments=attachments,
                )
                extracted_data = getattr(extraction_result, "extracted_slots", {}) or {}
                if is_initial_turn and len(extracted_data) == 1 and not attachments:
                    only_val = str(next(iter(extracted_data.values()))).strip()
                    if only_val.lower() == user_message.strip().lower():
                        extracted_data = {}
            except Exception:
                extracted_data = {}
                if not is_initial_turn and not attachments:
                    for item in required_fields:
                        fk = item.get("field")
                        if fk not in current_slots or not current_slots[fk]:
                            extracted_data[fk] = user_message
                            break

            for dk, dv in det_slots.items():
                if dk not in extracted_data or not extracted_data.get(dk):
                    extracted_data[dk] = dv
                elif str(extracted_data.get(dk)).lower() in ("null", "none", "-", "tidak disebutkan"):
                    extracted_data[dk] = dv

    # 2. TERAPKAN VALIDASI, SANITASI & AKUMULASI KE REDIS SLOTS (Accumulative Merge)
    field_map = {
        str(item.get("field")): item
        for item in required_fields
        if isinstance(item, dict) and item.get("field")
    }
    missing_fields_before = {
        str(item.get("field"))
        for item in required_fields
        if not (item.get("field") in current_slots and bool(current_slots[item.get("field")]))
    }

    has_attachments = bool(attachments and len(attachments) > 0)
    newly_filled_missing_count = 0
    candidate_updates: Dict[str, str] = {}

    for field_key, raw_val in extracted_data.items():
        if field_key in field_map and raw_val:
            validated_val = validate_and_normalize_slot(
                field_def=field_map[field_key],
                raw_value=raw_val,
                user_message=user_message,
                has_attachments=has_attachments,
            )
            if validated_val:
                # Tolak nilai slot yang hanya mengulang nama/kode surat atau kalimat niat awal
                field_type = str(field_map[field_key].get("type") or "string").strip().lower()
                if field_type != "date" and not field_key.startswith("tanggal_") and field_key != "judul_surat":
                    val_extra_tokens = [
                        tk for tk in re.findall(r'\w+', validated_val.lower())
                        if tk not in intent_noise_words
                    ]
                    if len(val_extra_tokens) == 0:
                        continue
                candidate_updates[field_key] = validated_val
                if field_key in missing_fields_before:
                    newly_filled_missing_count += 1

    # Saat agen tidak mengembalikan field yang sedang ditanyakan, jawaban singkat
    # pengguna tetap harus dipetakan ke satu-satunya field yang masih kosong.
    # Ini mencegah jawaban valid seperti "pengajuan beasiswa" ditolak berulang.
    if not is_initial_turn and not has_attachments and len(missing_items := [
        item for item in required_fields
        if not (item.get("field") in current_slots and bool(current_slots[item.get("field")]))
    ]) == 1 and not candidate_updates and not is_pure_date_expression(user_message):
        only_missing = missing_items[0]
        fallback_value = validate_and_normalize_slot(
            field_def=only_missing,
            raw_value=user_message,
            user_message=user_message,
            has_attachments=False,
        )
        if fallback_value:
            candidate_updates[str(only_missing.get("field"))] = fallback_value
            newly_filled_missing_count += 1

    if is_initial_turn or newly_filled_missing_count > 0:
        for fk, val in candidate_updates.items():
            if fk in missing_fields_before or not current_slots.get(fk):
                current_slots[fk] = val

    # Surat custom: judul otomatis mengikuti keperluan bila belum disebut jelas.
    if str(session_data.get("intent") or "").upper().startswith("CUSTOM") and not current_slots.get("judul_surat"):
        from .custom_letter_ai import normalize_letter_title

        _auto_title = normalize_letter_title(current_slots.get("keperluan_surat")) or normalize_letter_title(user_message)
        if _auto_title:
            current_slots["judul_surat"] = _auto_title

    session_data["slots"] = current_slots

    # 3. Evaluasi kelengkapan parameter (State 2 vs State 3)
    missing_items = [
        item for item in required_fields
        if not (item.get("field") in current_slots and bool(current_slots[item.get("field")]))
    ]

    if missing_items:
        missing_labels = [
            str(item.get("label") or item.get("field")).strip()
            for item in missing_items
        ]
        if not is_initial_turn and newly_filled_missing_count == 0:
            if is_out_of_context_message(user_message):
                msg_out = format_in_flight_out_of_context_response(surat_type.nama_surat, missing_labels, user_message)
                return re.sub(r'\bsurat\s+Surat\b', 'Surat', msg_out)
            msg_inv = format_invalid_input_response(surat_type.nama_surat, missing_labels)
            return re.sub(r'\bsurat\s+Surat\b', 'Surat', msg_inv)

        _first_examples = _field_examples(missing_items[0], surat_type.kode_surat)
        if _first_examples:
            session_data["field_suggestions"] = _first_examples

        # STATE 2: Penanganan Parameter Tidak Lengkap (Missing Entities)
        # LLM DILARANG menampilkan parameter yang sudah ada.
        # LLM hanya boleh meminta parameter yang kurang dengan format baku:
        msg_s2 = format_state2_missing_parameters(surat_type.nama_surat, missing_labels)
        return re.sub(r'\bsurat\s+Surat\b', 'Surat', msg_s2)

    # STATE 3: Jika seluruh parameter di skema telah terpenuhi
    slots_summary = [
        {
            "label": str(item.get("label") or item.get("field")).strip(),
            "value": str(current_slots.get(item.get("field"), "-")).strip()
        }
        for item in required_fields
    ]
    summary_lines = chr(10).join(f"- **{s['label']}**: {s['value']}" for s in slots_summary)
    return (
        f"Terima kasih, seluruh informasi wajib untuk **{surat_type.nama_surat}** telah terkumpul:"
        + chr(10) * 2
        + summary_lines
        + chr(10) * 2
        + (
            "ASURA langsung menyusun surat Anda secara otomatis."
            if str(surat_type.kode_surat or "").upper().startswith("CUSTOM")
            else "ASURA langsung menyusun draf resmi dan menerbitkan surat Anda secara otomatis."
        )
    )

def sanitize_extracted_slot(field_name: str, raw_value: Any) -> Any:
    """
    Membersihkan slot dari sisa kata depan atau kalimat percakapan 
    yang tidak sengaja ikut terekstrak pada input komposit.
    """
    if not isinstance(raw_value, str) or not raw_value.strip():
        return raw_value

    text = raw_value.strip()

    # Sanitasi khusus instansi tujuan (buang kata depan/pembuka dan sisa klausa komposit)
    if field_name == "instansi_tujuan":
        patterns_to_remove = [
            r'^(untuk|ke|pada|kepada|di)\s+',
            r'^(tolong buatkan surat(?: rekomendasi)?(?: beasiswa)?(?: untuk)?)\s+',
            r'^(ditujukan ke|ditujukan kepada)\s+'
        ]
        for pattern in patterns_to_remove:
            text = re.sub(pattern, '', text, flags=re.IGNORECASE).strip()
        # Jika nilai instansi memuat sisa kalimat seperti ", untuk keperluan...", pangkas
        if "," in text:
            cand = text.split(",")[0].strip()
            if len(cand) >= 2 and not is_pure_date_expression(cand):
                text = cand
        for conj in [" untuk keperluan ", " keperluan ", " sebagai ", " dari tanggal ", " tgl "]:
            if conj in text.lower():
                idx = text.lower().find(conj)
                cand = text[:idx].strip()
                if len(cand) >= 2 and not is_pure_date_expression(cand):
                    text = cand

    # Sanitasi khusus keperluan / alasan
    elif field_name in ["tujuan_keperluan", "keperluan_surat", "alasan_pengajuan", "alasan_pindah"]:
        patterns_to_remove = [
            r'^(untuk|guna|rangka|dalam rangka)\s+',
            r'^(keperluan)\s+'
        ]
        for pattern in patterns_to_remove:
            text = re.sub(pattern, '', text, flags=re.IGNORECASE).strip()
        for conj in [" sebagai ", " dari tanggal ", " tgl "]:
            if conj in text.lower():
                idx = text.lower().find(conj)
                cand = text[:idx].strip()
                if len(cand) >= 2:
                    text = cand

    # Sanitasi khusus posisi yang dilamar
    elif field_name in ["posisi_dilamar", "posisi_magang"]:
        patterns_to_remove = [
            r'^(sebagai|posisi|jabatan|role)\s+',
        ]
        for pattern in patterns_to_remove:
            text = re.sub(pattern, '', text, flags=re.IGNORECASE).strip()
        for conj in [" dari tanggal ", " tanggal ", " tgl ", " untuk keperluan "]:
            if conj in text.lower():
                idx = text.lower().find(conj)
                cand = text[:idx].strip()
                if len(cand) >= 2:
                    text = cand

    return text

