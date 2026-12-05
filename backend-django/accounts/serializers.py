from rest_framework import serializers


class LoginSerializer(serializers.Serializer):
    identifier = serializers.CharField(required=False, allow_blank=True)
    username = serializers.CharField(required=False, allow_blank=True)
    email = serializers.CharField(required=False, allow_blank=True)
    nip_nim = serializers.CharField(required=False, allow_blank=True)
    password = serializers.CharField(required=True, write_only=True)

    def validate(self, attrs):
        raw_identifier = (
            attrs.get("identifier")
            or attrs.get("username")
            or attrs.get("email")
            or attrs.get("nip_nim")
            or ""
        ).strip()
        if not raw_identifier:
            raise serializers.ValidationError(
                {"identifier": ["Email atau username wajib diisi."]}
            )
        attrs["identifier"] = raw_identifier
        return attrs


class StandardErrorResponseSerializer(serializers.Serializer):
    status = serializers.CharField(default="error")
    message = serializers.CharField(default="Terjadi kesalahan.")
    errors = serializers.DictField(
        child=serializers.ListField(child=serializers.CharField()),
        default={"field": ["Pesan error di sini."]},
    )


class UserInfoSerializer(serializers.Serializer):
    id = serializers.CharField(default="user-id")
    nama = serializers.CharField(default="Budi Santoso")
    username = serializers.CharField(required=False, allow_blank=True, default="budi.santoso")
    nip_nim = serializers.CharField(required=False, allow_blank=True, default="")
    role = serializers.CharField(default="STUDENT")
    email = serializers.EmailField(required=False, allow_blank=True)


class LoginResponseSuccessSerializer(serializers.Serializer):
    status = serializers.CharField(default="success")
    message = serializers.CharField(default="Login berhasil")
    access = serializers.CharField(default="eyJhbGciOi...")
    refresh = serializers.CharField(default="eyJhbGciOi...")
    user = UserInfoSerializer()


class GetMeResponseSerializer(serializers.Serializer):
    id = serializers.CharField(default="user-id")
    nama = serializers.CharField(default="Budi Santoso")
    username = serializers.CharField(required=False, allow_blank=True, default="budi.santoso")
    nip_nim = serializers.CharField(required=False, allow_blank=True, default="")
    role = serializers.CharField(default="STUDENT")
    email = serializers.EmailField(required=False, allow_blank=True)
    campus_documents_enabled = serializers.BooleanField(required=False)
    profile = serializers.DictField(
        help_text="Berisi objek profil sesuai role (Student/Lecturer) atau {} jika kosong",
        default={
            "nim": "23106050031",
            "prodi": "Informatika",
            "fakultas": "Fakultas Sains dan Teknologi",
        },
    )


class LogoutRequestSerializer(serializers.Serializer):
    refresh = serializers.CharField(
        required=True,
        help_text="Refresh token yang akan dimasukkan ke blacklist",
    )


class LogoutSuccessSerializer(serializers.Serializer):
    message = serializers.CharField(default="Logout berhasil. Sesi telah diakhiri.")
    status = serializers.CharField(default="success")
