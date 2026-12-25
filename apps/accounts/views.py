import base64
import hashlib
import json
import logging
import re
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from google.auth.exceptions import GoogleAuthError
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.contrib.auth.hashers import check_password, make_password
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.auth import admin_required, client_required, has_admin_access
from apps.accounts.security import consume_hourly_cache_limit, enforce_rate_limit, is_disposable_email
from apps.bookings.notifications import update_notification_preferences
from apps.core.http import api_error, json_payload

from .models import AdminPasskey, Client, CodigoVerificacionWhatsApp, EmailVerification, StaffAccount
from .services.whatsapp_service import enviar_otp_whatsapp

from webauthn import (
    base64url_to_bytes,
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers.structs import (
    AttestationConveyancePreference,
    AuthenticatorAttachment,
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

logger = logging.getLogger(__name__)


def _b64url_encode(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _passkey_challenge(request, purpose):
    ceremony = request.session.pop(f"admin-passkey-{purpose}", None)
    if not ceremony or timezone.now().timestamp() - ceremony["created"] > 300:
        return None
    return base64url_to_bytes(ceremony["challenge"])


@require_POST
@csrf_protect
@admin_required
def admin_passkey_registration_options(request):
    user = request.user
    options = generate_registration_options(
        rp_id=settings.WEBAUTHN_RP_ID,
        rp_name="Eusnolia Fotografía",
        user_id=str(user.pk).encode("utf-8"),
        user_name=user.get_username(),
        user_display_name=user.get_full_name() or user.get_username(),
        attestation=AttestationConveyancePreference.NONE,
        authenticator_selection=AuthenticatorSelectionCriteria(
            authenticator_attachment=AuthenticatorAttachment.PLATFORM,
            resident_key=ResidentKeyRequirement.REQUIRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        exclude_credentials=[
            PublicKeyCredentialDescriptor(id=base64url_to_bytes(passkey.credential_id))
            for passkey in AdminPasskey.objects.filter(user=user)
        ],
    )
    request.session["admin-passkey-register"] = {
        "challenge": _b64url_encode(options.challenge),
        "created": timezone.now().timestamp(),
    }
    return JsonResponse(json.loads(options_to_json(options)))


@require_POST
@csrf_protect
@admin_required
def admin_passkey_registration_verify(request):
    payload = json_payload(request)
    credential = payload.get("credential") if isinstance(payload, dict) else None
    challenge = _passkey_challenge(request, "register")
    if not isinstance(credential, dict) or not challenge:
        return api_error("La solicitud de registro expiró. Inténtalo otra vez.", 400)
    try:
        verification = verify_registration_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=settings.WEBAUTHN_RP_ID,
            expected_origin=settings.WEBAUTHN_ORIGIN,
            require_user_verification=True,
        )
        AdminPasskey.objects.create(
            user=request.user,
            credential_id=_b64url_encode(verification.credential_id),
            public_key=_b64url_encode(verification.credential_public_key),
            sign_count=verification.sign_count,
            transports=credential.get("response", {}).get("transports", []),
            device_name=str(payload.get("deviceName") or "Teléfono")[:120],
        )
    except Exception:
        logger.info("No se pudo verificar el registro de passkey para el administrador %s", request.user.pk, exc_info=True)
        return api_error("No se pudo validar el dispositivo. Confirma la solicitud y vuelve a intentar.", 400)
    return JsonResponse({"success": True, "csrfToken": get_token(request)})


@require_GET
@admin_required
def admin_passkey_list(request):
    return JsonResponse({"items": [{
        "id": passkey.pk,
        "deviceName": passkey.device_name,
        "createdAt": passkey.created_at.isoformat(),
        "lastUsedAt": passkey.last_used_at.isoformat() if passkey.last_used_at else None,
    } for passkey in AdminPasskey.objects.filter(user=request.user)]})


@require_http_methods(["DELETE"])
@csrf_protect
@admin_required
def admin_passkey_delete(request, passkey_id):
    deleted, _details = AdminPasskey.objects.filter(pk=passkey_id, user=request.user).delete()
    if not deleted:
        return api_error("La passkey no existe.", 404)
    return JsonResponse({"success": True})


@require_POST
@csrf_protect
def admin_passkey_authentication_options(request):
    blocked = enforce_rate_limit(request, "admin-login-ip", "all", settings.ADMIN_LOGIN_MAX_PER_IP)
    if blocked:
        return blocked
    if not AdminPasskey.objects.exists():
        return api_error("Todavía no hay passkeys registradas. Inicia sesión con usuario y contraseña.", 404)
    options = generate_authentication_options(
        rp_id=settings.WEBAUTHN_RP_ID,
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    request.session["admin-passkey-authenticate"] = {
        "challenge": _b64url_encode(options.challenge),
        "created": timezone.now().timestamp(),
    }
    return JsonResponse(json.loads(options_to_json(options)))


@require_POST
@csrf_protect
@transaction.atomic
def admin_passkey_authentication_verify(request):
    blocked = enforce_rate_limit(request, "admin-login-ip", "all", settings.ADMIN_LOGIN_MAX_PER_IP)
    if blocked:
        return blocked
    payload = json_payload(request)
    credential = payload.get("credential") if isinstance(payload, dict) else None
    challenge = _passkey_challenge(request, "authenticate")
    if not isinstance(credential, dict) or not challenge:
        return api_error("La solicitud de ingreso expiró. Vuelve a intentarlo.", 400)
    try:
        credential_id = _b64url_encode(base64url_to_bytes(str(credential.get("id", ""))))
        passkey = AdminPasskey.objects.select_for_update().select_related("user").get(credential_id=credential_id)
        if not (passkey.user.is_active and passkey.user.is_staff and has_admin_access(passkey.user)):
            return api_error("Esta cuenta no tiene acceso administrativo.", 403)
        verification = verify_authentication_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=settings.WEBAUTHN_RP_ID,
            expected_origin=settings.WEBAUTHN_ORIGIN,
            credential_public_key=base64url_to_bytes(passkey.public_key),
            credential_current_sign_count=passkey.sign_count,
            require_user_verification=True,
        )
    except Exception:
        logger.info("Falló el ingreso con passkey", exc_info=True)
        return api_error("No se pudo validar el dispositivo. Usa tu usuario y contraseña.", 401)
    passkey.sign_count = verification.new_sign_count
    passkey.last_used_at = timezone.now()
    passkey.save(update_fields=["sign_count", "last_used_at"])
    login(request, passkey.user, backend="django.contrib.auth.backends.ModelBackend")
    request.session.set_expiry(8 * 60 * 60)
    return JsonResponse({
        "success": True,
        "csrfToken": get_token(request),
        "redirectUrl": reverse("admin-summary"),
    })


@require_POST
def admin_login(request):
    payload = json_payload(request) or {}
    username = str(payload.get("username", "")).strip()
    blocked = enforce_rate_limit(
        request, "admin-login-ip", "all", settings.ADMIN_LOGIN_MAX_PER_IP
    )
    if blocked:
        return blocked
    blocked = enforce_rate_limit(
        request, "admin-login-username", username.lower() or "missing", settings.ADMIN_LOGIN_MAX_PER_USERNAME
    )
    if blocked:
        return blocked
    user = authenticate(
        request,
        username=username,
        password=str(payload.get("password", "")),
    )
    if not user or not user.is_active or not user.is_staff:
        return api_error("Usuario o contraseña incorrectos.", 401)
    if not user.is_superuser:
        staff_account = StaffAccount.objects.filter(user=user).first()
        if not staff_account or staff_account.role != StaffAccount.Role.ADMIN:
            return api_error("Esta cuenta no tiene acceso administrativo.", 403)
    login(request, user)
    request.session.set_expiry(8 * 60 * 60)
    return JsonResponse({
        "success": True,
        "user": {"name": user.get_full_name() or user.get_username(), "role": "admin"},
        "csrfToken": get_token(request),
    })


@require_POST
def admin_logout(request):
    logout(request)
    return JsonResponse({"success": True})


def _email_delivery_unavailable():
    if settings.EMAIL_BACKEND == "anymail.backends.resend.EmailBackend":
        return not settings.ANYMAIL.get("RESEND_API_KEY")
    return settings.EMAIL_BACKEND.endswith(".smtp.EmailBackend") and not settings.EMAIL_HOST


def _send_email_code(email, purpose):
    if _email_delivery_unavailable():
        return api_error("El servicio de correo no está configurado todavía.", 503)

    now = timezone.now()
    latest = EmailVerification.objects.filter(email=email, purpose=purpose).first()
    if latest and latest.created_at > now - timedelta(seconds=60):
        return api_error("Espera un minuto antes de solicitar otro código.", 429)

    code = f"{secrets.randbelow(1_000_000):06d}"
    with transaction.atomic():
        EmailVerification.objects.filter(
            email=email,
            purpose=purpose,
            consumed_at__isnull=True,
        ).update(expires_at=now)
        challenge = EmailVerification.objects.create(
            email=email,
            purpose=purpose,
            code_hash=make_password(code),
            expires_at=now + timedelta(minutes=10),
        )

    subject = "Código de acceso · Eusnolia Fotografía" if purpose == EmailVerification.Purpose.CLIENT_LOGIN else "Código de verificación · Eusnolia Fotografía"
    text_message = (
        f"Hola,\n\nTu código de verificación es: {code}\n\n"
        "Vence en 10 minutos. Si no solicitaste este código, puedes ignorar este mensaje."
    )
    html_message = f"""<!doctype html>
<html lang="es"><body style="margin:0;padding:28px 12px;background:#eef0ec;font-family:Arial,Helvetica,sans-serif;color:#202723">
  <table role="presentation" cellpadding="0" cellspacing="0" width="100%"><tr><td align="center">
    <table role="presentation" cellpadding="0" cellspacing="0" width="100%" style="max-width:520px;background:#fff;border:1px solid #dfe4dc;border-radius:8px;overflow:hidden">
      <tr><td style="padding:24px 28px;background:#102523;color:#fff">
        <p style="margin:0;color:#d1b58d;font-size:11px;font-weight:700">EUSNOLIA FOTOGRAFÍA</p>
        <h1 style="margin:10px 0 0;font-family:Georgia,serif;font-size:27px;font-weight:500">{subject}</h1>
      </td></tr>
      <tr><td style="padding:28px">
                <p style="margin:0 0 14px;font-size:15px;line-height:1.55">Hola,</p>
                <p style="margin:0 0 12px;font-size:15px;line-height:1.55">Te compartimos el código para verificar tu correo:</p>
        <div style="padding:19px 12px;border:1px solid #e6dece;border-radius:6px;background:#faf8f3;color:#193a34;text-align:center;font-family:Arial,Helvetica,sans-serif;font-size:34px;font-weight:700">{code}</div>
        <p style="margin:16px 0 22px;color:#59635c;font-size:13px;line-height:1.55">El código vence en 10 minutos. Si no solicitaste esta verificación, ignora este mensaje.</p>
        <p style="margin:24px 0 0;color:#818982;font-size:11px;line-height:1.5">No compartas este código con otras personas.</p>
      </td></tr>
    </table>
  </td></tr></table>
</body></html>"""
    try:
        sent = send_mail(
            subject,
            text_message,
            settings.DEFAULT_FROM_EMAIL,
            [email],
            fail_silently=False,
            html_message=html_message,
        )
    except Exception:
        logger.exception("No se pudo enviar el código de verificación de correo")
        challenge.delete()
        return api_error("No se pudo enviar el correo. Verifica la configuración de correo e inténtalo nuevamente.", 503)
    if not sent:
        challenge.delete()
        return api_error("No se pudo enviar el correo. Inténtalo nuevamente más tarde.", 503)
    return JsonResponse({"success": True, "expiresIn": 600, "resendIn": 60})


@csrf_protect
@require_POST
def send_email_verification(request):
    payload = json_payload(request) or {}
    if str(payload.get("website", "")).strip():
        return api_error("No se pudo procesar la solicitud.", 400)
    email = str(payload.get("email", "")).strip().lower()
    phone = str(payload.get("phone", "")).strip()
    try:
        validate_email(email)
    except ValidationError:
        return api_error("Ingresa un correo válido.", 400)
    if is_disposable_email(email):
        return api_error("Usa un correo permanente para gestionar tu sesión y galería.", 400)
    if not re.fullmatch(r"\+[1-9][0-9]{6,14}", phone):
        return api_error("Ingresa un WhatsApp internacional antes de verificar el correo.", 400)
    blocked = enforce_rate_limit(request, "otp-send-ip", "all", settings.OTP_SEND_MAX_PER_IP)
    if blocked:
        return blocked
    blocked = enforce_rate_limit(request, "otp-send-email", email, settings.OTP_SEND_MAX_PER_EMAIL)
    if blocked:
        return blocked
    return _send_email_code(email, EmailVerification.Purpose.BOOKING)


@csrf_protect
@require_POST
def whatsapp_otp_send(request):
    payload = json_payload(request) or {}
    if str(payload.get("website", "")).strip():
        return api_error("No se pudo procesar la solicitud.", 400)
    telefono = str(payload.get("phone", "")).strip()
    cedula = str(payload.get("cedula", "")).strip().upper()
    if not re.fullmatch(r"\+[1-9][0-9]{6,14}", telefono):
        return api_error("Ingresa un WhatsApp válido con prefijo internacional.", 400)
    if not re.fullmatch(r"[VE][0-9]{6,10}", cedula):
        return api_error("Ingresa una cédula venezolana válida.", 400)

    cedula_owner = Client.objects.filter(cedula=cedula).first()
    phone_owner = Client.objects.filter(telefono_whatsapp=telefono).first()
    if (
        (cedula_owner and cedula_owner.telefono_whatsapp and cedula_owner.telefono_whatsapp != telefono)
        or (phone_owner and phone_owner.cedula != cedula)
        or (cedula_owner and phone_owner and cedula_owner.pk != phone_owner.pk)
    ):
        return api_error("No se pudieron validar esos datos. Contacta al estudio para proteger tu cuenta.", 409)

    address = request.META.get("REMOTE_ADDR", "unknown")
    if not consume_hourly_cache_limit("whatsapp-otp-ip", address, settings.WHATSAPP_OTP_MAX_PER_HOUR):
        response = api_error("Alcanzaste el límite de códigos por hora. Inténtalo más tarde.", 429)
        response["Retry-After"] = "3600"
        return response
    if not consume_hourly_cache_limit("whatsapp-otp-phone", telefono, settings.WHATSAPP_OTP_MAX_PER_HOUR):
        response = api_error("Alcanzaste el límite de códigos por hora. Inténtalo más tarde.", 429)
        response["Retry-After"] = "3600"
        return response

    now = timezone.now()
    codigo = f"{secrets.randbelow(1_000_000):06d}"
    with transaction.atomic():
        CodigoVerificacionWhatsApp.objects.filter(
            telefono=telefono,
            usado=False,
            verificado_en__isnull=True,
        ).update(usado=True, expira_en=now)
        challenge = CodigoVerificacionWhatsApp.objects.create(
            telefono=telefono,
            cedula=cedula,
            codigo_hash=make_password(codigo),
            expira_en=now + timedelta(minutes=5),
        )

    delivery = enviar_otp_whatsapp(telefono, codigo)
    if not delivery["sent"]:
        challenge.usado = True
        challenge.save(update_fields=["usado"])
        if delivery.get("error") == "not_configured":
            return api_error(
                "WhatsApp Cloud API no está configurado. Configura el token, phone number ID y plantilla OTP en el servidor.",
                503,
            )
        return api_error("No se pudo enviar el código por WhatsApp. Inténtalo más tarde.", 503)
    result = {"success": True, "expiresIn": 300}
    if delivery["simulated"]:
        result["testCode"] = delivery["testCode"]
    return JsonResponse(result)


@csrf_protect
@require_POST
def whatsapp_otp_verify(request):
    payload = json_payload(request) or {}
    if str(payload.get("website", "")).strip():
        return api_error("No se pudo procesar la solicitud.", 400)
    telefono = str(payload.get("phone", "")).strip()
    cedula = str(payload.get("cedula", "")).strip().upper()
    codigo = str(payload.get("code", "")).strip()
    if not re.fullmatch(r"\+[1-9][0-9]{6,14}", telefono) or not re.fullmatch(r"[VE][0-9]{6,10}", cedula):
        return api_error("Los datos de verificación no son válidos.", 400)
    if not re.fullmatch(r"[0-9]{6}", codigo):
        return api_error("El código debe tener 6 dígitos.", 400)
    if not consume_hourly_cache_limit("whatsapp-otp-verify-ip", request.META.get("REMOTE_ADDR", "unknown"), 12):
        response = api_error("Demasiados intentos. Espera una hora antes de volver a probar.", 429)
        response["Retry-After"] = "3600"
        return response

    now = timezone.now()
    with transaction.atomic():
        challenge = CodigoVerificacionWhatsApp.objects.select_for_update().filter(
            telefono=telefono,
            cedula=cedula,
            expira_en__gt=now,
            verificado_en__isnull=True,
            usado=False,
        ).first()
        if not challenge or challenge.intentos_fallidos >= 3:
            return api_error("El código venció o agotó sus intentos. Solicita uno nuevo.", 400)
        if not check_password(codigo, challenge.codigo_hash):
            challenge.intentos_fallidos += 1
            challenge.save(update_fields=["intentos_fallidos"])
            return api_error("El código no coincide.", 400)
        token = secrets.token_urlsafe(32)
        challenge.token_verificacion_hash = hashlib.sha256(token.encode()).hexdigest()
        challenge.verificado_en = now
        challenge.save(update_fields=["token_verificacion_hash", "verificado_en"])
    return JsonResponse({"success": True, "verificationToken": token, "expiresIn": 300})


@csrf_protect
@require_POST
def client_login_send(request):
    payload = json_payload(request) or {}
    if str(payload.get("website", "")).strip():
        return api_error("No se pudo procesar la solicitud.", 400)
    email = str(payload.get("email", "")).strip().lower()
    register = payload.get("register") is True
    name = str(payload.get("name", "")).strip()
    try:
        validate_email(email)
    except ValidationError:
        return api_error("Ingresa un correo válido.", 400)
    if is_disposable_email(email):
        return api_error("Usa un correo permanente para crear tu cuenta.", 400)
    if register and not 2 <= len(name) <= 120:
        return api_error("El nombre debe tener entre 2 y 120 caracteres.", 400)
    blocked = enforce_rate_limit(request, "otp-send-ip", "all", settings.OTP_SEND_MAX_PER_IP)
    if blocked:
        return blocked
    blocked = enforce_rate_limit(request, "otp-send-email", email, settings.OTP_SEND_MAX_PER_EMAIL)
    if blocked:
        return blocked
    if _email_delivery_unavailable():
        return api_error("El acceso por correo no está configurado todavía.", 503)

    if register or Client.objects.filter(email=email, role=Client.Role.CLIENT).exists():
        return _send_email_code(email, EmailVerification.Purpose.CLIENT_LOGIN)
    return JsonResponse({"success": True, "expiresIn": 600, "resendIn": 60})


@csrf_protect
@require_POST
def client_google_login(request):
    if not settings.GOOGLE_CLIENT_ID:
        return api_error("El acceso con Google no está configurado.", 503)
    payload = json_payload(request)
    credential = str(payload.get("credential", "")) if payload else ""
    if not credential or len(credential) > 8192:
        return api_error("La credencial de Google no es válida.", 400)

    blocked = enforce_rate_limit(request, "google-login-ip", "all", settings.OTP_VERIFY_MAX_PER_IP)
    if blocked:
        return blocked
    try:
        claims = id_token.verify_oauth2_token(
            credential,
            google_requests.Request(),
            audience=settings.GOOGLE_CLIENT_ID,
        )
    except (ValueError, GoogleAuthError):
        return api_error("No se pudo verificar tu cuenta de Google. Inténtalo nuevamente.", 401)

    email = str(claims.get("email", "")).strip().lower()
    google_sub = str(claims.get("sub", "")).strip()
    if claims.get("email_verified") is not True or not email or not google_sub:
        return api_error("Google debe confirmar el correo de la cuenta para continuar.", 403)
    try:
        validate_email(email)
    except ValidationError:
        return api_error("Google devolvió un correo no válido.", 400)
    if is_disposable_email(email):
        return api_error("Usa un correo permanente para crear tu cuenta.", 400)

    display_name = str(claims.get("name", "")).strip()[:120] or email.split("@", 1)[0][:120]
    picture_url = ""
    picture_claim = claims.get("picture")
    if isinstance(picture_claim, str) and len(picture_claim) <= 500:
        picture_scheme = ""
        picture_host = ""
        try:
            picture_parts = urlsplit(picture_claim)
            picture_scheme = picture_parts.scheme
            picture_host = (picture_parts.hostname or "").lower()
        except ValueError:
            pass
        if picture_scheme == "https" and (
            picture_host == "googleusercontent.com" or picture_host.endswith(".googleusercontent.com")
        ):
            picture_url = picture_claim
    with transaction.atomic():
        client = Client.objects.select_for_update().filter(google_sub=google_sub).first()
        if client and client.email.lower() != email:
            return api_error("El correo de Google cambió. Contacta al estudio para proteger tu cuenta.", 409)
        if not client:
            client = Client.objects.select_for_update().filter(email=email).first()
        if client and client.role != Client.Role.CLIENT:
            return api_error("Esta dirección no corresponde a una cuenta de cliente.", 403)
        if client and client.google_sub and client.google_sub != google_sub:
            return api_error("Esta cuenta ya está enlazada a otra identidad de Google.", 409)

        if not client:
            try:
                with transaction.atomic():
                    client = Client.objects.create(name=display_name, email=email, google_sub=google_sub)
            except IntegrityError:
                client = Client.objects.select_for_update().filter(email=email).first()
                if not client or (client.google_sub and client.google_sub != google_sub):
                    return api_error("No se pudo enlazar esta cuenta de Google.", 409)

        user = client.user
        if user and (user.is_staff or user.is_superuser):
            return api_error("Usa el acceso administrativo para esta cuenta.", 403)
        link_user = user is None
        if not user:
            user_model = get_user_model()
            user = user_model.objects.create_user(
                username=f"client-{client.pk}",
                email=client.email,
                password=None,
            )
            client.user = user
        client.google_sub = google_sub
        update_fields = ["google_sub", "user"] if link_user else ["google_sub"]
        if picture_url and picture_url != client.google_picture_url:
            client.google_picture_url = picture_url
            update_fields.append("google_picture_url")
        if not client.name.strip():
            client.name = display_name
            update_fields.append("name")
        client.save(update_fields=update_fields)

    if not user.is_active:
        return api_error("La cuenta está desactivada. Contacta al estudio.", 403)
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    request.session.set_expiry(14 * 24 * 60 * 60)
    return JsonResponse({
        "success": True,
        "phoneRequired": not bool(client.phone.strip()),
        "user": {"name": client.name, "email": client.email, "role": "client"},
        "csrfToken": get_token(request),
    })


@csrf_protect
@require_POST
def verify_email_code(request):
    payload = json_payload(request) or {}
    email = str(payload.get("email", "")).strip().lower()
    phone = str(payload.get("phone", "")).strip()
    code = str(payload.get("code", "")).strip()
    if not re.fullmatch(r"[0-9]{6}", code):
        return api_error("El código debe tener 6 números.", 400)
    try:
        validate_email(email)
    except ValidationError:
        return api_error("Ingresa un correo válido.", 400)
    if is_disposable_email(email):
        return api_error("Usa un correo permanente para gestionar tu sesión.", 400)
    if not re.fullmatch(r"\+[1-9][0-9]{6,14}", phone):
        return api_error("Ingresa un WhatsApp internacional antes de verificar el correo.", 400)
    blocked = enforce_rate_limit(request, "otp-verify-ip", "all", settings.OTP_VERIFY_MAX_PER_IP)
    if blocked:
        return blocked
    blocked = enforce_rate_limit(request, "otp-verify-email", email, settings.OTP_VERIFY_MAX_PER_EMAIL)
    if blocked:
        return blocked

    now = timezone.now()
    with transaction.atomic():
        challenge = EmailVerification.objects.select_for_update().filter(
            email=email,
            purpose=EmailVerification.Purpose.BOOKING,
            expires_at__gt=now,
            verified_at__isnull=True,
            consumed_at__isnull=True,
        ).first()
        if not challenge:
            return api_error("El código venció o ya fue usado. Solicita uno nuevo.", 400)
        if challenge.attempt_count >= 5:
            return api_error("Se agotaron los intentos. Solicita un código nuevo.", 429)

        challenge.attempt_count += 1
        if not check_password(code, challenge.code_hash):
            challenge.save(update_fields=["attempt_count"])
            return api_error("El código no coincide.", 400)

        token = secrets.token_urlsafe(32)
        challenge.verification_token_hash = hashlib.sha256(token.encode()).hexdigest()
        challenge.verified_at = now
        challenge.save(update_fields=["attempt_count", "verification_token_hash", "verified_at"])
    return JsonResponse({"success": True, "verificationToken": token, "expiresIn": 600})


@csrf_protect
@require_POST
def client_login_verify(request):
    payload = json_payload(request) or {}
    if str(payload.get("website", "")).strip():
        return api_error("No se pudo procesar la solicitud.", 400)
    email = str(payload.get("email", "")).strip().lower()
    code = str(payload.get("code", "")).strip()
    register = payload.get("register") is True
    name = str(payload.get("name", "")).strip()
    if not re.fullmatch(r"[0-9]{6}", code):
        return api_error("El código debe tener 6 números.", 400)
    try:
        validate_email(email)
    except ValidationError:
        return api_error("Ingresa un correo válido.", 400)
    if register and is_disposable_email(email):
        return api_error("Usa un correo permanente para crear tu cuenta.", 400)
    blocked = enforce_rate_limit(request, "otp-verify-ip", "all", settings.OTP_VERIFY_MAX_PER_IP)
    if blocked:
        return blocked
    blocked = enforce_rate_limit(request, "otp-verify-email", email, settings.OTP_VERIFY_MAX_PER_EMAIL)
    if blocked:
        return blocked

    now = timezone.now()
    with transaction.atomic():
        challenge = EmailVerification.objects.select_for_update().filter(
            email=email,
            purpose=EmailVerification.Purpose.CLIENT_LOGIN,
            expires_at__gt=now,
            verified_at__isnull=True,
            consumed_at__isnull=True,
        ).first()
        if not challenge or challenge.attempt_count >= 5:
            return api_error("El código venció o no es válido. Solicita uno nuevo.", 400)
        challenge.attempt_count += 1
        if not check_password(code, challenge.code_hash):
            challenge.save(update_fields=["attempt_count"])
            return api_error("El código no coincide.", 400)

        client = Client.objects.select_for_update().filter(email=email).first()
        if not client:
            if not register or not 2 <= len(name) <= 120:
                challenge.consumed_at = now
                challenge.save(update_fields=["attempt_count", "consumed_at"])
                return api_error("No encontramos una cuenta. Crea una cuenta para registrarte.", 400)
            try:
                with transaction.atomic():
                    client = Client.objects.create(name=name, email=email)
            except IntegrityError:
                client = Client.objects.select_for_update().filter(email=email).first()
                if not client:
                    return api_error("No se pudo crear la cuenta. Inténtalo nuevamente.", 409)
        if client.role != Client.Role.CLIENT:
            challenge.consumed_at = now
            challenge.save(update_fields=["attempt_count", "consumed_at"])
            return api_error("Este correo no corresponde a una cuenta de cliente.", 403)

        user = client.user
        if not user:
            user_model = get_user_model()
            user = user_model.objects.create_user(
                username=f"client-{client.pk}",
                email=client.email,
                password=None,
            )
            client.user = user
            client.save(update_fields=["user"])
        if user.is_staff or user.is_superuser:
            return api_error("Esta dirección no corresponde a una cuenta de cliente.", 403)
        if not user.is_active:
            return api_error("La cuenta está desactivada. Contacta al estudio.", 403)

        challenge.consumed_at = now
        challenge.save(update_fields=["attempt_count", "consumed_at"])

    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    request.session.set_expiry(14 * 24 * 60 * 60)
    return JsonResponse({
        "success": True,
        "user": {"name": client.name, "email": client.email, "role": "client"},
        "csrfToken": get_token(request),
    })


@require_POST
@client_required
def client_logout(request):
    logout(request)
    return JsonResponse({"success": True})


@require_GET
@client_required
def client_session(request):
    client = request.client_account
    return JsonResponse({"user": {"name": client.name, "email": client.email, "role": "client"}})


@csrf_protect
@require_http_methods(["PATCH"])
@client_required
def client_notification_preferences(request):
    payload = json_payload(request)
    if not isinstance(payload, dict) or any(
        type(payload.get(channel)) is not bool
        for channel in ("email", "whatsapp")
    ):
        return api_error("Selecciona una preferencia válida para cada canal.", 400)
    phone = payload.get("phone")
    if phone is not None:
        phone = str(phone).strip()
        if not re.fullmatch(r"\+?[0-9][0-9 ()-]{5,18}", phone):
            return api_error("Ingresa un número de WhatsApp con código de país.", 400)

    now = timezone.now()
    with transaction.atomic():
        client = Client.objects.select_for_update().get(pk=request.client_account.pk)
        if phone is not None:
            client.phone = phone
        client.email_notifications_consented_at = now if payload["email"] else None
        client.whatsapp_notifications_consented_at = now if payload["whatsapp"] else None
        client.notification_preferences_updated_at = now
        update_fields = [
            "email_notifications_consented_at",
            "whatsapp_notifications_consented_at",
            "notification_preferences_updated_at",
        ]
        if phone is not None:
            update_fields.append("phone")
        client.save(update_fields=update_fields)
        update_notification_preferences(client)

    return JsonResponse({
        "success": True,
        "notificationPreferences": {"email": payload["email"], "whatsapp": payload["whatsapp"]},
    })


@csrf_protect
@require_POST
@client_required
def client_phone_update(request):
    payload = json_payload(request)
    if not isinstance(payload, dict):
        return api_error("Completa un número de WhatsApp válido.", 400)
    phone = str(payload.get("phone", "")).strip()
    email_consent = payload.get("emailConsent", bool(request.client_account.email_notifications_consented_at))
    whatsapp_consent = payload.get("whatsappConsent", bool(request.client_account.whatsapp_notifications_consented_at))
    if not re.fullmatch(r"\+?[0-9][0-9 ()-]{5,18}", phone):
        return api_error("Ingresa un número de WhatsApp con código de país.", 400)
    if type(email_consent) is not bool or type(whatsapp_consent) is not bool:
        return api_error("Las preferencias de notificación no son válidas.", 400)

    client = request.client_account
    now = timezone.now()
    client.phone = phone
    client.email_notifications_consented_at = now if email_consent else None
    client.whatsapp_notifications_consented_at = now if whatsapp_consent else None
    client.notification_preferences_updated_at = now
    client.save(update_fields=[
        "phone",
        "email_notifications_consented_at",
        "whatsapp_notifications_consented_at",
        "notification_preferences_updated_at",
    ])
    update_notification_preferences(client)
    return JsonResponse({
        "success": True,
        "phone": client.phone,
        "phoneRequired": False,
        "notificationPreferences": {"email": email_consent, "whatsapp": whatsapp_consent},
    })