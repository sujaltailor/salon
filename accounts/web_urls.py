from django.urls import path

from . import web_views


urlpatterns = [
    path("sign-in/", web_views.sign_in, name="account-sign-in"),
    path("register/", web_views.register, name="account-register-page"),
    path("verify-email/", web_views.email_verification, name="web-email-verification"),
    path(
        "verify-email/resend/",
        web_views.resend_email_verification,
        name="web-email-verification-resend",
    ),
    path("password/forgot/", web_views.forgot_password, name="web-password-forgot"),
    path("password/reset/", web_views.password_reset, name="web-password-reset"),
    path("sign-out/", web_views.sign_out, name="account-sign-out"),
    path("account/", web_views.account_home, name="account-home"),
    path("account/profile/", web_views.profile_edit, name="account-profile-edit-page"),
    path(
        "account/password/",
        web_views.password_change,
        name="account-password-change-page",
    ),
]
