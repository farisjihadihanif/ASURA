import re

from django.contrib.auth.hashers import make_password
from django.db import transaction
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from .campus_master import parse_nim
from .models import Lecturer, Student, User

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _is_claimed(user: User) -> bool:
    """Akun master data belum diklaim selama password-nya masih berupa hash 'tidak dapat dipakai' (diawali '!')."""
    return bool(user.password) and not user.password.startswith("!")


def _profile_payload(user: User) -> dict:
    if user.role == "STUDENT":
        st = Student.objects.filter(user=user).select_related("fakultas", "prodi").first()
        if not st:
            return {}
        info = parse_nim(st.nim) or {}
        return {
            "nama": user.nama,
            "role": "STUDENT",
            "nip_nim": user.nip_nim,
            "fakultas": st.fakultas.nama_fakultas,
            "prodi": st.prodi.nama_prodi,
            "angkatan": 2000 + info["angkatan"] if info else st.tahun_masuk,
            "semester_aktif": st.semester_aktif,
        }
    lec = Lecturer.objects.filter(user=user).select_related("fakultas", "prodi").first()
    if not lec:
        return {}
    return {
        "nama": user.nama,
        "role": "LECTURER",
        "nip_nim": user.nip_nim,
        "fakultas": lec.fakultas.nama_fakultas,
        "prodi": lec.prodi.nama_prodi,
        "jabatan": (lec.jabatan_struktural or [None])[0] or "Dosen",
    }


class RegisterLookupAPIView(APIView):
    """Deprecated legacy endpoint; registration no longer uses workbook lookups."""

    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        return Response(
            {"status": "error", "message": "Lookup data master tidak lagi digunakan. Daftar melalui verifikasi OTP."},
            status=status.HTTP_410_GONE,
        )


class RegisterAPIView(APIView):
    """Deprecated password-only registration endpoint."""

    authentication_classes = []
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        return Response(
            {"status": "error", "message": "Pendaftaran sekarang memerlukan verifikasi OTP."},
            status=status.HTTP_410_GONE,
        )

