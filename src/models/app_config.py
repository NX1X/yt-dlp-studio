"""
Application configuration data model.

This module defines the configuration structure for YT-DLP Studio.
"""

from dataclasses import asdict, dataclass, field
from typing import Any

# Allowed text sizes in percent.
TEXT_SCALES = (100, 115, 130, 150)


@dataclass
class AppConfig:
    """
    Application configuration settings.

    This class holds all user-configurable settings for the application.
    Settings are persisted to a JSON file using ConfigManager.

    Attributes:
        output_directory: Default directory for downloaded files
        default_quality: Default quality selection
        window_width: Last window width (for saving window size)
        window_height: Last window height
        last_url: Last URL entered (for convenience)
        check_updates_on_startup: Run a silent update check at launch
        skipped_update_version: Release version the user chose to skip
        last_update_check: ISO timestamp of the last successful update check
        notifications_enabled: Show desktop notifications for download events
        close_to_tray: Hide the window to the system tray on close, instead of quitting
        more_options_open: The "More options" section of the Download tab is open
        activity_log_open: The "Activity log" section of the Download tab is open
        theme: UI theme, "dark" (default) or "light"
        text_scale: Text size in percent: 100 (default), 115, 130 or 150
        cookies_browser: Browser to read cookies from for downloads ("" = none)
        cookies_profile: Browser profile name or folder ("" = default profile)
        proxy_url: Proxy for downloads and info look-ups ("" = no proxy).
            May hold a user name and password; never log it unmasked.
        filename_template_preset: File name preset (see download_options.FILENAME_PRESETS)
        custom_filename_template: yt-dlp template for the "custom" preset
        auto_folder: Automatic subfolder: "off", "site", "channel" or "date" (see download_options.AUTO_FOLDER_MODES)
        video_codec_preference: Preferred video codec ("any", "h264", "h265", "vp9", "av1")
        audio_codec_preference: Preferred audio codec for videos ("any", "aac", "opus", "vorbis")
        custom_format: yt-dlp format string that replaces quality and codecs ("" = not used)
        legal_notice_accepted: The user clicked "I understand" on the first-start legal notice
        remote_notify_channels: Channels that get a message when a download ends
            ("discord", "slack", "telegram", "email", "webhook"). Only the
            non-secret settings of the channels are kept here; webhook URLs,
            the bot token and the SMTP password live in the secret store
            (see backend/secret_store.py), never in this file.
        download_presets: Saved download presets, as plain dicts (see
            backend/download_presets.py). Checked when they are loaded.

    The advanced download fields are checked when they are used (see
    backend/download_preferences.py), not in ``validate()``: a bad value
    there falls back to its default instead of resetting the whole config.
    """

    output_directory: str
    default_quality: str = "Best Quality"
    window_width: int = 900
    window_height: int = 700
    last_url: str = ""
    check_updates_on_startup: bool = False
    skipped_update_version: str = ""
    last_update_check: str = ""
    notifications_enabled: bool = True
    close_to_tray: bool = False
    # Download tab sections that the user left open (both closed by default)
    more_options_open: bool = False
    activity_log_open: bool = False
    # UI theme, "dark" or "light". Unknown values start in dark (see ThemeMode.from_value).
    theme: str = "dark"
    # Text size in percent (1.3.0). One of TEXT_SCALES; 100 keeps the old look,
    # and a config file from an older version has no such key.
    text_scale: int = 100
    # Advanced download options (0.5.0)
    cookies_browser: str = ""
    cookies_profile: str = ""
    proxy_url: str = ""
    filename_template_preset: str = "title_quality"
    custom_filename_template: str = ""
    # Automatic folders (1.2.0). Off by default; a config file from an older
    # version has no such key and keeps the old behavior.
    auto_folder: str = "off"
    video_codec_preference: str = "any"
    audio_codec_preference: str = "any"
    custom_format: str = ""
    # First-start legal notice (1.2.0). A config file from an older version has
    # no such key, so an upgrading user sees the notice once.
    legal_notice_accepted: bool = False
    # Download presets (1.2.0). An older config file has no such key and
    # loads with an empty list.
    download_presets: list[dict[str, Any]] = field(default_factory=list)
    # Remote notifications (1.4.0). Non-secret settings only. An older config
    # file has no such keys and loads with all channels off.
    remote_notify_channels: list[str] = field(default_factory=list)
    remote_notify_finished: bool = True
    remote_notify_failed: bool = True
    telegram_chat_id: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_security: str = "starttls"  # "starttls" or "ssl"
    smtp_user: str = ""
    smtp_from: str = ""
    smtp_to: str = ""
    webhook_format: str = "json"  # "json" or "text"

    def __post_init__(self) -> None:
        """Replace an unknown text size by 100, so one bad value keeps the other settings."""
        if isinstance(self.text_scale, bool) or self.text_scale not in TEXT_SCALES:
            self.text_scale = 100

    def to_dict(self) -> dict[str, Any]:
        """
        Convert config to dictionary for JSON serialization.

        Returns:
            Dictionary representation of config
        """
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        """
        Create AppConfig from dictionary.

        Args:
            data: Dictionary with config values

        Returns:
            AppConfig instance
        """
        return cls(**data)

    def validate(self) -> bool:
        """
        Validate configuration values.

        Returns:
            True if valid, False otherwise
        """
        # Check output directory is not empty
        if not self.output_directory:
            return False

        # Check window dimensions are reasonable
        if self.window_width < 600 or self.window_height < 400:
            return False

        # Check quality is valid
        from ..utils.constants import QUALITY_NAMES

        if self.default_quality not in QUALITY_NAMES:
            return False

        return True

    def __repr__(self) -> str:
        """String representation for debugging."""
        return (
            f"AppConfig(output_directory={self.output_directory}, "
            f"default_quality={self.default_quality}, "
            f"window={self.window_width}x{self.window_height})"
        )
