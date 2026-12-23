"""Errors as RFC 9457 problem details: `{type, title, status, detail, errors?}`."""

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, OperationalError
from django.db.models import ProtectedError, RestrictedError
from django.http import Http404
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler

TITLES = {
    400: "請求內容有誤",
    401: "需要登入",
    403: "沒有權限",
    404: "找不到資源",
    405: "不支援的方法",
    406: "無法提供這種格式",
    415: "不支援的內容格式",
    409: "資料衝突",
    429: "請求太頻繁",
}


# deadlock_detected, serialization_failure: the other writer won; retrying is safe.
RETRYABLE_SQLSTATES = {"40P01", "40001"}

FRIENDLY = {
    "not_authenticated": "請先登入",
    "authentication_failed": "登入資訊無效",
    "token_not_valid": "登入已過期，請重新登入",
    "not_found": "找不到資源",
    "method_not_allowed": "不支援這個操作",
    "throttled": "請求太頻繁，請稍後再試",
    "parse_error": "請求內容不是合法的 JSON",
    "unsupported_media_type": "不支援這種內容格式，請用 application/json",
    "not_acceptable": "無法提供要求的回應格式",
}


def api_not_found(request, *args, **kwargs):
    """Unknown /api/... paths answer in the API's own error format, not Django's HTML page."""
    from django.http import JsonResponse

    return JsonResponse(
        {
            "type": "https://xcmdb.dev/problems/not_found",
            "title": TITLES[404],
            "status": 404,
            "detail": "找不到這個 API",
        },
        status=404,
        content_type="application/problem+json",
    )


class Conflict(exceptions.APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "資料衝突"
    default_code = "conflict"


def _problem(status_code: int, detail, errors=None, code: str | None = None) -> Response:
    body = {
        "type": f"https://xcmdb.dev/problems/{code or status_code}",
        "title": TITLES.get(status_code, "錯誤"),
        "status": status_code,
        "detail": detail,
    }
    if errors:
        body["errors"] = errors
    return Response(body, status=status_code, content_type="application/problem+json")


def problem_exception_handler(exc, context):
    if isinstance(exc, DjangoValidationError):
        exc = exceptions.ValidationError(exc.message_dict if hasattr(exc, "error_dict") else exc.messages)
    elif isinstance(exc, Http404):
        exc = exceptions.NotFound()
    elif isinstance(exc, DjangoPermissionDenied):
        exc = exceptions.PermissionDenied()
    elif isinstance(exc, (ProtectedError, RestrictedError)):
        exc = Conflict(detail="還有其他資料引用它，不能刪除")
    elif isinstance(exc, OperationalError) and getattr(exc.__cause__, "sqlstate", None) in RETRYABLE_SQLSTATES:
        exc = Conflict(detail="同時有其他人在修改同一筆資料，請重試")
    elif isinstance(exc, IntegrityError):
        message = "資料與既有紀錄衝突"
        if "rack_u_no_overlap" in str(exc):
            message = "這個 U 位已經有設備"
        exc = Conflict(detail=message)

    response = exception_handler(exc, context)
    if response is None:
        return None

    if isinstance(exc, exceptions.ValidationError):
        errors = exc.detail
        if isinstance(errors, dict) and set(errors) == {"non_field_errors"}:
            detail = " ".join(str(e) for e in errors["non_field_errors"])
        elif isinstance(errors, list):
            detail = " ".join(str(e) for e in errors)
            errors = None
        else:
            detail = "欄位驗證失敗"
        problem = _problem(response.status_code, detail, errors, "validation")
    else:
        detail = exc.detail if isinstance(exc, exceptions.APIException) else str(exc)
        code = getattr(detail, "code", None) or getattr(exc, "default_code", None)
        detail = FRIENDLY.get(code, detail)
        problem = _problem(response.status_code, str(detail), code=code)

    for header in ("WWW-Authenticate", "Retry-After"):
        if header in response:
            problem[header] = response[header]
    return problem
