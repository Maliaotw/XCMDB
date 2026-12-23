"""Django admin logins (/admin/) don't go through the API's LoginView: log them the same way."""

from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.dispatch import receiver


def _admin(request) -> bool:
    return request is not None and getattr(request, "path", "").startswith("/admin/")


def _log(request, username: str, user) -> None:
    from apps.audit import services as audit

    from .models import LoginLog

    LoginLog.objects.create(
        username=(username or "")[:150],
        user=user,
        success=user is not None,
        ip=audit._client_ip(request),
        user_agent=request.META.get("HTTP_USER_AGENT", "")[:255],
    )
    audit.record(
        request,
        audit.AuditAction.LOGIN if user is not None else audit.AuditAction.LOGIN_FAILED,
        actor=user,
        target_type="admin",
        target_id=user.pk if user is not None else "",
        target_name=(username or "")[:150],
    )


@receiver(user_logged_in)
def admin_logged_in(sender, request, user, **kwargs):
    if _admin(request):
        _log(request, user.get_username(), user)


@receiver(user_login_failed)
def admin_login_failed(sender, credentials, request=None, **kwargs):
    if _admin(request):
        _log(request, credentials.get("username", ""), None)
