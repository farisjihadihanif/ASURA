import secrets
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.contrib.auth.hashers import make_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Case, Count, IntegerField, Q, Value, When
from django.db.models.functions import TruncDate
from django.utils import timezone
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from surat.models import (
    AdminLifecycleStatus,
    ChatThread,
    SuratAuditLog,
    SuratEligibilityAttempt,
    SuratRequest,
    SuratStatus,
)

from .account_deletion import ADMIN_DELETE_CONFIRMATION, AccountDeletionError, permanently_delete_account
from .authentication import CustomJWTAuthentication
from .models import AdminAuditEvent, Department, Faculty, Lecturer, Student, User
from .provenance import backfill_deterministic_seed_accounts, is_unusable_password
from .student_status import can_access_campus_documents, ensure_student_profile, is_uin_student_email
from .username_utils import generate_unique_username, normalize_and_validate_username
from .views import _validate_avatar_url

SEED_CLEANUP_CONFIRMATION = "HAPUS DUMMY"
ALLOWED_USER_ROLES = {"ADMIN", "LECTURER", "STUDENT", "GENERAL"}


class IsAsuraAdmin(permissions.BasePermission):
    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and getattr(request.user, "role", "") == "ADMIN"
        )


class AdminAPIView(APIView):
    authentication_classes = [CustomJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated, IsAsuraAdmin]


def _record_admin_event(
    request,
    *,
    target_type: str,
    target_id: str,
    action: str,
    reason: str = "",
    metadata: dict | None = None,
) -> None:
    AdminAuditEvent.objects.create(
        actor=request.user,
        target_type=target_type,
        target_id=str(target_id),
        action=action,
        reason=reason,
        metadata=metadata or {},
    )


def _reason_error(request) -> Response | None:
    reason = str(request.data.get("reason") or "").strip()
    if not reason or len(reason) > 500:
        return Response(
            {"message": "Alasan wajib diisi dan maksimal 500 karakter."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return None


def _can_user_login(user: User) -> bool:
    return bool((user.email and user.email.strip()) or user.google_sub)


def _deactivate_lecturer(lecturer: Lecturer) -> dict:
    faculty_ids = list(
        Faculty.objects.filter(
            Q(dekan=lecturer) | Q(wadek_1=lecturer) | Q(wadek_3=lecturer)
        ).values_list("pk", flat=True)
    )
    department_ids = list(Department.objects.filter(kaprodi=lecturer).values_list("pk", flat=True))
    Faculty.objects.filter(dekan=lecturer).update(dekan=None)
    Faculty.objects.filter(wadek_1=lecturer).update(wadek_1=None)
    Faculty.objects.filter(wadek_3=lecturer).update(wadek_3=None)
    Department.objects.filter(kaprodi=lecturer).update(kaprodi=None)
    lecturer.user.is_active = False
    lecturer.user.save(update_fields=["is_active"])
    return {"faculty_signatory_ids": faculty_ids, "program_head_ids": department_ids}


def _request_summary(surat_request: SuratRequest) -> dict:
    requester = surat_request.requester_user
    return {
        "id": surat_request.pk,
        "kode_surat": surat_request.kode_surat_id,
        "nama_surat": surat_request.kode_surat.nama_surat,
        "nomor_surat": surat_request.nomor_surat_resmi,
        "status": surat_request.status,
        "requester_role": surat_request.requester_role,
        "requester_name": getattr(requester, "nama", ""),
        "requester_id": getattr(requester, "pk", None),
        "account_origin": getattr(requester, "account_origin", User.AccountOrigin.UNKNOWN),
        "created_at": surat_request.created_at.isoformat(),
        "lifecycle_status": surat_request.admin_lifecycle_status,
        "lifecycle_reason": surat_request.admin_lifecycle_reason,
        "lifecycle_changed_at": (
            surat_request.admin_lifecycle_changed_at.isoformat()
            if surat_request.admin_lifecycle_changed_at
            else None
        ),
    }


def _sync_seed_origins_if_needed() -> None:
    if User.objects.filter(
        account_origin=User.AccountOrigin.UNKNOWN,
        nip_nim__isnull=False,
        password__startswith="!",
    ).exists():
        backfill_deterministic_seed_accounts()


class AdminOverviewAPIView(AdminAPIView):
    def get(self, request):
        _sync_seed_origins_if_needed()
        now = timezone.now()
        week_ago = now - timedelta(days=7)
        day_ago = now - timedelta(hours=24)
        first_chart_day = timezone.localdate(now) - timedelta(days=6)
        issued_statuses = [SuratStatus.APPROVED, SuratStatus.SENT, SuratStatus.PRINTED]

        grouped_requests = (
            SuratRequest.objects.filter(created_at__gte=day_ago)
            .values("account_user_id", "student__user_id", "kode_surat_id")
            .annotate(total=Count("id"))
        )
        grouped_attempts = (
            SuratEligibilityAttempt.objects.filter(created_at__gte=day_ago)
            .values("user_id", "kode_surat")
            .annotate(total=Count("id"))
        )
        repeat_counts = {}
        for row in grouped_requests:
            user_id = row["account_user_id"] or row["student__user_id"]
            if user_id:
                key = (user_id, row["kode_surat_id"])
                repeat_counts[key] = repeat_counts.get(key, 0) + row["total"]
        for row in grouped_attempts:
            key = (row["user_id"], row["kode_surat"])
            repeat_counts[key] = repeat_counts.get(key, 0) + row["total"]
        repeat_keys = [(user_id, code, count) for (user_id, code), count in repeat_counts.items() if count >= 5]
        repeat_users = {
            user.pk: user
            for user in User.objects.filter(pk__in={item[0] for item in repeat_keys})
        }

        daily_activity = {
            (first_chart_day + timedelta(days=offset)).isoformat(): {
                "date": (first_chart_day + timedelta(days=offset)).isoformat(),
                "chat_threads": 0,
                "requests": 0,
                "eligibility_denials": 0,
            }
            for offset in range(7)
        }
        for field, queryset in (
            ("chat_threads", ChatThread.objects.all()),
            ("requests", SuratRequest.objects.all()),
            ("eligibility_denials", SuratEligibilityAttempt.objects.all()),
        ):
            day_rows = (
                queryset.filter(created_at__date__gte=first_chart_day)
                .annotate(day=TruncDate("created_at"))
                .values("day")
                .annotate(total=Count("id"))
            )
            for row in day_rows:
                date_key = row["day"].isoformat()
                if date_key in daily_activity:
                    daily_activity[date_key][field] = row["total"]

        return Response(
            {
                "accounts_total": User.objects.count(),
                "accounts_new_7d": User.objects.filter(created_at__gte=week_ago).count(),
                "chat_threads_7d": ChatThread.objects.filter(created_at__gte=week_ago).count(),
                "requests_7d": SuratRequest.objects.filter(created_at__gte=week_ago).count(),
                "issued_7d": SuratRequest.objects.filter(
                    created_at__gte=week_ago,
                    status__in=issued_statuses,
                    nomor_surat_resmi__isnull=False,
                ).count(),
                "eligibility_denied_7d": SuratEligibilityAttempt.objects.filter(created_at__gte=week_ago).count(),
                "account_origins": {
                    row["account_origin"]: row["total"]
                    for row in User.objects.values("account_origin").annotate(total=Count("id"))
                },
                "daily_activity": [
                    {
                        **item,
                        "total": item["chat_threads"] + item["requests"] + item["eligibility_denials"],
                    }
                    for item in daily_activity.values()
                ],
                "repeated_requests_24h": [
                    {
                        "user_id": user_id,
                        "kode_surat": code,
                        "attempts": count,
                        "window_hours": 24,
                        "account_origin": repeat_users[user_id].account_origin,
                    }
                    for user_id, code, count in sorted(repeat_keys, key=lambda item: item[2], reverse=True)[:50]
                    if user_id in repeat_users
                ],
                "as_of": now.isoformat(),
            }
        )


class AdminRegistrationListAPIView(AdminAPIView):
    def get(self, request):
        _sync_seed_origins_if_needed()
        query = str(request.query_params.get("q") or "").strip()
        qs = User.objects.annotate(
            login_priority=Case(
                When(role="ADMIN", then=Value(0)),
                When(~Q(email=""), then=Value(1)),
                When(google_sub__isnull=False, then=Value(1)),
                When(~Q(password__startswith="!"), then=Value(2)),
                default=Value(3),
                output_field=IntegerField(),
            )
        ).order_by("login_priority", "-created_at")

        if query:
            qs = qs.filter(
                Q(nama__icontains=query)
                | Q(username__icontains=query)
                | Q(email__icontains=query)
                | Q(id__icontains=query)
                | Q(role__icontains=query)
                | Q(nip_nim__icontains=query)
            )

        users = list(qs[:500])
        user_ids = [u.pk for u in users]
        lecturer_user_ids = set(Lecturer.objects.filter(user_id__in=user_ids).values_list("user_id", flat=True))
        student_by_user_id = {
            s.user_id: s
            for s in Student.objects.filter(user_id__in=user_ids).select_related("fakultas", "prodi")
        }
        student_user_ids = set(student_by_user_id.keys())

        return Response(
            [
                {
                    "id": user.pk,
                    "name": user.nama,
                    "username": user.username or "",
                    "nip_nim": user.nip_nim or "",
                    "role": user.role,
                    "email": user.email,
                    "phone": user.phone or "",
                    "avatar_url": user.avatar_url or "",
                    "student_email_verified": user.student_email_verified,
                    "campus_documents_enabled": can_access_campus_documents(user),
                    "google_linked": bool(user.google_sub),
                    "has_password": not is_unusable_password(user.password),
                    "can_login": _can_user_login(user),
                    "has_lecturer_profile": user.pk in lecturer_user_ids,
                    "has_student_profile": user.pk in student_user_ids,
                    "student_academic": (
                        {
                            "nim": student_by_user_id[user.pk].nim,
                            "fakultas": student_by_user_id[user.pk].fakultas.nama_fakultas,
                            "prodi": student_by_user_id[user.pk].prodi.nama_prodi,
                            "semester_aktif": student_by_user_id[user.pk].semester_aktif,
                            "status_akademik": student_by_user_id[user.pk].status_akademik,
                            "status_pembayaran_ukt": student_by_user_id[user.pk].status_pembayaran_ukt,
                            "ipk_kumulatif": float(student_by_user_id[user.pk].ipk_kumulatif or 0),
                            "total_sks_lulus": student_by_user_id[user.pk].total_sks_lulus,
                            "status_beasiswa_aktif": bool(student_by_user_id[user.pk].status_beasiswa_aktif),
                            "nama_beasiswa_aktif": student_by_user_id[user.pk].nama_beasiswa_aktif or "",
                            "status_krs_skripsi": bool(student_by_user_id[user.pk].status_krs_skripsi),
                            "catatan_pelanggaran_etik": bool(student_by_user_id[user.pk].catatan_pelanggaran_etik),
                            "status_disiplin_kampus": bool(student_by_user_id[user.pk].status_disiplin_kampus),
                        }
                        if user.pk in student_by_user_id
                        else None
                    ),
                    "account_origin": user.account_origin,
                    "is_active": user.is_active,
                    "created_at": user.created_at.isoformat(),
                }
                for user in users
            ]
        )

    def post(self, request):
        name = str(request.data.get("name") or "").strip()
        email = str(request.data.get("email") or "").strip().lower()
        raw_username = request.data.get("username")
        raw_password = str(request.data.get("password") or "").strip()
        role = str(request.data.get("role") or "GENERAL").strip().upper()
        if role not in {"GENERAL", "ADMIN"}:
            return Response({"message": "Peran akun baru hanya dapat berupa GENERAL atau ADMIN."}, status=400)
        if not name or len(name) > 255 or len(email) > 254:
            return Response({"message": "Nama dan email wajib diisi dengan panjang yang valid."}, status=400)
        try:
            validate_email(email)
        except ValidationError:
            return Response({"message": "Format email tidak valid."}, status=400)
        if User.objects.filter(email__iexact=email).exists():
            return Response({"message": "Email sudah terhubung ke akun ASURA."}, status=409)
        cleaned_username, username_err = normalize_and_validate_username(raw_username)
        if username_err:
            return Response({"message": username_err}, status=400)
        if raw_password and (len(raw_password) < 6 or len(raw_password) > 128):
            return Response({"message": "Kata sandi minimal 6 karakter dan maksimal 128 karakter."}, status=400)

        with transaction.atomic():
            final_username = cleaned_username or generate_unique_username(email=email, name=name)
            user = User.objects.create(
                id=secrets.token_urlsafe(24),
                nama=name,
                username=final_username,
                email=email,
                password=make_password(raw_password) if raw_password else "!",
                role=role,
                account_origin=User.AccountOrigin.ADMIN_CREATED,
            )
            _record_admin_event(
                request,
                target_type="USER",
                target_id=user.pk,
                action="USER_CREATED",
                metadata={"role": role},
            )
        return Response(
            {
                "id": user.pk,
                "name": user.nama,
                "role": user.role,
                "email": user.email,
                "is_active": user.is_active,
            },
            status=status.HTTP_201_CREATED,
        )


class AdminUserDetailAPIView(AdminAPIView):
    def patch(self, request, user_id):
        unknown_fields = set(request.data) - {
            "name",
            "username",
            "email",
            "avatar_url",
            "role",
            "password",
            "student_email_verified",
            "student_academic",
            "is_active",
            "reason",
        }
        if unknown_fields:
            return Response({"message": "Bidang akun yang diminta tidak dapat diubah."}, status=400)

        with transaction.atomic():
            user = User.objects.select_for_update().filter(pk=user_id).first()
            if user is None:
                return Response({"message": "Akun tidak ditemukan."}, status=404)

            changed_fields = []
            before = {
                "name": user.nama,
                "username": user.username or "",
                "email": user.email,
                "role": user.role,
                "has_avatar": bool(user.avatar_url),
            }

            if "name" in request.data:
                name = str(request.data.get("name") or "").strip()
                if not name or len(name) > 255:
                    return Response({"message": "Nama wajib diisi, maksimal 255 karakter."}, status=400)
                if name != user.nama:
                    user.nama = name
                    changed_fields.append("name")

            if "username" in request.data:
                cleaned_username, username_err = normalize_and_validate_username(
                    request.data.get("username"),
                    exclude_user_id=user.pk,
                )
                if username_err:
                    return Response({"message": username_err}, status=400)
                if cleaned_username != user.username:
                    user.username = cleaned_username
                    changed_fields.append("username")

            if "email" in request.data and request.data.get("email") is not None:
                email = str(request.data.get("email") or "").strip().lower()
                if email:
                    if len(email) > 254:
                        return Response({"message": "Email maksimal 254 karakter."}, status=400)
                    try:
                        validate_email(email)
                    except ValidationError:
                        return Response({"message": "Format email tidak valid."}, status=400)
                    if User.objects.filter(email__iexact=email).exclude(pk=user.pk).exists():
                        return Response({"message": "Email sudah terhubung ke akun ASURA."}, status=409)
                if email != (user.email or "").lower():
                    user.email = email
                    changed_fields.append("email")

            if "avatar_url" in request.data:
                avatar_value, avatar_err = _validate_avatar_url(request.data.get("avatar_url"))
                if avatar_err:
                    return Response({"message": avatar_err}, status=400)
                if avatar_value is not None and avatar_value != (user.avatar_url or ""):
                    user.avatar_url = avatar_value
                    changed_fields.append("avatar_url")

            password_changed = False
            if "password" in request.data:
                raw_password = str(request.data.get("password") or "").strip()
                if raw_password:
                    if len(raw_password) < 6 or len(raw_password) > 128:
                        return Response(
                            {"message": "Kata sandi baru minimal 6 karakter dan maksimal 128 karakter."},
                            status=400,
                        )
                    user.password = make_password(raw_password)
                    password_changed = True
                    changed_fields.append("password")

            if "student_email_verified" in request.data:
                sev = request.data.get("student_email_verified")
                if not isinstance(sev, bool):
                    return Response({"message": "Status verifikasi mahasiswa tidak valid."}, status=400)
                if sev != user.student_email_verified:
                    user.student_email_verified = sev
                    changed_fields.append("student_email_verified")

            role_changed = False
            previous_role = user.role
            if "role" in request.data and request.data.get("role") is not None:
                next_role = str(request.data.get("role") or "").strip().upper()
                if next_role not in ALLOWED_USER_ROLES:
                    return Response({"message": "Peran akun tidak valid."}, status=400)
                if next_role != user.role:
                    if user.pk == request.user.pk:
                        return Response(
                            {"message": "Admin tidak dapat mengubah perannya sendiri."},
                            status=400,
                        )
                    if (
                        user.role == "ADMIN"
                        and user.is_active
                        and next_role != "ADMIN"
                        and User.objects.filter(role="ADMIN", is_active=True).count() <= 1
                    ):
                        return Response(
                            {"message": "Admin aktif terakhir tidak dapat dicabut hak aksesnya."},
                            status=400,
                        )
                    user.role = next_role
                    role_changed = True

            active_changed = False
            cleared_assignments = {}
            if "is_active" in request.data:
                is_active = request.data.get("is_active")
                if not isinstance(is_active, bool):
                    return Response({"message": "Status aktif tidak valid."}, status=400)
                if is_active != user.is_active:
                    reason_error = _reason_error(request)
                    if reason_error:
                        return reason_error
                    if not is_active:
                        if user.pk == request.user.pk:
                            return Response({"message": "Admin tidak dapat menonaktifkan akunnya sendiri."}, status=400)
                        if user.role == "ADMIN" and User.objects.filter(role="ADMIN", is_active=True).count() <= 1:
                            return Response({"message": "Admin aktif terakhir tidak dapat dinonaktifkan."}, status=400)
                        try:
                            lecturer = user.lecturer_profile
                        except Lecturer.DoesNotExist:
                            lecturer = None
                        if lecturer:
                            cleared_assignments = _deactivate_lecturer(lecturer)
                        else:
                            user.is_active = False
                    else:
                        user.is_active = True
                    active_changed = True

            if (
                user.role == "STUDENT"
                and not user.student_email_verified
                and "student_email_verified" not in request.data
                and (is_uin_student_email(user.email) or password_changed or ("email" in changed_fields and user.email))
            ):
                user.student_email_verified = True
                changed_fields.append("student_email_verified")

            if (
                user.email
                and not user.username
                and "username" not in request.data
            ):
                user.username = generate_unique_username(
                    email=user.email,
                    name=user.nama,
                    exclude_user_id=user.pk,
                )
                changed_fields.append("username")

            academic_changed = False
            academic_payload = request.data.get("student_academic")
            if isinstance(academic_payload, dict) and user.role == "STUDENT":
                student_obj = Student.objects.select_for_update().filter(user=user).first() or ensure_student_profile(user)
                if student_obj is not None:
                    stu_update_fields = []
                    if "status_akademik" in academic_payload:
                        val = str(academic_payload.get("status_akademik") or "").strip().upper()
                        if val not in {"AKTIF", "CUTI", "NON-AKTIF", "LULUS"}:
                            return Response({"message": "Status akademik tidak valid."}, status=400)
                        if val != student_obj.status_akademik:
                            student_obj.status_akademik = val
                            stu_update_fields.append("status_akademik")
                    if "status_pembayaran_ukt" in academic_payload:
                        val = str(academic_payload.get("status_pembayaran_ukt") or "").strip().upper()
                        if val not in {"LUNAS", "BELUM_LUNAS"}:
                            return Response({"message": "Status UKT tidak valid."}, status=400)
                        if val != student_obj.status_pembayaran_ukt:
                            student_obj.status_pembayaran_ukt = val
                            stu_update_fields.append("status_pembayaran_ukt")
                    if "semester_aktif" in academic_payload:
                        try:
                            sem_val = int(academic_payload.get("semester_aktif"))
                        except (TypeError, ValueError):
                            return Response({"message": "Semester aktif harus berupa angka."}, status=400)
                        if not (1 <= sem_val <= 14):
                            return Response({"message": "Semester aktif harus antara 1 sampai 14."}, status=400)
                        if sem_val != student_obj.semester_aktif:
                            student_obj.semester_aktif = sem_val
                            stu_update_fields.append("semester_aktif")
                    if "total_sks_lulus" in academic_payload:
                        try:
                            sks_val = int(academic_payload.get("total_sks_lulus"))
                        except (TypeError, ValueError):
                            return Response({"message": "Total SKS lulus harus berupa angka."}, status=400)
                        if not (0 <= sks_val <= 200):
                            return Response({"message": "Total SKS lulus harus antara 0 sampai 200."}, status=400)
                        if sks_val != student_obj.total_sks_lulus:
                            student_obj.total_sks_lulus = sks_val
                            student_obj.total_sks = max(sks_val, student_obj.total_sks)
                            stu_update_fields.extend(["total_sks_lulus", "total_sks"])
                    if "ipk_kumulatif" in academic_payload:
                        try:
                            ipk_val = Decimal(str(academic_payload.get("ipk_kumulatif"))).quantize(Decimal("0.01"))
                        except (InvalidOperation, TypeError, ValueError):
                            return Response({"message": "IPK harus berupa angka desimal 0.00 - 4.00."}, status=400)
                        if not (Decimal("0.00") <= ipk_val <= Decimal("4.00")):
                            return Response({"message": "IPK harus berada antara 0.00 sampai 4.00."}, status=400)
                        if ipk_val != student_obj.ipk_kumulatif:
                            student_obj.ipk_kumulatif = ipk_val
                            stu_update_fields.append("ipk_kumulatif")
                    if "status_beasiswa_aktif" in academic_payload:
                        bval = bool(academic_payload.get("status_beasiswa_aktif"))
                        if bval != student_obj.status_beasiswa_aktif:
                            student_obj.status_beasiswa_aktif = bval
                            stu_update_fields.append("status_beasiswa_aktif")
                    if "nama_beasiswa_aktif" in academic_payload:
                        nb = str(academic_payload.get("nama_beasiswa_aktif") or "").strip()[:255] or None
                        if nb != student_obj.nama_beasiswa_aktif:
                            student_obj.nama_beasiswa_aktif = nb
                            stu_update_fields.append("nama_beasiswa_aktif")
                    if "status_krs_skripsi" in academic_payload:
                        sval = bool(academic_payload.get("status_krs_skripsi"))
                        if sval != student_obj.status_krs_skripsi:
                            student_obj.status_krs_skripsi = sval
                            stu_update_fields.append("status_krs_skripsi")
                    if "catatan_pelanggaran_etik" in academic_payload:
                        eval_ = bool(academic_payload.get("catatan_pelanggaran_etik"))
                        if eval_ != student_obj.catatan_pelanggaran_etik:
                            student_obj.catatan_pelanggaran_etik = eval_
                            stu_update_fields.append("catatan_pelanggaran_etik")
                    if "status_disiplin_kampus" in academic_payload:
                        dval = bool(academic_payload.get("status_disiplin_kampus"))
                        if dval != student_obj.status_disiplin_kampus:
                            student_obj.status_disiplin_kampus = dval
                            stu_update_fields.append("status_disiplin_kampus")
                    if stu_update_fields:
                        student_obj.save(update_fields=list(dict.fromkeys(stu_update_fields)))
                        academic_changed = True
                        changed_fields.append("student_academic")

            if changed_fields or active_changed or role_changed or academic_changed:
                user.save()
                if user.role == "STUDENT":
                    ensure_student_profile(user)
                if password_changed:
                    _record_admin_event(
                        request,
                        target_type="USER",
                        target_id=user.pk,
                        action="USER_PASSWORD_RESET_BY_ADMIN",
                        reason=str(request.data.get("reason") or "").strip()
                        or "Administrator menyetel ulang kata sandi pengguna",
                        metadata={"role": user.role, "method": "admin_reset", "password_disclosed": False},
                    )
                non_pwd_changes = [f for f in changed_fields if f != "password"]
                if non_pwd_changes:
                    _record_admin_event(
                        request,
                        target_type="USER",
                        target_id=user.pk,
                        action="USER_UPDATED",
                        reason=str(request.data.get("reason") or "").strip(),
                        metadata={
                            "changed_fields": non_pwd_changes,
                            "before": before,
                            "after": {
                                "name": user.nama,
                                "email": user.email,
                                "role": user.role,
                                "has_avatar": bool(user.avatar_url),
                            },
                        },
                    )
                if role_changed:
                    _record_admin_event(
                        request,
                        target_type="USER",
                        target_id=user.pk,
                        action="USER_ROLE_CHANGED",
                        reason=str(request.data.get("reason") or "").strip()
                        or f"Perubahan peran dari {previous_role} ke {user.role}",
                        metadata={"before": previous_role, "after": user.role},
                    )
                if active_changed:
                    action = "USER_REACTIVATED" if user.is_active else "USER_DEACTIVATED"
                    _record_admin_event(
                        request,
                        target_type="USER",
                        target_id=user.pk,
                        action=action,
                        reason=str(request.data.get("reason") or "").strip(),
                        metadata=cleared_assignments,
                    )

        return Response(
            {
                "id": user.pk,
                "name": user.nama,
                "username": user.username or "",
                "email": user.email,
                "role": user.role,
                "avatar_url": user.avatar_url or "",
                "has_password": not is_unusable_password(user.password),
                "student_email_verified": user.student_email_verified,
                "campus_documents_enabled": can_access_campus_documents(user),
                "can_login": _can_user_login(user),
                "is_active": user.is_active,
            }
        )

    def delete(self, request, user_id):
        if str(request.data.get("confirmation") or "").strip() != ADMIN_DELETE_CONFIRMATION:
            return Response(
                {"message": f"Ketik {ADMIN_DELETE_CONFIRMATION} untuk menghapus akun secara permanen."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        reason_error = _reason_error(request)
        if reason_error:
            return reason_error
        try:
            permanently_delete_account(
                user_id=user_id,
                actor=request.user,
                action="USER_PERMANENTLY_DELETED",
                reason=str(request.data.get("reason") or "").strip(),
            )
        except AccountDeletionError as exc:
            return Response({"message": str(exc)}, status=exc.status_code)
        return Response({"message": "Akun dihapus permanen. Riwayat surat dan audit yang diperlukan tetap tersimpan."})


class AdminSeedCleanupAPIView(AdminAPIView):
    """Menghapus massal akun dummy hasil seed yang belum punya email dan belum bisa login."""

    def post(self, request):
        if str(request.data.get("confirmation") or "").strip() != SEED_CLEANUP_CONFIRMATION:
            return Response(
                {"message": f"Ketik {SEED_CLEANUP_CONFIRMATION} untuk membersihkan data dummy."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        reason_error = _reason_error(request)
        if reason_error:
            return reason_error

        scope = str(request.data.get("scope") or "students_only").strip().lower()
        if scope not in {"students_only", "all_unclaimed"}:
            return Response({"message": "Cakupan pembersihan tidak dikenal."}, status=400)

        _sync_seed_origins_if_needed()

        qs = User.objects.filter(
            account_origin=User.AccountOrigin.SEED_IMPORT,
            email="",
            google_sub__isnull=True,
            password__startswith="!",
        ).exclude(role="ADMIN").exclude(pk=request.user.pk)

        if scope == "students_only":
            qs = qs.filter(role="STUDENT")

        with transaction.atomic():
            target_ids = list(qs.values_list("pk", flat=True))
            deleted_count = len(target_ids)
            if deleted_count:
                if scope == "all_unclaimed":
                    target_lecturers = Lecturer.objects.filter(user_id__in=target_ids)
                    Faculty.objects.filter(dekan__in=target_lecturers).update(dekan=None)
                    Faculty.objects.filter(wadek_1__in=target_lecturers).update(wadek_1=None)
                    Faculty.objects.filter(wadek_3__in=target_lecturers).update(wadek_3=None)
                    Department.objects.filter(kaprodi__in=target_lecturers).update(kaprodi=None)
                User.objects.filter(pk__in=target_ids).delete()
                _record_admin_event(
                    request,
                    target_type="USER",
                    target_id=f"SEED-BATCH-{deleted_count}",
                    action="SEED_DUMMY_CLEANUP",
                    reason=str(request.data.get("reason") or "").strip(),
                    metadata={"scope": scope, "deleted_count": deleted_count},
                )

        return Response(
            {
                "deleted_count": deleted_count,
                "scope": scope,
                "message": (
                    f"{deleted_count} akun dummy tanpa email berhasil dibersihkan."
                    if deleted_count
                    else "Tidak ada akun dummy tanpa email yang tersisa untuk dibersihkan."
                ),
            }
        )


class AdminLecturerListAPIView(AdminAPIView):
    def get(self, request):
        _sync_seed_origins_if_needed()
        lecturers = Lecturer.objects.select_related("user", "fakultas", "prodi").order_by("user__nama")
        return Response(
            [
                {
                    "id": lecturer.pk,
                    "user_id": lecturer.user_id,
                    "role": lecturer.user.role,
                    "name": lecturer.user.nama,
                    "username": lecturer.user.username or "",
                    "title": ", ".join(lecturer.jabatan_struktural or []),
                    "faculty_id": lecturer.fakultas_id,
                    "faculty": lecturer.fakultas.nama_fakultas,
                    "program_id": lecturer.prodi_id,
                    "program": lecturer.prodi.nama_prodi,
                    "account_origin": lecturer.user.account_origin,
                    "email": lecturer.user.email,
                    "avatar_url": lecturer.user.avatar_url or "",
                    "can_login": _can_user_login(lecturer.user),
                    "nip_nim": lecturer.user.nip_nim or "",
                    "is_active": lecturer.user.is_active,
                }
                for lecturer in lecturers
            ]
        )

    def post(self, request):
        name = str(request.data.get("name") or "").strip()
        nip_nim = str(request.data.get("nip_nim") or "").strip()
        title = str(request.data.get("title") or "").strip()
        email = str(request.data.get("email") or "").strip().lower()
        faculty_id = str(request.data.get("faculty_id") or "")
        department_id = str(request.data.get("department_id") or "")
        if not name or len(name) > 255 or not nip_nim or len(nip_nim) > 50 or len(title) > 120:
            return Response({"message": "Nama, NIP/NIM, dan jabatan harus valid."}, status=400)
        if email:
            try:
                validate_email(email)
            except ValidationError:
                return Response({"message": "Format email tidak valid."}, status=400)
            if User.objects.filter(email__iexact=email).exists():
                return Response({"message": "Email sudah terhubung ke akun ASURA."}, status=409)
        if User.objects.filter(nip_nim=nip_nim).exists():
            return Response({"message": "NIP/NIM sudah digunakan."}, status=409)
        faculty = Faculty.objects.filter(pk=faculty_id).first()
        department = Department.objects.filter(pk=department_id, fakultas_id=faculty_id).first()
        if not faculty or not department:
            return Response({"message": "Pilih fakultas dan program studi yang sesuai."}, status=400)

        with transaction.atomic():
            user = User.objects.create(
                id=secrets.token_urlsafe(24),
                nama=name,
                email=email,
                nip_nim=nip_nim,
                password="!",
                role="LECTURER",
                account_origin=User.AccountOrigin.ADMIN_CREATED,
            )
            lecturer = Lecturer.objects.create(
                id=f"L-{secrets.token_urlsafe(20)}",
                user=user,
                fakultas=faculty,
                prodi=department,
                jabatan_struktural=[title] if title else [],
            )
            _record_admin_event(
                request,
                target_type="LECTURER",
                target_id=lecturer.pk,
                action="LECTURER_CREATED",
                metadata={"user_id": user.pk, "faculty_id": faculty.pk, "department_id": department.pk},
            )
        return Response({"id": lecturer.pk, "user_id": user.pk, "name": user.nama, "title": title}, status=201)

    def patch(self, request, lecturer_id):
        unknown_fields = set(request.data) - {"name", "title", "email", "is_active", "reason"}
        if unknown_fields:
            return Response({"message": "Bidang dosen yang diminta tidak dapat diubah."}, status=400)
        name = str(request.data.get("name", "") or "").strip()
        title = str(request.data.get("title", "") or "").strip()
        if ("name" in request.data and (not name or len(name) > 255)) or len(title) > 120:
            return Response(
                {"message": "Nama dosen wajib diisi; jabatan maksimal 120 karakter."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if "is_active" in request.data:
            if not isinstance(request.data.get("is_active"), bool):
                return Response({"message": "Status aktif tidak valid."}, status=400)
            if request.data["is_active"] != self._current_active(lecturer_id):
                reason_error = _reason_error(request)
                if reason_error:
                    return reason_error
        with transaction.atomic():
            lecturer = (
                Lecturer.objects.select_for_update()
                .select_related("user")
                .filter(pk=lecturer_id)
                .first()
            )
            if lecturer is None:
                return Response({"message": "Dosen tidak ditemukan."}, status=status.HTTP_404_NOT_FOUND)

            if "email" in request.data and request.data.get("email") is not None:
                email = str(request.data.get("email") or "").strip().lower()
                if email:
                    try:
                        validate_email(email)
                    except ValidationError:
                        return Response({"message": "Format email tidak valid."}, status=400)
                    if User.objects.filter(email__iexact=email).exclude(pk=lecturer.user_id).exists():
                        return Response({"message": "Email sudah terhubung ke akun ASURA."}, status=409)
                lecturer.user.email = email
                lecturer.user.save(update_fields=["email"])

            if "name" in request.data or "title" in request.data or "email" in request.data:
                before = {
                    "name": lecturer.user.nama,
                    "title": ", ".join(lecturer.jabatan_struktural or []),
                    "email": lecturer.user.email,
                }
                if "name" in request.data:
                    lecturer.user.nama = name
                    lecturer.user.save(update_fields=["nama"])
                if "title" in request.data:
                    lecturer.jabatan_struktural = [title] if title else []
                    lecturer.save(update_fields=["jabatan_struktural"])
                metadata = {
                    "before": before,
                    "after": {
                        "name": lecturer.user.nama,
                        "title": ", ".join(lecturer.jabatan_struktural or []),
                        "email": lecturer.user.email,
                    },
                }
                _record_admin_event(
                    request,
                    target_type="LECTURER",
                    target_id=lecturer.pk,
                    action="LECTURER_UPDATED",
                    metadata=metadata,
                )
            if "is_active" in request.data:
                is_active = request.data.get("is_active")
                if is_active != lecturer.user.is_active:
                    if is_active:
                        lecturer.user.is_active = True
                        lecturer.user.save(update_fields=["is_active"])
                        action = "LECTURER_REACTIVATED"
                        cleared = {}
                    else:
                        cleared = _deactivate_lecturer(lecturer)
                        action = "LECTURER_DEACTIVATED"
                    _record_admin_event(
                        request,
                        target_type="LECTURER",
                        target_id=lecturer.pk,
                        action=action,
                        reason=str(request.data.get("reason") or "").strip(),
                        metadata={"user_id": lecturer.user_id, **cleared},
                    )
        return Response(
            {
                "id": lecturer.pk,
                "user_id": lecturer.user_id,
                "name": lecturer.user.nama,
                "email": lecturer.user.email,
                "title": ", ".join(lecturer.jabatan_struktural or []),
                "is_active": lecturer.user.is_active,
            }
        )

    @staticmethod
    def _current_active(lecturer_id):
        return Lecturer.objects.filter(pk=lecturer_id).values_list("user__is_active", flat=True).first()

    def delete(self, request, lecturer_id):
        reason_error = _reason_error(request)
        if reason_error:
            return reason_error
        with transaction.atomic():
            lecturer = Lecturer.objects.select_for_update().select_related("user").filter(pk=lecturer_id).first()
            if lecturer is None:
                return Response({"message": "Dosen tidak ditemukan."}, status=404)
            if lecturer.user.is_active:
                cleared = _deactivate_lecturer(lecturer)
                _record_admin_event(
                    request,
                    target_type="LECTURER",
                    target_id=lecturer.pk,
                    action="LECTURER_DEACTIVATED",
                    reason=str(request.data.get("reason") or "").strip(),
                    metadata={"user_id": lecturer.user_id, **cleared},
                )
        return Response({"id": lecturer.pk, "is_active": False, "message": "Dosen dinonaktifkan; referensi surat dipertahankan."})


class AdminFacultySignatoryAPIView(AdminAPIView):
    def get(self, request):
        faculties = Faculty.objects.select_related(
            "dekan__user", "wadek_1__user", "wadek_3__user"
        ).order_by("nama_fakultas")
        lecturers = Lecturer.objects.select_related("user", "fakultas").order_by("user__nama")
        departments = Department.objects.select_related("fakultas", "kaprodi__user").order_by(
            "fakultas__nama_fakultas", "nama_prodi"
        )
        lecturer_options = [
            {
                "id": lecturer.pk,
                "name": lecturer.user.nama,
                "faculty_id": lecturer.fakultas_id,
                "program_id": lecturer.prodi_id,
                "account_origin": lecturer.user.account_origin,
                "title": ", ".join(lecturer.jabatan_struktural or []),
                "is_active": lecturer.user.is_active,
            }
            for lecturer in lecturers
        ]
        return Response(
            {
                "faculties": [
                    {
                        "id": faculty.pk,
                        "name": faculty.nama_fakultas,
                        "dean_id": faculty.dekan_id,
                        "dean_name": faculty.dekan.user.nama if faculty.dekan else "",
                        "dean_title": ", ".join(faculty.dekan.jabatan_struktural or []) if faculty.dekan else "",
                        "dean_origin": faculty.dekan.user.account_origin if faculty.dekan else User.AccountOrigin.UNKNOWN,
                        "dean_active": faculty.dekan.user.is_active if faculty.dekan else False,
                        "vice_dean_1_id": faculty.wadek_1_id,
                        "vice_dean_1_name": faculty.wadek_1.user.nama if faculty.wadek_1 else "",
                        "vice_dean_1_origin": faculty.wadek_1.user.account_origin if faculty.wadek_1 else User.AccountOrigin.UNKNOWN,
                        "vice_dean_3_id": faculty.wadek_3_id,
                        "vice_dean_3_name": faculty.wadek_3.user.nama if faculty.wadek_3 else "",
                        "vice_dean_3_origin": faculty.wadek_3.user.account_origin if faculty.wadek_3 else User.AccountOrigin.UNKNOWN,
                    }
                    for faculty in faculties
                ],
                "lecturers": lecturer_options,
                "departments": [
                    {
                        "id": department.pk,
                        "name": department.nama_prodi,
                        "faculty_id": department.fakultas_id,
                        "program_head_id": department.kaprodi_id,
                        "program_head_name": department.kaprodi.user.nama if department.kaprodi else "",
                    }
                    for department in departments
                ],
            }
        )

    def patch(self, request, faculty_id):
        fields = {
            "dean_id": "dekan",
            "vice_dean_1_id": "wadek_1",
            "vice_dean_3_id": "wadek_3",
        }
        if "lecturer_id" in request.data and not any(field in request.data for field in fields):
            fields = {"lecturer_id": "dekan"}
        updates = {
            field: request.data[field]
            for field in fields
            if field in request.data
        }
        if not updates:
            return Response({"message": "Pilih penandatangan yang ingin diperbarui."}, status=400)
        with transaction.atomic():
            faculty = Faculty.objects.select_for_update().filter(pk=faculty_id).first()
            if faculty is None:
                return Response({"message": "Fakultas tidak ditemukan."}, status=status.HTTP_404_NOT_FOUND)
            before = {}
            after = {}
            for field, role in updates.items():
                lecturer_id = role
                field_name = fields[field]
                lecturer = None
                if lecturer_id:
                    lecturer = Lecturer.objects.filter(
                        pk=lecturer_id,
                        fakultas_id=faculty.pk,
                        user__is_active=True,
                    ).first()
                    if lecturer is None:
                        return Response(
                            {"message": "Pilih dosen aktif dari fakultas yang sama."},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                before[field_name] = getattr(faculty, f"{field_name}_id")
                setattr(faculty, field_name, lecturer)
                after[field_name] = lecturer.pk if lecturer else None
            faculty.save(update_fields=list(after))
            _record_admin_event(
                request,
                target_type="FACULTY",
                target_id=faculty.pk,
                action="FACULTY_SIGNATORIES_UPDATED",
                metadata={"before": before, "after": after},
            )
        return Response({"faculty_id": faculty.pk, **after})


class AdminDepartmentSignatoryAPIView(AdminAPIView):
    def patch(self, request, department_id):
        lecturer_id = request.data.get("lecturer_id")
        with transaction.atomic():
            department = Department.objects.select_for_update().filter(pk=department_id).first()
            if department is None:
                return Response({"message": "Program studi tidak ditemukan."}, status=404)
            lecturer = None
            if lecturer_id:
                lecturer = Lecturer.objects.filter(
                    pk=lecturer_id,
                    fakultas_id=department.fakultas_id,
                    prodi_id=department.pk,
                    user__is_active=True,
                ).first()
                if lecturer is None:
                    return Response(
                        {"message": "Pilih dosen aktif dari program studi yang sama."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
            previous_id = department.kaprodi_id
            department.kaprodi = lecturer
            department.save(update_fields=["kaprodi"])
            _record_admin_event(
                request,
                target_type="DEPARTMENT",
                target_id=department.pk,
                action="PROGRAM_HEAD_UPDATED",
                metadata={"before": previous_id, "after": department.kaprodi_id},
            )
        return Response(
            {
                "department_id": department.pk,
                "program_head_id": lecturer.pk if lecturer else None,
                "program_head_name": lecturer.user.nama if lecturer else "",
            }
        )


class AdminSuratListAPIView(AdminAPIView):
    def get(self, request, mode):
        queryset = SuratRequest.objects.select_related(
            "kode_surat", "account_user", "student__user"
        ).order_by("-created_at")
        if mode == "issued":
            queryset = queryset.filter(
                status__in=[SuratStatus.APPROVED, SuratStatus.SENT, SuratStatus.PRINTED],
                nomor_surat_resmi__isnull=False,
            )
        elif mode != "history":
            return Response({"message": "Mode riwayat tidak dikenal."}, status=status.HTTP_404_NOT_FOUND)
        return Response([_request_summary(item) for item in queryset[:200]])


class AdminSuratLifecycleAPIView(AdminAPIView):
    def patch(self, request, surat_id):
        action_name = str(request.data.get("action") or "").strip().upper()
        reason = str(request.data.get("reason") or "").strip()
        if action_name not in {"ARCHIVE", "VOID", "RESTORE"}:
            return Response({"message": "Aksi surat tidak dikenal."}, status=400)
        if not reason or len(reason) > 500:
            return Response({"message": "Alasan wajib diisi dan maksimal 500 karakter."}, status=400)

        with transaction.atomic():
            surat_request = SuratRequest.objects.select_for_update().filter(pk=surat_id).first()
            if surat_request is None:
                return Response({"message": "Permohonan surat tidak ditemukan."}, status=404)
            current_state = surat_request.admin_lifecycle_status
            if action_name == "ARCHIVE":
                if current_state != AdminLifecycleStatus.ACTIVE:
                    return Response({"message": "Hanya surat aktif yang dapat diarsipkan."}, status=409)
                new_state = AdminLifecycleStatus.ARCHIVED
            elif action_name == "RESTORE":
                if current_state != AdminLifecycleStatus.ARCHIVED:
                    return Response({"message": "Hanya arsip yang dapat dipulihkan."}, status=409)
                new_state = AdminLifecycleStatus.ACTIVE
            else:
                issued_statuses = {SuratStatus.APPROVED, SuratStatus.SENT, SuratStatus.PRINTED}
                if surat_request.status not in issued_statuses or not surat_request.nomor_surat_resmi:
                    return Response({"message": "Hanya surat terbit bernomor yang dapat dibatalkan."}, status=409)
                if current_state == AdminLifecycleStatus.VOIDED:
                    return Response({"message": "Surat ini sudah dibatalkan."}, status=409)
                new_state = AdminLifecycleStatus.VOIDED

            surat_request.admin_lifecycle_status = new_state
            surat_request.admin_lifecycle_reason = reason
            surat_request.admin_lifecycle_changed_at = timezone.now()
            surat_request.admin_lifecycle_changed_by = request.user
            surat_request.save(
                update_fields=[
                    "admin_lifecycle_status",
                    "admin_lifecycle_reason",
                    "admin_lifecycle_changed_at",
                    "admin_lifecycle_changed_by",
                ]
            )
            audit_action = f"ADMIN_{action_name}"
            SuratAuditLog.objects.create(
                surat_request=surat_request,
                action_id=f"admin-{request.user.pk}",
                action=f"{action_name}: {reason}",
            )
            _record_admin_event(
                request,
                target_type="SURAT",
                target_id=surat_request.pk,
                action=audit_action,
                reason=reason,
                metadata={"before": current_state, "after": new_state},
            )
        return Response(_request_summary(surat_request))


class AdminEligibilityAttemptListAPIView(AdminAPIView):
    def get(self, request):
        attempts = SuratEligibilityAttempt.objects.select_related("user").order_by("-created_at")[:200]
        return Response(
            [
                {
                    "id": attempt.pk,
                    "user_id": attempt.user_id,
                    "name": attempt.user.nama if attempt.user else "Akun dihapus",
                    "role": attempt.user.role if attempt.user else "DELETED",
                    "account_origin": (
                        attempt.user.account_origin if attempt.user else User.AccountOrigin.UNKNOWN
                    ),
                    "kode_surat": attempt.kode_surat,
                    "reason": attempt.reason,
                    "created_at": attempt.created_at.isoformat(),
                    "status": "ELIGIBILITY_DENIED",
                    "issued": False,
                }
                for attempt in attempts
            ]
        )


class AdminAuditEventListAPIView(AdminAPIView):
    def get(self, request):
        events = AdminAuditEvent.objects.select_related("actor").order_by("-created_at")[:300]
        return Response(
            [
                {
                    "id": event.pk,
                    "actor_name": (
                        event.actor.nama
                        if event.actor
                        else (
                            "Pemilik akun (hapus mandiri)"
                            if event.action == "ACCOUNT_SELF_DELETED"
                            else "Akun admin tidak tersedia"
                        )
                    ),
                    "target_type": event.target_type,
                    "target_id": event.target_id,
                    "action": event.action,
                    "reason": event.reason,
                    "metadata": event.metadata,
                    "created_at": event.created_at.isoformat(),
                }
                for event in events
            ]
        )
