from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import List, Optional


# ==================== CLI Export Module Data Classes ====================
@dataclass
class CLIToolStatus:
    """CLI tool installation status"""

    cli_type: str  # "claude" | "codex" | "gemini"
    installed: bool  # Whether installed (configuration directory exists)
    config_dir: Optional[Path]  # Configuration directory path
    has_config: bool  # Whether a configuration file already exists
    version: Optional[str] = None  # CLI version (if detectable)


@dataclass
class ValidationResult:
    """Provider configuration validation result"""

    valid: bool
    errors: List[str]  # List of error messages
    warnings: List[str]  # List of warning messages

    @staticmethod
    def success() -> "ValidationResult":
        """Create a successful validation result"""
        return ValidationResult(valid=True, errors=[], warnings=[])

    @staticmethod
    def failure(
        errors: List[str], warnings: Optional[List[str]] = None
    ) -> "ValidationResult":
        """Create a failed validation result"""
        return ValidationResult(valid=False, errors=errors, warnings=warnings or [])


@dataclass
class ExportResult:
    """Single CLI tool export result"""

    success: bool
    cli_type: str
    backup_path: Optional[Path]
    error_message: Optional[str]
    files_written: List[Path]

    @staticmethod
    def ok(
        cli_type: str, files_written: List[Path], backup_path: Optional[Path] = None
    ) -> "ExportResult":
        """Create a successful export result"""
        return ExportResult(
            success=True,
            cli_type=cli_type,
            backup_path=backup_path,
            error_message=None,
            files_written=files_written,
        )

    @staticmethod
    def fail(
        cli_type: str, error_message: str, backup_path: Optional[Path] = None
    ) -> "ExportResult":
        """Create a failed export result"""
        return ExportResult(
            success=False,
            cli_type=cli_type,
            backup_path=backup_path,
            error_message=error_message,
            files_written=[],
        )


@dataclass
class BatchExportResult:
    """Batch export result"""

    total: int
    successful: int
    failed: int
    results: List[ExportResult]

    @property
    def all_success(self) -> bool:
        """Whether all exports succeeded"""
        return self.failed == 0

    @property
    def partial_success(self) -> bool:
        """Whether partially successful"""
        return self.successful > 0 and self.failed > 0


@dataclass
class BackupInfo:
    """Backup information"""

    path: Path
    cli_type: str
    created_at: datetime
    files: List[str]
