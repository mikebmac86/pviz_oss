# SPDX-License-Identifier: AGPL-3.0-only
# backend/settings.py
"""
Application settings (environment). The free relaunch needs no payment, LLM or MCP
configuration: none is read here, and the application starts without any of it.

Usage policy and admission defaults live in services/usage_policy.py (PVIZ_QUOTA_*,
PVIZ_GLOBAL_DAILY_*); admission slot counts in s0/admission.py (PVIZ_ADMISSION_SLOTS_*).
"""
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # ---- Core app URLs ----
    pviz_app_base_url: str = Field(validation_alias="PVIZ_APP_BASE_URL")
    pviz_app_front_url: str = Field(validation_alias="PVIZ_APP_FRONT_URL")

    # ---- Database / Redis ----
    database_url: str = Field(validation_alias="DATABASE_URL")
    redis_url: str = Field(validation_alias="REDIS_URL")

    # ---- JWT / Auth ----
    jwt_secret_key: str = Field(validation_alias="JWT_SECRET_KEY")
    pviz_access_token_expire_minutes: int = Field(default=60, validation_alias="PVIZ_ACCESS_TOKEN_EXPIRE_MINUTES")

    # ---- S3-compatible artifact storage ----
    pviz_s3_endpoint_internal: str = Field(validation_alias="PVIZ_S3_ENDPOINT_INTERNAL")
    pviz_s3_endpoint_public: str = Field(validation_alias="PVIZ_S3_ENDPOINT_PUBLIC")
    pviz_artifacts_bucket: str = Field(validation_alias="PVIZ_ARTIFACTS_BUCKET")
    pviz_artifacts_prefix: str = Field(default="artifacts", validation_alias="PVIZ_ARTIFACTS_PREFIX")

    aws_access_key_id: str = Field(validation_alias="AWS_ACCESS_KEY_ID")
    aws_secret_access_key: str = Field(validation_alias="AWS_SECRET_ACCESS_KEY")
    aws_region: str = Field(validation_alias="AWS_REGION")

    # ---- Analyzer / worker config ----
    pviz_work_dir: str = Field(validation_alias="PVIZ_WORK_DIR")
    pviz_max_job_retries: int = Field(default=2, validation_alias="PVIZ_MAX_JOB_RETRIES")

    # ---- Emailer config ----
    pviz_email_mode: str = Field(default="console", validation_alias="PVIZ_EMAIL_MODE")
    pviz_email_output_dir: str = Field(default="/tmp/pviz_emails", validation_alias="PVIZ_EMAIL_OUTPUT_DIR")

    pviz_from_email: str = Field(default="mikemc@pvizgenerator.com", validation_alias="PVIZ_FROM_EMAIL")
    pviz_smtp_host: str | None = Field(default=None, validation_alias="PVIZ_SMTP_HOST")
    pviz_smtp_port: int = Field(default=2525, validation_alias="PVIZ_SMTP_PORT")
    pviz_smtp_username: str | None = Field(default=None, validation_alias="PVIZ_SMTP_USERNAME")
    pviz_smtp_password: str | None = Field(default=None, validation_alias="PVIZ_SMTP_PASSWORD")
    pviz_smtp_use_tls: bool = Field(default=True, validation_alias="PVIZ_SMTP_USE_TLS")

    # ---- OAuth (optional: unset = that sign-in method answers 503 oauth_not_configured) ----
    github_client_id: str = Field(default="", validation_alias="GITHUB_CLIENT_ID")
    github_client_secret: str = Field(default="", validation_alias="GITHUB_CLIENT_SECRET")
    google_client_id: str = Field(default="", validation_alias="GOOGLE_CLIENT_ID")
    google_client_secret: str = Field(default="", validation_alias="GOOGLE_CLIENT_SECRET")

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
    )

    # ---- Session cookie (P2a, AP-A02-10) ----
    # Domain attribute of the pviz_auth / oauth_state cookies. Unset: the production value.
    # Empty: a host-only cookie (local development on localhost).
    pviz_cookie_domain: str = Field(default=".pvizgenerator.com", validation_alias="PVIZ_COOKIE_DOMAIN")


settings = Settings()
