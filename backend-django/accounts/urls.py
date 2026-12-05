from django.urls import path
from .views import ChangeOwnPasswordAPIView, LoginAPIView, GetMeAPIView, LogoutAPIView, SelfDeleteAccountAPIView, TokenRefreshAPIView
from .register_views import RegisterAPIView, RegisterLookupAPIView
from .otp_registration import RegistrationOtpRequestAPIView, RegistrationOtpVerifyAPIView
from .admin_views import (
    AdminAuditEventListAPIView,
    AdminDepartmentSignatoryAPIView,
    AdminEligibilityAttemptListAPIView,
    AdminFacultySignatoryAPIView,
    AdminLecturerListAPIView,
    AdminOverviewAPIView,
    AdminRegistrationListAPIView,
    AdminSeedCleanupAPIView,
    AdminSuratListAPIView,
    AdminSuratLifecycleAPIView,
    AdminUserDetailAPIView,
)
from .student_link import GoogleStudentLinkAPIView
from .sia_sync import SiaCaptchaStartAPIView, SiaSyncExecuteAPIView
from .google_auth import (
    GoogleCallbackAPIView,
    GoogleDesktopCallbackAPIView,
    GoogleDesktopLoginStartAPIView,
    GoogleDesktopTicketExchangeAPIView,
    GoogleLoginAPIView,
)

urlpatterns = [
    path('google/login/', GoogleLoginAPIView.as_view(), name='google-login'),
    path('google/callback/', GoogleCallbackAPIView.as_view(), name='google-callback'),
    path('google/desktop/start/', GoogleDesktopLoginStartAPIView.as_view(), name='google-desktop-start'),
    path('google/desktop/callback/', GoogleDesktopCallbackAPIView.as_view(), name='google-desktop-callback'),
    path('google/desktop/exchange/', GoogleDesktopTicketExchangeAPIView.as_view(), name='google-desktop-exchange'),
    path('google/student-link/', GoogleStudentLinkAPIView.as_view(), name='google-student-link'),
    path('login/', LoginAPIView.as_view(), name='api-login'),
    path('logout/', LogoutAPIView.as_view(), name='api-logout'),
    path('token/refresh/', TokenRefreshAPIView.as_view(), name='api-token-refresh'),
    path('register/', RegisterAPIView.as_view(), name='api-register'),
    path('register/lookup/', RegisterLookupAPIView.as_view(), name='api-register-lookup'),
    path('register/otp/request/', RegistrationOtpRequestAPIView.as_view(), name='api-register-otp-request'),
    path('register/otp/verify/', RegistrationOtpVerifyAPIView.as_view(), name='api-register-otp-verify'),
    path('admin/overview/', AdminOverviewAPIView.as_view(), name='api-admin-overview'),
    path('admin/registrations/', AdminRegistrationListAPIView.as_view(), name='api-admin-registrations'),
    path('admin/seed-cleanup/', AdminSeedCleanupAPIView.as_view(), name='api-admin-seed-cleanup'),
    path('admin/users/<str:user_id>/', AdminUserDetailAPIView.as_view(), name='api-admin-user'),
    path('admin/lecturers/', AdminLecturerListAPIView.as_view(), name='api-admin-lecturers'),
    path('admin/lecturers/<str:lecturer_id>/', AdminLecturerListAPIView.as_view(), name='api-admin-lecturer'),
    path('admin/faculty-signatories/', AdminFacultySignatoryAPIView.as_view(), name='api-admin-faculty-signatories'),
    path('admin/faculty-signatories/<str:faculty_id>/', AdminFacultySignatoryAPIView.as_view(), name='api-admin-faculty-signatory'),
    path('admin/department-signatories/<str:department_id>/', AdminDepartmentSignatoryAPIView.as_view(), name='api-admin-department-signatory'),
    path('admin/surat/<str:mode>/', AdminSuratListAPIView.as_view(), name='api-admin-surat-list'),
    path('admin/surat/<int:surat_id>/lifecycle/', AdminSuratLifecycleAPIView.as_view(), name='api-admin-surat-lifecycle'),
    path('admin/eligibility-denials/', AdminEligibilityAttemptListAPIView.as_view(), name='api-admin-eligibility-denials'),
    path('admin/audit-events/', AdminAuditEventListAPIView.as_view(), name='api-admin-audit-events'),
    path('me/', GetMeAPIView.as_view(), name='api-get-me'),
    path('me/sia/captcha/', SiaCaptchaStartAPIView.as_view(), name='api-sia-captcha'),
    path('me/sia/sync/', SiaSyncExecuteAPIView.as_view(), name='api-sia-sync'),
    path('me/password/', ChangeOwnPasswordAPIView.as_view(), name='api-change-own-password'),
    path('me/delete/', SelfDeleteAccountAPIView.as_view(), name='api-delete-own-account'),
]
