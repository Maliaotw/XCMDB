from .base import *  # noqa: F403

DEBUG = False
REFRESH_COOKIE_SECURE = False
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
MIDDLEWARE = [m for m in MIDDLEWARE if "whitenoise" not in m]  # noqa: F405
STORAGES["staticfiles"] = {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}  # noqa: F405
REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"] = {  # noqa: F405
    "login": "1000/min",
    "anon": "10000/min",
    "user": "10000/min",
    "agent": "10000/min",
}
SIMPLE_JWT["SIGNING_KEY"] = "test-signing-key-that-is-long-enough-for-hs256"  # noqa: F405
