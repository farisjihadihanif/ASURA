import inspect
from rest_framework import serializers
from .helpers import (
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
    verify_observation_course_enrolled,
    verify_scholarship_eligibility,
    verify_semester_and_credits,
    verify_thesis_krs_status,
)


def validate_global_requirement(student_data):
    is_paid, msg = validate_payment_status(student_data)
    if not is_paid:
        raise serializers.ValidationError(msg)

    is_active, msg = validate_active_status(student_data)
    if not is_active:
        raise serializers.ValidationError(msg)


def validate_sk_mk(student_data, payload=None):
    pass


def validate_sk_ukt(student_data, payload=None):
    is_paid, msg = validate_payment_status(student_data)
    if not is_paid:
        raise serializers.ValidationError(msg)


def validate_sk_bb(student_data):
    is_valid, msg = verify_ethical_policy(student_data)
    if not is_valid:
        raise serializers.ValidationError(msg)


def validate_sk_ht(student_data, payload=None, student_courses_data=None):
    is_valid, msg = verify_habis_teori(student_data, student_courses_data)
    if not is_valid:
        raise serializers.ValidationError(msg)


def validate_sk_tb(student_data):
    is_valid, msg = check_active_scholarship_status(student_data)
    if not is_valid:
        raise serializers.ValidationError(msg)


def validate_sk_ps(student_data, payload=None):
    is_valid, msg = verify_semester_and_credits(student_data, minimum_sks=0, minimum_semester=2)
    if not is_valid:
        raise serializers.ValidationError(msg)
    is_valid, msg = verify_ethical_policy(student_data)
    if not is_valid:
        raise serializers.ValidationError(msg)


def validate_sk_ll(student_data):
    status_akademik = str(student_data.get("status_akademik", "") or "").strip().upper()
    if status_akademik != "LULUS":
        raise serializers.ValidationError(
            "Pengajuan ditolak: Data kelulusan/yudisium belum berstatus LULUS di sistem."
        )
    is_paid, msg = validate_payment_status(student_data)
    if not is_paid:
        raise serializers.ValidationError(msg)
    sks = int(student_data.get("total_sks_lulus", 0) or 0)
    if sks < LULUS_MIN_SKS:
        raise serializers.ValidationError(
            f"Pengajuan ditolak: Total SKS lulus ({sks}) belum memenuhi syarat kelulusan ({LULUS_MIN_SKS} SKS)."
        )


def validate_si_tl(student_data, payload=None):
    is_valid, msg = verify_ethical_policy(student_data)
    if not is_valid:
        raise serializers.ValidationError(msg)


def validate_si_pkl(student_data, payload=None):
    is_valid, msg = verify_semester_and_credits(
        student_data, minimum_sks=PKL_MIN_SKS, minimum_semester=PKL_MIN_SEMESTER
    )
    if not is_valid:
        raise serializers.ValidationError(msg)

    is_valid, msg = verify_ethical_policy(student_data)
    if not is_valid:
        raise serializers.ValidationError(msg)


def validate_si_mag(student_data):
    is_valid, msg = verify_internship_semester_and_credits(
        student_data, minimum_sks=MAGANG_MIN_SKS, minimum_semester=MAGANG_MIN_SEMESTER
    )
    if not is_valid:
        raise serializers.ValidationError(msg)

    is_valid, msg = verify_ethical_policy(student_data)
    if not is_valid:
        raise serializers.ValidationError(msg)


def validate_si_pmk(student_data, payload=None, student_courses_data=None):
    is_valid, msg = verify_ethical_policy(student_data)
    if not is_valid:
        raise serializers.ValidationError(msg)

    safe_payload = payload if isinstance(payload, dict) else {}
    course_code = safe_payload.get("kode_matkul") or safe_payload.get("course_code") or ""
    if course_code:
        is_enrolled, msg = verify_observation_course_enrolled(
            student_data.get("nim"),
            course_code,
            student_courses_data or [],
        )
        if not is_enrolled:
            raise serializers.ValidationError(msg)


def validate_si_sp(student_data, payload=None):
    is_valid, msg = verify_semester_and_credits(
        student_data,
        minimum_sks=STUDI_PENDAHULUAN_MIN_SKS,
        minimum_semester=STUDI_PENDAHULUAN_MIN_SEMESTER,
    )
    if not is_valid:
        raise serializers.ValidationError(msg)

    is_valid, msg = verify_ethical_policy(student_data)
    if not is_valid:
        raise serializers.ValidationError(msg)


def validate_si_pta(student_data, payload=None, student_courses_data=None):
    is_valid, msg = verify_semester_and_credits(
        student_data, minimum_sks=TA_MIN_SKS, minimum_semester=TA_MIN_SEMESTER
    )
    if not is_valid:
        raise serializers.ValidationError(msg)

    is_valid, msg = verify_thesis_krs_status(student_data, student_courses_data)
    if not is_valid:
        raise serializers.ValidationError(msg)

    is_valid, msg = verify_ethical_policy(student_data)
    if not is_valid:
        raise serializers.ValidationError(msg)


def validate_sr_pnl(student_data, payload=None):
    is_valid, msg = verify_ethical_policy(student_data)
    if not is_valid:
        raise serializers.ValidationError(msg)


def validate_sr_bea(student_data, payload=None):
    is_valid, msg = check_active_scholarship_status(student_data)
    if not is_valid:
        raise serializers.ValidationError(msg)

    is_valid, msg = verify_scholarship_eligibility(student_data)
    if not is_valid:
        raise serializers.ValidationError(msg)


SURAT_VALIDATORS = {
    "SK-MK": validate_sk_mk,
    "SK-UKT": validate_sk_ukt,
    "SK-BB": validate_sk_bb,
    "SK-HT": validate_sk_ht,
    "SK-TB": validate_sk_tb,
    "SK-PS": validate_sk_ps,
    "SK-LL": validate_sk_ll,
    "SI-TL": validate_si_tl,
    "SI-PKL": validate_si_pkl,
    "SI-MAG": validate_si_mag,
    "SI-PMK": validate_si_pmk,
    "SI-SP": validate_si_sp,
    "SI-PTA": validate_si_pta,
    "SR-PNL": validate_sr_pnl,
    "SR-BEA": validate_sr_bea,
}


def _normalize_courses_data(student_data, courses_data):
    """Menormalisasi courses_data agar toleran terhadap tuple, None, dan field DB."""
    if not isinstance(courses_data, (list, tuple)):
        return []
    default_nim = student_data.get("nim", "") if isinstance(student_data, dict) else ""
    normalized = []
    for item in courses_data:
        if not isinstance(item, dict):
            continue
        row = dict(item)
        if "nim" not in row:
            row["nim"] = row.get("student_id") or default_nim
        if "kode_matkul" not in row and "course_id" in row:
            row["kode_matkul"] = row["course_id"]
        normalized.append(row)
    return normalized


def run_validators(kode_surat, student_data, payload, student_courses_data=None):
    """Fungsi orkestrator utama untuk menjalankan global dan specific check."""
    kode = str(kode_surat or "").strip().upper()

    if kode.startswith("CUSTOM"):
        return

    if kode == "SK-LL":
        validator_func = SURAT_VALIDATORS.get("SK-LL")
        if validator_func:
            validator_func(student_data)
        return

    validate_global_requirement(student_data)

    validator_func = SURAT_VALIDATORS.get(kode)
    if not validator_func:
        return

    if getattr(validator_func, "_is_agent_adapted", False):
        validator_func(student_data, payload, student_courses_data)
        return

    safe_payload = payload if isinstance(payload, dict) else {}
    norm_courses = _normalize_courses_data(student_data, student_courses_data)

    sig = inspect.signature(validator_func)
    param_count = len(sig.parameters)
    if param_count == 1:
        validator_func(student_data)
    elif param_count == 2:
        validator_func(student_data, safe_payload)
    else:
        validator_func(student_data, safe_payload, norm_courses)
