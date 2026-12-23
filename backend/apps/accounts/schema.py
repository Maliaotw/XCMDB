from drf_spectacular.contrib.rest_framework_simplejwt import SimpleJWTScheme
from drf_spectacular.extensions import OpenApiAuthenticationExtension


class XcmdbJWTScheme(SimpleJWTScheme):
    target_class = "apps.accounts.auth.JWTAuthentication"
    name = "jwtAuth"


class ApiTokenScheme(OpenApiAuthenticationExtension):
    target_class = "apps.accounts.tokens.ApiTokenAuthentication"
    name = "apiToken"

    def get_security_definition(self, auto_schema):
        return {
            "type": "apiKey",
            "in": "header",
            "name": "Authorization",
            "description": "給腳本用：`Token xcmdb_…`（在「我的 API Token」建立；權限不超過擁有者，且限定權限碼與業務線）",
        }
