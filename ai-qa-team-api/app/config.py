from pydantic_settings import BaseSettings
from pydantic import BaseModel, Field, SecretStr, EmailStr, HttpUrl, field_validator
from typing import Literal


class FeatureFlags(BaseModel):
    platform_customer_deletion: bool = False
    managed_spend_guard: bool = False
    billing_checkout: bool = False
    billing_plan_upgrades: bool = False
    jira_story_import: bool = False
    knowledge_ask: bool = False
    knowledge_uploads: bool = False
    knowledge_media_processing: bool = False
    knowledge_image_interpretation: bool = False
    test_design_admin_review: bool = False
    manual_test_results: bool = False
    automation_execution_ui: bool = False
    automation_preview: bool = False
    orangehrm_automation: bool = False
    project_automation: bool = False
    project_action_library: bool = False
    account_invitation_email: bool = False
    test_execution_ui: bool = False
    separate_ai_allowances: bool = False
    customer_accounts: bool = False
    account_subscriptions: bool = False
    story_management: bool = False
    scenario_generation: bool = False
    test_generation: bool = False
    recorder: bool = False
    native_execution: bool = False
    visual_runner_lab: bool = False
    visual_runner_batches: bool = False
    approved_visual_run_admission: bool = False
    approved_visual_run_execution: bool = False
    approved_workflow_worker: bool = False
    bug_reproduction_ui: bool = False
    repository_ui: bool = False
    reusable_workflows: bool = False
    product_knowledge: bool = False
    story_analysis: bool = False
    jira_trigger: bool = False
    failure_diagnostics: bool = False
    self_healing: bool = False
    playwright_repo_adapter: bool = False
    selenium_repo_adapter: bool = False

    # Policy switches, not a declaration that these capabilities exist yet.
    repository_discovery: bool = True
    test_registry: bool = True
    test_data_generation: bool = True


class AIUsageSettings(BaseModel):
    bug_interpreter_credit_cost: int = Field(default=1, ge=1)
    bug_interpreter_max_input_chars: int = Field(default=20_000, ge=1)
    bug_interpreter_max_output_tokens: int = Field(default=1_200, ge=1)
    max_concurrent_requests: int = Field(default=1, ge=1)
    rate_limit_requests: int = Field(default=10, ge=1)
    rate_limit_window_seconds: int = Field(default=60, ge=1)
    concurrency_ttl_seconds: int = Field(default=300, ge=1)

class AIAllowanceSettings(BaseModel):
    free_managed: int = Field(default=25, ge=0)
    free_byok: int = Field(default=25, ge=0)
    pro_managed: int = Field(default=500, ge=0)
    pro_byok: int = Field(default=500, ge=0)
    enterprise_managed: int = Field(default=5000, ge=0)
    enterprise_byok: int = Field(default=5000, ge=0)


class PricingOfferSettings(BaseModel):
    monthly_usd: int = Field(default=49, ge=0)
    users_limit: int = Field(default=5, ge=1)
    projects_limit: int = Field(default=5, ge=0)
    stories_limit: int = Field(default=200, ge=0)
    scenarios_limit: int = Field(default=1000, ge=0)
    testcases_limit: int = Field(default=3000, ge=0)
    managed_ai_credits_limit: int = Field(default=500, ge=0)
    byok_ai_requests_limit: int = Field(default=500, ge=0)


class BusinessPricingOfferSettings(PricingOfferSettings):
    monthly_usd: int = Field(default=149, ge=0)
    users_limit: int = Field(default=15, ge=1)
    projects_limit: int = Field(default=20, ge=0)
    stories_limit: int = Field(default=1000, ge=0)
    scenarios_limit: int = Field(default=5000, ge=0)
    testcases_limit: int = Field(default=15000, ge=0)
    managed_ai_credits_limit: int = Field(default=2000, ge=0)
    byok_ai_requests_limit: int = Field(default=2000, ge=0)


class PricingSettings(BaseModel):
    managed_monthly_usd: int = Field(default=499, ge=0)
    byok_monthly_usd: int = Field(default=349, ge=0)
    pilot_fixed_usd: int = Field(default=1000, ge=0)
    team: PricingOfferSettings = Field(default_factory=PricingOfferSettings)
    business: BusinessPricingOfferSettings = Field(default_factory=BusinessPricingOfferSettings)
    additional_user_monthly_usd: int = Field(default=8, ge=0)
    ai_pack_requests: int = Field(default=500, ge=1)
    managed_pack_usd: int = Field(default=10, ge=0)
    byok_pack_usd: int = Field(default=5, ge=0)
    contact_url: HttpUrl | None = None

    @field_validator("contact_url")
    @classmethod
    def safe_contact(cls, value):
        if value and (value.scheme != "https" or value.username or value.password):
            raise ValueError("Pricing contact must be an HTTPS URL without credentials.")
        return value


class ManagedModelCost(BaseModel):
    input_micro_usd_per_million: int = Field(ge=1)
    output_micro_usd_per_million: int = Field(ge=1)


class ManagedSpendSettings(BaseModel):
    cutover_id: str = ""
    pricing_revision: str = ""
    rates_verified: bool = False
    per_request_micro_usd: int = Field(default=0, ge=0)
    platform_monthly_micro_usd: int = Field(default=0, ge=0)
    account_monthly_micro_usd: dict[str, int] = Field(default_factory=dict)
    models: dict[str, ManagedModelCost] = Field(default_factory=dict)


class BillingSettings(BaseModel):
    provider: Literal["stripe"] = "stripe"
    mode: Literal["test", "live"] = "test"
    stripe_key: SecretStr | None = None
    stripe_webhook_secret: SecretStr | None = None
    stripe_price_ids: dict[str, str] = Field(default_factory=dict)
    stripe_portal_configuration: str = ""
    app_origin: HttpUrl | None = None
    terms_url: HttpUrl | None = None
    privacy_url: HttpUrl | None = None
    commercial_terms_reviewed: bool = False
    tax_setup_verified: bool = False
    sandbox_qualified: bool = False
    live_mode_approved: bool = False


class KnowledgeIngestionSettings(BaseModel):
    storage_backend: str = "unconfigured"
    private_bucket: str = ""
    local_private_root: str = ""
    allow_local_development: bool = False
    infrastructure_verified: bool = False
    worker_python: str = ""
    decoder_engine: str = ""
    decoder_image: str = ""
    ffmpeg_path: str = ""
    ffprobe_path: str = ""
    max_upload_bytes: int = Field(default=104857600, ge=1024, le=104857600)
    max_duration_seconds: int = Field(default=1800, ge=1, le=1800)
    max_pages: int = Field(default=30, ge=1, le=50)
    max_images: int = Field(default=4, ge=0, le=4)
    processing_timeout_seconds: int = Field(default=120, ge=5, le=300)
    retention_days: int = Field(default=7, ge=1, le=30)
    speech_model: str = "whisper-1"


class Settings(BaseSettings):
    jira_secret_master_key: str | None = None
    jira_oauth_client_id: str | None = None
    jira_oauth_client_secret: str | None = None
    jira_oauth_redirect_uri: str | None = None
    # Reserved fail-closed gate: enable only after the encrypted storage cutover.
    knowledge_encryption_required: bool = False
    knowledge_ingestion: KnowledgeIngestionSettings = Field(default_factory=KnowledgeIngestionSettings)
    features: FeatureFlags = Field(default_factory=FeatureFlags)
    ai_allowances: AIAllowanceSettings = Field(default_factory=AIAllowanceSettings)
    pricing: PricingSettings = Field(default_factory=PricingSettings)
    ai_usage: AIUsageSettings = Field(default_factory=AIUsageSettings)
    managed_spend: ManagedSpendSettings = Field(default_factory=ManagedSpendSettings)
    billing: BillingSettings = Field(default_factory=BillingSettings)
    mongo_uri: str
    mongo_db: str
    mongo_tls_ca_file: str | None = None

    redis_host: str
    redis_port: int
    redis_username: str
    redis_password: str

    ai_provider: str = "openai"
    openai_api_key: str | None = None
    managed_ai_model: str = "gpt-4o-mini"
    llm_secret_master_key: str | None = None
    environment_secret_master_key: str | None = None
    app_env: str = "development"
    app_port: int = 8000
    enable_local_repositories: bool = False
    # Developer-owned paths only; never accepted from HTTP input.
    visual_runner_python: str | None = None
    visual_runner_chrome: str | None = None
    visual_runner_driver: str | None = None
    visual_runner_timeout_seconds: int = Field(default=90, ge=15, le=120)
    visual_batch_podman: str | None = None
    visual_batch_image: str | None = None  # Immutable local image ID, never a request field.
    visual_batch_global_slots: int = Field(default=5, ge=1, le=10)
    visual_batch_account_slots: int = Field(default=5, ge=1, le=10)
    visual_batch_project_slots: int = Field(default=5, ge=1, le=10)
    browserstack_username: str | None = None
    browserstack_access_key: str | None = None
    orangehrm_browserstack_proxy: str | None = None
    project_automation_browserstack_enabled: bool = False
    github_browserstack: bool = False
    project_automation_byo: bool = False
    github_browserstack_project: str | None = None
    github_browserstack_repository_id: int | None = None
    github_browserstack_app_id: str | None = None
    github_browserstack_installation_id: int | None = None
    github_browserstack_private_key: SecretStr | None = None
    github_browserstack_ref: Literal["dev", "main"] = "dev"
    browserstack_local_binary: str | None = None

    session_secret_key: str
    jwt_secret_key: str
    cors_origins: str | None = None
    google_client_id: str | None = None
    google_client_secret: str | None = None
    google_redirect_uri: str | None = None
    frontend_url: str | None = None
    platform_owner_email: str | None = None
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from_email: EmailStr | None = None

    github_client_id: str | None = None
    github_client_secret: str | None = None
    github_redirect_uri: str | None = None
    
    gitlab_client_id: str | None = None
    gitlab_client_secret: str | None = None
    gitlab_redirect_uri: str | None = None

    bitbucket_client_id: str | None = None
    bitbucket_client_secret: str | None = None
    bitbucket_redirect_uri: str | None = None
    class Config:
        env_file = ".env"
        env_nested_delimiter = "__"
        extra = "ignore"

settings = Settings()
