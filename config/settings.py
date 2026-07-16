from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Project paths
    project_root: Path = Path(__file__).parent.parent
    session_dir: Path = Path("data/sessions")
    screenshot_dir: Path = Path("data/screenshots")

    # Database
    database_url: str = "postgresql+asyncpg://shuju2:shuju2_dev@localhost:5432/shuju2"
    database_url_sync: str = "postgresql+psycopg2://shuju2:shuju2_dev@localhost:5432/shuju2"

    # Redis
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"
    celery_result_backend: str = "redis://localhost:6379/2"

    # Chanmama credentials
    chanmama_username: str = ""
    chanmama_password: str = ""

    # Browser
    browser_headless: bool = False
    browser_slow_mo: int = 0
    browser_viewport_width: int = 1440
    browser_viewport_height: int = 900
    browser_use_cdp: bool = False
    browser_cdp_url: str | None = None
    browser_cdp_port: int = 9222
    browser_chrome_exe: str = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    browser_chrome_profile_dir: str = "data/chrome_profile"

    # Anti-detection timing
    min_action_delay_ms: int = 500
    max_action_delay_ms: int = 3000
    scroll_segment_count_min: int = 3
    scroll_segment_count_max: int = 6
    tap_coordinate_jitter_px: int = 15

    # Session
    session_max_age_hours: int = 24

    # Task timeout (minutes)
    task_timeout_minutes: int = 10

    # Lightweight sales request window
    chanmama_snapshot_days: int = 30


settings = Settings()
