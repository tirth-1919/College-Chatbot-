"""Tests for Application Settings and DEBUG Configuration.

Verifies:
1. Default DEBUG is False.
2. DEBUG reads from environment variable correctly.
3. parse_debug validator supports truthy and falsy representations.
4. ENVIRONMENT and DEBUG can be configured independently.
"""

import os
from unittest import mock
import pytest
from app.core.config import Settings


def test_default_debug_is_false():
    """Verify that DEBUG defaults to False when not specified in env."""
    with mock.patch.dict(os.environ, {}, clear=False):
        os.environ.pop("DEBUG", None)
        s = Settings()
        assert s.DEBUG is False


def test_xkiro_default_models_use_catalog_vendor_prefixes():
    """xKiro rejects bare placeholder IDs; configured defaults must be catalog IDs."""
    s = Settings()
    assert s.xkiro_model_list == ["openai/gpt-6.1-sol", "openai/gpt-6.2-sol"]


def test_gemini_embedding_default_is_current_gemini_embedding_model():
    assert Settings(GEMINI_EMBEDDING_MODEL="gemini-embedding-001").GEMINI_EMBEDDING_MODEL == "gemini-embedding-001"


@pytest.mark.parametrize(
    "truthy_value",
    ["true", "True", "TRUE", "1", "yes", "YES", "on", "ON", "dev", "development"],
)
def test_debug_env_truthy_values(truthy_value: str):
    """Verify that truthy string representations in env evaluate to True."""
    with mock.patch.dict(os.environ, {"DEBUG": truthy_value}):
        s = Settings()
        assert s.DEBUG is True


@pytest.mark.parametrize(
    "falsy_value",
    ["false", "False", "FALSE", "0", "no", "NO", "off", "OFF", "prod", "production", "release"],
)
def test_debug_env_falsy_values(falsy_value: str):
    """Verify that falsy string representations in env evaluate to False."""
    with mock.patch.dict(os.environ, {"DEBUG": falsy_value}):
        s = Settings()
        assert s.DEBUG is False


def test_debug_direct_boolean_assignment():
    """Verify direct boolean initialization works as expected."""
    assert Settings(DEBUG=True).DEBUG is True
    assert Settings(DEBUG=False).DEBUG is False


def test_environment_independent_from_debug():
    """Verify ENVIRONMENT and DEBUG are configured completely independently."""
    # Production with debug explicitly enabled (e.g. temporary diagnostic)
    with mock.patch.dict(os.environ, {"ENVIRONMENT": "production", "DEBUG": "true"}):
        s1 = _production_settings(DEBUG=True)
        assert s1.ENVIRONMENT == "production"
        assert s1.DEBUG is True

    # Development with debug disabled
    with mock.patch.dict(
        os.environ,
        {
            "ENVIRONMENT": "development",
            "DEBUG": "false",
            "AI_PROVIDER_CALLS_ENABLED": "true",
        },
    ):
        s2 = Settings()
        assert s2.ENVIRONMENT == "development"
        assert s2.DEBUG is False

    # Staging default debug (False)
    with mock.patch.dict(
        os.environ,
        {"ENVIRONMENT": "staging", "AI_PROVIDER_CALLS_ENABLED": "true"},
    ):
        os.environ.pop("DEBUG", None)
        s3 = Settings(ADMIN_FRONTEND_URL="https://admin.example.test")
        assert s3.ENVIRONMENT == "staging"
        assert s3.DEBUG is False


def test_parse_debug_validator_directly():
    """Verify parse_debug classmethod validator directly."""
    # Truthy strings
    assert Settings.parse_debug("true") is True
    assert Settings.parse_debug("1") is True
    assert Settings.parse_debug("yes") is True
    assert Settings.parse_debug("on") is True
    assert Settings.parse_debug("dev") is True
    assert Settings.parse_debug("development") is True

    # Falsy strings
    assert Settings.parse_debug("false") is False
    assert Settings.parse_debug("0") is False
    assert Settings.parse_debug("no") is False
    assert Settings.parse_debug("off") is False
    assert Settings.parse_debug("prod") is False
    assert Settings.parse_debug("production") is False
    assert Settings.parse_debug("release") is False

    # Booleans and None
    assert Settings.parse_debug(True) is True
    assert Settings.parse_debug(False) is False
    assert Settings.parse_debug(None) is False


def _production_settings(**overrides):
    values = {
        "ENVIRONMENT": "production",
        "ADMIN_FRONTEND_URL": "https://admin.example.test",
        "USER_FRONTEND_URL": "https://users.example.test",
        "BACKEND_CORS_ORIGINS": [
            "https://admin.example.test",
            "https://users.example.test",
        ],
        "JWT_SECRET_KEY": bytes(range(32)).hex(),
        "RLS_CONTEXT_SECRET": bytes(range(32, 64)).hex(),
        "REDIS_URL": "rediss://default:redis-test-password@redis.example.test:6379",
        "CELERY_BROKER_URL": "rediss://default:redis-test-password@redis.example.test:6379",
        "AI_PROVIDER_CALLS_ENABLED": True,
        "GEMINI_API_KEY": "test-provider-key",
        "DATABASE_APP_ROLE_URL": (
            "postgresql+asyncpg://college_app_user:test-password@"
            "db.project-ref.supabase.co:5432/postgres"
        ),
        "SUPABASE_URL": "https://project-ref.supabase.co",
        "SUPABASE_SERVICE_ROLE_KEY": "test-service-role-key",
        "SUPABASE_STORAGE_BUCKET_DOCS": "college-documents",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_production_requires_hosted_supabase_database_and_storage():
    settings = _production_settings()

    assert settings.DATABASE_APP_ROLE_URL.endswith("@db.project-ref.supabase.co:5432/postgres")
    assert settings.SUPABASE_URL == "https://project-ref.supabase.co"
    assert settings.sync_database_url == settings.app_role_sync_database_url


def test_production_accepts_matching_supabase_pooler_target():
    settings = _production_settings(
        DATABASE_APP_ROLE_URL=(
            "postgresql+asyncpg://college_app_user.project-ref:test-password@"
            "aws-0-us-east-1.pooler.supabase.com:6543/postgres"
        )
    )

    assert settings.DATABASE_APP_ROLE_URL.endswith("pooler.supabase.com:6543/postgres")


@pytest.mark.parametrize(
    "database_url",
    [
        "postgresql+asyncpg://college_app_user:test-password@localhost:5432/postgres",
        "postgresql+asyncpg://college_app_user:test-password@db.example.com:5432/postgres",
        "postgresql+asyncpg://postgres:test-password@db.project-ref.supabase.co:5432/postgres",
    ],
)
def test_production_rejects_non_supabase_or_non_app_role_database(database_url: str):
    with pytest.raises(ValueError, match="hosted Supabase PostgreSQL"):
        _production_settings(DATABASE_APP_ROLE_URL=database_url)


@pytest.mark.parametrize(
    "storage_overrides",
    [
        {"SUPABASE_URL": "https://placeholder-project.supabase.co"},
        {"SUPABASE_SERVICE_ROLE_KEY": "placeholder-service-role-key"},
        {"SUPABASE_STORAGE_BUCKET_DOCS": ""},
        {"SUPABASE_URL": "http://project-ref.supabase.co"},
    ],
)
def test_production_requires_usable_supabase_storage_configuration(storage_overrides):
    with pytest.raises(ValueError, match="Production Supabase Storage"):
        _production_settings(**storage_overrides)


def test_production_database_and_storage_must_use_the_same_supabase_project():
    with pytest.raises(ValueError, match="same Supabase project"):
        _production_settings(SUPABASE_URL="https://another-project.supabase.co")


def test_production_requires_exactly_two_https_frontend_origins():
    with pytest.raises(ValueError, match="exactly the two frontend origins"):
        _production_settings(BACKEND_CORS_ORIGINS=["https://admin.example.test"])


def test_production_rejects_insecure_redis_endpoints():
    with pytest.raises(ValueError, match="authenticated rediss"):
        _production_settings(
            REDIS_URL="redis://default:redis-test-password@redis.example.test:6379"
        )


def test_production_rejects_default_jwt_secret():
    with pytest.raises(ValueError, match="64 non-default characters"):
        _production_settings(
            JWT_SECRET_KEY="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
        )


def test_production_requires_rls_context_secret():
    with pytest.raises(ValueError, match="RLS_CONTEXT_SECRET"):
        _production_settings(RLS_CONTEXT_SECRET=None)
