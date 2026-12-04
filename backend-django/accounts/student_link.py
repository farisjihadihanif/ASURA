from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .authentication import CustomJWTAuthentication
class GoogleStudentLinkAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    authentication_classes = [CustomJWTAuthentication]

    def post(self, request):
        return Response(
            {
                "status": "error",
                "message": "Hubungkan identitas mahasiswa melalui pendaftaran OTP email student UIN, bukan NIM dari data demo.",
            },
            status=status.HTTP_410_GONE,
        )
