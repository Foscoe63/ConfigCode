# ConfigCode

<p align="center">
  <img src="assets/icon.png" alt="ConfigCode Logo" width="180" height="180">
</p>

<p align="center">
  <strong>🎨 Visual GUI Tool for Managing OpenCode and Oh My OpenCode Configuration Files</strong>
</p>

<p align="center">
  <a href="https://github.com/Foscoe63/ConfigCode/blob/main/LICENSE"><img src="https://img.shields.io/github/license/Foscoe63/ConfigCode?style=flat-square" alt="License"></a>
  <a href="https://github.com/Foscoe63/ConfigCode/stargazers"><img src="https://img.shields.io/github/stars/Foscoe63/ConfigCode?style=flat-square" alt="Stars"></a>
</p>

<p align="center">
  <a href="#-highlights">Highlights</a> •
  <a href="#-opencode-2-support">OpenCode 2</a> •
  <a href="#-features">Features</a> •
  <a href="#-configuration">Configuration</a> •
  <a href="#-version-history">Version History</a>
</p>

<p align="center">
  <a href="README.md">English</a> | <a href="README_ZH.md">简体中文</a>
</p>

---

## ✨ Highlights

> **Say goodbye to manual JSON editing - Configure your AI coding assistant with one click!**

- 🎨 **Fluent Design Style** - Microsoft design language, modern card layout, automatic dark/light theme switching
- 🚀 **Zero Learning Curve** - Visual operations, no need to memorize JSON structure, easy for beginners
- 🔧 **All-in-One Management** - Provider, Model, MCP, Agent, Permissions - all in one place
- 🛡️ **Smart Configuration Validation** - Auto-detect configuration issues on startup, one-click format error fixes
- 📦 **Cross-Platform Support** - Native support for Windows / macOS / Linux
- 🔄 **External Import** - One-click import from Claude Code, Codex, Gemini, and more

---

## 🆕 OpenCode 2 Support

ConfigCode (formerly OpenCode Config Manager) works with OpenCode 2, including the desktop app.

- **Active in OpenCode panel** — The Provider, MCP, Agent, Skill and Plugin pages list what OpenCode has actually loaded, with status. This includes providers you signed in to and items added by plugins. The panel is read-only and needs the `opencode` command (version 2) installed.
- **Native config format** — `providers`, `mcp.servers`, `plugins`, `agents` and `permissions` are read and saved back in the same shape. Entries you don't edit are written back unchanged.
- **Skill folders** — Skills are found in `~/.config/opencode/skills`, `~/.agents/skills` and `~/.claude/skills`, including grouping subfolders, plus the matching project folders.

Sign-ins are stored in OpenCode's own database, so add or remove them in OpenCode (`/connect`). The editable provider list shows only providers defined in your config file.

---

## 🎯 v1.8.1

### 🛠️ Stability & Codebase Polish
- **macOS Stability** — Robust config saves, JSONC parsing with trailing-comma tolerance, and comment-preserving in-place edits
- **Unified Provider/Model Flows** — Consistent model management across desktop and web with clearer fetch error messages (Cloudflare 1010 vs. invalid API key)
- **Regression Tests** — Added tests for JSONC parsing, model-fetch parsing, web provider fetch, and locale/i18n integrity
- **CI & Docs** — Added pytest CI workflow, documented ConfigCode Web source setup/testing, and installed full web requirements in web builds
- **English Codebase** — Source comments, docstrings, UI strings, scripts, and CI workflow translated to English; Chinese translations preserved in `locales/zh_CN.json`
- **Complete Bilingual Locales** — Filled all 24 missing `en_US` keys plus 15 keys missing from both locales; desktop translations now fall back to English and validate saved language preferences

### 🎨 v1.8.0 Highlights (Recap)

### 🆕 ConfigCode Web Edition
- **Full Web Interface** — 17 pages, NiceGUI-based, browser access with glassmorphism CSS design system
- **Custom Config Path** — `--config-dir` CLI arg / `OPENCODE_CONFIG_DIR` env var / auto-open browser
- **Cross-Platform Builds** — Windows exe / macOS zip / Linux tar.gz, unified release with desktop

### 🐛 Key Fixes
- **Provider Save Crash Fix** (Issue #1) — `hasattr` guard for `_on_models_fetched`
- **Web Scroll Jank Fix** — Removed blur/smooth-scroll, simplified transitions

### 🎨 Improvements
- Provider + Model merged into collapsible page
- Permission/Category/Rules inline editing
- Sidebar grouped navigation with icons

---

## 🎨 Features

### Provider Management
- ✅ Add/Edit/Delete custom API providers
- ✅ Support multiple SDKs: `@ai-sdk/anthropic`, `@ai-sdk/openai`, `@ai-sdk/google`, `@ai-sdk/azure`
- ✅ API key secure show/hide
- ✅ SDK compatibility smart hints

### Model Management
- ✅ **Preset Common Models Quick Select** - Claude, GPT-5, Gemini series one-click add
- ✅ **Complete Preset Config** - Select preset model auto-fill options and variants
- ✅ **Thinking Mode Support**:
  - Claude: `thinking.type`, `thinking.budgetTokens`
  - OpenAI: `reasoningEffort` (high/medium/low/xhigh)
  - Gemini: `thinkingConfig.thinkingBudget`

### MCP Server Management
- ✅ **Local Type** - Configure startup command and environment variables
- ✅ **Remote Type** - Configure server URL and request headers
- ✅ Support enable/disable, timeout settings
- ✅ Preset common MCP servers (Context7, Sentry, etc.)

### OpenCode Agent Configuration
- ✅ **Mode Settings** - primary / subagent / all
- ✅ **Parameter Config** - temperature, maxSteps, hidden, disable
- ✅ **Tool Permissions** - Configure available tools for Agent
- ✅ **Preset Templates** - build, plan, explore, code-reviewer, etc.

### Oh My OpenCode Support
- ✅ Agent Management - Bind Provider/Model
- ✅ Category Management - Temperature slider adjustment
- ✅ Preset Templates - oracle, librarian, explore, etc.

### Smart Features
- ✅ **Config Validator** - Auto-detect format issues on startup
- ✅ **Auto Fix** - One-click fix missing fields and format errors
- ✅ **JSONC Support** - Perfect compatibility with commented config files
- ✅ **External Import** - Support Claude Code, Codex, Gemini, cc-switch
- ✅ **Backup & Restore** - Multi-version backup management, one-click restore

### Other Features
- ✅ **GitHub Version Check** - Auto-detect latest version
- ✅ **Dark/Light Theme** - Auto-switch following system
- ✅ **Global Tooltip** - Mouse hover shows parameter descriptions
- ✅ **Unified Save Logic** - Save changes directly write to file

---

## ⚙️ Configuration

### Config File Locations

| Config File | Path |
|-------------|------|
| OpenCode | `~/.config/opencode/opencode.json` |
| Oh My OpenCode | `~/.config/opencode/oh-my-opencode.json` |
| Backup Directory | `~/.config/opencode/backups/` |
| ConfigCode settings | `~/.config/opencode/configcode-*.json` |
| Global skills | `~/.config/opencode/skills/`, `~/.agents/skills/`, `~/.claude/skills/` |

Settings saved by earlier versions (`occm-*.json`) are copied to the new names on first use.

### How OpenCode combines config files

OpenCode 2 reads `.json` or `.jsonc` files from these places. Project files add to and override the global file, and system-managed settings override both.

- Global: `~/.config/opencode/opencode.json`
- Project: `<project>/opencode.json` and `<project>/.opencode/opencode.json`
- System (managed): `/Library/Application Support/opencode/` on macOS, `/etc/opencode/` on Linux, `%ProgramData%\opencode\` on Windows

See the [OpenCode 2 migration guide](https://opencode.ai/docs/migrate-v1/) for details.

### Options vs Variants

According to [OpenCode Official Documentation](https://opencode.ai/docs/models/):

- **options**: Default config parameters for the model, used in every call
- **variants**: Switchable variant configs, toggle via `variant_cycle` shortcut

The example uses the version 1 keys, which OpenCode 2 still accepts. In its native format, `provider` becomes `providers`, `options` becomes `settings`, and `variants` is a list of entries with an `id`.

```json
{
  "provider": {
    "anthropic": {
      "models": {
        "claude-sonnet-4-5-20250929": {
          "options": {
            "thinking": {"type": "enabled", "budgetTokens": 16000}
          },
          "variants": {
            "high": {"thinking": {"type": "enabled", "budgetTokens": 32000}},
            "max": {"thinking": {"type": "enabled", "budgetTokens": 64000}}
          }
        }
      }
    }
  }
}
```

---

## 📋 Version History

### Latest Release

**[v1.8.1](https://github.com/icysaintdx/OpenCode-Config-Manager/releases/tag/v1.8.1)** - 2026-12-30
- 🍎 macOS Stability - Robust JSONC parsing/saving, trailing-comma tolerance, comment-preserving edits, crash handling fixes
- 🔌 Unified Provider/Model Flows - Consistent native/OpenCode/web model management and clearer fetch error messages
- ✅ Regression Tests - Added tests for JSONC parsing, model-fetch parsing, and web provider fetch
- 🌐 English Codebase - Translated source comments, docstrings, UI strings, scripts, and CI workflow to English; preserved zh_CN translations and completed en_US locale keys

**[v1.8.0](https://github.com/icysaintdx/OpenCode-Config-Manager/releases/tag/v1.8.0)** - 2026-02-17
- 🌐 ConfigCode Web Edition - Full 17-page web interface with NiceGUI, glassmorphism CSS, cross-platform builds
- 🐛 Issue Fixes - Provider save crash (#1), web scroll jank, multiple web page fixes
- 📦 Unified CI - Desktop + Web 6-platform artifacts in single GitHub Release

[View Full Changelog →](CHANGELOG_EN.md) | [查看中文更新日志 →](CHANGELOG.md)

---

## 🧪 Testing

```bash
pip install pytest -r requirements.txt -r requirements_web.txt
pytest -q
```

---

## 🔗 Related Projects

- [OpenCode](https://github.com/anomalyco/opencode) - AI Coding Assistant
- [Oh My OpenCode](https://github.com/code-yeongyu/oh-my-opencode) - OpenCode Enhancement Plugin

---

## 📄 License

MIT License

---

## 🤝 Contributing

Issues and Pull Requests are welcome!

1. Fork this repository
2. Create feature branch (`git checkout -b feature/AmazingFeature`)
3. Commit changes (`git commit -m 'Add some AmazingFeature'`)
4. Push to branch (`git push origin feature/AmazingFeature`)
5. Submit Pull Request

---

<p align="center">
  Made with ❤️ by <a href="https://github.com/icysaintdx">IcySaint</a>
</p>
