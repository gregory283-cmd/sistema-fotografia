from django.urls import path

from . import views

urlpatterns = [
    path("admin/login", views.admin_login, name="admin-login"),
    path("admin/logout", views.admin_logout, name="admin-logout"),
    path("admin/passkeys/register/options", views.admin_passkey_registration_options, name="admin-passkey-registration-options"),
    path("admin/passkeys/register/verify", views.admin_passkey_registration_verify, name="admin-passkey-registration-verify"),
    path("admin/passkeys", views.admin_passkey_list, name="admin-passkey-list"),
    path("admin/passkeys/<int:passkey_id>", views.admin_passkey_delete, name="admin-passkey-delete"),
    path("admin/passkeys/authenticate/options", views.admin_passkey_authentication_options, name="admin-passkey-authentication-options"),
    path("admin/passkeys/authenticate/verify", views.admin_passkey_authentication_verify, name="admin-passkey-authentication-verify"),
    path("client/login/send", views.client_login_send, name="client-login-send"),
    path("client/login/verify", views.client_login_verify, name="client-login-verify"),
    path("client/google-login", views.client_google_login, name="client-google-login"),
    path("client/logout", views.client_logout, name="client-logout"),
    path("client/session", views.client_session, name="client-session"),
    path("client/phone", views.client_phone_update, name="client-phone"),
    path("client/notifications", views.client_notification_preferences, name="client-notifications"),
    path("email-verification/send", views.send_email_verification, name="email-verification-send"),
    path("email-verification/verify", views.verify_email_code, name="email-verification-verify"),
    path("whatsapp-verification/send", views.whatsapp_otp_send, name="whatsapp-otp-send"),
    path("whatsapp-verification/verify", views.whatsapp_otp_verify, name="whatsapp-otp-verify"),
]