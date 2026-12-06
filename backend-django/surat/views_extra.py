import base64
import logging
import os
import re
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.http import HttpResponse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.clickjacking import xframe_options_exempt
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView
from accounts.authentication import CustomJWTAuthentication
from .models import ChatMessage, ChatThread, SuratRequest, SuratStatus
from .services.email_service import send_surat_via_gmail_admin
from .services.manual_handlers import resolve_official_approver
from .services import pdf_generator_safe
from .services.pdf_generator_safe import clean_letter_body_text, normalize_signature_mode
from .services.signature_storage import resolve_signature_path_and_uri, humanize_jabatan, clean_fakultas_name

logger = logging.getLogger(__name__)


def _issued_date_text(surat_req: SuratRequest) -> str:
    """Tanggal terbit surat bersifat tetap (waktu TTE/permohonan), tidak berubah tiap PDF dibuat ulang."""
    from .services.pdf_generator_safe import _BULAN_ID
    try:
        sig = surat_req.signatures.order_by("created_at").first()
    except Exception:
        sig = None
    moment = sig.created_at if sig else surat_req.created_at
    if moment is None:
        moment = timezone.now()
    if timezone.is_aware(moment):
        moment = timezone.localtime(moment)
    return f"{moment.day:02d} {_BULAN_ID[moment.month - 1]} {moment.year}"


def _allow_email_send(user_id, surat_id) -> bool:
    for key, limit in (
        (f"asura:mail:user:{user_id}", 10),
        (f"asura:mail:surat:{surat_id}", 5),
    ):
        if cache.add(key, 1, timeout=3600):
            continue
        try:
            if cache.incr(key) > limit:
                return False
        except ValueError:
            cache.add(key, 1, timeout=3600)
    return True


def _is_custom_surat(surat_req: SuratRequest) -> bool:
    kode = str(getattr(getattr(surat_req, "kode_surat", None), "kode_surat", "") or "")
    return kode.upper().startswith("CUSTOM")


def _user_owns_surat(user, surat_req: SuratRequest) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    requester_user = getattr(surat_req, "requester_user", None)
    if requester_user is not None and requester_user.pk == user.pk:
        return True
    student_user_id = getattr(getattr(surat_req, "student", None), "user_id", None)
    return student_user_id is not None and student_user_id == user.pk


def _user_can_view_surat(user, surat_req: SuratRequest) -> bool:
    if _user_owns_surat(user, surat_req):
        return True
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if hasattr(user, "lecturer_profile") and not _is_custom_surat(surat_req):
        if not getattr(settings, "REQUIRE_MANUAL_APPROVAL", False):
            from .views import _filter_non_custom_for_lecturer
            return _filter_non_custom_for_lecturer(
                SuratRequest.objects.filter(pk=surat_req.pk),
                user.lecturer_profile,
            ).exists()
        # Alur persetujuan manual: dosen hanya boleh melihat surat yang memang menunggu keputusannya.
        return surat_req.approvals.filter(approver=user.lecturer_profile).exists()
    return False


def _resolve_signer(surat_req: SuratRequest):
    """Resolve the approved official signer without trusting requester-supplied payload fields."""
    lec = None
    approved = surat_req.approvals.filter(status="APPROVED").select_related("approver__user").order_by("-step_order").first()
    if approved:
        lec = approved.approver
    if lec is None:
        requester = surat_req.requester_profile
        kode = getattr(getattr(surat_req, "kode_surat", None), "kode_surat", None)
        lec = resolve_official_approver(requester, kode)
    user = getattr(lec, "user", None)
    raw_jabatan = getattr(lec, "jabatan_struktural", None) if lec else None
    jab = (
        raw_jabatan[0]
        if isinstance(raw_jabatan, (list, tuple)) and raw_jabatan
        else raw_jabatan.strip()
        if isinstance(raw_jabatan, str)
        else ""
    )
    return (
        (surat_req.signer_nama_override or "").strip() or getattr(user, "nama", ""),
        (surat_req.signer_nip_override or "").strip() or getattr(user, "nip_nim", ""),
        jab,
    )


def _build_official_a4_html(surat_req: SuratRequest) -> str:
    requester = surat_req.requester_profile
    requester_user = surat_req.requester_user
    requester_nama = getattr(requester_user, "nama", None) or "-"
    requester_id = surat_req.requester_identifier or "-"
    is_lecturer = surat_req.requester_role == "LECTURER"
    prodi_nama = getattr(surat_req.requester_prodi, "nama_prodi", None) or "-"
    fakultas_nama = clean_fakultas_name(getattr(surat_req.requester_fakultas, "nama_fakultas", None) or "-")
    semester_mhs = getattr(requester, "semester_aktif", "-")
    tahun_akademik = getattr(requester, "tahun_akademik", "-")
    jabatan_pemohon = ", ".join(getattr(requester, "jabatan_struktural", None) or []) if is_lecturer else ""
    nomor_resmi = surat_req.nomor_surat_resmi or "-"
    payload = surat_req.payload_data or {}
    nama_surat = str(payload.get("judul_surat") or surat_req.kode_surat.nama_surat or "SURAT KETERANGAN RESMI")
    id_word = "NIP" if is_lecturer else "NIM"
    raw_isi = (
        (surat_req.final_approved_content or "").strip()
        or (surat_req.ai_original_draft or "").strip()
        or f"Dengan ini menerangkan bahwa {requester_nama} ({id_word} {requester_id}) mengajukan {nama_surat}."
    )
    isi_html = clean_letter_body_text(raw_isi)
    paragraphs_html = "".join(
        f"<p style='text-align: justify; text-indent: 28px; margin: 0 0 10px 0; line-height: 1.55;'>{p.strip()}</p>"
        for p in isi_html.splitlines()
        if p.strip()
    ) or f"<p style='text-align: justify;'>{isi_html}</p>"
    tanggal_surat = _issued_date_text(surat_req)
    qr_url = surat_req.qr_verification_code or nomor_resmi
    from .services.pdf_generator_safe import _build_qr_img_html
    qr_img_html = _build_qr_img_html(qr_url)
    qr_token = str(qr_url).rstrip("/").split("/")[-1][:8].upper()
    signer_nama, signer_nip, signer_jabatan = _resolve_signer(surat_req)
    signature_mode = normalize_signature_mode(payload.get("_signature_mode"))
    if signature_mode == "wet":
        sig_uri = resolve_signature_path_and_uri(
            surat_id=surat_req.id,
            context_data={**payload, "manual_signature_data_uri": surat_req.manual_signature_data_uri or ""},
        )[1]
        right_sig_html = (
            f"<div style='margin:6px 0;'><img src='{sig_uri}' style='height:92px;max-width:230px;width:auto;' /></div>"
            if sig_uri
            else "<div style='height: 68px; line-height: 68px;'>&nbsp;</div>"
        )
    else:
        right_sig_html = (
            f"<div style='margin:6px 0;'>{qr_img_html}"
            f"<div style='font-family: monospace; font-size: 7.5pt; color: #333; margin-top: 2px;'>{qr_token}</div>"
            f"</div>"
        )
    from html import escape as _he

    def _e(v):
        return _he(str(v if v is not None else ""), quote=False)

    fakultas_upper_html = _e(fakultas_nama.upper())
    jabatan_signer_html = _e(humanize_jabatan(signer_jabatan, fakultas_nama))
    fakultas_nama = _e(fakultas_nama)
    requester_nama = _e(requester_nama)
    requester_id = _e(requester_id)
    prodi_nama = _e(prodi_nama)
    semester_mhs = _e(semester_mhs)
    tahun_akademik = _e(tahun_akademik)
    jabatan_pemohon = _e(jabatan_pemohon)
    nomor_resmi = _e(nomor_resmi)
    nama_surat = _e(nama_surat)
    signer_nama = _e(signer_nama)
    signer_nip = _e(signer_nip)
    pemohon_rows_html = (
        f"<tr><td style='width: 155px; padding: 2px 0;'>Nama</td><td style='width: 14px;'>:</td><td><b>{requester_nama}</b></td></tr>"
        f"<tr><td style='padding: 2px 0;'>NIP</td><td>:</td><td>{requester_id}</td></tr>"
        f"<tr><td style='padding: 2px 0;'>Program Studi</td><td>:</td><td>{prodi_nama}</td></tr>"
        f"<tr><td style='padding: 2px 0;'>Fakultas</td><td>:</td><td>{fakultas_nama}</td></tr>"
        + (f"<tr><td style='padding: 2px 0;'>Jabatan</td><td>:</td><td>{jabatan_pemohon}</td></tr>" if jabatan_pemohon else "")
        if is_lecturer
        else
        f"<tr><td style='width: 155px; padding: 2px 0;'>Nama Mahasiswa</td><td style='width: 14px;'>:</td><td><b>{requester_nama}</b></td></tr>"
        f"<tr><td style='padding: 2px 0;'>NIM</td><td>:</td><td>{requester_id}</td></tr>"
        f"<tr><td style='padding: 2px 0;'>Program Studi</td><td>:</td><td>{prodi_nama}</td></tr>"
        f"<tr><td style='padding: 2px 0;'>Fakultas</td><td>:</td><td>{fakultas_nama}</td></tr>"
        f"<tr><td style='padding: 2px 0;'>Semester / T.A.</td><td>:</td><td>{semester_mhs} / {tahun_akademik}</td></tr>"
    )
    return f"""<!DOCTYPE html>
<html lang="id">
<head>
<meta charset="UTF-8">
<style>
  @page {{ size: A4 portrait; margin: 18mm 20mm; }}
  html, body {{
    width: 210mm;
    min-height: 297mm;
    margin: 0 auto;
    padding: 16mm 18mm;
    box-sizing: border-box;
    font-family: 'Times New Roman', Times, serif;
    font-size: 11.5pt;
    line-height: 1.5;
    color: #000000;
    background: #ffffff;
  }}
  table {{ width: 100%; border-collapse: collapse; }}
  td {{ vertical-align: top; }}
</style>
</head>
<body>
  <div style="text-align: center; border-bottom: 3px double #000; padding-bottom: 8px; margin-bottom: 16px;">
    <div style="font-size: 12pt; font-weight: bold;">KEMENTERIAN AGAMA REPUBLIK INDONESIA</div>
    <div style="font-size: 13.5pt; font-weight: bold;">UNIVERSITAS ISLAM NEGERI SUNAN KALIJAGA</div>
    <div style="font-size: 12pt; font-weight: bold;">FAKULTAS {fakultas_upper_html}</div>
    <div style="font-size: 9pt;">Jl. Marsda Adisucipto Yogyakarta 55281 | Laman: www.uin-suka.ac.id</div>
  </div>
  <div style="text-align: center; margin: 14px 0 18px 0;">
    <div style="font-size: 12.5pt; font-weight: bold; text-decoration: underline; text-transform: uppercase;">{nama_surat}</div>
    <div style="font-size: 11pt; margin-top: 2px;">Nomor: {nomor_resmi}</div>
  </div>
  <p style="margin: 0 0 6px 0;">Yang bertanda tangan di bawah ini:</p>
  <table style="margin-bottom: 12px;">
    <tr><td style="width: 155px; padding: 2px 0;">Nama</td><td style="width: 14px;">:</td><td><b>{signer_nama}</b></td></tr>
    <tr><td style="padding: 2px 0;">NIP</td><td>:</td><td>{signer_nip}</td></tr>
    <tr><td style="padding: 2px 0;">Jabatan</td><td>:</td><td>{jabatan_signer_html}</td></tr>
    <tr><td style="padding: 2px 0;">Instansi</td><td>:</td><td>UIN Sunan Kalijaga Yogyakarta</td></tr>
  </table>
  <p style="margin: 0 0 6px 0;">Dengan ini menerangkan bahwa:</p>
  <table style="margin-bottom: 14px;">
    {pemohon_rows_html}
  </table>
  <div style="margin-top: 8px;">{paragraphs_html}</div>
  <p style="margin: 12px 0 22px 0; text-indent: 28px; text-align: justify;">
    Demikian surat ini dibuat dengan sebenarnya untuk dapat dipergunakan sebagaimana mestinya.
  </p>
  <table style="margin-top: 10px;">
    <tr>
      <td style="width: 48%; padding-right: 16px; vertical-align: bottom;"></td>
      <td style="width: 52%; padding-left: 24px; text-align: left;">
        <div>Yogyakarta, {tanggal_surat}</div>
        <div>{jabatan_signer_html},</div>
        {right_sig_html}
        <div style="font-weight: bold; text-decoration: underline;">{signer_nama}</div>
        <div style="font-size: 10.5pt;">NIP. {signer_nip}</div>
      </td>
    </tr>
  </table>
</body>
</html>"""


def _regenerate_official_pdf_for_request(surat_req: SuratRequest) -> str:
    requester = surat_req.requester_profile
    requester_user = surat_req.requester_user
    requester_nama = getattr(requester_user, "nama", None) or "-"
    requester_id = surat_req.requester_identifier or "-"
    is_lecturer = surat_req.requester_role == "LECTURER"
    prodi_nama = getattr(surat_req.requester_prodi, "nama_prodi", None) or "-"
    fakultas_nama = clean_fakultas_name(getattr(surat_req.requester_fakultas, "nama_fakultas", None) or "-")
    nomor_resmi = surat_req.nomor_surat_resmi or "-"
    id_word = "NIP" if is_lecturer else "NIM"
    pdata = surat_req.payload_data or {}
    effective_content = (
        (surat_req.final_approved_content or "").strip()
        or (surat_req.ai_original_draft or "").strip()
        or f"Dengan ini menerangkan bahwa {requester_nama} ({id_word} {requester_id}) mengajukan {surat_req.kode_surat.nama_surat}."
    )
    signer_nama, signer_nip, signer_jabatan = _resolve_signer(surat_req)
    return pdf_generator_safe.generate_and_save_official_pdf(
        {
            "id": surat_req.id,
            "surat_request_id": surat_req.id,
            "kode_surat": surat_req.kode_surat.kode_surat,
            "is_custom_personal": _is_custom_surat(surat_req),
            "requester_role": surat_req.requester_role,
            "jabatan_pemohon": ", ".join(getattr(requester, "jabatan_struktural", None) or []) if is_lecturer else "",
            "nomor_surat": nomor_resmi,
            "nama_surat": pdata.get("judul_surat") or surat_req.kode_surat.nama_surat,
            "nama_mahasiswa": requester_nama,
            "nim": requester_id,
            "program_studi": prodi_nama,
            "fakultas": fakultas_nama,
            "semester_aktif": getattr(requester, "semester_aktif", "") if requester else "",
            "tahun_akademik": getattr(requester, "tahun_akademik", "") if requester else "",
            "final_approved_content": effective_content,
            "isi_surat": effective_content,
            "payload": pdata,
            "signature_mode": normalize_signature_mode(pdata.get("_signature_mode")),
            "qr_verification_code": surat_req.qr_verification_code or nomor_resmi,
            "tanggal_surat": _issued_date_text(surat_req),
            "manual_signature_data_uri": surat_req.manual_signature_data_uri or "",
            "nama_penandatangan": signer_nama,
            "nip_penandatangan": signer_nip,
            "jabatan_penandatangan": signer_jabatan,
        }
    )


def _ensure_pdf_on_disk(surat_req: SuratRequest) -> str:
    pdf_dir = os.path.join(settings.BASE_DIR, "media", "generated_pdf")
    os.makedirs(pdf_dir, exist_ok=True)
    target_pdf = os.path.join(pdf_dir, f"surat_{surat_req.id}.pdf")
    if not (os.path.exists(target_pdf) and os.path.getsize(target_pdf) > 0):
        _regenerate_official_pdf_for_request(surat_req)
    return target_pdf
def _append_chat_feedback(surat_req: SuratRequest, text: str) -> None:
    try:
        thread = getattr(surat_req, "chat_thread", None)
        if thread is None:
            thread = ChatThread.objects.filter(surat_requests=surat_req).order_by("-updated_at").first()
        if thread is not None:
            ChatMessage.objects.create(
                thread=thread,
                sender="assistant",
                message=text,
            )
    except Exception as exc:
        logger.warning(
            "Gagal menambahkan pesan umpan balik chat untuk surat_request=%s: %s",
            getattr(surat_req, "id", None),
            exc,
        )


def _build_pdf_preview_response(request, pk: int, attachment: bool = False):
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
            "kode_surat",
        )
        .filter(pk=pk)
        .first()
    )
    if not surat_req:
        return Response({"error": "Surat tidak ditemukan."}, status=status.HTTP_404_NOT_FOUND)
    if not _user_can_view_surat(request.user, surat_req):
        return Response(
            {"error": "Anda tidak memiliki izin untuk mengakses dokumen surat ini."},
            status=status.HTTP_403_FORBIDDEN,
        )
    target_pdf = _ensure_pdf_on_disk(surat_req)
    nomor_clean = str(surat_req.nomor_surat_resmi or f"req_{pk}").replace("/", "_")
    with open(target_pdf, "rb") as f_pdf:
        pdf_bytes = f_pdf.read()
    if request.query_params.get("encoding") == "base64" or request.query_params.get("as_base64") == "1":
        return Response(
            {
                "pdf_base64": base64.b64encode(pdf_bytes).decode("ascii"),
                "print_html": _build_official_a4_html(surat_req),
                "filename": f"surat_{nomor_clean}.pdf",
            },
            status=status.HTTP_200_OK,
        )
    resp = HttpResponse(pdf_bytes, content_type="application/pdf")
    disposition = "attachment" if attachment else "inline"
    resp["Content-Disposition"] = f'{disposition}; filename="surat_{nomor_clean}.pdf"'
    resp["Content-Security-Policy"] = "frame-ancestors 'self' http://localhost:* http://127.0.0.1:*"
    return resp


@method_decorator(xframe_options_exempt, name="dispatch")
class SuratPreviewPdfAPIView(APIView):
    authentication_classes = [CustomJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk: int):
        return _build_pdf_preview_response(request, pk, attachment=False)


class SuratDownloadPdfAPIView(APIView):
    authentication_classes = [CustomJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk: int):
        return _build_pdf_preview_response(request, pk, attachment=True)


class SuratMarkPrintedAPIView(APIView):
    authentication_classes = [CustomJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk: int):
        surat_req = SuratRequest.objects.select_related(
            "kode_surat",
            "student",
            "student__user",
            "student__prodi",
            "student__fakultas",
            "requester_lecturer",
            "requester_lecturer__user",
            "requester_lecturer__prodi",
            "requester_lecturer__fakultas",
        ).filter(pk=pk).first()
        if not surat_req:
            return Response({"error": "Surat tidak ditemukan."}, status=status.HTTP_404_NOT_FOUND)
        if not _user_owns_surat(request.user, surat_req):
            return Response(
                {"error": "Anda tidak memiliki izin untuk mencetak dokumen surat ini."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if not _is_custom_surat(surat_req) and surat_req.status not in (
            SuratStatus.APPROVED,
            SuratStatus.SENT,
            SuratStatus.PRINTED,
        ):
            return Response(
                {"error": "Surat resmi belum disetujui sehingga belum siap dicetak."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        _ensure_pdf_on_disk(surat_req)
        surat_req.status = SuratStatus.PRINTED
        surat_req.save(update_fields=["status"])
        _append_chat_feedback(
            surat_req,
            f"🖨️ Dokumen resmi **{surat_req.kode_surat.nama_surat}** "
            f"(No. `{surat_req.nomor_surat_resmi or surat_req.id}`) telah dicetak ke printer.",
        )
        return Response(
            {
                "status": "PRINTED",
                "message": "Dokumen resmi telah dicetak ke printer.",
            },
            status=status.HTTP_200_OK,
        )


class SuratDeliverEmailAPIView(APIView):
    authentication_classes = [CustomJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk: int):
        surat_req = SuratRequest.objects.select_related(
            "kode_surat",
            "student",
            "student__user",
            "student__prodi",
            "student__fakultas",
            "requester_lecturer",
            "requester_lecturer__user",
            "requester_lecturer__prodi",
            "requester_lecturer__fakultas",
        ).filter(pk=pk).first()
        if not surat_req:
            return Response({"error": "Surat tidak ditemukan."}, status=status.HTTP_404_NOT_FOUND)
        if not _user_owns_surat(request.user, surat_req):
            return Response(
                {"error": "Anda tidak memiliki izin untuk mengirim dokumen surat ini."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if not _is_custom_surat(surat_req) and surat_req.status not in (
            SuratStatus.APPROVED,
            SuratStatus.SENT,
            SuratStatus.PRINTED,
        ):
            return Response(
                {"error": "Surat resmi belum disetujui sehingga belum dapat dikirim ke email."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        recipient_email = str(request.data.get("recipient_email") or "").strip()
        if not recipient_email:
            return Response({"error": "Alamat email tujuan wajib diisi."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            if len(recipient_email) > 254 or re.search(r"[\s,;<>]", recipient_email):
                raise ValidationError("invalid")
            validate_email(recipient_email)
        except ValidationError:
            return Response({"error": "Alamat email tujuan tidak valid."}, status=status.HTTP_400_BAD_REQUEST)
        if not _allow_email_send(request.user.pk, surat_req.pk):
            return Response(
                {"error": "Terlalu banyak pengiriman email. Coba lagi dalam beberapa menit."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
        target_pdf = _ensure_pdf_on_disk(surat_req)
        id_word = "NIP" if surat_req.requester_role == "LECTURER" else "NIM"
        requester_nama = getattr(surat_req.requester_user, "nama", None) or "-"
        requester_id = surat_req.requester_identifier or "-"
        # Label "ASURA Created" diganti nama lengkap aplikasi pada email; NIM/NIP kosong (akun umum) tidak ditampilkan.
        nama_surat_email = str(surat_req.kode_surat.nama_surat or "").replace(
            "ASURA Created", "ASURA - Auto Surat Reasoning Agent"
        )
        subject = f"Dokumen Resmi: {nama_surat_email} ({surat_req.nomor_surat_resmi or surat_req.id})"
        id_part = f" ({id_word}: {requester_id})" if str(requester_id).strip() not in ("", "-") else ""
        body = (
            f"Yth. Penerima,\n\n"
            f"Berikut kami lampirkan dokumen resmi {nama_surat_email} "
            f"atas nama {requester_nama}{id_part}.\n\n"
            f"Terima kasih,\nASURA - Auto Surat Reasoning Agent"
        )
        if _is_custom_surat(surat_req):
            judul = str((surat_req.payload_data or {}).get("judul_surat") or "").strip()
            if judul.lower().startswith("surat "):
                judul = judul[6:].strip()
            if judul:
                body = (
                    "Yth. Penerima,\n\n"
                    f"Berikut kami lampirkan dokumen Surat {judul}\n\n"
                    "Terima kasih,\nASURA - Auto Surat Reasoning Agent"
                )
        # Surat resmi kampus dikirim atas nama ASURA; surat mandiri dikirim atas nama pembuat surat (Reply-To ke emailnya).
        sender_name = None
        reply_to = None
        if _is_custom_surat(surat_req):
            owner_name = str(requester_nama or "").strip()
            owner_email = str(getattr(surat_req.requester_user, "email", "") or "").strip()
            if owner_name and owner_name != "-":
                sender_name = f"{owner_name} (via ASURA)"
            if owner_email:
                reply_to = owner_email
        res = send_surat_via_gmail_admin(
            recipient_email=recipient_email,
            subject=subject,
            body_message=body,
            pdf_path=target_pdf,
            sender_name=sender_name,
            reply_to=reply_to,
        )
        if res.get("status") != "SUCCESS":
            return Response(
                {"error": res.get("message", "Gagal mengirim email.")},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        surat_req.status = SuratStatus.SENT
        surat_req.target_destination_address = recipient_email
        surat_req.save(update_fields=["status", "target_destination_address"])
        _append_chat_feedback(
            surat_req,
            f"✉️ Dokumen resmi **{surat_req.kode_surat.nama_surat}** "
            f"(No. `{surat_req.nomor_surat_resmi or surat_req.id}`) berhasil dikirim ke email **{recipient_email}**.",
        )
        return Response(
            {
                "status": "SENT",
                "message": f"Dokumen berhasil dikirim ke {recipient_email}.",
            },
            status=status.HTTP_200_OK,
        )


class SuratUploadSignatureAPIView(APIView):
    authentication_classes = [CustomJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk: int):
        from .services.signature_storage import save_request_signature_file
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
        ).filter(pk=pk).first()
        if not surat_req:
            return Response({"error": "Surat tidak ditemukan."}, status=status.HTTP_404_NOT_FOUND)
        if not _user_owns_surat(request.user, surat_req):
            return Response(
                {"error": "Anda tidak memiliki izin untuk mengunggah tanda tangan pada surat ini."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if not _is_custom_surat(surat_req):
            return Response(
                {"error": "Unggah tanda tangan hanya tersedia untuk surat mandiri. Surat resmi kampus ditandatangani pejabat berwenang."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        sig_file = request.FILES.get("signature_image") or request.FILES.get("file")
        data_uri = str(request.data.get("signature_data_uri") or "")
        if (sig_file is not None and getattr(sig_file, "size", 0) > 2 * 1024 * 1024) or len(data_uri) > 3_000_000:
            return Response(
                {"error": "Ukuran gambar tanda tangan maksimal 2 MB."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        saved_path = save_request_signature_file(
            surat_id=surat_req.id,
            uploaded_file=sig_file,
            data_uri=data_uri,
        )
        if not saved_path:
            return Response(
                {"error": "File gambar tanda tangan tidak valid."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        pdata = dict(surat_req.payload_data or {})
        pdata["_manual_signature_path"] = saved_path
        surat_req.payload_data = pdata
        try:
            with open(saved_path, "rb") as f_sig:
                surat_req.manual_signature_data_uri = "data:image/png;base64," + base64.b64encode(f_sig.read()).decode("ascii")
        except OSError:
            pass
        surat_req.save(update_fields=["payload_data", "manual_signature_data_uri"])
        _regenerate_official_pdf_for_request(surat_req)
        return Response(
            {
                "status": "OK",
                "message": "Tanda tangan berhasil dipasang ke dokumen PDF.",
            },
            status=status.HTTP_200_OK,
        )


class SuratSignatureModeAPIView(APIView):
    authentication_classes = [CustomJWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def _handle(self, request, pk: int):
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
        ).filter(pk=pk).first()
        if not surat_req:
            return Response({"error": "Surat tidak ditemukan."}, status=status.HTTP_404_NOT_FOUND)
        if not _user_owns_surat(request.user, surat_req):
            return Response(
                {"error": "Anda tidak memiliki izin untuk mengubah mode tanda tangan surat ini."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if _is_custom_surat(surat_req):
            return Response(
                {"error": "Mode barcode/TTD basah hanya berlaku untuk surat resmi kampus."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if surat_req.status not in (
            SuratStatus.APPROVED,
            SuratStatus.SENT,
            SuratStatus.PRINTED,
        ):
            return Response(
                {"error": "Surat resmi belum diterbitkan sehingga mode tanda tangan belum dapat diubah."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        raw_mode = str(request.data.get("signature_mode") or "").strip().lower()
        if raw_mode not in ("barcode", "wet"):
            return Response(
                {"error": "Mode tanda tangan harus 'barcode' atau 'wet'."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        pdata = dict(surat_req.payload_data or {})
        pdata["_signature_mode"] = raw_mode
        surat_req.payload_data = pdata
        surat_req.save(update_fields=["payload_data"])
        _regenerate_official_pdf_for_request(surat_req)
        return Response(
            {
                "status": "OK",
                "signature_mode": raw_mode,
                "message": (
                    "Mode tanda tangan diubah ke Barcode (QR Code)."
                    if raw_mode == "barcode"
                    else "Mode tanda tangan diubah ke Tanda Tangan Basah."
                ),
            },
            status=status.HTTP_200_OK,
        )

    def post(self, request, pk: int):
        return self._handle(request, pk)

    def patch(self, request, pk: int):
        return self._handle(request, pk)
