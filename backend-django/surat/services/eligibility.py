"""Cek kelayakan mahasiswa untuk seluruh 15 jenis surat kampus (mengikuti autosurat.uin-suka.ac.id)."""

from typing import Any, Callable, Dict, Optional

from .helpers import (
    HABIS_TEORI_MIN_SKS,
    LULUS_MIN_SKS,
    MAGANG_MIN_SEMESTER,
    MAGANG_MIN_SKS,
    PKL_MIN_SEMESTER,
    PKL_MIN_SKS,
    STUDI_PENDAHULUAN_MIN_SEMESTER,
    STUDI_PENDAHULUAN_MIN_SKS,
    TA_MIN_SEMESTER,
    TA_MIN_SKS,
    check_active_scholarship_status,
    validate_active_status,
    validate_payment_status,
    verify_ethical_policy,
    verify_habis_teori,
    verify_internship_semester_and_credits,
    verify_scholarship_eligibility,
    verify_semester_and_credits,
    verify_thesis_krs_status,
)


def _to_student_dict(student: Any) -> dict:
    if isinstance(student, dict):
        return dict(student)
    if hasattr(student, "to_validator_data") and callable(student.to_validator_data):
        return dict(student.to_validator_data())
    return {
        "nim": getattr(student, "nim", ""),
        "status_akademik": getattr(student, "status_akademik", "AKTIF"),
        "semester_aktif": getattr(student, "semester_aktif", 1),
        "total_sks": getattr(student, "total_sks", 0),
        "total_sks_lulus": getattr(student, "total_sks_lulus", 0),
        "tahun_akademik": getattr(student, "tahun_akademik", ""),
        "tahun_masuk": getattr(student, "tahun_masuk", 2023),
        "status_pembayaran_ukt": getattr(student, "status_pembayaran_ukt", "LUNAS"),
        "ipk_kumulatif": getattr(student, "ipk_kumulatif", 0.0),
        "catatan_pelanggaran_etik": getattr(student, "catatan_pelanggaran_etik", False),
        "status_disiplin_kampus": getattr(student, "status_disiplin_kampus", True),
        "status_beasiswa_aktif": getattr(student, "status_beasiswa_aktif", False),
        "nama_beasiswa_aktif": getattr(student, "nama_beasiswa_aktif", None),
        "status_krs_skripsi": getattr(student, "status_krs_skripsi", False),
    }


def _extract_courses(student: Any) -> list[dict]:
    if isinstance(student, dict):
        raw = student.get("student_courses_data") or []
    else:
        raw = getattr(student, "student_courses_data", None) or []
    return list(raw) if isinstance(raw, (list, tuple)) else []


def _check_global_active_and_ukt(data: dict) -> Optional[str]:
    ok, msg = validate_active_status(data)
    if not ok:
        return msg
    ok, msg = validate_payment_status(data)
    if not ok:
        return msg
    return None


def _rule_sk_mk(data: dict, _courses: list[dict]) -> Optional[str]:
    return _check_global_active_and_ukt(data)


def _rule_sk_ukt(data: dict, _courses: list[dict]) -> Optional[str]:
    return _check_global_active_and_ukt(data)


def _rule_sk_bb(data: dict, _courses: list[dict]) -> Optional[str]:
    err = _check_global_active_and_ukt(data)
    if err:
        return err
    ok, msg = verify_ethical_policy(data)
    return None if ok else msg


def _rule_sk_ht(data: dict, courses: list[dict]) -> Optional[str]:
    err = _check_global_active_and_ukt(data)
    if err:
        return err
    ok, msg = verify_habis_teori(data, courses)
    return None if ok else msg


def _rule_sk_tb(data: dict, _courses: list[dict]) -> Optional[str]:
    err = _check_global_active_and_ukt(data)
    if err:
        return err
    ok, msg = check_active_scholarship_status(data)
    return None if ok else msg


def _rule_sk_ps(data: dict, _courses: list[dict]) -> Optional[str]:
    err = _check_global_active_and_ukt(data)
    if err:
        return err
    ok, msg = verify_semester_and_credits(data, minimum_sks=0, minimum_semester=2)
    if not ok:
        return msg
    ok, msg = verify_ethical_policy(data)
    return None if ok else msg


def _rule_sk_ll(data: dict, _courses: list[dict]) -> Optional[str]:
    status_akademik = str(data.get("status_akademik", "") or "").strip().upper()
    if status_akademik != "LULUS":
        return "Data kelulusan/yudisium Anda belum berstatus LULUS di sistem akademik."
    ok, msg = validate_payment_status(data)
    if not ok:
        return msg
    sks = int(data.get("total_sks_lulus", 0) or 0)
    if sks < LULUS_MIN_SKS:
        return f"Total SKS lulus Anda ({sks} SKS) belum memenuhi syarat kelulusan ({LULUS_MIN_SKS} SKS)."
    return None


def _rule_si_tl(data: dict, _courses: list[dict]) -> Optional[str]:
    err = _check_global_active_and_ukt(data)
    if err:
        return err
    ok, msg = verify_ethical_policy(data)
    return None if ok else msg


def _rule_si_pkl(data: dict, _courses: list[dict]) -> Optional[str]:
    err = _check_global_active_and_ukt(data)
    if err:
        return err
    ok, msg = verify_semester_and_credits(data, minimum_sks=PKL_MIN_SKS, minimum_semester=PKL_MIN_SEMESTER)
    if not ok:
        return msg
    ok, msg = verify_ethical_policy(data)
    return None if ok else msg


def _rule_si_mag(data: dict, _courses: list[dict]) -> Optional[str]:
    err = _check_global_active_and_ukt(data)
    if err:
        return err
    ok, msg = verify_internship_semester_and_credits(
        data, minimum_sks=MAGANG_MIN_SKS, minimum_semester=MAGANG_MIN_SEMESTER
    )
    if not ok:
        return msg
    ok, msg = verify_ethical_policy(data)
    return None if ok else msg


def _rule_si_pmk(data: dict, _courses: list[dict]) -> Optional[str]:
    err = _check_global_active_and_ukt(data)
    if err:
        return err
    ok, msg = verify_ethical_policy(data)
    return None if ok else msg


def _rule_si_sp(data: dict, _courses: list[dict]) -> Optional[str]:
    err = _check_global_active_and_ukt(data)
    if err:
        return err
    ok, msg = verify_semester_and_credits(
        data,
        minimum_sks=STUDI_PENDAHULUAN_MIN_SKS,
        minimum_semester=STUDI_PENDAHULUAN_MIN_SEMESTER,
    )
    if not ok:
        return msg
    ok, msg = verify_ethical_policy(data)
    return None if ok else msg


def _rule_si_pta(data: dict, courses: list[dict]) -> Optional[str]:
    err = _check_global_active_and_ukt(data)
    if err:
        return err
    ok, msg = verify_semester_and_credits(data, minimum_sks=TA_MIN_SKS, minimum_semester=TA_MIN_SEMESTER)
    if not ok:
        return msg
    ok, msg = verify_thesis_krs_status(data, courses)
    if not ok:
        return msg
    ok, msg = verify_ethical_policy(data)
    return None if ok else msg


def _rule_sr_pnl(data: dict, _courses: list[dict]) -> Optional[str]:
    err = _check_global_active_and_ukt(data)
    if err:
        return err
    ok, msg = verify_ethical_policy(data)
    return None if ok else msg


def _rule_sr_bea(data: dict, _courses: list[dict]) -> Optional[str]:
    err = _check_global_active_and_ukt(data)
    if err:
        return err
    ok, msg = check_active_scholarship_status(data)
    if not ok:
        return msg
    ok, msg = verify_scholarship_eligibility(data)
    return None if ok else msg


_RULES: Dict[str, Callable[[dict, list[dict]], Optional[str]]] = {
    "SK-MK": _rule_sk_mk,
    "SK-UKT": _rule_sk_ukt,
    "SK-BB": _rule_sk_bb,
    "SK-HT": _rule_sk_ht,
    "SK-TB": _rule_sk_tb,
    "SK-PS": _rule_sk_ps,
    "SK-LL": _rule_sk_ll,
    "SI-TL": _rule_si_tl,
    "SI-PKL": _rule_si_pkl,
    "SI-MAG": _rule_si_mag,
    "SI-PMK": _rule_si_pmk,
    "SI-SP": _rule_si_sp,
    "SI-PTA": _rule_si_pta,
    "SR-PNL": _rule_sr_pnl,
    "SR-BEA": _rule_sr_bea,
}


def check_eligibility(student: Any, kode_surat: str) -> Optional[str]:
    """Kembalikan pesan penolakan yang jelas, atau None bila seluruh syarat terpenuhi."""
    kode = str(kode_surat or "").strip().upper()
    if not kode or kode.startswith("CUSTOM"):
        return None
    rule = _RULES.get(kode)
    if not rule:
        return None
    data = _to_student_dict(student)
    courses = _extract_courses(student)
    reason = rule(data, courses)
    if not reason:
        return None
    return (
        f"Persyaratan tidak terpenuhi: {reason} "
        "Jika data akademik tersebut perlu diperbarui, silakan hubungi bagian akademik atau administrator ASURA."
    )
