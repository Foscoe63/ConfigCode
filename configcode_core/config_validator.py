from __future__ import annotations

from typing import Any, Dict, List, Tuple


class ConfigValidator:
    """Config file validator - checks if OpenCode config format is correct"""

    @staticmethod
    def _is_blank(value: Any) -> bool:
        if value is None:
            return True
        if isinstance(value, str):
            return value.strip() == ""
        return False

    PROVIDER_REQUIRED_FIELDS = ["npm", "options"]
    PROVIDER_OPTIONS_REQUIRED = ["baseURL", "apiKey"]
    MODEL_RECOMMENDED_FIELDS = ["name", "limit"]
    OHMY_AGENT_REQUIRED_FIELDS = ["model"]
    OHMY_CATEGORY_REQUIRED_FIELDS = ["model"]
    VALID_NPM_PACKAGES = [
        "@ai-sdk/anthropic",
        "@ai-sdk/openai",
        "@ai-sdk/openai-compatible",
        "@ai-sdk/google",
        "@ai-sdk/azure",
        "@ai-sdk/amazon-bedrock",
        "@ai-sdk/google-vertex",
        "@ai-sdk/mistral",
        "@ai-sdk/xai",
        "@ai-sdk/togetherai",
        "@ai-sdk/cohere",
        "@ai-sdk/deepseek",
    ]

    @staticmethod
    def validate_opencode_config(config: Dict) -> List[Dict]:
        issues = []

        if config is None:
            issues.append(
                {
                    "level": "error",
                    "path": "root",
                    "message": "Configuration file cannot be parsed or read",
                }
            )
            return issues

        if not isinstance(config, dict):
            issues.append(
                {"level": "error", "path": "root", "message": "Configuration root must be an object type"}
            )
            return issues

        if not config or config == {}:
            issues.append(
                {
                    "level": "warning",
                    "path": "root",
                    "message": "Configuration is empty; no Provider has been added yet",
                }
            )
            return issues

        schema = config.get("$schema")
        if schema != "https://opencode.ai/config.json":
            issues.append(
                {
                    "level": "warning",
                    "path": "$schema",
                    "message": "It is recommended to set $schema to https://opencode.ai/config.json",
                }
            )

        providers = config.get("provider", {})
        if not providers:
            issues.append(
                {
                    "level": "warning",
                    "path": "provider",
                    "message": "No Provider configured",
                }
            )
        if not isinstance(providers, dict):
            issues.append(
                {
                    "level": "error",
                    "path": "provider",
                    "message": "provider must be an object type",
                }
            )
            return issues

        for provider_name, provider_data in providers.items():
            provider_path = f"provider.{provider_name}"

            if not isinstance(provider_data, dict):
                issues.append(
                    {
                        "level": "error",
                        "path": provider_path,
                        "message": f"The value of Provider '{provider_name}' must be an object, currently {type(provider_data).__name__}",
                    }
                )
                continue

            for field in ConfigValidator.PROVIDER_REQUIRED_FIELDS:
                if field not in provider_data:
                    issues.append(
                        {
                            "level": "error",
                            "path": f"{provider_path}.{field}",
                            "message": f"Provider '{provider_name}' is missing required field '{field}'",
                        }
                    )
                elif ConfigValidator._is_blank(provider_data.get(field)):
                    issues.append(
                        {
                            "level": "error",
                            "path": f"{provider_path}.{field}",
                            "message": f"Provider '{provider_name}' has empty '{field}'",
                        }
                    )

            npm = provider_data.get("npm", "")
            if npm and npm not in ConfigValidator.VALID_NPM_PACKAGES:
                issues.append(
                    {
                        "level": "warning",
                        "path": f"{provider_path}.npm",
                        "message": f"Provider '{provider_name}' npm package '{npm}' is not in the known list",
                    }
                )

            options = provider_data.get("options", {})
            if not isinstance(options, dict):
                issues.append(
                    {
                        "level": "error",
                        "path": f"{provider_path}.options",
                        "message": f"Provider '{provider_name}' options must be an object",
                    }
                )
            else:
                for opt_field in ConfigValidator.PROVIDER_OPTIONS_REQUIRED:
                    if opt_field not in options:
                        issues.append(
                            {
                                "level": "warning",
                                "path": f"{provider_path}.options.{opt_field}",
                                "message": f"Provider '{provider_name}' options is missing '{opt_field}'",
                            }
                        )
                    elif ConfigValidator._is_blank(options.get(opt_field)):
                        issues.append(
                            {
                                "level": "warning",
                                "path": f"{provider_path}.options.{opt_field}",
                                "message": f"Provider '{provider_name}' options.{opt_field} is empty",
                            }
                        )

            models = provider_data.get("models", {})
            if not isinstance(models, dict):
                issues.append(
                    {
                        "level": "error",
                        "path": f"{provider_path}.models",
                        "message": f"Provider '{provider_name}' models must be an object",
                    }
                )
            else:
                if not models:
                    issues.append(
                        {
                            "level": "warning",
                            "path": f"{provider_path}.models",
                            "message": f"Provider '{provider_name}' has no models configured",
                        }
                    )
                for model_id, model_data in models.items():
                    model_path = f"{provider_path}.models.{model_id}"
                    if ConfigValidator._is_blank(model_id):
                        issues.append(
                            {
                                "level": "error",
                                "path": model_path,
                                "message": f"Provider '{provider_name}' has empty model ID",
                            }
                        )
                        continue
                    if not isinstance(model_data, dict):
                        issues.append(
                            {
                                "level": "error",
                                "path": model_path,
                                "message": f"Model '{model_id}' value must be an object",
                            }
                        )
                        continue

                    limit = model_data.get("limit", {})
                    if not isinstance(limit, dict):
                        issues.append(
                            {
                                "level": "warning",
                                "path": f"{model_path}.limit",
                                "message": f"Model '{model_id}' limit should be an object",
                            }
                        )
                    elif limit:
                        context = limit.get("context")
                        output = limit.get("output")
                        if context is not None and not isinstance(context, int):
                            issues.append(
                                {
                                    "level": "warning",
                                    "path": f"{model_path}.limit.context",
                                    "message": f"Model '{model_id}' context should be an integer",
                                }
                            )
                        if output is not None and not isinstance(output, int):
                            issues.append(
                                {
                                    "level": "warning",
                                    "path": f"{model_path}.limit.output",
                                    "message": f"Model '{model_id}' output should be an integer",
                                }
                            )

        mcp = config.get("mcp", {})
        if mcp and not isinstance(mcp, dict):
            issues.append(
                {"level": "error", "path": "mcp", "message": "mcp must be an object type"}
            )
        elif isinstance(mcp, dict):
            for mcp_name, mcp_data in mcp.items():
                mcp_path = f"mcp.{mcp_name}"
                if not isinstance(mcp_data, dict):
                    issues.append(
                        {
                            "level": "error",
                            "path": mcp_path,
                            "message": f"MCP '{mcp_name}' value must be an object",
                        }
                    )
                    continue

                mcp_type = mcp_data.get("type")
                if mcp_type == "local" and "command" not in mcp_data:
                    issues.append(
                        {
                            "level": "warning",
                            "path": f"{mcp_path}.command",
                            "message": f"Local MCP '{mcp_name}' is missing the 'command' field",
                        }
                    )
                elif mcp_type == "remote" and "url" not in mcp_data:
                    issues.append(
                        {
                            "level": "warning",
                            "path": f"{mcp_path}.url",
                            "message": f"Remote MCP '{mcp_name}' is missing the 'url' field",
                        }
                    )

        agent = config.get("agent", {})
        if agent and not isinstance(agent, dict):
            issues.append(
                {"level": "error", "path": "agent", "message": "agent must be an object type"}
            )

        return issues

    @staticmethod
    def validate_ohmyopencode_config(config: Dict) -> List[Dict]:
        issues = []
        if not config:
            issues.append(
                {"level": "error", "path": "root", "message": "Configuration file is empty or cannot be parsed"}
            )
            return issues
        if not isinstance(config, dict):
            issues.append(
                {"level": "error", "path": "root", "message": "Configuration root must be an object type"}
            )
            return issues

        agents = config.get("agents", {})
        if not agents:
            issues.append(
                {"level": "warning", "path": "agents", "message": "No Agent configured"}
            )
        if agents and not isinstance(agents, dict):
            issues.append(
                {"level": "error", "path": "agents", "message": "agents must be an object type"}
            )
            return issues

        if isinstance(agents, dict):
            for agent_name, agent_data in agents.items():
                agent_path = f"agents.{agent_name}"
                if ConfigValidator._is_blank(agent_name):
                    issues.append(
                        {
                            "level": "error",
                            "path": agent_path,
                            "message": "Agent name is empty",
                        }
                    )
                    continue
                if not isinstance(agent_data, dict):
                    issues.append(
                        {
                            "level": "error",
                            "path": agent_path,
                            "message": f"The value of Agent '{agent_name}' must be an object",
                        }
                    )
                    continue
                for field in ConfigValidator.OHMY_AGENT_REQUIRED_FIELDS:
                    if field not in agent_data:
                        issues.append(
                            {
                                "level": "error",
                                "path": f"{agent_path}.{field}",
                                "message": f"Agent '{agent_name}' is missing required field '{field}'",
                            }
                        )
                    elif ConfigValidator._is_blank(agent_data.get(field)):
                        issues.append(
                            {
                                "level": "error",
                                "path": f"{agent_path}.{field}",
                                "message": f"Agent '{agent_name}' has empty '{field}'",
                            }
                        )
                if "description" in agent_data and ConfigValidator._is_blank(
                    agent_data.get("description")
                ):
                    issues.append(
                        {
                            "level": "warning",
                            "path": f"{agent_path}.description",
                            "message": f"Agent '{agent_name}' has empty description",
                        }
                    )

        categories = config.get("categories", {})
        if not categories:
            issues.append(
                {
                    "level": "warning",
                    "path": "categories",
                    "message": "No Category configured",
                }
            )
        if categories and not isinstance(categories, dict):
            issues.append(
                {
                    "level": "error",
                    "path": "categories",
                    "message": "categories must be an object type",
                }
            )
            return issues

        if isinstance(categories, dict):
            for category_name, category_data in categories.items():
                category_path = f"categories.{category_name}"
                if ConfigValidator._is_blank(category_name):
                    issues.append(
                        {
                            "level": "error",
                            "path": category_path,
                            "message": "Category name is empty",
                        }
                    )
                    continue
                if not isinstance(category_data, dict):
                    issues.append(
                        {
                            "level": "error",
                            "path": category_path,
                            "message": f"The value of Category '{category_name}' must be an object",
                        }
                    )
                    continue
                for field in ConfigValidator.OHMY_CATEGORY_REQUIRED_FIELDS:
                    if field not in category_data:
                        issues.append(
                            {
                                "level": "error",
                                "path": f"{category_path}.{field}",
                                "message": f"Category '{category_name}' is missing required field '{field}'",
                            }
                        )
                    elif ConfigValidator._is_blank(category_data.get(field)):
                        issues.append(
                            {
                                "level": "error",
                                "path": f"{category_path}.{field}",
                                "message": f"Category '{category_name}' has empty '{field}'",
                            }
                        )

                temperature = category_data.get("temperature")
                if temperature is not None and not isinstance(
                    temperature, (int, float)
                ):
                    issues.append(
                        {
                            "level": "warning",
                            "path": f"{category_path}.temperature",
                            "message": f"Category '{category_name}' temperature must be a number",
                        }
                    )
                if "description" in category_data and ConfigValidator._is_blank(
                    category_data.get("description")
                ):
                    issues.append(
                        {
                            "level": "warning",
                            "path": f"{category_path}.description",
                            "message": f"Category '{category_name}' has empty description",
                        }
                    )

        return issues

    @staticmethod
    def fix_provider_structure(config: Dict) -> Tuple[Dict, List[str]]:
        fixes = []
        if not config:
            return config, fixes

        providers = config.get("provider", {})
        if not isinstance(providers, dict):
            return config, fixes

        fixed_providers = {}
        for provider_name, provider_data in providers.items():
            if not isinstance(provider_data, dict):
                fixes.append(f"Skipping invalid Provider '{provider_name}' (value is not an object)")
                continue

            fixed_provider = dict(provider_data)

            if "npm" not in fixed_provider:
                fixed_provider["npm"] = "@ai-sdk/openai"
                fixes.append(f"Provider '{provider_name}': Adding default npm field")

            if "options" not in fixed_provider or not isinstance(
                fixed_provider.get("options"), dict
            ):
                fixed_provider["options"] = fixed_provider.get("options", {})
                if not isinstance(fixed_provider["options"], dict):
                    fixed_provider["options"] = {}
                fixes.append(f"Provider '{provider_name}': Fixing options field")

            if "baseURL" not in fixed_provider["options"]:
                fixed_provider["options"]["baseURL"] = ""
                fixes.append(f"Provider '{provider_name}': Adding empty baseURL")
            if "apiKey" not in fixed_provider["options"]:
                fixed_provider["options"]["apiKey"] = ""
                fixes.append(f"Provider '{provider_name}': Adding empty apiKey")

            if "models" not in fixed_provider:
                fixed_provider["models"] = {}
                fixes.append(f"Provider '{provider_name}': Adding empty models field")
            elif not isinstance(fixed_provider.get("models"), dict):
                fixed_provider["models"] = {}
                fixes.append(f"Provider '{provider_name}': Fixing models field to be an object")

            for model_id, model_cfg in list(fixed_provider.get("models", {}).items()):
                if not isinstance(model_cfg, dict):
                    continue
                if "limit" not in model_cfg:
                    continue

                limit = model_cfg.get("limit")
                if not isinstance(limit, dict):
                    model_cfg.pop("limit", None)
                    fixes.append(
                        f"Provider '{provider_name}' Model '{model_id}': Removed invalid limit"
                    )
                    continue

                normalized_limit = {}
                if isinstance(limit.get("context"), int):
                    normalized_limit["context"] = limit["context"]
                if isinstance(limit.get("output"), int):
                    normalized_limit["output"] = limit["output"]

                if normalized_limit:
                    model_cfg["limit"] = normalized_limit
                else:
                    model_cfg.pop("limit", None)
                    fixes.append(
                        f"Provider '{provider_name}' Model '{model_id}': Removed empty limit"
                    )

            ordered_provider = {}
            if "npm" in fixed_provider:
                ordered_provider["npm"] = fixed_provider["npm"]
            if "name" in fixed_provider:
                ordered_provider["name"] = fixed_provider["name"]
            if "options" in fixed_provider:
                ordered_provider["options"] = fixed_provider["options"]
            if "models" in fixed_provider:
                ordered_provider["models"] = fixed_provider["models"]
            for k, v in fixed_provider.items():
                if k not in ordered_provider:
                    ordered_provider[k] = v

            fixed_providers[provider_name] = ordered_provider

        config["provider"] = fixed_providers
        return config, fixes

    @staticmethod
    def get_issues_summary(issues: List[Dict]) -> str:
        """Generate issue summary"""
        errors = [i for i in issues if i["level"] == "error"]
        warnings = [i for i in issues if i["level"] == "warning"]

        lines = []
        if errors:
            lines.append(f"❌ {len(errors)} errors:")
            for e in errors[:5]:
                lines.append(f"  • {e['message']}")
            if len(errors) > 5:
                lines.append(f"  ... and {len(errors) - 5} more errors")

        if warnings:
            lines.append(f"⚠️ {len(warnings)} warnings:")
            for w in warnings[:5]:
                lines.append(f"  • {w['message']}")
            if len(warnings) > 5:
                lines.append(f"  ... and {len(warnings) - 5} more warnings")

        return "\n".join(lines) if lines else "✅ Configuration format is valid"
