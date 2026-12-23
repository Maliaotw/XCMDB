from drf_spectacular.contrib.rest_framework_simplejwt import SimpleJWTScheme


class XcmdbJWTScheme(SimpleJWTScheme):
    target_class = "apps.accounts.auth.JWTAuthentication"
    name = "jwtAuth"
