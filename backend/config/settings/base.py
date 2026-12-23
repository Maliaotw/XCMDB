"""Shared settings. Every secret comes from the environment; nothing real is committed."""

from datetime import timedelta
from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env", overwrite=False)

SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])
CSRF_TRUSTED_ORIGINS = env.list("DJANGO_CSRF_TRUSTED_ORIGINS", default=[])
# Render sets the service's public host name; nothing to configure by hand there.
if RENDER_HOST := env("RENDER_EXTERNAL_HOSTNAME", default=""):
    ALLOWED_HOSTS.append(RENDER_HOST)
    CSRF_TRUSTED_ORIGINS.append(f"https://{RENDER_HOST}")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "django_filters",
    "drf_spectacular",
    "drf_spectacular_sidecar",
    "apps.accounts",
    "apps.org",
    "apps.rbac",
    "apps.inventory",
    "apps.assets",
    "apps.virtualization",
    "apps.cloud",
    "apps.dashboard",
    "apps.collect",
    "apps.audit",
    "apps.approvals",
    "apps.provision",
    "apps.configmgmt",
    "apps.agents",
    "apps.topology",
    "apps.demo",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

DATABASES = {"default": env.db("DATABASE_URL")}
DATABASES["default"]["CONN_MAX_AGE"] = env.int("DB_CONN_MAX_AGE", default=60)
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_USER_MODEL = "accounts.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]

LANGUAGE_CODE = "zh-hant"
TIME_ZONE = "Asia/Taipei"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "apps.accounts.auth.JWTAuthentication",
        "apps.accounts.tokens.ApiTokenAuthentication",
    ],
    # Per user (or per IP before login). Counters live in the shared DB cache below.
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_PAGINATION_CLASS": "core.pagination.PageNumberPagination",
    "PAGE_SIZE": 20,
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "core.exceptions.problem_exception_handler",
    "DEFAULT_THROTTLE_RATES": {
        "login": env("THROTTLE_LOGIN", default="10/min"),
        "anon": env("THROTTLE_ANON", default="60/min"),
        "user": env("THROTTLE_USER", default="600/min"),
        "agent": env("THROTTLE_AGENT", default="30/min"),
    },
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
    # How many reverse proxies sit in front of Django. 0 = ignore X-Forwarded-For (direct hits);
    # compose sets 1 for nginx. Used by throttling and the login log.
    "NUM_PROXIES": env.int("NUM_PROXIES", default=0),
}

# Throttle counters must be shared by every gunicorn worker.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "xcmdb_cache",
    }
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=env.int("JWT_ACCESS_MINUTES", default=15)),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=env.int("JWT_REFRESH_DAYS", default=7)),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": True,
    "SIGNING_KEY": env("JWT_SIGNING_KEY", default=SECRET_KEY),
    "AUTH_HEADER_TYPES": ("Bearer",),
}

# Refresh token lives in an httpOnly cookie scoped to the auth endpoints.
REFRESH_COOKIE_NAME = "xcmdb_refresh"
REFRESH_COOKIE_PATH = "/api/v1/auth/"
REFRESH_COOKIE_SECURE = env.bool("REFRESH_COOKIE_SECURE", default=True)
REFRESH_COOKIE_SAMESITE = "Strict"

SPECTACULAR_SETTINGS = {
    "TITLE": "XCMDB API",
    "DESCRIPTION": "XCMDB v2：機房資產 → 虛擬機、雲資源，業務線 × RBAC 權限。",
    "VERSION": "2.0.0-phase5",
    "SERVE_INCLUDE_SCHEMA": False,
    "SWAGGER_UI_DIST": "SIDECAR",
    "SWAGGER_UI_FAVICON_HREF": "SIDECAR",
    "REDOC_DIST": "SIDECAR",
    "COMPONENT_SPLIT_REQUEST": True,
    "SCHEMA_PATH_PREFIX": r"/api/v1",
    "ENUM_NAME_OVERRIDES": {
        "NodeKindEnum": "apps.org.models.NodeKind",
        "ResourceKindEnum": "apps.inventory.models.ResourceKind",
        "DeviceKindEnum": "apps.assets.models.DeviceKind",
        "ResourceSourceEnum": "apps.inventory.models.Source",
        "ResourceStatusEnum": "apps.inventory.models.Status",
        "ManagedStateEnum": "apps.inventory.models.ManagedState",
        "PowerStateEnum": "apps.virtualization.models.PowerState",
        "ProviderEnum": "apps.cloud.models.Provider",
        "JobStatusEnum": "apps.collect.models.JobStatus",
        "JobTriggerEnum": "apps.collect.models.JobTrigger",
        "SourceKindEnum": "apps.collect.models.SourceKind",
        "ChangeActionEnum": "apps.collect.models.ChangeAction",
        "RuleMatchEnum": "apps.collect.models.RuleMatch",
        "AuditActionEnum": "apps.audit.models.AuditAction",
        "ApprovalStatusEnum": "apps.approvals.models.ApprovalStatus",
        "ApprovalKindEnum": "apps.approvals.models.ApprovalKind",
        "VMRequestStatusEnum": "apps.provision.models.RequestStatus",
        "GuestOSEnum": "apps.provision.models.GuestOS",
        "ProvisionerEnum": "apps.provision.models.Provisioner",
        "TemplateKindEnum": "apps.configmgmt.models.TemplateKind",
        "TemplateValidatorEnum": "apps.configmgmt.models.Validator",
        "ConfigRunModeEnum": "apps.configmgmt.models.RunMode",
        "ConfigRunStatusEnum": "apps.configmgmt.models.RunStatus",
        "ConfigHostStatusEnum": "apps.configmgmt.models.HostStatus",
        "TopologyNodeTypeEnum": "apps.topology.graph.NodeType",
    },
    "POSTPROCESSING_HOOKS": [
        "drf_spectacular.hooks.postprocess_schema_enums",
    ],
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", default="INFO")},
}
DEMO_PASSWORD = env("DEMO_PASSWORD", default="xcmdb-demo")

# --- 採集（phase 2）: Celery + Redis ---------------------------------------------------------------
CELERY_BROKER_URL = env("CELERY_BROKER_URL", default="redis://localhost:6379/0")
CELERY_TASK_ALWAYS_EAGER = env.bool("CELERY_TASK_ALWAYS_EAGER", default=False)
CELERY_TASK_ACKS_LATE = True  # a worker killed mid-task leaves the message for another worker…
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TIMEZONE = TIME_ZONE
#: …and the reaper (`manage.py reap_jobs`, its own process) catches what the broker can't:
#: a running job whose heartbeat stopped.
COLLECT_STALE_SECONDS = env.int("COLLECT_STALE_SECONDS", default=120)
COLLECT_RETRY_BACKOFF = env.list("COLLECT_RETRY_BACKOFF", cast=int, default=[10, 30])
#: Only for scripts/verify.sh: lets a source sleep (config.debug_delay_seconds) so a worker can be killed mid-run.
COLLECT_ALLOW_DEBUG_DELAY = env.bool("COLLECT_ALLOW_DEBUG_DELAY", default=False)
CELERY_BEAT_SCHEDULE = {
    "schedule-due-sources": {"task": "apps.collect.tasks.schedule_due_sources", "schedule": 60.0},
    "mark-lost-agents": {
        "task": "apps.agents.tasks.mark_lost_agents",
        "schedule": env.float("AGENT_SWEEP_SECONDS", default=30.0),
    },
    "purge-agent-data": {"task": "apps.agents.tasks.purge_agent_data", "schedule": 3600.0},
}

# --- 配置管理（phase 4）: Ansible over SSH; the key is a file on the worker, never in the database --
CONFIG_EXECUTOR = env("CONFIG_EXECUTOR", default="ansible")  # "ansible" | "sim" (in-memory) | "demo-sim"
CONFIG_SSH_KEY_FILE = env("CONFIG_SSH_KEY_FILE", default="/var/lib/xcmdb/ssh/id_ed25519")
#: the simulated hosts get new host keys on every start; turn this on (with known_hosts) for real hosts
CONFIG_SSH_HOST_KEY_CHECKING = env.bool("CONFIG_SSH_HOST_KEY_CHECKING", default=False)
CONFIG_SSH_CONNECT_TIMEOUT = env.int("CONFIG_SSH_CONNECT_TIMEOUT", default=10)
CONFIG_FORKS = env.int("CONFIG_FORKS", default=10)
CONFIG_RUN_TIMEOUT = env.int("CONFIG_RUN_TIMEOUT", default=600)
#: a real push to hosts under an 環境 with one of these codes waits for 審批
CONFIG_APPROVAL_ENV_CODES = env.list("CONFIG_APPROVAL_ENV_CODES", default=["prod"])
#: a template may only write under these directories (no /etc/shadow, no cron, no authorized_keys)
CONFIG_DEST_PREFIXES = env.list(
    "CONFIG_DEST_PREFIXES", default=["/etc/nginx/", "/etc/ssh/sshd_config.d/", "/etc/xcmdb/", "/opt/xcmdb/"]
)
#: rendering one host runs in a child process with these limits (a template can't hang the worker)
CONFIG_RENDER_TIMEOUT = env.float("CONFIG_RENDER_TIMEOUT", default=5.0)
CONFIG_RENDER_MEMORY_MB = env.int("CONFIG_RENDER_MEMORY_MB", default=256)

# --- Agent 回報（phase 5）: HMAC-signed reports, 納管狀態, 7 days of load ----------------------------
#: each agent's secret is HMAC(AGENT_MASTER_KEY, key id + salt); defaults to SECRET_KEY. Set it (and keep
#: it out of the database) anywhere public: whoever has both the database and this key can forge reports.
AGENT_MASTER_KEY = env("AGENT_MASTER_KEY", default="")
#: a report whose timestamp is further than this from the server clock is refused (and so is a replay)
AGENT_MAX_SKEW_SECONDS = env.int("AGENT_MAX_SKEW_SECONDS", default=300)
#: 失聯 after max(this, 2 × the agent's interval) without a report
AGENT_LOST_SECONDS = env.int("AGENT_LOST_SECONDS", default=300)
#: …but never longer than this, whatever interval an agent reports
AGENT_LOST_MAX_SECONDS = env.int("AGENT_LOST_MAX_SECONDS", default=900)
AGENT_HISTORY_DAYS = env.int("AGENT_HISTORY_DAYS", default=7)
AGENT_MAX_BODY_BYTES = env.int("AGENT_MAX_BODY_BYTES", default=256 * 1024)
#: seed_demo writes the demo agents' credentials here (a volume the fake hosts and agent-sim read)
AGENT_CREDENTIALS_DIR = env("AGENT_CREDENTIALS_DIR", default="")

# --- 公開 demo（phase 6）: one container, no simulator containers, data resets every day ----------
#: replay recorded simulator snapshots, simulate the agents in the worker, Ansible → in-memory hosts
DEMO_LITE = env.bool("DEMO_LITE", default=False)
#: reset when the data is older than this (checked on every worker start and every night at 04:00)
DEMO_RESET_HOURS = env.int("DEMO_RESET_HOURS", default=20)
#: the simulated agents report this often; they post to the demo's own gunicorn, signed like a real agent
DEMO_AGENT_INTERVAL = env.int("DEMO_AGENT_INTERVAL", default=300)
DEMO_AGENT_SERVER = env("DEMO_AGENT_SERVER", default="http://127.0.0.1:8000")
#: the built SPA; when set, Django serves it (one origin, so the refresh cookie needs no CORS)
DEMO_SPA_DIR = env("DEMO_SPA_DIR", default="")
#: a row still waiting for its Celery message after this long gets it again (the free Redis forgets)
DEMO_ORPHAN_SECONDS = env.int("DEMO_ORPHAN_SECONDS", default=120)
#: reset early when the database grows past this (Neon's free plan stops at 1 GB)
DEMO_MAX_DB_MB = env.int("DEMO_MAX_DB_MB", default=400)
if DEMO_LITE:
    from celery.schedules import crontab

    CONFIG_EXECUTOR = "demo-sim"  # SimExecutor whose hosts are kept in the database (apps.demo.executor)
    PASSWORD_HASHERS = [
        "core.hashers.DemoPBKDF2PasswordHasher",
        "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    ]
    CELERY_BEAT_SCHEDULE |= {
        "demo-agents": {"task": "apps.demo.tasks.demo_tick", "schedule": float(DEMO_AGENT_INTERVAL)},
        "demo-reap": {
            "task": "apps.demo.tasks.demo_reap",
            "schedule": env.float("COLLECT_REAP_INTERVAL", default=30.0),
        },
        "demo-nightly-reset": {"task": "apps.demo.tasks.demo_reset", "schedule": crontab(hour=4, minute=0)},
        "demo-heal": {"task": "apps.demo.tasks.demo_heal", "schedule": 900.0},
    }
    #: requests stay small (no 2 MB template descriptions piling up in the audit log)
    DATA_UPLOAD_MAX_MEMORY_SIZE = env.int("DEMO_MAX_BODY_BYTES", default=128 * 1024)
    #: every visitor shares the 3 demo accounts: count per account *and* per address
    REST_FRAMEWORK["DEFAULT_THROTTLE_CLASSES"] = [
        "rest_framework.throttling.AnonRateThrottle",
        "core.throttling.UserIpRateThrottle",
    ]
if DEMO_SPA_DIR:
    WHITENOISE_ROOT = DEMO_SPA_DIR
    #: Vite puts a content hash in every file under /assets/: cache those for a year
    #: …and keep WhiteNoise's own rule for Django's hashed /static/ files (setting this replaces it)
    WHITENOISE_IMMUTABLE_FILE_TEST = r"^/(assets/|static/.+\.[0-9a-f]{12}\.)"
#: one JSON object per log line (LOG_FORMAT=json) for hosts that index logs
if env("LOG_FORMAT", default="text") == "json":
    LOGGING["formatters"] = {"json": {"()": "core.logging.JsonFormatter"}}
    LOGGING["handlers"]["console"]["formatter"] = "json"
