import json
import logging
import urllib.error
import urllib.request
from django.conf import settings

logger = logging.getLogger(__name__)


class OtpDeliveryUnavailable(Exception):
    """Raised when OTP delivery cannot be completed."""


def _build_otp_html(code: str) -> str:
    digits = "".join(
        f'<td align="center" style="width:42px;height:50px;background:#f4f4f6;border:1px solid #e4e4e7;border-radius:10px;font-family:\'SFMono-Regular\',Consolas,Menlo,monospace;font-size:22px;font-weight:700;color:#111111;">{ch}</td>'
        for ch in code
    )
    return f"""<!DOCTYPE html>
<html lang="id">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1.0" />
  <title>Kode Verifikasi ASURA: {code}</title>
</head>
<body style="margin:0;padding:0;background-color:#f6f6f8;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#18181b;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background-color:#f6f6f8;padding:36px 16px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="max-width:480px;background-color:#ffffff;border:1px solid #e4e4e7;border-radius:14px;overflow:hidden;">
          <tr>
            <td style="padding:28px 32px 24px 32px;">
              <div style="font-size:12px;font-weight:700;letter-spacing:0.12em;text-transform:uppercase;color:#d76b3e;margin-bottom:10px;">
                ASURA · Auto Surat Reasoning Agent
              </div>
              <h1 style="margin:0 0 12px 0;font-size:20px;line-height:1.35;font-weight:700;color:#111111;">
                Kode verifikasi akun Anda
              </h1>
              <p style="margin:0 0 18px 0;font-size:14px;line-height:1.6;color:#52525b;">
                Gunakan kode OTP 6 digit di bawah ini untuk menyelesaikan verifikasi akun ASURA Anda:
              </p>

              <table role="presentation" cellspacing="6" cellpadding="0" border="0" style="margin:0 0 14px 0;">
                <tr>
                  {digits}
                </tr>
              </table>

              <div style="margin:0 0 20px 0;padding:10px 14px;background-color:#fafafa;border:1px dashed #d4d4d8;border-radius:8px;font-size:13px;color:#3f3f46;">
                Kode untuk disalin: <strong style="font-family:'SFMono-Regular',Consolas,Menlo,monospace;font-size:15px;letter-spacing:0.12em;color:#111111;user-select:all;-webkit-user-select:all;">{code}</strong>
              </div>

              <p style="margin:0;font-size:13px;line-height:1.55;color:#71717a;">
                Kode ini berlaku selama <strong style="color:#27272a;">5 menit</strong>. Jika Anda tidak merasa meminta kode ini, abaikan saja email ini.
              </p>
            </td>
          </tr>
          <tr>
            <td style="padding:14px 32px;background-color:#fafafa;border-top:1px solid #f4f4f5;font-size:12px;line-height:1.5;color:#a1a1aa;">
              Pesan otomatis dari sistem ASURA — jangan bagikan kode verifikasi kepada siapa pun.
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def _build_otp_text(code: str) -> str:
    return (
        f"Kode verifikasi ASURA: {code}\n"
        "Berlaku selama 5 menit. Jangan bagikan kode ini."
    )


def _send_via_brevo(recipient: str, code: str) -> None:
    api_key = str(getattr(settings, "BREVO_API_KEY", "") or "").strip()
    sender_email = str(
        getattr(settings, "DEFAULT_FROM_EMAIL", "")
        or getattr(settings, "BREVO_SENDER_EMAIL", "")
        or "asura.uinsuka@gmail.com"
    ).strip()
    sender_name = str(getattr(settings, "BREVO_SENDER_NAME", "ASURA UIN Sunan Kalijaga") or "ASURA UIN Sunan Kalijaga").strip()

    payload = json.dumps({
        "sender": {"name": sender_name, "email": sender_email},
        "to": [{"email": recipient}],
        "subject": f"Kode verifikasi ASURA: {code}",
        "htmlContent": _build_otp_html(code),
        "textContent": _build_otp_text(code),
    }).encode("utf-8")

    req = urllib.request.Request(
        "https://api.brevo.com/v3/smtp/email",
        data=payload,
        headers={
            "api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status not in (200, 201, 202):
                raise OtpDeliveryUnavailable("Gagal mengirim email verifikasi.")
    except urllib.error.HTTPError as exc:
        logger.warning("Brevo OTP send failed with status %s", exc.code)
        raise OtpDeliveryUnavailable("Gagal mengirim email verifikasi.") from exc
    except Exception as exc:
        logger.warning("Brevo OTP send error: %s", exc)
        raise OtpDeliveryUnavailable("Layanan pengiriman email sedang tidak tersedia.") from exc


def _send_via_resend(recipient: str, code: str) -> None:
    api_key = str(getattr(settings, "RESEND_API_KEY", "") or "").strip()
    sender_email = str(
        getattr(settings, "DEFAULT_FROM_EMAIL", "")
        or getattr(settings, "RESEND_FROM_EMAIL", "")
        or "onboarding@resend.dev"
    ).strip()

    payload = json.dumps({
        "from": sender_email,
        "to": [recipient],
        "subject": f"Kode verifikasi ASURA: {code}",
        "html": _build_otp_html(code),
        "text": _build_otp_text(code),
    }).encode("utf-8")

    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status not in (200, 201, 202):
                raise OtpDeliveryUnavailable("Gagal mengirim email verifikasi.")
    except Exception as exc:
        logger.warning("Resend OTP send error: %s", exc)
        raise OtpDeliveryUnavailable("Layanan pengiriman email sedang tidak tersedia.") from exc


def send_registration_otp(channel: str, recipient: str, code: str) -> None:
    if channel != "email":
        raise OtpDeliveryUnavailable("Pengiriman OTP hanya mendukung kanal email.")

    brevo_key = str(getattr(settings, "BREVO_API_KEY", "") or "").strip()
    resend_key = str(getattr(settings, "RESEND_API_KEY", "") or "").strip()

    if brevo_key:
        _send_via_brevo(recipient, code)
        return
    if resend_key:
        _send_via_resend(recipient, code)
        return

    if getattr(settings, "DEBUG", False):
        logger.info("[DEV OTP EMAIL] To=%s Code=%s", recipient, code)
        return

    raise OtpDeliveryUnavailable("Konfigurasi layanan email OTP belum diatur.")
