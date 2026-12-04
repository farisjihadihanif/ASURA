import requests
from django.conf import settings


class OtpDeliveryUnavailable(RuntimeError):
    pass


def send_registration_otp(*, channel: str, recipient: str, code: str) -> None:
    if channel == "email":
        from surat.services.email_service import send_surat_via_gmail_admin

        result = send_surat_via_gmail_admin(
            recipient_email=recipient,
            subject="Kode verifikasi akun ASURA",
            body_message=f"Kode verifikasi ASURA: {code}\nBerlaku selama 5 menit. Jangan bagikan kode ini.",
        )
        if result.get("status") != "SUCCESS":
            raise OtpDeliveryUnavailable("Layanan email OTP belum dikonfigurasi atau tidak tersedia.")
        return

    account_sid = str(getattr(settings, "TWILIO_ACCOUNT_SID", "") or "").strip()
    auth_token = str(getattr(settings, "TWILIO_AUTH_TOKEN", "") or "").strip()
    from_number = str(getattr(settings, "TWILIO_FROM_NUMBER", "") or "").strip()
    if not account_sid or not auth_token or not from_number:
        raise OtpDeliveryUnavailable("Layanan SMS OTP belum dikonfigurasi.")

    try:
        response = requests.post(
            f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Messages.json",
            auth=(account_sid, auth_token),
            data={
                "To": recipient,
                "From": from_number,
                "Body": f"Kode verifikasi ASURA: {code}. Berlaku 5 menit. Jangan bagikan kode ini.",
            },
            timeout=10,
        )
    except requests.RequestException as exc:
        raise OtpDeliveryUnavailable("Layanan SMS OTP sementara tidak tersedia.") from exc
    if not 200 <= response.status_code < 300:
        raise OtpDeliveryUnavailable("Layanan SMS OTP menolak pengiriman.")
