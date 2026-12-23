import ipaddress

from django.conf import settings
from django.contrib.auth import authenticate
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, generics, permissions, status
from rest_framework.response import Response
from rest_framework.throttling import BaseThrottle, ScopedRateThrottle
from rest_framework.views import APIView

from . import auth
from .models import LoginLog, User
from .serializers import AccessTokenSerializer, LoginSerializer, MeSerializer, UserBriefSerializer


def _unauthorized(detail: str, code: str = "401") -> Response:
    # Built by hand: these views have no authenticator, so DRF would turn 401 into 403.
    return Response(
        {"type": f"https://xcmdb.dev/problems/{code}", "title": "需要登入", "status": 401, "detail": detail},
        status=status.HTTP_401_UNAUTHORIZED,
        content_type="application/problem+json",
    )


def _client_ip(request) -> str | None:
    # Same rule as throttling: trust X-Forwarded-For only for NUM_PROXIES hops.
    ident = BaseThrottle().get_ident(request)
    try:
        ipaddress.ip_address(ident)
    except ValueError:
        return None
    return ident


class LoginView(APIView):
    authentication_classes: list = []
    permission_classes = [permissions.AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    @extend_schema(
        operation_id="auth_login",
        request=LoginSerializer,
        responses={200: AccessTokenSerializer},
        summary="登入，回傳 access token 並設定 refresh cookie",
    )
    def post(self, request):
        data = LoginSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        username = data.validated_data["username"]
        user = authenticate(request, username=username, password=data.validated_data["password"])
        LoginLog.objects.create(
            username=username[:150],
            user=user,
            success=user is not None,
            ip=_client_ip(request),
            user_agent=request.META.get("HTTP_USER_AGENT", "")[:255],
        )
        from apps.audit import services as audit

        audit.record(
            request,
            audit.AuditAction.LOGIN if user is not None else audit.AuditAction.LOGIN_FAILED,
            actor=user,
            target_type="user",
            target_id=user.pk if user is not None else "",
            target_name=username[:150],
        )
        if user is None:
            return _unauthorized("帳號或密碼錯誤", "invalid_credentials")
        pair = auth.issue_tokens(user)
        response = Response({"access": pair.access})
        auth.set_refresh_cookie(response, pair.refresh)
        return response


class RefreshView(APIView):
    authentication_classes: list = []
    permission_classes = [permissions.AllowAny]

    @extend_schema(
        operation_id="auth_refresh",
        request=None,
        responses={200: AccessTokenSerializer},
        summary="用 refresh cookie 換新的 access token（refresh 會輪替）",
    )
    def post(self, request):
        token = request.COOKIES.get(settings.REFRESH_COOKIE_NAME)
        if not token:
            return _unauthorized("沒有登入資訊")
        try:
            pair = auth.rotate(token)
        except exceptions.AuthenticationFailed as exc:
            response = _unauthorized(str(exc.detail), "token_not_valid")
            if not isinstance(exc, auth.RefreshReused):  # the browser may hold a newer cookie: keep it
                auth.clear_refresh_cookie(response)
            return response
        response = Response({"access": pair.access})
        auth.set_refresh_cookie(response, pair.refresh)
        return response


class LogoutView(APIView):
    authentication_classes: list = []
    permission_classes = [permissions.AllowAny]

    @extend_schema(operation_id="auth_logout", request=None, responses={204: None}, summary="登出並作廢 refresh token")
    def post(self, request):
        auth.revoke(request.COOKIES.get(settings.REFRESH_COOKIE_NAME))
        response = Response(status=status.HTTP_204_NO_CONTENT)
        auth.clear_refresh_cookie(response)
        return response


class MeView(generics.RetrieveAPIView):
    serializer_class = MeSerializer

    @extend_schema(operation_id="me_retrieve", summary="目前登入者")
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_object(self):
        return self.request.user


class HasAnyResourceScope(permissions.BasePermission):
    message = "沒有權限"

    def has_permission(self, request, view):
        from apps.rbac.services import has_any

        return has_any(request.user, "resource.view")


class UserListView(generics.ListAPIView):
    """Active users, for picking a resource owner. Only exposes id / username / name."""

    permission_classes = [permissions.IsAuthenticated, HasAnyResourceScope]
    serializer_class = UserBriefSerializer
    queryset = User.objects.filter(is_active=True)
    search_fields = ["username", "display_name"]
    pagination_class = None

    @extend_schema(operation_id="users_list", summary="可選的負責人清單")
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)


class NotViaApiToken(permissions.BasePermission):
    message = "API Token 不能用來管理 Token，請登入網頁操作"

    def has_permission(self, request, view):
        from .models import ApiToken

        return not isinstance(request.auth, ApiToken)


class MyTokenListView(generics.ListCreateAPIView):
    """我的 API Token. 明文只在建立時回傳一次；之後只看得到前綴。"""

    permission_classes = [permissions.IsAuthenticated, NotViaApiToken]
    pagination_class = None

    def get_serializer_class(self):
        from .serializers import ApiTokenCreatedSerializer, ApiTokenSerializer

        return ApiTokenCreatedSerializer if self.request.method == "POST" else ApiTokenSerializer

    def get_queryset(self):
        from .models import ApiToken

        if getattr(self, "swagger_fake_view", False):
            return ApiToken.objects.none()
        return ApiToken.objects.filter(user=self.request.user).select_related("node")

    def get_serializer(self, *args, **kwargs):
        from apps.org.models import BusinessNode
        from apps.rbac import services

        serializer = super().get_serializer(*args, **kwargs)
        field = getattr(serializer, "fields", {}).get("node")
        if field is not None:
            field.queryset = BusinessNode.objects.filter(services.scope_for(self.request.user, "business.view").q(""))
        return serializer

    @extend_schema(operation_id="me_tokens_list", summary="我的 API Token")
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    @extend_schema(operation_id="me_tokens_create", summary="建立 API Token（明文只回傳這一次）")
    def post(self, request, *args, **kwargs):
        return super().post(request, *args, **kwargs)

    def perform_create(self, serializer):
        from datetime import timedelta

        from django.utils import timezone

        from apps.audit import services as audit

        from . import tokens

        days = serializer.validated_data.pop("expires_in_days")
        prefix, raw = tokens.generate()
        token = serializer.save(
            user=self.request.user,
            prefix=prefix,
            digest=tokens.digest(raw),
            expires_at=timezone.now() + timedelta(days=days),
        )
        token.token = raw
        audit.record(
            self.request,
            audit.AuditAction.TOKEN_CREATE,
            target_type="apitoken",
            target_id=token.pk,
            target_name=str(token),
            changes=[
                {"field": "codes", "label": "權限碼", "old": None, "new": "、".join(token.codes)},
                {"field": "expires_at", "label": "到期時間", "old": None, "new": str(token.expires_at)},
            ],
        )


class MyTokenDetailView(generics.DestroyAPIView):
    permission_classes = [permissions.IsAuthenticated, NotViaApiToken]

    def get_queryset(self):
        from .models import ApiToken

        if getattr(self, "swagger_fake_view", False):
            return ApiToken.objects.none()
        return ApiToken.objects.filter(user=self.request.user, revoked_at__isnull=True)

    @extend_schema(operation_id="me_tokens_revoke", summary="撤銷 API Token", responses={204: None})
    def delete(self, request, *args, **kwargs):
        return super().delete(request, *args, **kwargs)

    def perform_destroy(self, instance):
        from django.utils import timezone

        from apps.audit import services as audit

        instance.revoked_at = timezone.now()
        instance.save(update_fields=["revoked_at"])
        audit.record(
            self.request,
            audit.AuditAction.TOKEN_REVOKE,
            target_type="apitoken",
            target_id=instance.pk,
            target_name=str(instance),
        )
