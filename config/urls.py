from django.conf import settings
from django.contrib import admin
from django.urls import include, path, re_path
from django.views.static import serve
from rest_framework.routers import SimpleRouter

import common.admin  # noqa: F401  Read-only admin registrations.
from accounts import views as accounts
from accounts import views_auth as auth
from audit.views import AuditLogViewSet
from common.dashboard import DashboardView
from common.views import DocsView, HealthView, SchemaView
from enrollments import views as enrollments
from files import views as files
from messaging import views as messaging
from subjects import views as subjects

router = SimpleRouter(use_regex_path=False)
router.register("me/files", accounts.MyFilesViewSet, "my-file")
router.register("me/subjects", subjects.MySubjectsViewSet, "my-subject")
router.register("me/lectures", subjects.MyLecturesViewSet, "my-lecture")
router.register("me/certificates", files.MyCertificatesViewSet, "my-certificate")
router.register("users", accounts.UserViewSet, "user")
router.register("categories", subjects.CategoryViewSet, "category")
router.register("subjects", subjects.SubjectViewSet, "subject")
router.register("enrollments", enrollments.EnrollmentViewSet, "enrollment")
router.register("messages", messaging.MessageViewSet, "message")
router.register("audit-log", AuditLogViewSet, "audit-log")

collection = {"get": "list", "post": "create"}

api = [
    path("auth/register/", auth.RegisterView.as_view()),
    path("auth/verify-email/", auth.VerifyEmailView.as_view()),
    path("auth/resend-otp/", auth.ResendOtpView.as_view()),
    path("auth/login/", auth.LoginView.as_view()),
    path("auth/refresh/", auth.RefreshView.as_view()),
    path("auth/logout/", auth.LogoutView.as_view()),
    path("auth/logout-all/", auth.LogoutAllView.as_view()),
    path("auth/password/forgot/", auth.ForgotPasswordView.as_view()),
    path("auth/password/verify-otp/", auth.VerifyResetOtpView.as_view()),
    path("auth/password/reset/", auth.ResetPasswordView.as_view()),
    path("auth/password/change/", auth.ChangePasswordView.as_view()),
    path("auth/email/change/", auth.ChangeEmailView.as_view()),
    path("auth/email/confirm/", auth.ConfirmEmailView.as_view()),
    path("auth/invitation/accept/", auth.AcceptInvitationView.as_view()),
    path("me/", accounts.MeView.as_view()),
    path("me/avatar/", accounts.AvatarView.as_view()),
    path("me/dashboard/", DashboardView.as_view()),
    path("profile-files/<uuid:pk>/download/", accounts.ProfileFileDownloadView.as_view()),
    path("subjects/<str:slug>/cover/", subjects.CoverView.as_view()),
    path("subjects/<str:slug>/publish/", subjects.PublishView.as_view()),
    path("subjects/<str:slug>/archive/", subjects.ArchiveView.as_view()),
    path("subjects/<str:slug>/teacher/", subjects.SubjectTeacherView.as_view()),
    path("subjects/<str:slug>/lectures/", subjects.SubjectLectureViewSet.as_view(collection)),
    path("subjects/<str:slug>/files/", files.SubjectFileViewSet.as_view(collection)),
    path("subjects/<str:slug>/subscribe/", enrollments.SubscribeView.as_view()),
    path("subjects/<str:slug>/leave/", enrollments.LeaveView.as_view()),
    path("subjects/<str:slug>/students/", enrollments.SubjectStudentViewSet.as_view(collection)),
    path(
        "subjects/<str:slug>/students/<uuid:user_id>/",
        enrollments.SubjectStudentViewSet.as_view({"delete": "destroy"}),
    ),
    path("subjects/<str:slug>/messages/", messaging.SendMessageView.as_view()),
    path("lectures/<uuid:pk>/", subjects.LectureView.as_view()),
    path("lectures/<uuid:pk>/cancel/", subjects.CancelLectureView.as_view()),
    path("files/<uuid:pk>/", files.SubjectFileView.as_view()),
    path("files/<uuid:pk>/download/", files.SubjectFileDownloadView.as_view()),
    path("download/", files.SignedDownloadView.as_view(), name="signed-download"),
    path("health/", HealthView.as_view()),
    path("schema/", SchemaView.as_view(), name="schema"),
    path("docs/", DocsView.as_view(url_name="schema"), name="docs"),
    path("", include(router.urls)),
]

urlpatterns = [path("api/v1/", include(api)), path(settings.ADMIN_URL, admin.site.urls)]
if not settings.USE_S3:
    # Avatars and covers only. Private files live outside this folder.
    urlpatterns.append(
        re_path(r"^media/(?P<path>.+)$", serve, {"document_root": settings.MEDIA_ROOT / "public"})
    )

handler404 = "common.exceptions.json_404"
handler500 = "common.exceptions.json_500"
