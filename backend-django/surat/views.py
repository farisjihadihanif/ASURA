from .services.conversational_ai import upgrade_static_assistant_reply
import base64
import logging
import os
import threading
from typing import Any, Dict, Optional

from django.conf import settings
from django.db import close_old_connections
from django.db.models import Q
from rest_framework import permissions, status
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
from rest_framework.generics import ListAPIView, RetrieveAPIView
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.authentication import CustomJWTAuthentication
from accounts.models import Lecturer, Student
from accounts.student_status import (
    StudentStatus,
    StudentStatusProviderUnavailable,
    build_local_student_status,
    can_access_campus_documents,
    ensure_student_profile,
    resolve_student_status,
)

from .agents.backend_bridge import persist_attachments_for_request
from .agents.letter_agent import (
    SuratAgentError,
    SuratAgentRateLimitError,
    SuratAgentTimeoutError,
    SuratDraftingAgent,
)
from .models import (
    AgentFeedbackMemory,
    ApprovalStatus,
    SuratApproval,
    SuratAuditLog,
    SuratEligibilityAttempt,
    SuratRequest,
    SuratStatus,
    SuratType,
    TteSignature,
    ChatThread,
    ChatMessage,
    Notification,
)
from .serializers import (
    AgentFeedbackMemorySerializer,
    SuratApprovalActionSerializer,
    SuratRequestCreateSerializer,
    SuratRequestDetailSerializer,
    SuratRequestListSerializer,
    SuratTypeSerializer,
    ReDraftSuratRequestSerializer,
)
from .services.workflow_service import process_approval_action, _execute_final_issuance_worker
from .services.manual_handlers import create_approval_workflow_for_request, resolve_official_approver
from .services.session_manager import AutoSuratSessionManager
from .services.notifications import notify_user
from .services.eligibility import check_eligibility

logger = logging.getLogger(__name__)


class StudentStatusUnavailable(APIException):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = "Validasi status mahasiswa sedang tidak tersedia."
    default_code = "student_status_unavailable"


def _authoritative_student_for_user(user) -> tuple[Student, StudentStatus]:
    if not can_access_campus_documents(user):
        raise PermissionDenied(
            "Pengajuan surat kampus hanya tersedia untuk akun mahasiswa UIN yang telah terverifikasi."
        )

    student = (
        Student.objects.select_related("user", "prodi", "fakultas").filter(user=user).first()
        or ensure_student_profile(user)
    )
    if student is None:
        raise StudentStatusUnavailable(
            "Profil akademik mahasiswa belum ditemukan. Hubungi administrator atau lengkapi NIM pada akun."
        )

    provider_path = str(getattr(settings, "STUDENT_STATUS_PROVIDER", "") or "").strip()
    if provider_path:
        try:
            student_status = resolve_student_status(
                google_sub=user.google_sub or "",
                email=user.email or "",
            )
        except StudentStatusProviderUnavailable as exc:
            raise StudentStatusUnavailable(
                "Validasi akademik belum tersedia; pengajuan surat kampus ditolak."
            ) from exc
        except Exception as exc:
            logger.exception("Authoritative student-status lookup failed.")
            raise StudentStatusUnavailable(
                "Validasi akademik gagal; pengajuan surat kampus ditolak."
            ) from exc

        if not student_status or not student_status.verified:
            raise PermissionDenied("Status mahasiswa tidak dapat diverifikasi oleh sumber data akademik.")
        if student_status.nim != student.nim:
            raise PermissionDenied("Identitas mahasiswa dari sumber akademik tidak cocok dengan profil akun.")
        if (
            student_status.prodi != student.prodi.nama_prodi
            or student_status.fakultas != student.fakultas.nama_fakultas
        ):
            raise PermissionDenied("Program studi atau fakultas belum cocok dengan data akademik terverifikasi.")
        return student, student_status

    return student, build_local_student_status(student)


def _sync_student_status_snapshot(student: Student, student_status: StudentStatus) -> None:
    fields = (
        "semester_aktif",
        "total_sks",
        "total_sks_lulus",
        "tahun_akademik",
        "tahun_masuk",
        "status_akademik",
        "status_pembayaran_ukt",
        "ipk_kumulatif",
        "catatan_pelanggaran_etik",
        "status_disiplin_kampus",
        "status_beasiswa_aktif",
        "nama_beasiswa_aktif",
    )
    for field in fields:
        setattr(student, field, getattr(student_status, field))
    student.save(update_fields=fields)


def _record_eligibility_attempt(user, kode_surat: str, reason: str) -> None:
    safe_reason = " ".join(str(reason).split())[:500]
    SuratEligibilityAttempt.objects.create(
        user=user,
        kode_surat=str(kode_surat)[:50],
        reason=safe_reason or "Persyaratan eligibility tidak terpenuhi.",
    )


def _mark_surat_request_failed(surat_request_id: int, error_code: str, error_reason: str) -> None:
    try:
        surat_req = SuratRequest.objects.filter(pk=surat_request_id).first()
        if surat_req is not None:
            existing_notes = list(surat_req.revision_notes) if isinstance(surat_req.revision_notes, list) else []
            existing_notes.append(error_reason)
            surat_req.status = SuratStatus.FAILED
            surat_req.revision_notes = existing_notes
            surat_req.save(update_fields=["status", "revision_notes"])
            SuratAuditLog.objects.create(
                surat_request=surat_req,
                action_id=error_code[:100],
                action=f"AI_DRAFT_FAILED: {error_reason}"[:255],
            )
    except Exception as db_exc:
        logger.error("Gagal memperbarui status FAILED untuk SuratRequest id=%s: %s", surat_request_id, db_exc)


def _handle_incomplete_draft_in_worker(
    surat_req: SuratRequest,
    draft_output: Any,
    readiness: Dict[str, Any],
    *,
    is_redraft: bool = False,
) -> None:
    surat_req.payload_data = readiness["structured_payload"]
    surat_req.ai_original_draft = getattr(draft_output, "ai_original_draft", "") or surat_req.ai_original_draft or ""
    surat_req.self_critique_score = readiness["critique_score"]
    surat_req.revision_notes = readiness["revision_notes"]
    surat_req.status = SuratStatus.REVISION_REQUIRED
    surat_req.save(
        update_fields=[
            "payload_data",
            "ai_original_draft",
            "self_critique_score",
            "revision_notes",
            "status",
        ]
    )
    SuratAuditLog.objects.create(
        surat_request=surat_req,
        action_id="AI_02" if is_redraft else "AI_REV_REQ",
        action="AI_REDRAFT_STILL_INCOMPLETE" if is_redraft else "AI_DRAFTING_LOW_QUALITY_SCORE",
    )
    if not getattr(settings, "REQUIRE_MANUAL_APPROVAL", False):
        notes_text = "; ".join(
            str(n).strip() for n in (surat_req.revision_notes or []) if str(n).strip()
        ) or "Mohon lengkapi detail permohonan surat."
        notify_user(
            surat_req.requester_user,
            "REVISION_REQUIRED",
            f"Perlu Perbaikan Data: {surat_req.kode_surat.nama_surat}",
            notes_text,
            surat_req,
        )
        if surat_req.chat_thread:
            ChatMessage.objects.create(
                thread=surat_req.chat_thread,
                sender="assistant",
                message=(
                    f"Draf **{surat_req.kode_surat.nama_surat}** belum dapat diterbitkan otomatis karena data masih perlu dilengkapi:\n\n"
                    f"- {notes_text}\n\n"
                    f"Balas chat ini dengan informasi yang dibutuhkan, lalu ketik **\"terbitkan ulang\"**."
                ),
                slots_snapshot={"event": "REVISION_REQUIRED", "surat_request_id": surat_req.id},
            )
            surat_req.chat_thread.save(update_fields=["updated_at"])


def _finalize_ready_draft_in_worker(
    surat_req: SuratRequest,
    draft_output: Any,
    readiness: Dict[str, Any],
    *,
    is_redraft: bool = False,
) -> None:
    kode = str(surat_req.kode_surat.kode_surat or "").upper()
    surat_req.payload_data = readiness["structured_payload"]
    surat_req.ai_original_draft = getattr(draft_output, "ai_original_draft", "") or surat_req.ai_original_draft or ""
    surat_req.self_critique_score = readiness["critique_score"]
    surat_req.revision_notes = readiness["revision_notes"]

    if kode.startswith("CUSTOM"):
        surat_req.final_approved_content = surat_req.final_approved_content or surat_req.ai_original_draft or ""
        surat_req.status = SuratStatus.APPROVED
        surat_req.save(
            update_fields=[
                "payload_data",
                "ai_original_draft",
                "final_approved_content",
                "self_critique_score",
                "revision_notes",
                "status",
            ]
        )
        SuratApproval.objects.filter(surat_request=surat_req).delete()
        SuratAuditLog.objects.create(
            surat_request=surat_req,
            action_id="AI_02",
            action="CUSTOM_LETTER_READY_NO_APPROVAL",
        )
        return

    require_manual = getattr(settings, "REQUIRE_MANUAL_APPROVAL", False)
    if require_manual:
        surat_req.status = SuratStatus.PENDING_APPROVAL
        surat_req.save(
            update_fields=[
                "payload_data",
                "ai_original_draft",
                "self_critique_score",
                "revision_notes",
                "status",
            ]
        )
        if is_redraft:
            SuratApproval.objects.filter(surat_request=surat_req).delete()
        create_approval_workflow_for_request(surat_req, surat_req.requester_profile)
        if is_redraft:
            from .agents import ensure_approval_queue_for_request
            ensure_approval_queue_for_request(surat_req)
        req_nama = getattr(surat_req.requester_user, "nama", "")
        req_id = surat_req.requester_identifier
        for app_step in SuratApproval.objects.filter(
            surat_request=surat_req, status=ApprovalStatus.PENDING
        ).select_related("approver__user"):
            notify_user(
                app_step.approver.user,
                "APPROVAL_REQUIRED",
                f"{'Revisi Diajukan Ulang' if is_redraft else 'Permohonan Baru'}: {surat_req.kode_surat.nama_surat}",
                (
                    f"Pemohon {req_nama} ({req_id}) mengajukan ulang surat setelah revisi."
                    if is_redraft
                    else f"Pemohon {req_nama} ({req_id}) mengajukan {surat_req.kode_surat.nama_surat}."
                ),
                surat_req,
            )
        SuratAuditLog.objects.create(
            surat_request=surat_req,
            action_id="AI_02",
            action="AI_REDRAFT_SUCCESS_PENDING_APPROVAL" if is_redraft else "AI_DRAFT_COMPLETED_PENDING_APPROVAL",
        )
        return

    # Mode V2 Direct Auto-Issuance: langsung terbitkan surat resmi tanpa antrean approval dosen
    SuratApproval.objects.filter(surat_request=surat_req).delete()
    surat_req.final_approved_content = surat_req.ai_original_draft or surat_req.final_approved_content or ""
    surat_req.save(
        update_fields=[
            "payload_data",
            "ai_original_draft",
            "final_approved_content",
            "self_critique_score",
            "revision_notes",
        ]
    )
    signer_obj = resolve_official_approver(surat_req.requester_profile, surat_req.kode_surat.kode_surat)
    _execute_final_issuance_worker(
        surat_request_id=surat_req.id,
        signer_lecturer_id=getattr(signer_obj, "pk", None),
        final_status=SuratStatus.APPROVED,
    )
    surat_req.refresh_from_db(fields=["status"])
    if surat_req.status != SuratStatus.FAILED:
        SuratAuditLog.objects.create(
            surat_request=surat_req,
            action_id="AI_02",
            action="AI_REDRAFT_AUTO_ISSUED" if is_redraft else "AI_DRAFT_AUTO_ISSUED",
        )


# Antrean penyusunan surat: jumlah pekerja dibatasi agar lonjakan permintaan tidak membuka puluhan thread
# sekaligus (memori Render free tier kecil dan kuota LLM terbatas). Permintaan lebih dari kapasitas menunggu
# dengan status SUBMITTED dan diproses berurutan.
from concurrent.futures import ThreadPoolExecutor as _ThreadPoolExecutor

_DRAFTING_MAX_WORKERS = max(1, int(os.environ.get("DRAFTING_MAX_WORKERS", "3") or 3))
_DRAFTING_EXECUTOR = _ThreadPoolExecutor(max_workers=_DRAFTING_MAX_WORKERS, thread_name_prefix="asura-draft")


def _enqueue_drafting(target, **kwargs):
    def _run():
        try:
            target(**kwargs)
        except Exception:  # pragma: no cover - worker sudah menangani error sendiri
            logger.exception("Worker penyusunan surat berhenti tak terduga")

    return _DRAFTING_EXECUTOR.submit(_run)


_ACTIVE_DRAFTING_REQUEST_IDS: set[int] = set()
_ACTIVE_DRAFTING_LOCK = threading.Lock()


def _fallback_issue_from_payload(surat_request_id: int, reason: str = "") -> bool:
    """Terbitkan surat memakai template resmi/pribadi jika LLM timeout/gagal atau worker terhenti di status SUBMITTED."""
    from .services.pdf_generator_safe import _build_safe_official_fallback_body, clean_fakultas_name
    from .services.custom_letter_ai import generate_custom_letter_body

    surat_req = (
        SuratRequest.objects.select_related(
            "student",
            "student__user",
            "student__prodi",
            "student__fakultas",
            "requester_lecturer",
            "requester_lecturer__user",
            "requester_lecturer__prodi",
            "requester_lecturer__fakultas",
            "account_user",
            "kode_surat",
            "chat_thread",
        )
        .filter(pk=surat_request_id)
        .first()
    )
    if surat_req is None or surat_req.status != SuratStatus.SUBMITTED:
        return False

    kode = str(getattr(surat_req.kode_surat, "kode_surat", "") or "").upper()
    nama_surat = str(getattr(surat_req.kode_surat, "nama_surat", "Surat Resmi") or "Surat Resmi")
    payload = dict(surat_req.payload_data) if isinstance(surat_req.payload_data, dict) else {}

    if kode.startswith("CUSTOM"):
        req_owner = surat_req.requester_profile or surat_req.account_user
        body_text = generate_custom_letter_body(
            req_owner,
            payload_data=payload,
            user_prompt_context=surat_req.user_prompt_context or nama_surat,
            kode_surat=kode,
        )
        surat_req.ai_original_draft = body_text
        surat_req.final_approved_content = body_text
        surat_req.self_critique_score = 8
        surat_req.revision_notes = []
        surat_req.status = SuratStatus.APPROVED
        surat_req.save(
            update_fields=[
                "ai_original_draft",
                "final_approved_content",
                "self_critique_score",
                "revision_notes",
                "status",
            ]
        )
        SuratApproval.objects.filter(surat_request=surat_req).delete()
        SuratAuditLog.objects.create(
            surat_request=surat_req,
            action_id="AI_FB_CUSTOM",
            action=f"CUSTOM_FALLBACK_ISSUED: {reason}"[:255],
        )
        return True

    if getattr(settings, "REQUIRE_MANUAL_APPROVAL", False):
        return False

    fak_obj = surat_req.requester_fakultas
    prodi_obj = surat_req.requester_prodi
    fakultas_clean = clean_fakultas_name(getattr(fak_obj, "nama_fakultas", "") or "Sains dan Teknologi")
    prodi_nama = getattr(prodi_obj, "nama_prodi", "") or "-"
    body_text = _build_safe_official_fallback_body(
        kode_surat=kode,
        nama_surat=nama_surat,
        fakultas_clean=fakultas_clean,
        prodi_mhs=prodi_nama,
        payload=payload,
    )
    surat_req.ai_original_draft = body_text
    surat_req.final_approved_content = body_text
    surat_req.self_critique_score = 8
    surat_req.revision_notes = []
    surat_req.save(
        update_fields=[
            "ai_original_draft",
            "final_approved_content",
            "self_critique_score",
            "revision_notes",
        ]
    )
    SuratApproval.objects.filter(surat_request=surat_req).delete()
    signer_obj = resolve_official_approver(surat_req.requester_profile, kode)
    _execute_final_issuance_worker(
        surat_request_id=surat_req.id,
        signer_lecturer_id=getattr(signer_obj, "pk", None),
        final_status=SuratStatus.APPROVED,
    )
    surat_req.refresh_from_db(fields=["status"])
    if surat_req.status != SuratStatus.FAILED:
        SuratAuditLog.objects.create(
            surat_request=surat_req,
            action_id="AI_FB_OFFICIAL",
            action=f"OFFICIAL_FALLBACK_ISSUED: {reason}"[:255],
        )
        return True
    return False


def _recover_stuck_submitted_request(surat_req: Optional[SuratRequest]) -> Optional[SuratRequest]:
    """Pulihkan otomatis surat yang tertahan terlalu lama di status SUBMITTED (mis. worker terhenti / restart server)."""
    if surat_req is None or surat_req.status != SuratStatus.SUBMITTED:
        return surat_req
    created = getattr(surat_req, "created_at", None)
    if not created:
        return surat_req
    age_seconds = (timezone.now() - created).total_seconds()
    with _ACTIVE_DRAFTING_LOCK:
        is_running = surat_req.id in _ACTIVE_DRAFTING_REQUEST_IDS
    threshold = 65.0 if is_running else 28.0
    if age_seconds < threshold:
        return surat_req
    with _ACTIVE_DRAFTING_LOCK:
        if surat_req.id in _ACTIVE_DRAFTING_REQUEST_IDS and age_seconds < 65.0:
            return surat_req
        _ACTIVE_DRAFTING_REQUEST_IDS.add(surat_req.id)
    try:
        if _fallback_issue_from_payload(
            surat_req.id,
            reason=f"Auto-recovery SUBMITTED setelah {int(age_seconds)} detik",
        ):
            surat_req.refresh_from_db()
    except Exception as rec_exc:
        logger.warning("Gagal auto-recovery SuratRequest id=%s: %s", surat_req.id, rec_exc)
    finally:
        with _ACTIVE_DRAFTING_LOCK:
            _ACTIVE_DRAFTING_REQUEST_IDS.discard(surat_req.id)
    return surat_req


def _execute_drafting_agent_worker(
    surat_request_id: int,
    user_prompt_context: str,
    kode_surat: str,
    student_metadata: Optional[Dict[str, Any]] = None,
    agent: Optional[SuratDraftingAgent] = None,
    dynamic_fields_dict: Optional[Dict[str, Any]] = None,
) -> None:
    close_old_connections()
    with _ACTIVE_DRAFTING_LOCK:
        _ACTIVE_DRAFTING_REQUEST_IDS.add(surat_request_id)
    try:
        surat_req_init = SuratRequest.objects.filter(pk=surat_request_id).first()
        initial_payload = (
            dict(surat_req_init.payload_data)
            if surat_req_init is not None and isinstance(surat_req_init.payload_data, dict) and surat_req_init.payload_data
            else None
        )

        active_agent = agent if agent is not None else SuratDraftingAgent()
        draft_output = active_agent.draft_letter(
            user_prompt_context=user_prompt_context,
            kode_surat=kode_surat,
            student_metadata=student_metadata,
            previous_payload=initial_payload,
            dynamic_fields_dict=dynamic_fields_dict,
        )

        from .agents import evaluate_draft_readiness

        readiness = evaluate_draft_readiness(
            draft_output=draft_output,
            kode_surat=kode_surat,
            dynamic_fields_dict=dynamic_fields_dict,
            agent=active_agent,
        )
        if not readiness["structured_payload"] and initial_payload:
            readiness["structured_payload"] = dict(initial_payload)

        surat_req = SuratRequest.objects.select_related(
            "student",
            "student__user",
            "student__prodi",
            "student__fakultas",
            "requester_lecturer",
            "requester_lecturer__user",
            "requester_lecturer__prodi",
            "requester_lecturer__fakultas",
            "kode_surat",
            "chat_thread",
        ).get(pk=surat_request_id)

        has_missing_info = getattr(getattr(draft_output, "evaluation", None), "has_missing_info", False)
        is_ready = readiness["is_ready_for_approval"] and not has_missing_info

        if not is_ready:
            _handle_incomplete_draft_in_worker(surat_req, draft_output, readiness, is_redraft=False)
            return

        _finalize_ready_draft_in_worker(surat_req, draft_output, readiness, is_redraft=False)
    except (SuratAgentTimeoutError, SuratAgentRateLimitError) as exc:
        logger.warning("LLM timeout/rate-limit pada surat id=%s, mencoba fallback template: %s", surat_request_id, exc)
        if not _fallback_issue_from_payload(surat_request_id, f"{type(exc).__name__}: {exc}"):
            _mark_surat_request_failed(surat_request_id, "AI_ERR_LIMIT", f"{type(exc).__name__}: {exc}")
    except SuratAgentError as exc:
        logger.warning("SuratAgentError pada surat id=%s, mencoba fallback template: %s", surat_request_id, exc)
        if not _fallback_issue_from_payload(surat_request_id, f"{type(exc).__name__}: {exc}"):
            _mark_surat_request_failed(surat_request_id, "AI_ERR_AGENT", f"{type(exc).__name__}: {exc}")
    except Exception as exc:
        logger.exception("Kesalahan tak terduga saat menyusun draf surat id=%s: %s", surat_request_id, exc)
        if not _fallback_issue_from_payload(surat_request_id, f"{type(exc).__name__}: {exc}"):
            _mark_surat_request_failed(surat_request_id, "AI_ERR_UNEXPECTED", f"{type(exc).__name__}: {exc}")
    finally:
        with _ACTIVE_DRAFTING_LOCK:
            _ACTIVE_DRAFTING_REQUEST_IDS.discard(surat_request_id)
        close_old_connections()


def _execute_redraft_agent_worker(
    surat_request_id: int,
    user_prompt_context: str,
    kode_surat: str,
    previous_draft: str,
    previous_payload: dict,
    previous_score: int,
    revision_notes: list,
    student_metadata: dict,
    agent: Optional[SuratDraftingAgent] = None,
) -> None:
    close_old_connections()
    try:
        surat_req = SuratRequest.objects.select_related(
            "student",
            "student__user",
            "student__prodi",
            "student__fakultas",
            "requester_lecturer",
            "requester_lecturer__user",
            "requester_lecturer__prodi",
            "requester_lecturer__fakultas",
            "kode_surat",
            "chat_thread",
        ).get(pk=surat_request_id)
        active_agent = agent if agent is not None else SuratDraftingAgent()
        draft_output = active_agent.draft_letter_with_reflection(
            user_prompt_context=user_prompt_context,
            kode_surat=kode_surat,
            previous_draft=previous_draft,
            previous_payload=previous_payload,
            previous_score=previous_score,
            revision_notes=revision_notes,
            student_metadata=student_metadata,
        )

        from .agents import evaluate_draft_readiness

        readiness = evaluate_draft_readiness(
            draft_output=draft_output,
            kode_surat=kode_surat,
            agent=active_agent,
        )

        has_missing_info = getattr(getattr(draft_output, "evaluation", None), "has_missing_info", False)
        is_ready = readiness["is_ready_for_approval"] and not has_missing_info

        if not is_ready:
            _handle_incomplete_draft_in_worker(surat_req, draft_output, readiness, is_redraft=True)
            return

        _finalize_ready_draft_in_worker(surat_req, draft_output, readiness, is_redraft=True)
    except Exception as exc:
        _mark_surat_request_failed(surat_request_id, "AI_REDRAFT_ERR", f"{type(exc).__name__}: {exc}")
    finally:
        close_old_connections()


class ChatThreadCreateAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    authentication_classes = [CustomJWTAuthentication]

    def post(self, request):
        title = request.data.get("title", "Permohonan Surat Baru")
        document_type = request.data.get("document_type", None)

        thread = ChatThread.objects.create(
            user=request.user,
            title=title,
            document_type=document_type,
            status=ChatThread.ThreadStatus.ACTIVE,
        )

        AutoSuratSessionManager.save_session(
            thread_id=str(thread.id),
            state="COLLECTING_SLOTS",
            intent=document_type,
            slots={},
            missing_slots=[],
        )

        return Response(
            {
                "status": "success",
                "message": "Sesi chat (thread) berhasil diinisialisasi.",
                "initial_message": "Halo, saya adalah ASURA. Silakan deskripsikan jenis surat yang ingin Anda buat beserta detail keperluannya.",
                "thread_id": str(thread.id),
                "title": thread.title,
                "document_type": thread.document_type,
                "created_at": thread.created_at,
            },
            status=status.HTTP_201_CREATED,
        )


class ChatThreadListAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    authentication_classes = [CustomJWTAuthentication]

    def get(self, request):
        threads = ChatThread.objects.filter(user=request.user).order_by("-updated_at")[:50]
        return Response(
            [
                {
                    "thread_id": str(thread.id),
                    "title": thread.title,
                    "document_type": thread.document_type,
                    "status": thread.status,
                    "updated_at": thread.updated_at,
                    "created_at": thread.created_at,
                }
                for thread in threads
            ],
            status=status.HTTP_200_OK,
        )


class NotificationListAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    authentication_classes = [CustomJWTAuthentication]

    def get(self, request):
        queryset = Notification.objects.filter(user=request.user)
        if hasattr(request.user, 'lecturer_profile'):
            queryset = queryset.filter(
                Q(surat_request__requester_lecturer=request.user.lecturer_profile)
                | ~Q(surat_request__kode_surat__kode_surat__startswith='CUSTOM')
            )
        if request.query_params.get('unread') == '1':
            queryset = queryset.filter(is_read=False)
        return Response(
            [
                {
                    'id': item.id,
                    'type': item.type,
                    'title': item.title,
                    'body': item.body,
                    'surat_request_id': item.surat_request_id,
                    'is_read': item.is_read,
                    'created_at': item.created_at,
                }
                for item in queryset[:50]
            ]
        )


class NotificationUnreadCountAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    authentication_classes = [CustomJWTAuthentication]

    def get(self, request):
        qs = Notification.objects.filter(user=request.user, is_read=False)
        if hasattr(request.user, 'lecturer_profile'):
            qs = qs.filter(
                Q(surat_request__requester_lecturer=request.user.lecturer_profile)
                | ~Q(surat_request__kode_surat__kode_surat__startswith='CUSTOM')
            )
        return Response({'count': qs.count()})


class NotificationReadAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    authentication_classes = [CustomJWTAuthentication]

    def post(self, request, notification_id):
        updated = Notification.objects.filter(id=notification_id, user=request.user).update(is_read=True)
        if not updated:
            return Response({'message': 'Notifikasi tidak ditemukan.'}, status=status.HTTP_404_NOT_FOUND)
        return Response({'status': 'success'})


class NotificationReadAllAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    authentication_classes = [CustomJWTAuthentication]

    def post(self, request):
        Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
        return Response({'status': 'success'})


MAX_CHAT_MESSAGE_CHARS = 4000
MAX_CHAT_ATTACHMENTS = 5
MAX_CHAT_ATTACHMENT_BYTES = 10 * 1024 * 1024
_ALLOWED_ATTACHMENT_TYPES = {
    "application/pdf": (".pdf",),
    "image/png": (".png",),
    "image/jpeg": (".jpg", ".jpeg"),
    "image/webp": (".webp",),
    "image/heic": (".heic",),
    "image/heif": (".heif", ".heic"),
    "image/gif": (".gif",),
}


def _validate_chat_attachments(files) -> Optional[str]:
    """Batasi jumlah, ukuran, dan jenis lampiran chat. Mengembalikan pesan error atau None bila valid."""
    if len(files) > MAX_CHAT_ATTACHMENTS:
        return f"Maksimal {MAX_CHAT_ATTACHMENTS} lampiran per pesan."
    for f in files:
        name = str(getattr(f, "name", "") or "").lower()
        ctype = str(getattr(f, "content_type", "") or "").lower().split(";")[0].strip()
        if getattr(f, "size", 0) > MAX_CHAT_ATTACHMENT_BYTES:
            return f"Ukuran lampiran maksimal {MAX_CHAT_ATTACHMENT_BYTES // (1024 * 1024)} MB per berkas."
        exts = _ALLOWED_ATTACHMENT_TYPES.get(ctype)
        if exts is None or not name.endswith(exts):
            return "Lampiran harus berupa PDF atau gambar (PNG, JPG, WEBP)."
    return None


class ChatSessionMessageAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    authentication_classes = [CustomJWTAuthentication]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def post(self, request, thread_id):
        thread = ChatThread.objects.filter(id=thread_id, user=request.user).first()
        if not thread:
            return Response(
                {"status": "error", "message": "Sesi chat atau thread tidak ditemukan."},
                status=status.HTTP_404_NOT_FOUND,
            )

        user_msg = str(request.data.get("message", "") or "").strip()
        attachment_files = request.FILES.getlist('attachments')
        if len(user_msg) > MAX_CHAT_MESSAGE_CHARS:
            return Response(
                {"status": "error", "message": f"Pesan terlalu panjang (maksimal {MAX_CHAT_MESSAGE_CHARS} karakter)."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        attachment_error = _validate_chat_attachments(attachment_files)
        if attachment_error:
            return Response(
                {"status": "error", "message": attachment_error},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not user_msg and not attachment_files:
            # === ASURA_CONVERSATIONAL_UPGRADE ===
            try:
                _last_ai = thread.messages.filter(sender='assistant').order_by('-created_at').first()
                _stu_obj = getattr(request.user, 'student_profile', None) or getattr(thread, 'student', None)
                _raw_msg = str(request.data.get('message') or request.data.get('text') or '')
                if _last_ai:
                    _upgraded = upgrade_static_assistant_reply(_last_ai.message, _raw_msg, thread=thread, student=_stu_obj)
                    if _upgraded and _upgraded != _last_ai.message:
                        _last_ai.message = _upgraded
                        _last_ai.save(update_fields=['message'])
            except Exception:
                pass
            return Response(
                {"status": "error", "message": "Pesan atau berkas lampiran tidak boleh kosong."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        multimodal_parts = []
        if attachment_files:
            try:
                multimodal_parts = persist_attachments_for_request(None, attachment_files)
            except Exception as exc:
                logger.warning("Gagal mengekstrak berkas lampiran multimodal: %s", exc)

        if not user_msg and attachment_files:
            file_names = ", ".join(getattr(f, "name", "berkas") for f in attachment_files)
            user_msg = f"Berikut dokumen lampiran pendukung yang saya unggah: {file_names}"

        if multimodal_parts or attachment_files:
            try:
                from django.core.cache import cache
                from .services.llm_client import describe_attachments_as_text

                notes = describe_attachments_as_text(multimodal_parts or attachment_files)
                if notes:
                    key = f"asura_attach_notes:{thread.id}"
                    prev = cache.get(key) or ""
                    cache.set(key, (prev + "\n\n" + notes).strip()[-8000:], 60 * 60)
            except Exception as exc:
                logger.warning("Gagal menyimpan catatan lampiran: %s", exc)

        reply_message = AutoSuratSessionManager.handle_incoming_message(
            thread_id=str(thread.id),
            user_message=user_msg,
            user_obj=request.user,
            attachments=multimodal_parts or attachment_files,
        )

        session_data = AutoSuratSessionManager.get_session(str(thread.id))
        if session_data.get("state") in ["CANCELLED", "EXPIRED"]:
            return Response(
                {
                    "status": "success",
                    "state": session_data["state"],
                    "reply": reply_message,
                },
                status=status.HTTP_200_OK,
            )

        intent = session_data.get("intent")
        if (
            intent
            and not str(intent).upper().startswith("CUSTOM")
            and not can_access_campus_documents(request.user)
        ):
            surat_label = intent
            try:
                surat_label = SuratType.objects.get(kode_surat=intent).nama_surat
            except SuratType.DoesNotExist:
                pass
            campus_denial_reply = (
                f"Permohonan **{surat_label}** hanya dapat diajukan melalui akun mahasiswa UIN "
                f"yang telah terverifikasi (`@student.uin-suka.ac.id`).\n\n"
                f"Dengan akun saat ini, kamu tetap dapat membuat **Surat Umum (ASURA Created)** "
                f"(seperti surat izin pribadi, surat pernyataan, atau surat permohonan umum). "
                f"Silakan jelaskan surat pribadi/umum yang ingin kamu buat."
            )
            last_ai_msg = thread.messages.filter(sender="assistant").order_by("-created_at").first()
            if last_ai_msg is not None:
                last_ai_msg.message = campus_denial_reply
                last_ai_msg.slots_snapshot = {"event": "CAMPUS_ACCESS_DENIED", "kode_surat": intent}
                last_ai_msg.save(update_fields=["message", "slots_snapshot"])
            else:
                ChatMessage.objects.create(
                    thread=thread,
                    sender="assistant",
                    message=campus_denial_reply,
                    slots_snapshot={"event": "CAMPUS_ACCESS_DENIED", "kode_surat": intent},
                )
            AutoSuratSessionManager.reset_active_session(str(thread.id))
            thread.document_type = None
            if (thread.title or "").startswith("Permohonan "):
                thread.title = "Permohonan Surat Baru"
            thread.save(update_fields=["document_type", "title", "updated_at"])
            return Response(
                {
                    "status": "campus_access_denied",
                    "campus_access_denied": True,
                    "state": "ACTIVE",
                    "is_ready_to_draft": False,
                    "action_required": None,
                    "action_options": [],
                    "intent": None,
                    "detected_intent": intent,
                    "kode_surat": None,
                    "collected_slots": {},
                    "missing_fields": [],
                    "required_fields": [],
                    "reply": campus_denial_reply,
                    "message": "Surat kampus hanya dapat diajukan melalui akun mahasiswa UIN yang telah terverifikasi.",
                },
                status=status.HTTP_200_OK,
            )
        if (
            intent
            and not str(intent).upper().startswith("CUSTOM")
            and getattr(request.user, "role", "") == "STUDENT"
        ):
            student_obj = (
                Student.objects.select_related("user", "prodi", "fakultas").filter(user=request.user).first()
                or ensure_student_profile(request.user)
            )
            if student_obj is not None:
                local_status = build_local_student_status(student_obj)
                denial_reason = check_eligibility(local_status, intent)
                if denial_reason:
                    _record_eligibility_attempt(request.user, intent, denial_reason)
                    surat_label = intent
                    try:
                        surat_label = SuratType.objects.get(kode_surat=intent).nama_surat
                    except SuratType.DoesNotExist:
                        pass
                    beasiswa_txt = (
                        f"Aktif ({local_status.nama_beasiswa_aktif or 'Penerima Beasiswa'})"
                        if local_status.status_beasiswa_aktif
                        else "Tidak sedang menerima beasiswa"
                    )
                    denial_reply = (
                        f"Permohonan **{surat_label}** tidak dapat diproses karena persyaratan akademik belum terpenuhi.\n\n"
                        f"- **Alasan Penolakan:** {denial_reason}\n"
                        f"- **Data Akademik Anda Saat Ini:** Semester {local_status.semester_aktif} · "
                        f"SKS Lulus {local_status.total_sks_lulus} SKS · IPK {local_status.ipk_kumulatif} · "
                        f"Status {local_status.status_akademik} · UKT {local_status.status_pembayaran_ukt} · "
                        f"Beasiswa: {beasiswa_txt}."
                    )
                    last_ai_msg = thread.messages.filter(sender="assistant").order_by("-created_at").first()
                    if last_ai_msg is not None:
                        last_ai_msg.message = denial_reply
                        last_ai_msg.slots_snapshot = {"event": "ELIGIBILITY_DENIED", "kode_surat": intent}
                        last_ai_msg.save(update_fields=["message", "slots_snapshot"])
                    else:
                        ChatMessage.objects.create(
                            thread=thread,
                            sender="assistant",
                            message=denial_reply,
                            slots_snapshot={"event": "ELIGIBILITY_DENIED", "kode_surat": intent},
                        )
                    AutoSuratSessionManager.reset_active_session(str(thread.id))
                    thread.document_type = None
                    thread.save(update_fields=["document_type", "updated_at"])
                    return Response(
                        {
                            "status": "eligibility_denied",
                            "state": "ELIGIBILITY_DENIED",
                            "is_ready_to_draft": False,
                            "action_required": None,
                            "action_options": [],
                            "intent": None,
                            "detected_intent": intent,
                            "kode_surat": None,
                            "collected_slots": {},
                            "missing_fields": [],
                            "required_fields": [],
                            "reply": denial_reply,
                        },
                        status=status.HTTP_200_OK,
                    )

        slots = session_data.get("slots", {})
        waiting_confirmation = session_data.get("is_waiting_for_switch_confirmation", False)

        from .services.chat_workflow import get_effective_required_fields

        required_fields = []
        if intent:
            try:
                surat_type_obj = SuratType.objects.get(kode_surat=intent)
                required_fields = get_effective_required_fields(surat_type_obj)
            except SuratType.DoesNotExist:
                pass

        main_slots_complete = bool(intent and required_fields) and all(
            item.get("field") in slots and bool(slots[item.get("field")])
            for item in required_fields
        )
        surat_is_complete = not waiting_confirmation and main_slots_complete

        waiting_clarification = session_data.get("is_waiting_for_intent_clarification", False)
        candidate_intents = session_data.get("candidate_intents", [])

        action_required = None
        action_options = []
        if waiting_confirmation:
            action_required = "switch_confirmation"
            action_options = [
                {"label": "Ya, Beralih Surat", "value": "Ya"},
                {"label": "Tidak, Lanjutkan Sebelumnya", "value": "Tidak"},
            ]
        elif waiting_clarification and candidate_intents:
            action_required = "intent_clarification"
            for c in candidate_intents:
                try:
                    surat_type_obj = SuratType.objects.get(kode_surat=c)
                    lbl = surat_type_obj.nama_surat
                except Exception:
                    lbl = c
                action_options.append({"label": lbl, "value": c})
        elif session_data.get("field_suggestions") and not surat_is_complete:
            action_required = "field_suggestion"
            action_options = [
                {"label": str(s), "value": str(s)}
                for s in (session_data.get("field_suggestions") or [])
            ]

        missing_fields = (
            [
                item.get("field")
                for item in required_fields
                if not (item.get("field") in slots and bool(slots[item.get("field")]))
            ]
            if required_fields
            else []
        )

        if surat_is_complete:
            # Isolasi konteks hanya untuk permohonan surat SAAT INI agar tidak tercampur dengan surat sebelumnya di thread yang sama
            cutoff_dt = None
            last_req = SuratRequest.objects.filter(chat_thread=thread).order_by("-created_at").first()
            if last_req is not None:
                cutoff_dt = last_req.created_at
            last_boundary_msg = (
                thread.messages.filter(sender="assistant")
                .filter(
                    Q(message__icontains="Surat Resmi Anda Telah Terbit")
                    | Q(message__icontains="Surat Umum Anda Telah Selesai")
                    | Q(slots_snapshot__event__in=[
                        "SURAT_ISSUED",
                        "SURAT_SUBMITTED",
                        "ELIGIBILITY_DENIED",
                        "SUBMISSION_REJECTED",
                        "CAMPUS_ACCESS_DENIED",
                    ])
                )
                .order_by("-created_at")
                .first()
            )
            if last_boundary_msg is not None and (cutoff_dt is None or last_boundary_msg.created_at > cutoff_dt):
                cutoff_dt = last_boundary_msg.created_at

            msg_qs = thread.messages.filter(sender="user")
            if cutoff_dt is not None:
                msg_qs = msg_qs.filter(created_at__gt=cutoff_dt)
            recent_user_msgs = list(msg_qs.order_by("-created_at").values_list("message", flat=True)[:6])
            current_turn_text = "\n".join(reversed(recent_user_msgs)).strip()

            slot_lines = [
                f"- {k.replace('_', ' ').title()}: {v}"
                for k, v in (slots or {}).items()
                if v not in (None, "") and not str(k).startswith("_")
            ]
            surat_label_ctx = intent
            try:
                surat_label_ctx = SuratType.objects.get(kode_surat=intent).nama_surat
            except SuratType.DoesNotExist:
                pass
            if not str(intent or "").upper().startswith("CUSTOM") and slot_lines:
                prompt_ctx = (
                    f"Jenis Surat: {surat_label_ctx}\n"
                    f"Rincian Permohonan Saat Ini:\n" + "\n".join(slot_lines)
                )
                if current_turn_text:
                    prompt_ctx += f"\nCatatan Pemohon (khusus surat ini):\n{current_turn_text}"
            else:
                prompt_ctx = current_turn_text or user_msg or f"Permohonan {surat_label_ctx}"
            submit_payload = dict(slots)
            try:
                from django.core.cache import cache as _cache

                _notes = _cache.get(f"asura_attach_notes:{thread.id}")
                if _notes:
                    submit_payload["_lampiran_konteks"] = _notes
            except Exception:
                pass
            surat_req, err_resp = _submit_surat_request_for_user(
                user=request.user,
                kode_surat_str=intent,
                payload_data=submit_payload,
                user_prompt_context=prompt_ctx,
                linked_thread=thread,
                post_submitted_chat_msg=False,
            )
            if err_resp is not None:
                err_payload = getattr(err_resp, "data", {}) or {}
                raw_err = err_payload.get("message") or err_payload.get("errors") or "Permohonan surat tidak dapat diproses."
                if isinstance(raw_err, (list, tuple)):
                    err_text = " ".join(str(x) for x in raw_err)
                elif isinstance(raw_err, dict):
                    err_text = " ".join(str(v) for v in raw_err.values())
                else:
                    err_text = str(raw_err)
                surat_label = intent
                try:
                    surat_label = SuratType.objects.get(kode_surat=intent).nama_surat
                except SuratType.DoesNotExist:
                    pass
                err_reply = (
                    f"Permohonan **{surat_label}** belum dapat diterbitkan.\n\n"
                    f"- **Alasan:** {err_text}\n\n"
                    f"Silakan periksa kembali data atau syarat akademik Anda, lalu ajukan ulang jika sudah sesuai."
                )
                last_ai_msg = thread.messages.filter(sender="assistant").order_by("-created_at").first()
                if last_ai_msg is not None:
                    last_ai_msg.message = err_reply
                    last_ai_msg.slots_snapshot = {"event": "SUBMISSION_REJECTED", "kode_surat": intent}
                    last_ai_msg.save(update_fields=["message", "slots_snapshot"])
                else:
                    ChatMessage.objects.create(
                        thread=thread,
                        sender="assistant",
                        message=err_reply,
                        slots_snapshot={"event": "SUBMISSION_REJECTED", "kode_surat": intent},
                    )
                AutoSuratSessionManager.reset_active_session(str(thread.id))
                thread.document_type = None
                thread.save(update_fields=["document_type", "updated_at"])
                return Response(
                    {
                        "status": "submission_rejected",
                        "state": "ACTIVE",
                        "is_ready_to_draft": False,
                        "action_required": None,
                        "action_options": [],
                        "intent": None,
                        "detected_intent": intent,
                        "kode_surat": None,
                        "collected_slots": {},
                        "missing_fields": [],
                        "required_fields": [],
                        "reply": err_reply,
                        "message": err_text,
                    },
                    status=status.HTTP_200_OK,
                )
            return Response(
                {
                    "status": "auto_submitted",
                    "state": "SUBMITTED",
                    "is_ready_to_draft": False,
                    "auto_issued": True,
                    "request_id": surat_req.id,
                    "action_required": None,
                    "action_options": [],
                    "intent": None,
                    "detected_intent": intent,
                    "kode_surat": None,
                    "is_waiting_for_switch_confirmation": False,
                    "collected_slots": {},
                    "missing_fields": [],
                    "required_fields": [],
                    "latest_surat_request": SuratRequestDetailSerializer(surat_req).data,
                    "reply": reply_message,
                },
                status=status.HTTP_200_OK,
            )

        return Response(
            {
                "status": "success",
                "state": "COLLECTING_SLOTS",
                "is_ready_to_draft": False,
                "action_required": action_required,
                "action_options": action_options,
                "intent": intent,
                "detected_intent": intent,
                "kode_surat": intent,
                "is_waiting_for_switch_confirmation": waiting_confirmation,
                "is_waiting_for_intent_clarification": waiting_clarification,
                "reply": reply_message,
                "collected_slots": slots,
                "missing_fields": missing_fields,
                "required_fields": required_fields,
            },
            status=status.HTTP_200_OK,
        )

    def get(self, request, thread_id):
        thread = ChatThread.objects.filter(id=thread_id, user=request.user).first()
        if not thread:
            return Response(
                {"status": "error", "message": "Sesi chat atau thread tidak ditemukan."},
                status=status.HTTP_404_NOT_FOUND,
            )

        session_data = AutoSuratSessionManager.get_session(str(thread.id))
        intent = session_data.get("intent") or thread.document_type
        slots = session_data.get("slots", {})
        waiting_confirmation = session_data.get("is_waiting_for_switch_confirmation", False)

        if (
            intent
            and not str(intent).upper().startswith("CUSTOM")
            and not can_access_campus_documents(request.user)
        ):
            AutoSuratSessionManager.reset_active_session(str(thread.id))
            intent = None
            slots = {}
            waiting_confirmation = False
            session_data = AutoSuratSessionManager.get_session(str(thread.id))

        from .services.chat_workflow import get_effective_required_fields

        required_fields = []
        if intent:
            try:
                surat_type_obj = SuratType.objects.get(kode_surat=intent)
                required_fields = get_effective_required_fields(surat_type_obj)
            except SuratType.DoesNotExist:
                pass

        main_slots_complete = bool(intent and required_fields) and all(
            item.get("field") in slots and bool(slots[item.get("field")])
            for item in required_fields
        )
        if (
            main_slots_complete
            and intent
            and not str(intent).upper().startswith("CUSTOM")
            and getattr(request.user, "role", "") == "STUDENT"
        ):
            _stu = Student.objects.select_related("user", "prodi", "fakultas").filter(user=request.user).first()
            if _stu is None or check_eligibility(build_local_student_status(_stu), intent):
                main_slots_complete = False
        surat_is_complete = not waiting_confirmation and main_slots_complete

        waiting_clarification = session_data.get("is_waiting_for_intent_clarification", False)
        candidate_intents = session_data.get("candidate_intents", [])

        action_required = None
        action_options = []
        if waiting_confirmation:
            action_required = "switch_confirmation"
            action_options = [
                {"label": "Ya, Beralih Surat", "value": "Ya"},
                {"label": "Tidak, Lanjutkan Sebelumnya", "value": "Tidak"},
            ]
        elif waiting_clarification and candidate_intents:
            action_required = "intent_clarification"
            for c in candidate_intents:
                try:
                    surat_type_obj = SuratType.objects.get(kode_surat=c)
                    lbl = surat_type_obj.nama_surat
                except Exception:
                    lbl = c
                action_options.append({"label": lbl, "value": c})
        elif session_data.get("field_suggestions") and not surat_is_complete:
            action_required = "field_suggestion"
            action_options = [
                {"label": str(s), "value": str(s)}
                for s in (session_data.get("field_suggestions") or [])
            ]

        missing_fields = (
            [
                item.get("field")
                for item in required_fields
                if not (item.get("field") in slots and bool(slots[item.get("field")]))
            ]
            if required_fields
            else []
        )

        messages = ChatMessage.objects.filter(thread=thread).order_by('created_at')
        formatted_messages = [
            {
                "id": str(msg.id),
                "sender": msg.sender,
                "text": msg.message,
                "timestamp": msg.created_at.strftime("%H:%M") if msg.created_at else "",
                "created_at": msg.created_at.isoformat() if msg.created_at else None,
                "slots_snapshot": msg.slots_snapshot,
            }
            for msg in messages
        ]

        latest_req = thread.surat_requests.order_by("-created_at").first()
        if latest_req is not None and latest_req.status == SuratStatus.SUBMITTED:
            latest_req = _recover_stuck_submitted_request(latest_req)
            if latest_req is not None and latest_req.status != SuratStatus.SUBMITTED:
                messages = ChatMessage.objects.filter(thread=thread).order_by('created_at')
                formatted_messages = [
                    {
                        "id": str(msg.id),
                        "sender": msg.sender,
                        "text": msg.message,
                        "timestamp": msg.created_at.strftime("%H:%M") if msg.created_at else "",
                        "created_at": msg.created_at.isoformat() if msg.created_at else None,
                        "slots_snapshot": msg.slots_snapshot,
                    }
                    for msg in messages
                ]
        state = "READY_TO_DRAFT" if surat_is_complete else session_data.get("state", "COLLECTING_SLOTS")
        status_str = "ready_to_draft" if surat_is_complete else "success"

        return Response(
            {
                "status": status_str,
                "state": state,
                "is_ready_to_draft": surat_is_complete,
                "action_required": action_required,
                "action_options": action_options,
                "is_waiting_for_switch_confirmation": waiting_confirmation,
                "is_waiting_for_intent_clarification": waiting_clarification,
                "thread_id": str(thread.id),
                "title": thread.title,
                "intent": intent,
                "detected_intent": intent,
                "kode_surat": intent,
                "collected_slots": slots,
                "missing_fields": missing_fields,
                "required_fields": required_fields,
                "messages": formatted_messages,
                "latest_surat_request": SuratRequestDetailSerializer(latest_req).data if latest_req else None,
            },
            status=status.HTTP_200_OK,
        )


    def delete(self, request, thread_id):
        thread = ChatThread.objects.filter(id=thread_id, user=request.user).first()
        if not thread:
            return Response(
                {"status": "error", "message": "Riwayat chat tidak ditemukan."},
                status=status.HTTP_404_NOT_FOUND,
            )
        thread.delete()
        return Response({"status": "success", "message": "Riwayat chat berhasil dihapus."}, status=status.HTTP_200_OK)
def _resolve_requester_profile_and_metadata(user):
    if hasattr(user, "student_profile"):
        student_obj = user.student_profile
        return (
            "STUDENT",
            student_obj,
            {
                "nim": student_obj.nim,
                "nama": getattr(student_obj.user, "nama", ""),
                "prodi": getattr(student_obj.prodi, "nama_prodi", ""),
                "fakultas": getattr(student_obj.fakultas, "nama_fakultas", ""),
                "semester_aktif": student_obj.semester_aktif,
                "tahun_akademik": student_obj.tahun_akademik,
                "peran": "STUDENT",
            },
        )
    if hasattr(user, "lecturer_profile"):
        lecturer_obj = user.lecturer_profile
        jabs = ", ".join(getattr(lecturer_obj, "jabatan_struktural", None) or [])
        return (
            "LECTURER",
            lecturer_obj,
            {
                "nip": getattr(lecturer_obj.user, "nip_nim", ""),
                "nama": getattr(lecturer_obj.user, "nama", ""),
                "prodi": getattr(lecturer_obj.prodi, "nama_prodi", ""),
                "fakultas": getattr(lecturer_obj.fakultas, "nama_fakultas", ""),
                "jabatan": jabs,
                "peran": "LECTURER",
            },
        )
    if getattr(user, "role", "") == "STUDENT":
        return (
            "STUDENT",
            None,
            {
                "nama": getattr(user, "nama", ""),
                "email": getattr(user, "email", ""),
                "peran": "STUDENT",
            },
        )
    return (
        "GENERAL",
        None,
        {
            "nama": getattr(user, "nama", ""),
            "email": getattr(user, "email", ""),
            "peran": "GENERAL",
        },
    )



def _submit_surat_request_for_user(
    *,
    user,
    kode_surat_str: str,
    payload_data: dict,
    user_prompt_context: str = "",
    linked_thread: Optional[ChatThread] = None,
    chosen_destination: Optional[str] = None,
    target_destination_address: Optional[str] = None,
    agent: Optional[SuratDraftingAgent] = None,
    post_submitted_chat_msg: bool = True,
) -> tuple[Optional[SuratRequest], Optional[Response]]:
    """
    Orkestrator tunggal (DRY) untuk memvalidasi RBAC + kelayakan akademik + membuat SuratRequest +
    memulai worker AI + mereset sesi chat agar surat berikutnya di thread yang sama langsung bersih.
    """
    req_role, req_profile, student_metadata = _resolve_requester_profile_and_metadata(user)
    if not req_role or (req_role == "LECTURER" and req_profile is None):
        return None, Response(
            {
                "status": "error",
                "message": "Validasi gagal",
                "errors": "Hanya mahasiswa atau dosen/penanggung jawab yang dapat mengajukan surat.",
            },
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        surat_type = SuratType.objects.get(kode_surat=kode_surat_str)
    except SuratType.DoesNotExist:
        return None, Response({"status": "error", "errors": "Jenis surat tidak ditemukan."}, status=status.HTTP_404_NOT_FOUND)

    is_custom = str(surat_type.kode_surat or "").upper().startswith("CUSTOM")
    if not is_custom and req_role != "STUDENT":
        return None, Response(
            {
                "status": "error",
                "message": "Surat kampus hanya tersedia bagi mahasiswa dengan status akademik terverifikasi.",
            },
            status=status.HTTP_403_FORBIDDEN,
        )

    if not is_custom:
        try:
            req_profile, authoritative_status = _authoritative_student_for_user(user)
        except PermissionDenied as exc:
            return None, Response({"status": "error", "message": str(exc.detail)}, status=status.HTTP_403_FORBIDDEN)
        except StudentStatusUnavailable as exc:
            return None, Response({"status": "error", "message": str(exc.detail)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        not_eligible = check_eligibility(authoritative_status, surat_type.kode_surat)
        if not_eligible:
            _record_eligibility_attempt(user, surat_type.kode_surat, not_eligible)
            return None, Response(
                {"status": "error", "message": not_eligible, "errors": not_eligible},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            from .services.validators import run_validators
            run_validators(
                kode_surat=surat_type.kode_surat,
                student_data=authoritative_status.to_validator_data(),
                payload=payload_data or {},
                student_courses_data=authoritative_status.student_courses_data,
            )
        except ValidationError as exc:
            _record_eligibility_attempt(user, surat_type.kode_surat, str(exc.detail))
            return None, Response(
                {"status": "error", "message": str(exc.detail), "errors": exc.detail},
                status=status.HTTP_400_BAD_REQUEST,
            )
        _sync_student_status_snapshot(req_profile, authoritative_status)
        if user.nama != authoritative_status.nama:
            user.nama = authoritative_status.nama
            user.save(update_fields=["nama"])
        student_metadata.update(
            {
                "nim": authoritative_status.nim,
                "nama": authoritative_status.nama,
                "prodi": authoritative_status.prodi,
                "fakultas": authoritative_status.fakultas,
                "semester_aktif": authoritative_status.semester_aktif,
                "tahun_akademik": authoritative_status.tahun_akademik,
                "status_akademik": authoritative_status.status_akademik,
                "peran": "STUDENT",
            }
        )

    surat_req = SuratRequest.objects.create(
        student=req_profile if req_role == "STUDENT" else None,
        requester_lecturer=req_profile if req_role == "LECTURER" else None,
        account_user=(
            user
            if req_role == "GENERAL" or (req_role == "STUDENT" and req_profile is None)
            else None
        ),
        kode_surat=surat_type,
        status=SuratStatus.SUBMITTED,
        payload_data=payload_data or {},
        user_prompt_context=user_prompt_context or f"Permohonan {surat_type.nama_surat}",
        chosen_destination=chosen_destination,
        target_destination_address=target_destination_address,
        chat_thread=linked_thread,
    )

    if linked_thread:
        if post_submitted_chat_msg:
            ChatMessage.objects.create(
                thread=linked_thread,
                sender="assistant",
                message=(
                    f"Permohonan **{surat_type.nama_surat}** telah diterima. "
                    + (
                        "ASURA sedang menyusun suratmu. Surat ini bersifat pribadi, tanpa kop pejabat dan langsung siap digunakan."
                        if is_custom
                        else (
                            "ASURA sedang menyusun draf resmi dan menerbitkan surat Anda secara otomatis."
                            if not getattr(settings, "REQUIRE_MANUAL_APPROVAL", False)
                            else "ASURA sedang menyusun draf resmi dan meneruskannya ke dosen untuk di-ACC."
                        )
                    )
                ),
                slots_snapshot={"event": "SURAT_SUBMITTED", "surat_request_id": surat_req.id},
            )
            linked_thread.save(update_fields=["updated_at"])
        # Reset sesi chat agar surat berikutnya di thread yang sama tidak tersangkut sesi lama
        AutoSuratSessionManager.reset_active_session(str(linked_thread.id))

    SuratAuditLog.objects.create(
        surat_request=surat_req,
        action_id="AI_01",
        action="SURAT_SUBMITTED_FOR_AI_DRAFTING",
    )

    _enqueue_drafting(
        _execute_drafting_agent_worker,
        surat_request_id=surat_req.id,
        user_prompt_context=surat_req.user_prompt_context,
        kode_surat=surat_type.kode_surat,
        student_metadata=student_metadata,
        agent=agent,
    )
    return surat_req, None


class SuratRequestRedraftAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    authentication_classes = [CustomJWTAuthentication]
    parser_classes = [JSONParser, FormParser, MultiPartParser]
    agent_instance: Optional[SuratDraftingAgent] = None

    def get_drafting_agent(self) -> Optional[SuratDraftingAgent]:
        return self.agent_instance

    def post(self, request, pk=None):
        req_role, req_profile, student_metadata = _resolve_requester_profile_and_metadata(request.user)
        if not req_role or (req_role in {"STUDENT", "LECTURER"} and req_profile is None):
            return Response(
                {"status": "error", "errors": "Hanya mahasiswa atau dosen/penanggung jawab yang dapat merevisi pengajuan."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            surat_req = SuratRequest.objects.select_related(
                "kode_surat",
                "student",
                "student__user",
                "requester_lecturer",
                "requester_lecturer__user",
            ).get(pk=pk)
        except SuratRequest.DoesNotExist:
            return Response({"status": "error", "errors": "Permohonan surat tidak ditemukan."}, status=status.HTTP_404_NOT_FOUND)

        owner_user = surat_req.requester_user
        if owner_user is None or owner_user.pk != request.user.pk:
            return Response({"status": "error", "errors": "Akses ditolak."}, status=status.HTTP_403_FORBIDDEN)
        if req_role == "GENERAL" and not str(surat_req.kode_surat.kode_surat or "").upper().startswith("CUSTOM"):
            return Response({"status": "error", "errors": "Akun umum hanya dapat merevisi surat pribadi."}, status=status.HTTP_403_FORBIDDEN)

        serializer = ReDraftSuratRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({"status": "error", "errors": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)

        additional_context = serializer.validated_data["additional_prompt_context"]
        combined_prompt = f"{surat_req.user_prompt_context or ''}\n\n[Tambahan Informasi Revisi]: {additional_context}".strip()

        previous_draft = surat_req.ai_original_draft or ""
        previous_payload = dict(surat_req.payload_data or {})
        raw_new_payload = serializer.validated_data.get("payload_data")
        if isinstance(raw_new_payload, dict) and raw_new_payload:
            previous_payload.update(raw_new_payload)

        surat_req.user_prompt_context = combined_prompt
        surat_req.payload_data = previous_payload
        surat_req.status = SuratStatus.SUBMITTED
        surat_req.save(update_fields=["user_prompt_context", "payload_data", "status"])

        _enqueue_drafting(
            _execute_redraft_agent_worker,
            surat_request_id=surat_req.id,
            user_prompt_context=additional_context,
            kode_surat=surat_req.kode_surat.kode_surat,
            previous_draft=previous_draft,
            previous_payload=previous_payload,
            previous_score=int(surat_req.self_critique_score or 0),
            revision_notes=list(surat_req.revision_notes or []),
            student_metadata=student_metadata,
            agent=self.get_drafting_agent(),
        )

        return Response(
            {
                "status": "success",
                "message": "Revisi permohonan surat berhasil diterima, sedang disusun ulang dan diterbitkan otomatis oleh ASURA.",
                "request_id": surat_req.id,
                "surat_status": surat_req.status,
                "data": {"request_id": surat_req.id, "status": surat_req.status},
            },
            status=status.HTTP_202_ACCEPTED,
        )

    def patch(self, request, pk=None):
        return self.post(request, pk=pk)


class SuratTypeListAPIView(ListAPIView):
    serializer_class = SuratTypeSerializer
    permission_classes = [permissions.IsAuthenticatedOrReadOnly]
    def get_queryset(self):
        from .services.campus_catalog import ensure_campus_surat_types
        ensure_campus_surat_types()
        from django.db.models import Q
        from .services.campus_catalog import CATALOG_CODES
        user = self.request.user
        if not can_access_campus_documents(user):
            return SuratType.objects.filter(kode_surat="CUSTOM-UMUM")
        # Tepat 13 jenis surat kampus resmi sesuai urutan menu autosurat.uin-suka.ac.id
        # (Kategori lain masuk "Surat Umum (ASURA Created)" tanpa katalog tetap)
        from django.db.models import Case, IntegerField, When
        order_expr = Case(
            *[When(kode_surat=code, then=idx) for idx, code in enumerate(CATALOG_CODES)],
            default=999,
            output_field=IntegerField(),
        )
        return SuratType.objects.filter(kode_surat__in=CATALOG_CODES).order_by(order_expr)


class SuratRequestCreateAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    authentication_classes = [CustomJWTAuthentication]
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    agent_instance: Optional[SuratDraftingAgent] = None

    def get_drafting_agent(self) -> Optional[SuratDraftingAgent]:
        return self.agent_instance

    def post(self, request):
        serializer = SuratRequestCreateSerializer(data=request.data, context={"request": request})
        if not serializer.is_valid():
            def _flatten_errors(err):
                if isinstance(err, dict):
                    return " ".join(_flatten_errors(x) for x in err.values())
                if isinstance(err, (list, tuple)):
                    return " ".join(_flatten_errors(x) for x in err)
                return str(err)

            reason = _flatten_errors(serializer.errors).strip() or "Validasi gagal"
            return Response(
                {"status": "error", "message": reason, "errors": serializer.errors},
                status=status.HTTP_400_BAD_REQUEST,
            )

        raw_thread_id = request.data.get("thread_id")
        linked_thread = ChatThread.objects.filter(id=raw_thread_id, user=request.user).first() if raw_thread_id else None

        surat_req, err_resp = _submit_surat_request_for_user(
            user=request.user,
            kode_surat_str=serializer.validated_data["kode_surat"],
            payload_data=serializer.validated_data.get("payload_data") or {},
            user_prompt_context=serializer.validated_data.get("user_prompt_context", ""),
            linked_thread=linked_thread,
            chosen_destination=serializer.validated_data.get("chosen_destination") or request.data.get("chosen_destination"),
            target_destination_address=serializer.validated_data.get("target_destination_address") or request.data.get("target_destination_address"),
            agent=self.get_drafting_agent(),
            post_submitted_chat_msg=True,
        )
        if err_resp is not None:
            return err_resp

        surat_type = surat_req.kode_surat
        return Response(
            {
                "status": "success",
                "message": (
                    f"Permohonan surat {surat_type.nama_surat} berhasil diterima dan sedang diproses secara otomatis."
                    if str(surat_type.kode_surat or "").upper().startswith("CUSTOM")
                    else (
                        f"Permohonan surat {surat_type.nama_surat} berhasil diterima dan sedang diproses untuk diterbitkan otomatis."
                        if not getattr(settings, "REQUIRE_MANUAL_APPROVAL", False)
                        else f"Permohonan surat {surat_type.nama_surat} berhasil diterima dan diteruskan ke dosen."
                    )
                ),
                "request_id": surat_req.id,
                "surat_status": surat_req.status,
                "data": {"request_id": surat_req.id, "kode_surat": surat_type.kode_surat, "status": surat_req.status},
            },
            status=status.HTTP_202_ACCEPTED,
        )


def _filter_non_custom_for_lecturer(queryset, lecturer: Lecturer):
    """Membatasi arsip surat resmi yang dapat dipantau dosen sesuai lingkup prodi/fakultas."""
    jabs = " ".join(str(j).lower() for j in (getattr(lecturer, "jabatan_struktural", None) or []))
    if any(role in jabs for role in ("dekan", "wadek")):
        if lecturer.fakultas_id:
            return queryset.filter(
                Q(student__fakultas_id=lecturer.fakultas_id)
                | Q(requester_lecturer__fakultas_id=lecturer.fakultas_id)
            )
    elif lecturer.prodi_id:
        return queryset.filter(
            Q(student__prodi_id=lecturer.prodi_id)
            | Q(requester_lecturer__prodi_id=lecturer.prodi_id)
        )
    elif lecturer.fakultas_id:
        return queryset.filter(
            Q(student__fakultas_id=lecturer.fakultas_id)
            | Q(requester_lecturer__fakultas_id=lecturer.fakultas_id)
        )
    return queryset


def _filter_memory_for_lecturer(queryset, lecturer: Lecturer):
    """Membatasi memori kalibrasi AI sesuai lingkup prodi/fakultas dosen (+ memori global)."""
    jabs = " ".join(str(j).lower() for j in (getattr(lecturer, "jabatan_struktural", None) or []))
    if any(role in jabs for role in ("dekan", "wadek")):
        if lecturer.fakultas_id:
            return queryset.filter(
                Q(surat_request__isnull=True)
                | Q(surat_request__student__fakultas_id=lecturer.fakultas_id)
                | Q(surat_request__requester_lecturer__fakultas_id=lecturer.fakultas_id)
            )
    elif lecturer.prodi_id:
        return queryset.filter(
            Q(surat_request__isnull=True)
            | Q(surat_request__student__prodi_id=lecturer.prodi_id)
            | Q(surat_request__requester_lecturer__prodi_id=lecturer.prodi_id)
        )
    elif lecturer.fakultas_id:
        return queryset.filter(
            Q(surat_request__isnull=True)
            | Q(surat_request__student__fakultas_id=lecturer.fakultas_id)
            | Q(surat_request__requester_lecturer__fakultas_id=lecturer.fakultas_id)
        )
    return queryset


class SuratRequestListAPIView(ListAPIView):
    permission_classes = [permissions.IsAuthenticated]
    authentication_classes = [CustomJWTAuthentication]
    serializer_class = SuratRequestListSerializer

    def get_queryset(self):
        user = self.request.user
        if hasattr(user, 'student_profile'):
            return SuratRequest.objects.filter(student=user.student_profile).order_by('-created_at')
        if hasattr(user, 'lecturer_profile'):
            lecturer = user.lecturer_profile
            if self.request.query_params.get('mine') == '1':
                return SuratRequest.objects.filter(requester_lecturer=lecturer).order_by('-created_at')
            # Monitoring dosen hanya menampilkan surat resmi kampus; surat custom pribadi tidak ditampilkan.
            non_custom = SuratRequest.objects.exclude(kode_surat__kode_surat__startswith='CUSTOM')
            if not getattr(settings, 'REQUIRE_MANUAL_APPROVAL', False):
                return _filter_non_custom_for_lecturer(non_custom, lecturer).order_by('-created_at')
            return non_custom.filter(approvals__approver=lecturer).order_by('-created_at').distinct()
        return SuratRequest.objects.filter(account_user=user).order_by('-created_at')


class SuratRequestDetailAPIView(RetrieveAPIView):
    permission_classes = [permissions.IsAuthenticated]
    authentication_classes = [CustomJWTAuthentication]
    serializer_class = SuratRequestDetailSerializer

    def get_object(self):
        obj = super().get_object()
        if obj is not None and obj.status == SuratStatus.SUBMITTED:
            obj = _recover_stuck_submitted_request(obj) or obj
        return obj

    def get_queryset(self):
        user = self.request.user
        if hasattr(user, 'student_profile'):
            return SuratRequest.objects.filter(student=user.student_profile)
        if hasattr(user, 'lecturer_profile'):
            lecturer = user.lecturer_profile
            non_custom = SuratRequest.objects.exclude(kode_surat__kode_surat__startswith='CUSTOM')
            if not getattr(settings, 'REQUIRE_MANUAL_APPROVAL', False):
                scoped = _filter_non_custom_for_lecturer(non_custom, lecturer)
                return SuratRequest.objects.filter(
                    Q(pk__in=scoped.values('pk')) | Q(requester_lecturer=lecturer)
                )
            return SuratRequest.objects.filter(
                Q(pk__in=non_custom.values('pk')) | Q(requester_lecturer=lecturer)
            )
        return SuratRequest.objects.filter(account_user=user)


class LecturerApprovalActionAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    authentication_classes = [CustomJWTAuthentication]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def post(self, request, approval_id):
        if not getattr(settings, "REQUIRE_MANUAL_APPROVAL", False):
            return Response(
                {
                    "error": "Alur persetujuan dosen telah dinonaktifkan. Surat kampus diproses dan diterbitkan secara otomatis.",
                },
                status=status.HTTP_410_GONE,
            )
        action = request.data.get("action")
        if action not in ["APPROVE", "REJECT", "REVISION_REQUIRED"]:
            return Response(
                {"error": "Aksi harus bernilai 'APPROVE', 'REVISION_REQUIRED', atau 'REJECT'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            lecturer_obj = request.user.lecturer_profile
        except (Lecturer.DoesNotExist, AttributeError):
            return Response(
                {"error": "Anda tidak memiliki hak akses sebagai dosen pemberi persetujuan."},
                status=status.HTTP_403_FORBIDDEN,
            )

        try:
            approval_step = SuratApproval.objects.select_related('approver', 'surat_request').get(id=approval_id)
        except SuratApproval.DoesNotExist:
            return Response({"error": "Antrean approval tidak ditemukan."}, status=status.HTTP_404_NOT_FOUND)

        catatan = ""
        final_approved_content = None
        final_status = "APPROVED"

        if action == "APPROVE":
            serializer = SuratApprovalActionSerializer(data=request.data)
            if not serializer.is_valid():
                return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            catatan = serializer.validated_data.get("catatan") or ""
            final_approved_content = serializer.validated_data.get("final_approved_content")

            surat_req = approval_step.surat_request
            custom_nama = str(request.data.get("signer_nama") or "").strip()
            custom_nip = str(request.data.get("signer_nip") or "").strip()
            save_to_profile = str(request.data.get("save_to_profile") or "").lower() in ("true", "1", "yes")
            signature_mode = str(request.data.get("signature_mode") or "qr").strip().lower()
            sig_file = request.FILES.get("signature_image")

            update_fields = []
            if custom_nama:
                surat_req.signer_nama_override = custom_nama
                update_fields.append("signer_nama_override")
            if custom_nip:
                surat_req.signer_nip_override = custom_nip
                update_fields.append("signer_nip_override")

            if save_to_profile:
                user_updates = []
                if custom_nama and custom_nama != request.user.nama:
                    request.user.nama = custom_nama
                    user_updates.append("nama")
                if custom_nip and custom_nip != request.user.nip_nim:
                    from accounts.models import User as AccountUser
                    if not AccountUser.objects.filter(nip_nim=custom_nip).exclude(pk=request.user.pk).exists():
                        request.user.nip_nim = custom_nip
                        user_updates.append("nip_nim")
                if user_updates:
                    request.user.save(update_fields=user_updates)

            if signature_mode == "manual_image" and sig_file is not None:
                raw_bytes = sig_file.read()
                mime_type = getattr(sig_file, "content_type", None) or "image/png"
                if not mime_type.startswith("image/"):
                    return Response(
                        {"error": "File tanda tangan harus berupa gambar (PNG, JPG, atau WEBP)."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                sig_dir = os.path.join(settings.BASE_DIR, "media", "signatures")
                os.makedirs(sig_dir, exist_ok=True)
                with open(os.path.join(sig_dir, f"sig_{surat_req.id}.png"), "wb") as f_sig:
                    f_sig.write(raw_bytes)

                b64_sig = base64.b64encode(raw_bytes).decode("utf-8")
                surat_req.manual_signature_data_uri = f"data:{mime_type};base64,{b64_sig}"
                update_fields.append("manual_signature_data_uri")
            elif signature_mode == "qr":
                surat_req.manual_signature_data_uri = None
                update_fields.append("manual_signature_data_uri")

            if update_fields:
                surat_req.save(update_fields=update_fields)

        elif action in ["REJECT", "REVISION_REQUIRED"]:
            catatan = str(request.data.get("alasan_penolakan") or request.data.get("catatan") or "").strip()
            if not catatan:
                return Response(
                    {"error": "Catatan alasan penolakan atau revisi wajib diisi."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        result_data, http_code = process_approval_action(
            approval_id=approval_id,
            lecturer=lecturer_obj,
            action=action,
            catatan=catatan,
            final_approved_content=final_approved_content,
            final_status=final_status,
        )
        return Response(result_data, status=http_code)


class SuratVerifyAPIView(APIView):
    permission_classes = [permissions.AllowAny]

    def get(self, request, token):
        try:
            tte_sig = TteSignature.objects.select_related(
                'surat_request',
                'surat_request__student',
                'surat_request__student__user',
                'surat_request__student__prodi',
                'surat_request__student__fakultas',
                'surat_request__requester_lecturer',
                'surat_request__requester_lecturer__user',
                'surat_request__requester_lecturer__prodi',
                'surat_request__requester_lecturer__fakultas',
                'surat_request__kode_surat',
                'signer__user',
            ).get(token=token)
        except TteSignature.DoesNotExist:
            return Response(
                {
                    "status": "INVALID",
                    "message": "Dokumen Surat TIDAK VALID atau palsu. Token verifikasi tidak ditemukan di sistem.",
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        surat_req = tte_sig.surat_request
        if str(getattr(surat_req, "admin_lifecycle_status", "") or "") == "VOIDED":
            return Response(
                {
                    "status": "REVOKED",
                    "message": "Dokumen ini telah DIBATALKAN oleh administrator ASURA dan tidak lagi berlaku.",
                    "detail_surat": {
                        "nomor_surat_resmi": surat_req.nomor_surat_resmi,
                        "jenis_surat": surat_req.kode_surat.nama_surat,
                        "kategori": surat_req.kode_surat.kategori,
                        "tanggal_terbit": surat_req.created_at,
                    },
                },
                status=status.HTTP_200_OK,
            )
        req_user = surat_req.requester_user
        signer_display = (
            (surat_req.signer_nama_override or "").strip()
            or (tte_sig.signer.user.nama if tte_sig.signer else "Sistem Otomatis Kampus")
        )

        return Response(
            {
                "status": "VALID",
                "message": "Dokumen Surat ASLI dan terdaftar secara resmi di sistem ASURA.",
                "detail_surat": {
                    "nomor_surat_resmi": surat_req.nomor_surat_resmi,
                    "jenis_surat": surat_req.kode_surat.nama_surat,
                    "kategori": surat_req.kode_surat.kategori,
                    "tanggal_terbit": surat_req.created_at,
                },
                "mahasiswa": {
                    "nim": surat_req.requester_identifier or "-",
                    "nama": getattr(req_user, "nama", "-"),
                    "prodi": getattr(surat_req.requester_prodi, "nama_prodi", "-"),
                    "fakultas": getattr(surat_req.requester_fakultas, "nama_fakultas", "-"),
                    "requester_role": surat_req.requester_role,
                },
                "tte_info": {
                    "hash_sha256": tte_sig.hash_document,
                    "penandatangan": signer_display,
                    "tanggal_ttd": tte_sig.created_at,
                },
            },
            status=status.HTTP_200_OK,
        )


class SuratVerifyDocumentAPIView(APIView):
    """Publik: cocokkan berkas PDF yang dipegang pengguna dengan surat terdaftar (berdasarkan token TTE)."""
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def post(self, request, token):
        from django.core.cache import cache
        from .services.document_integrity import MAX_PDF_BYTES, compare_document, extract_pdf_text

        ip = (request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[0].strip() or request.META.get("REMOTE_ADDR", "x"))
        key = f"verify_doc_rl:{ip}"
        hits = cache.get(key, 0)
        if hits >= 20:
            return Response({"status": "error", "message": "Terlalu banyak pemeriksaan. Coba lagi beberapa menit lagi."}, status=429)
        cache.set(key, hits + 1, 600)

        tte_sig = TteSignature.objects.select_related("surat_request", "surat_request__kode_surat").filter(token=token).first()
        if tte_sig is None:
            return Response({"status": "INVALID", "message": "Token verifikasi tidak ditemukan di sistem."}, status=404)
        surat_req = tte_sig.surat_request
        if str(getattr(surat_req, "admin_lifecycle_status", "") or "") == "VOIDED":
            return Response({"status": "REVOKED", "message": "Dokumen ini telah dibatalkan administrator."}, status=200)

        upload = request.FILES.get("file")
        if upload is None:
            return Response({"status": "error", "message": "Unggah berkas PDF pada field 'file'."}, status=400)
        if upload.size > MAX_PDF_BYTES:
            return Response({"status": "error", "message": "Ukuran berkas maksimal 5 MB."}, status=400)
        raw = upload.read()
        if not raw.startswith(b"%PDF"):
            return Response({"status": "error", "message": "Berkas harus berformat PDF."}, status=400)
        try:
            pdf_text = extract_pdf_text(raw)
        except Exception as exc:
            logger.info("Verifikasi berkas gagal dibaca: %s", exc)
            return Response({"status": "error", "message": "Berkas PDF tidak dapat dibaca."}, status=400)

        result = compare_document(surat_req, pdf_text)
        result["status"] = "MATCH" if result["match"] else "MISMATCH"
        result["message"] = (
            "Isi berkas sesuai dengan surat yang terdaftar di ASURA."
            if result["match"]
            else "Isi berkas TIDAK sesuai dengan surat terdaftar. " + " ".join(result["alasan"])
        )
        return Response(result, status=200)


class LecturerAiDraftListAPIView(APIView):
    """Menampilkan 5 draf buatan AI terakhir per jenis/kategori surat untuk kalibrasi gaya bahasa."""
    permission_classes = [permissions.IsAuthenticated]
    authentication_classes = [CustomJWTAuthentication]

    def get(self, request):
        try:
            lecturer = request.user.lecturer_profile
        except (Lecturer.DoesNotExist, AttributeError):
            return Response(
                {"error": "Hanya akun dosen/penanggung jawab yang dapat mengakses kalibrasi draf AI."},
                status=status.HTTP_403_FORBIDDEN,
            )

        from .services.campus_catalog import CAMPUS_SURAT_CATALOG, ensure_campus_surat_types

        ensure_campus_surat_types()
        filter_kategori = str(request.query_params.get("kategori") or "").strip()
        filter_kode = str(request.query_params.get("kode_surat") or "").strip().upper()

        catalog_items = [
            item for item in CAMPUS_SURAT_CATALOG
            if not str(item.get("kode_surat") or "").upper().startswith("CUSTOM")
        ]
        categories = sorted({str(item["kategori"]) for item in catalog_items if item.get("kategori")})

        base_qs = _filter_non_custom_for_lecturer(
            SuratRequest.objects.exclude(kode_surat__kode_surat__startswith="CUSTOM")
            .exclude(ai_original_draft__isnull=True)
            .exclude(ai_original_draft="")
            .select_related(
                "kode_surat",
                "student",
                "student__user",
                "student__prodi",
                "student__fakultas",
                "requester_lecturer",
                "requester_lecturer__user",
                "requester_lecturer__prodi",
                "requester_lecturer__fakultas",
            )
            .prefetch_related("feedback_memories"),
            lecturer,
        )

        groups = []
        for item in catalog_items:
            kode = str(item["kode_surat"]).upper()
            kat = str(item.get("kategori") or "")
            if filter_kategori and kat.lower() != filter_kategori.lower():
                continue
            if filter_kode and kode != filter_kode:
                continue

            recent_qs = base_qs.filter(kode_surat_id=kode).order_by("-created_at", "-id")[:5]
            draft_rows = []
            for req_obj in recent_qs:
                memories = sorted(req_obj.feedback_memories.all(), key=lambda m: m.id, reverse=True)
                latest_calibrated = next(
                    (m.reference_draft for m in memories if m.reference_draft),
                    None,
                )
                draft_rows.append(
                    {
                        "id": req_obj.id,
                        "kode_surat": kode,
                        "nama_surat": req_obj.kode_surat.nama_surat,
                        "kategori": kat,
                        "nomor_surat_resmi": req_obj.nomor_surat_resmi,
                        "status": req_obj.status,
                        "pemohon_nama": getattr(req_obj.requester_user, "nama", None) or "-",
                        "pemohon_identitas": req_obj.requester_identifier or "-",
                        "pemohon_role": req_obj.requester_role,
                        "prodi_nama": getattr(req_obj.requester_prodi, "nama_prodi", None) or "-",
                        "fakultas_nama": getattr(req_obj.requester_fakultas, "nama_fakultas", None) or "-",
                        "self_critique_score": req_obj.self_critique_score,
                        "payload_data": req_obj.payload_data or {},
                        "ai_original_draft": req_obj.ai_original_draft or "",
                        "calibrated_draft": latest_calibrated,
                        "feedback_count": len(memories),
                        "created_at": req_obj.created_at,
                    }
                )

            active_rule_count = _filter_memory_for_lecturer(
                AgentFeedbackMemory.objects.filter(kode_surat_id=kode, is_active=True),
                lecturer,
            ).count()

            groups.append(
                {
                    "kode_surat": kode,
                    "nama_surat": item["nama_surat"],
                    "kategori": kat,
                    "active_rule_count": active_rule_count,
                    "drafts": draft_rows,
                }
            )

        return Response(
            {
                "categories": categories,
                "groups": groups,
            },
            status=status.HTTP_200_OK,
        )


class LecturerAiDraftFeedbackAPIView(APIView):
    """Menerima suntingan dosen atas draf AI untuk melatih AgentFeedbackMemory tanpa mengubah PDF historis."""
    permission_classes = [permissions.IsAuthenticated]
    authentication_classes = [CustomJWTAuthentication]

    def post(self, request, pk: int):
        try:
            lecturer = request.user.lecturer_profile
        except (Lecturer.DoesNotExist, AttributeError):
            return Response(
                {"error": "Hanya akun dosen/penanggung jawab yang dapat memberikan kalibrasi draf AI."},
                status=status.HTTP_403_FORBIDDEN,
            )

        scoped_qs = _filter_non_custom_for_lecturer(
            SuratRequest.objects.exclude(kode_surat__kode_surat__startswith="CUSTOM").select_related(
                "kode_surat",
                "student",
                "student__prodi",
                "student__fakultas",
                "requester_lecturer",
                "requester_lecturer__prodi",
                "requester_lecturer__fakultas",
            ),
            lecturer,
        )
        surat_req = scoped_qs.filter(pk=pk).first()
        if not surat_req:
            return Response(
                {"error": "Draf surat tidak ditemukan dalam cakupan prodi/fakultas Anda."},
                status=status.HTTP_404_NOT_FOUND,
            )

        if not (surat_req.ai_original_draft or "").strip():
            return Response(
                {"error": "Surat ini tidak memiliki draf asli buatan AI untuk dibandingkan."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        edited_draft = str(request.data.get("edited_draft") or "").strip()
        if not edited_draft:
            return Response(
                {"error": "Teks draf penyesuaian wajib diisi."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from .agents.memory_agent import AgenticMemoryAgent

        mem_agent = AgenticMemoryAgent()
        memory_record = mem_agent.record_feedback_memory(
            surat_request=surat_req,
            ai_original_draft=surat_req.ai_original_draft,
            final_approved_content=edited_draft,
            allow_heuristic_fallback=True,
        )

        if memory_record is None:
            return Response(
                {
                    "status": "no_significant_change",
                    "learned": False,
                    "message": "Tidak terdeteksi perubahan redaksional yang signifikan dari draf asli AI untuk dijadikan aturan baru.",
                },
                status=status.HTTP_200_OK,
            )

        memory_record.reference_draft = edited_draft
        memory_record.save(update_fields=["reference_draft"])

        SuratAuditLog.objects.create(
            surat_request=surat_req,
            action_id="MEM_CAL",
            action=f"AI_DRAFT_CALIBRATED_BY_{lecturer.id}"[:255],
        )

        return Response(
            {
                "status": "learned",
                "learned": True,
                "message": "Penyesuaian draf berhasil dipelajari ke AgentFeedbackMemory untuk generasi surat berikutnya.",
                "memory": AgentFeedbackMemorySerializer(memory_record).data,
            },
            status=status.HTTP_200_OK,
        )


class LecturerAiFeedbackMemoryListAPIView(APIView):
    """Daftar aturan AgentFeedbackMemory aktif/nonaktif untuk dikurasi dosen."""
    permission_classes = [permissions.IsAuthenticated]
    authentication_classes = [CustomJWTAuthentication]

    def get(self, request):
        try:
            lecturer = request.user.lecturer_profile
        except (Lecturer.DoesNotExist, AttributeError):
            return Response(
                {"error": "Hanya akun dosen/penanggung jawab yang dapat mengakses memori gaya bahasa AI."},
                status=status.HTTP_403_FORBIDDEN,
            )

        qs = _filter_memory_for_lecturer(
            AgentFeedbackMemory.objects.select_related("kode_surat").order_by("-created_at", "-id"),
            lecturer,
        )
        kode_surat = str(request.query_params.get("kode_surat") or "").strip().upper()
        if kode_surat:
            qs = qs.filter(kode_surat_id=kode_surat)

        return Response(AgentFeedbackMemorySerializer(qs[:50], many=True).data, status=status.HTTP_200_OK)


class LecturerAiFeedbackMemoryToggleAPIView(APIView):
    """Mengaktifkan atau menonaktifkan aturan gaya bahasa AI di AgentFeedbackMemory."""
    permission_classes = [permissions.IsAuthenticated]
    authentication_classes = [CustomJWTAuthentication]

    def patch(self, request, pk: int):
        try:
            lecturer = request.user.lecturer_profile
        except (Lecturer.DoesNotExist, AttributeError):
            return Response(
                {"error": "Hanya akun dosen/penanggung jawab yang dapat mengubah status aturan memori AI."},
                status=status.HTTP_403_FORBIDDEN,
            )

        mem = _filter_memory_for_lecturer(
            AgentFeedbackMemory.objects.select_related("kode_surat"),
            lecturer,
        ).filter(pk=pk).first()
        if not mem:
            return Response({"error": "Aturan memori AI tidak ditemukan."}, status=status.HTTP_404_NOT_FOUND)

        if "is_active" not in request.data:
            return Response({"error": "Field 'is_active' wajib dikirim."}, status=status.HTTP_400_BAD_REQUEST)

        raw_val = request.data.get("is_active")
        if isinstance(raw_val, bool):
            mem.is_active = raw_val
        elif isinstance(raw_val, str):
            mem.is_active = raw_val.strip().lower() in ("true", "1", "yes")
        else:
            mem.is_active = bool(raw_val)

        mem.save(update_fields=["is_active"])
        return Response(AgentFeedbackMemorySerializer(mem).data, status=status.HTTP_200_OK)

