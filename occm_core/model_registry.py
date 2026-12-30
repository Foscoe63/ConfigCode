from __future__ import annotations

from typing import Dict, List, Optional

from .auth_manager import AuthManager


class ModelRegistry:
    """Model Registry — manages all configured models"""

    def __init__(
        self,
        opencode_config: Optional[Dict],
        auth_manager: Optional[AuthManager] = None,
    ):
        self.config = opencode_config or {}
        self.auth_manager = auth_manager or AuthManager()
        self.models: Dict[str, bool] = {}
        self.native_providers: Dict[str, bool] = {}  # Configured native Providers
        self.refresh()

    def refresh(self):
        self.models = {}
        self.native_providers = {}

        providers = self.config.get("provider", {})
        for provider_name, provider_data in providers.items():
            if not isinstance(provider_data, dict):
                continue
            models = provider_data.get("models", {})
            for model_id in models.keys():
                full_ref = f"{provider_name}/{model_id}"
                self.models[full_ref] = True

        try:
            auth_data = self.auth_manager.read_auth()
            for provider_id in auth_data:
                if auth_data[provider_id]:
                    self.native_providers[provider_id] = True
        except Exception:
            pass

    def get_all_models(self) -> List[str]:
        return list(self.models.keys())

    def get_configured_native_providers(self) -> List[str]:
        """Get list of configured native Provider IDs"""
        return list(self.native_providers.keys())

    def is_native_provider_configured(self, provider_id: str) -> bool:
        """Check whether a native Provider is configured"""
        return provider_id in self.native_providers
