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
