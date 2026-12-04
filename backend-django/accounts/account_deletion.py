import uuid

from django.db import transaction
from django.db.models import Q

from accounts.models import AdminAuditEvent, User
from surat.models import SuratAttachment, SuratRequest, SuratStatus

ADMIN_DELETE_CONFIRMATION = "HAPUS PERMANEN"
SELF_DELETE_CONFIRMATION = "HAPUS AKUN"
ISSUED_STATUSES = {
    SuratStatus.APPROVED,
    SuratStatus.SENT,
    SuratStatus.PRINTED,
}
PERSONAL_METADATA_KEYS = {
    "email",
    "google_sub",
    "nama",
    "name",
    "nim",
    "nip_nim",
    "phone",
    "username",
}


class AccountDeletionError(Exception):
    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.status_code = status_code


def _redact_personal_metadata(value):
    if isinstance(value, dict):
        return {
            key: _redact_personal_metadata(item)
            for key, item in value.items()
            if str(key).casefold() not in PERSONAL_METADATA_KEYS
        }
    if isinstance(value, list):
        return [_redact_personal_metadata(item) for item in value]
    return value


def _erase_unissued_request_content(requests):
    personal_fields = (
        "payload_data",
        "user_prompt_context",
        "ai_original_draft",
        "final_approved_content",
        "revision_notes",
        "target_destination_address",
        "file_pdf_url",
        "qr_verification_code",
        "signer_nama_override",
        "signer_nip_override",
        "manual_signature_data_uri",
        "chosen_destination",
    )
    issued_ids = requests.filter(status__in=ISSUED_STATUSES).values("pk")
    drafts = requests.exclude(pk__in=issued_ids)
    redacted_fields = {
        field: [] if field == "revision_notes" else {} if field == "payload_data" else None
        for field in personal_fields
    }
    drafts.update(**redacted_fields)
    SuratAttachment.objects.filter(surat_request__in=drafts).delete()


@transaction.atomic
def permanently_delete_account(*, user_id: str, actor: User, action: str, reason: str) -> None:
    active_admin_ids = list(
        User.objects.select_for_update()
        .filter(role="ADMIN", is_active=True)
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    user = User.objects.select_for_update().filter(pk=user_id).first()
    if user is None:
        raise AccountDeletionError("Akun tidak ditemukan.", 404)
    if user.role == "ADMIN" and user.is_active and len(active_admin_ids) <= 1:
        raise AccountDeletionError("Admin aktif terakhir tidak dapat dihapus.", 400)

    deleted_reference = f"DELETED-{uuid.uuid4().hex}"
    account_requests = SuratRequest.objects.filter(
        Q(account_user=user)
        | Q(student__user=user)
        | Q(requester_lecturer__user=user)
    ).distinct()
    _erase_unissued_request_content(account_requests)

    target_events = AdminAuditEvent.objects.filter(target_type="USER", target_id=user.pk)
    for event in target_events.iterator():
        event.target_id = deleted_reference
        event.metadata = _redact_personal_metadata(event.metadata)
        event.save(update_fields=["target_id", "metadata"])

    AdminAuditEvent.objects.create(
        actor=actor,
        target_type="USER",
        target_id=deleted_reference,
        action=action,
        reason=reason,
        metadata={"role": user.role, "account_origin": user.account_origin},
    )
    user.delete()
