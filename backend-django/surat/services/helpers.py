"""Helper validasi persyaratan akademik surat kampus mengikuti ketentuan autosurat.uin-suka.ac.id."""

import os

HABIS_TEORI_MIN_SKS = int(os.environ.get("HABIS_TEORI_MIN_SKS", "138"))
LULUS_MIN_SKS = int(os.environ.get("LULUS_MIN_SKS", "144"))
PKL_MIN_SEMESTER = int(os.environ.get("PKL_MIN_SEMESTER", "5"))
PKL_MIN_SKS = int(os.environ.get("PKL_MIN_SKS", "80"))
MAGANG_MIN_SEMESTER = int(os.environ.get("MAGANG_MIN_SEMESTER", "5"))
MAGANG_MIN_SKS = int(os.environ.get("MAGANG_MIN_SKS", "80"))
STUDI_PENDAHULUAN_MIN_SEMESTER = int(os.environ.get("STUDI_PENDAHULUAN_MIN_SEMESTER", "6"))
STUDI_PENDAHULUAN_MIN_SKS = int(os.environ.get("STUDI_PENDAHULUAN_MIN_SKS", "100"))
TA_MIN_SEMESTER = int(os.environ.get("TA_MIN_SEMESTER", "7"))
TA_MIN_SKS = int(os.environ.get("TA_MIN_SKS", "110"))
BEASISWA_MIN_GPA = float(os.environ.get("BEASISWA_MIN_GPA", "3.00"))
BEASISWA_MIN_SEMESTER = int(os.environ.get("BEASISWA_MIN_SEMESTER", "2"))

_NON_THEORY_KEYWORDS = (
    "skripsi",
    "tugas akhir",
    "munaqasyah",
    "munaqosyah",
    "tesis",
    "disertasi",
    "kkn",
    "kuliah kerja nyata",
)


def _is_non_theory_course(course_name: str) -> bool:
    low = str(course_name or "").strip().lower()
    return any(kw in low for kw in _NON_THEORY_KEYWORDS)


def validate_payment_status(student_data):
    """Syarat pembayaran UKT: harus LUNAS."""
    status_ukt = str(student_data.get("status_pembayaran_ukt", "") or "").strip().upper()
    if status_ukt == "LUNAS":
        return True, "Pembayaran UKT valid (Lunas)."
    return False, f"Pembayaran UKT tercatat '{status_ukt or 'BELUM LUNAS'}' (wajib LUNAS)."


def validate_active_status(student_data):
    """Syarat status akademik: harus AKTIF."""
    status_akademik = str(student_data.get("status_akademik", "") or "").strip().upper()
    if status_akademik == "AKTIF":
        return True, "Status akademik mahasiswa aktif."
    return False, f"Status akademik saat ini '{status_akademik or 'TIDAK AKTIF'}' (wajib AKTIF)."


def check_semester_registration(student_nim, student_courses_data, semester_aktif):
    """Validasi apakah mahasiswa sudah mengisi KRS di semester aktif."""
    enrolled_courses = [
        sc for sc in (student_courses_data or [])
        if sc.get("nim") == student_nim
        and sc.get("semester_taken") == semester_aktif
        and str(sc.get("status_krs", "")).upper() == "AMBIL"
    ]
    if len(enrolled_courses) > 0:
        return True, f"Valid: Terdaftar pada {len(enrolled_courses)} mata kuliah semester aktif."
    return False, "Mahasiswa belum melakukan pengisian KRS semester aktif."


def verify_ethical_policy(student_data):
    """Validasi bebas pelanggaran etik dan masalah kedisiplinan kampus."""
    ada_pelanggaran = bool(student_data.get("catatan_pelanggaran_etik", False))
    status_disiplin = bool(student_data.get("status_disiplin_kampus", True))

    if ada_pelanggaran or not status_disiplin:
        return False, "Terdapat catatan pelanggaran etik atau status disiplin kampus tidak memenuhi syarat."
    return True, "Rekam jejak etik dan kedisiplinan terpenuhi."


def verify_habis_teori(student_data, student_courses_data=None):
    """
    Validasi Surat Keterangan Habis Teori (SK-HT) sesuai aturan autosurat.uin-suka.ac.id:
    1. Total SKS lulus minimal HABIS_TEORI_MIN_SKS (default 138 SKS untuk S1 tanpa Skripsi 6 SKS).
    2. Tidak memiliki tanggungan mata kuliah teori yang masih berstatus AMBIL di KRS aktif
       (hanya Skripsi/Tugas Akhir/KKN yang diperbolehkan masih berjalan).
    """
    sks = int(student_data.get("total_sks_lulus", 0) or 0)
    if sks < HABIS_TEORI_MIN_SKS:
        kurang = HABIS_TEORI_MIN_SKS - sks
        return (
            False,
            f"Masih terdapat tanggungan SKS teori: total SKS lulus Anda baru {sks} SKS "
            f"(kurang {kurang} SKS dari syarat minimal {HABIS_TEORI_MIN_SKS} SKS untuk Surat Keterangan Habis Teori).",
        )

    pending_theory = []
    for sc in (student_courses_data or []):
        if str(sc.get("status_krs", "")).upper() == "AMBIL":
            nama_mk = str(sc.get("nama_matkul") or sc.get("kode_matkul") or "").strip()
            if nama_mk and not _is_non_theory_course(nama_mk):
                pending_theory.append(nama_mk)

    if pending_theory:
        sample = ", ".join(pending_theory[:3])
        extra = f" (+{len(pending_theory) - 3} lainnya)" if len(pending_theory) > 3 else ""
        return (
            False,
            f"Masih terdapat tanggungan mata kuliah teori yang sedang ditempuh pada KRS aktif ({sample}{extra}). "
            "Surat Keterangan Habis Teori hanya dapat diterbitkan setelah seluruh mata kuliah teori lulus.",
        )

    return True, "Seluruh mata kuliah teori telah selesai."


def verify_scholarship_eligibility(student_data, minimum_gpa=BEASISWA_MIN_GPA, minimum_semester=BEASISWA_MIN_SEMESTER):
    """Validasi syarat akademik (semester, IPK minimum) dan etik untuk rekomendasi beasiswa."""
    semester_aktif = int(student_data.get("semester_aktif", 1) or 1)
    ipk = float(student_data.get("ipk_kumulatif", 0.00) or 0.00)
    ada_pelanggaran = bool(student_data.get("catatan_pelanggaran_etik", False))
    status_disiplin = bool(student_data.get("status_disiplin_kampus", True))

    if semester_aktif < minimum_semester:
        return False, f"Semester aktif Anda ({semester_aktif}) belum memenuhi syarat minimal (Semester {minimum_semester})."
    if ipk < minimum_gpa:
        return False, f"IPK kumulatif Anda ({ipk:.2f}) belum memenuhi syarat minimum rekomendasi beasiswa ({minimum_gpa:.2f})."
    if ada_pelanggaran or not status_disiplin:
        return False, "Terdapat catatan pelanggaran etik atau masalah kedisiplinan kampus."
    return True, "Memenuhi syarat akademik dan kedisiplinan beasiswa."


def check_active_scholarship_status(student_data):
    """Cek apakah mahasiswa sedang tercatat sebagai penerima beasiswa aktif (mencegah double funding)."""
    is_beasiswa_active = bool(student_data.get("status_beasiswa_aktif", False))
    if is_beasiswa_active:
        nama_beasiswa = str(student_data.get("nama_beasiswa_aktif") or "").strip()
        label = f" ({nama_beasiswa})" if nama_beasiswa else ""
        return (
            False,
            f"Anda tercatat sedang menerima beasiswa aktif{label}, sehingga tidak dapat mengajukan surat ini.",
        )
    return True, "Tidak tercatat sedang menerima beasiswa aktif."


def verify_internship_semester_and_credits(student_data, minimum_sks=MAGANG_MIN_SKS, minimum_semester=MAGANG_MIN_SEMESTER):
    """Validasi syarat semester dan SKS lulus untuk Magang."""
    return verify_semester_and_credits(student_data, minimum_sks=minimum_sks, minimum_semester=minimum_semester)


def verify_thesis_krs_status(student_data, student_courses_data=None):
    """Validasi apakah mahasiswa sudah memprogram KRS Skripsi / Tugas Akhir."""
    if bool(student_data.get("status_krs_skripsi", False)):
        return True, "KRS Skripsi/Tugas Akhir tercatat aktif."
    for sc in (student_courses_data or []):
        nama_mk = str(sc.get("nama_matkul") or "").strip().lower()
        if ("skripsi" in nama_mk or "tugas akhir" in nama_mk) and str(sc.get("status_krs", "")).upper() in {"AMBIL", "LULUS"}:
            return True, "Mata kuliah Skripsi tercatat pada KRS."
    return (
        False,
        "Anda belum memprogram KRS Skripsi/Tugas Akhir di sistem akademik. "
        "Izin Penelitian Tugas Akhir hanya dapat diajukan setelah KRS Skripsi aktif.",
    )


def verify_observation_course_enrolled(student_nim, course_code, student_courses_data):
    """Validasi apakah mahasiswa mengambil mata kuliah observasi pada semester berjalan."""
    enrolled = [
        sc for sc in (student_courses_data or [])
        if sc.get("nim") == student_nim
        and str(sc.get("kode_matkul", "")).upper() == str(course_code or "").upper()
        and str(sc.get("status_krs", "")).upper() == "AMBIL"
    ]
    if enrolled:
        return True, "Valid: Mahasiswa terdaftar aktif pada mata kuliah terkait."
    return False, f"Anda tidak terdaftar pada mata kuliah dengan kode '{course_code}' di KRS semester berjalan."


def verify_semester_and_credits(student_data, minimum_sks=80, minimum_semester=5):
    """Validasi syarat semester minimal dan SKS lulus minimal."""
    total_sks_lulus = int(student_data.get("total_sks_lulus", 0) or 0)
    semester_aktif = int(student_data.get("semester_aktif", 1) or 1)

    if semester_aktif < minimum_semester:
        return False, f"Semester aktif Anda ({semester_aktif}) belum memenuhi syarat minimum (Semester {minimum_semester})."
    if total_sks_lulus < minimum_sks:
        return False, f"Total SKS lulus Anda ({total_sks_lulus} SKS) belum memenuhi syarat minimum ({minimum_sks} SKS)."
    return True, "Syarat semester dan SKS terpenuhi."
