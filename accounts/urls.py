from django.urls import path

from . import views


urlpatterns = [
    path("csrf/", views.csrf_token, name="account-csrf-token"),
    path("register/", views.register, name="account-register"),
    path("verify-email/", views.verify_email, name="account-email-verification"),
    path("verify-email/resend/", views.resend_verification, name="account-email-resend"),
    path("login/", views.login_view, name="account-login"),
    path("logout/", views.logout_view, name="account-logout"),
    path("password/forgot/", views.forgot_password, name="account-password-forgot"),
    path("password/reset/", views.reset_password_view, name="account-password-reset"),
    path("password/change/", views.password_change, name="account-password-change"),
    path("profile/", views.profile_view, name="account-profile"),
    path("profile/update/", views.profile_update_view, name="account-profile-update"),
]
