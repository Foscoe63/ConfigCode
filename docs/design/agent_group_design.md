# Agent分组管理功能设计文档

## 1. 功能概述

### 1.1 需求背景
- **问题**: Oh My OpenCode默认workflow过重，许多轻量级任务不需要完整的Agent组
- **痛点**: 
  - 频繁手动开关Agent配置繁琐
  - 缺乏针对特定项目的Agent组合管理
  - Token消耗过高，工作效率低
- **目标**: 提供便捷的Agent分组管理，支持快速切换不同场景的Agent组合

### 1.2 核心价值
1. **降低Token消耗** - 按需启用最小Agent集合
2. **提高工作效率** - 一键切换预设Agent组
3. **项目定制化** - 针对不同项目创建专属Agent组
4. **简化配置** - 避免频繁手动编辑JSON和开关Plugin

### 1.3 功能范围
- ✅ Agent分组创建、编辑、删除
- ✅ 分组快速应用（一键启用/禁用Agent）
- ✅ 预设分组模板（轻量级、标准、完整等）
- ✅ 分组导入/导出（跨项目共享）
- ✅ 支持OpenCode Agent和Oh My OpenCode Agent

---

## 2. 数据结构设计

### 2.1 存储位置
```
~/.config/opencode/agent-groups.json
```

**选择理由**:
- 与opencode.json、oh-my-opencode.json同级，便于管理
- 独立文件，不影响现有配置结构
- 支持版本控制和备份

### 2.2 数据结构

```json
{
  "version": "1.0.0",
  "groups": [
    {
      "id": "group-uuid-1",
      "name": "轻量级网页设计",
      "description": "适用于简单的风格化网页设计任务",
      "type": "custom",
      "icon": "🎨",
      "created_at": "2026-01-28T10:00:00Z",
      "updated_at": "2026-01-28T10:00:00Z",
      "agents": {
        "opencode": [
          {
            "agent_id": "plan",
            "enabled": true,
            "config": {
              "temperature": 0.7,
              "maxSteps": 50
            }
          },
          {
            "agent_id": "build",
            "enabled": true,
            "config": {
              "temperature": 0.5
            }
          }
        ],
        "oh_my_opencode": [
          {
            "agent_id": "prometheus",
            "enabled": true,
            "provider": "anthropic",
            "model": "claude-sonnet-4"
          },
          {
            "agent_id": "sisyphus-junior",
            "enabled": true,
            "provider": "anthropic",
            "model": "claude-sonnet-4"
          }
        ]
      },
      "statistics": {
        "usage_count": 15,
        "last_used": "2026-01-28T15:30:00Z"
      }
    }
  ],
  "presets": [
    {
      "id": "preset-minimal",
      "name": "最小化配置",
      "description": "仅启用核心Agent，适合简单任务",
      "icon": "⚡",
      "agents": {
        "opencode": ["build"],
        "oh_my_opencode": ["sisyphus-junior"]
      }
    },
    {
      "id": "preset-standard",
      "name": "标准配置",
      "description": "平衡的Agent组合，适合大多数任务",
      "icon": "⚙️",
      "agents": {
        "opencode": ["build", "plan"],
        "oh_my_opencode": ["prometheus", "sisyphus-junior", "oracle"]
      }
    },
    {
      "id": "preset-full",
      "name": "完整配置",
      "description": "启用所有Agent，适合复杂项目",
      "icon": "🚀",
      "agents": {
        "opencode": ["build", "plan", "explore", "code-reviewer"],
        "oh_my_opencode": ["prometheus", "sisyphus-junior", "oracle", "librarian", "explore"]
      }
    },
    {
      "id": "preset-frontend",
      "name": "前端开发",
      "description": "针对前端UI/UX开发优化",
      "icon": "🎨",
      "agents": {
        "opencode": ["build", "plan"],
        "oh_my_opencode": ["prometheus", "sisyphus-junior"]
      }
    },
    {
      "id": "preset-backend",
      "name": "后端开发",
      "description": "针对后端API/数据库开发优化",
      "icon": "🔧",
      "agents": {
        "opencode": ["build", "plan", "explore"],
        "oh_my_opencode": ["prometheus", "sisyphus-junior", "oracle"]
      }
    }
  ],
  "settings": {
    "auto_backup": true,
    "show_usage_stats": true,
    "default_group_id": null
  }
}
```

### 2.3 数据字段说明

| 字段 | 类型 | 说明 |
|------|------|------|
| `version` | string | 配置文件版本号 |
| `groups` | array | 用户自定义分组列表 |
| `groups[].id` | string | 分组唯一标识（UUID） |
| `groups[].name` | string | 分组名称 |
| `groups[].description` | string | 分组描述 |
| `groups[].type` | string | 分组类型：custom/preset |
| `groups[].icon` | string | 分组图标（emoji） |
| `groups[].agents.opencode` | array | OpenCode Agent配置 |
| `groups[].agents.oh_my_opencode` | array | Oh My OpenCode Agent配置 |
| `groups[].statistics` | object | 使用统计信息 |
| `presets` | array | 预设分组模板 |
| `settings` | object | 全局设置 |

---

## 3. UI界面设计

### 3.1 界面布局

#### 3.1.1 Agent配置页面增强
```
┌─────────────────────────────────────────────────────────┐
│ Agent配置                                    [分组管理] │
├─────────────────────────────────────────────────────────┤
│                                                         │
│ 当前分组: [轻量级网页设计 ▼]  [应用] [编辑] [新建]      │
│                                                         │
│ ┌─────────────────────────────────────────────────┐   │
│ │ Agent列表                                        │   │
│ │ ☑ build      [启用]  Temperature: 0.5           │   │
│ │ ☑ plan       [启用]  Temperature: 0.7           │   │
│ │ ☐ explore    [禁用]                             │   │
│ │ ☐ code-reviewer [禁用]                          │   │
│ └─────────────────────────────────────────────────┘   │
│                                                         │
└─────────────────────────────────────────────────────────┘
```

#### 3.1.2 分组管理对话框
```
┌─────────────────────────────────────────────────────────┐
│ Agent分组管理                                    [×]     │
├─────────────────────────────────────────────────────────┤
│                                                         │
│ 我的分组                                    [+ 新建分组] │
│ ┌─────────────────────────────────────────────────┐   │
│ │ 🎨 轻量级网页设计                    [应用] [编辑] │   │
│ │    适用于简单的风格化网页设计任务                │   │
│ │    使用次数: 15次  最后使用: 2小时前             │   │
│ │                                                  │   │
│ │ 🔧 后端API开发                       [应用] [编辑] │   │
│ │    针对RESTful API和数据库开发                   │   │
│ │    使用次数: 8次   最后使用: 1天前               │   │
│ └─────────────────────────────────────────────────┘   │
│                                                         │
│ 预设模板                                                │
│ ┌─────────────────────────────────────────────────┐   │
│ │ ⚡ 最小化配置                         [使用模板]  │   │
│ │    仅启用核心Agent，适合简单任务                 │   │
│ │                                                  │   │
│ │ ⚙️ 标准配置                          [使用模板]  │   │
│ │    平衡的Agent组合，适合大多数任务               │   │
│ │                                                  │   │
│ │ 🚀 完整配置                          [使用模板]  │   │
│ │    启用所有Agent，适合复杂项目                   │   │
│ └─────────────────────────────────────────────────┘   │
│                                                         │
│                           [导入分组] [导出分组] [关闭]  │
└─────────────────────────────────────────────────────────┘
```

#### 3.1.3 创建/编辑分组对话框
```
┌─────────────────────────────────────────────────────────┐
│ 创建Agent分组                                    [×]     │
├─────────────────────────────────────────────────────────┤
│                                                         │
│ 基本信息                                                │
│ ┌─────────────────────────────────────────────────┐   │
│ │ 分组名称: [轻量级网页设计___________________]    │   │
│ │ 图标: [🎨▼]                                      │   │
│ │ 描述: [适用于简单的风格化网页设计任务_______]    │   │
│ │      [_____________________________________]    │   │
│ └─────────────────────────────────────────────────┘   │
│                                                         │
│ OpenCode Agent配置                                      │
│ ┌─────────────────────────────────────────────────┐   │
│ │ ☑ build      Temperature: [0.5] MaxSteps: [50]  │   │
│ │ ☑ plan       Temperature: [0.7] MaxSteps: [50]  │   │
│ │ ☐ explore    Temperature: [0.5] MaxSteps: [50]  │   │
│ │ ☐ code-reviewer                                  │   │
│ └─────────────────────────────────────────────────┘   │
│                                                         │
│ Oh My OpenCode Agent配置                                │
│ ┌─────────────────────────────────────────────────┐   │
│ │ ☑ prometheus    Provider: [anthropic▼]          │   │
│ │                 Model: [claude-sonnet-4▼]       │   │
│ │ ☑ sisyphus-junior Provider: [anthropic▼]        │   │
│ │                   Model: [claude-sonnet-4▼]     │   │
│ │ ☐ oracle                                         │   │
│ │ ☐ librarian                                      │   │
│ └─────────────────────────────────────────────────┘   │
│                                                         │
│                                     [取消] [保存]       │
└─────────────────────────────────────────────────────────┘
```

### 3.2 交互流程

#### 3.2.1 应用分组流程
```
用户点击"应用分组"
    ↓
显示确认对话框
"应用分组将修改当前Agent配置，是否继续？"
    ↓
用户确认
    ↓
读取分组配置
    ↓
更新opencode.json中的agent配置
    ↓
更新oh-my-opencode.json中的agent配置
    ↓
刷新UI显示
    ↓
显示成功提示
"已应用分组：轻量级网页设计"
```

#### 3.2.2 创建分组流程
```
用户点击"新建分组"
    ↓
打开创建分组对话框
    ↓
用户填写基本信息
    ↓
用户选择要启用的Agent
    ↓
用户配置Agent参数
    ↓
用户点击"保存"
    ↓
验证配置有效性
    ↓
生成UUID
    ↓
保存到agent-groups.json
    ↓
刷新分组列表
    ↓
显示成功提示
```

#### 3.2.3 导入/导出流程
```
导出:
用户点击"导出分组"
    ↓
选择要导出的分组
    ↓
选择保存位置
    ↓
生成JSON文件
    ↓
显示成功提示

导入:
用户点击"导入分组"
    ↓
选择JSON文件
    ↓
验证文件格式
    ↓
检查分组名称冲突
    ↓
合并到agent-groups.json
    ↓
刷新分组列表
    ↓
显示成功提示
```

---

## 4. 类架构设计

### 4.1 AgentGroupManager类

```python
class AgentGroupManager:
    """Agent分组管理器"""
    
    def __init__(self, config_dir: Path):
        """
        初始化分组管理器
        
        Args:
            config_dir: 配置文件目录 (~/.config/opencode)
        """
        self.config_dir = config_dir
        self.groups_file = config_dir / "agent-groups.json"
        self.groups_data = {}
        self.load_groups()
    
    # ========== 数据加载/保存 ==========
    
    def load_groups(self) -> None:
        """从文件加载分组配置"""
        pass
    
    def save_groups(self) -> None:
        """保存分组配置到文件"""
        pass
    
    def backup_groups(self) -> Path:
        """备份当前分组配置"""
        pass
    
    # ========== 分组CRUD操作 ==========
    
    def create_group(self, name: str, description: str, 
                     agents: Dict, icon: str = "📁") -> str:
        """
        创建新分组
        
        Args:
            name: 分组名称
            description: 分组描述
            agents: Agent配置字典
            icon: 分组图标
            
        Returns:
            str: 分组ID (UUID)
        """
        pass
    
    def update_group(self, group_id: str, **kwargs) -> bool:
        """更新分组配置"""
        pass
    
    def delete_group(self, group_id: str) -> bool:
        """删除分组"""
        pass
    
    def get_group(self, group_id: str) -> Optional[Dict]:
        """获取分组配置"""
        pass
    
    def list_groups(self, include_presets: bool = False) -> List[Dict]:
        """列出所有分组"""
        pass
    
    # ========== 分组应用 ==========
    
    def apply_group(self, group_id: str, 
                    opencode_config: Dict, 
                    omo_config: Dict) -> Tuple[Dict, Dict]:
        """
        应用分组配置到OpenCode和Oh My OpenCode
        
        Args:
            group_id: 分组ID
            opencode_config: 当前OpenCode配置
            omo_config: 当前Oh My OpenCode配置
            
        Returns:
            Tuple[Dict, Dict]: 更新后的(opencode_config, omo_config)
        """
        pass
    
    def get_current_group_match(self, opencode_config: Dict, 
                                omo_config: Dict) -> Optional[str]:
        """
        检测当前配置是否匹配某个分组
        
        Returns:
            Optional[str]: 匹配的分组ID，无匹配返回None
        """
        pass
    
    # ========== 预设模板 ==========
    
    def get_presets(self) -> List[Dict]:
        """获取所有预设模板"""
        pass
    
    def create_from_preset(self, preset_id: str, name: str) -> str:
        """从预设模板创建分组"""
        pass
    
    # ========== 导入/导出 ==========
    
    def export_group(self, group_id: str, file_path: Path) -> bool:
        """导出分组到文件"""
        pass
    
    def import_group(self, file_path: Path, 
                     overwrite: bool = False) -> Optional[str]:
        """从文件导入分组"""
        pass
    
    # ========== 统计信息 ==========
    
    def update_usage_stats(self, group_id: str) -> None:
        """更新分组使用统计"""
        pass
    
    def get_usage_stats(self, group_id: str) -> Dict:
        """获取分组使用统计"""
        pass
```

### 4.2 UI组件类

```python
class AgentGroupWidget(QWidget):
    """Agent分组选择器组件"""
    
    group_changed = pyqtSignal(str)  # 分组切换信号
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.group_manager = None
        self.init_ui()
    
    def init_ui(self):
        """初始化UI"""
        pass
    
    def set_group_manager(self, manager: AgentGroupManager):
        """设置分组管理器"""
        pass
    
    def refresh_groups(self):
        """刷新分组列表"""
        pass
    
    def apply_group(self, group_id: str):
        """应用选中的分组"""
        pass


class AgentGroupDialog(QDialog):
    """Agent分组管理对话框"""
    
    def __init__(self, group_manager: AgentGroupManager, parent=None):
        super().__init__(parent)
        self.group_manager = group_manager
        self.init_ui()
    
    def init_ui(self):
        """初始化UI"""
        pass
    
    def show_create_dialog(self):
        """显示创建分组对话框"""
        pass
    
    def show_edit_dialog(self, group_id: str):
        """显示编辑分组对话框"""
        pass
    
    def delete_group(self, group_id: str):
        """删除分组"""
        pass
    
    def export_group(self, group_id: str):
        """导出分组"""
        pass
    
    def import_group(self):
        """导入分组"""
        pass


class AgentGroupEditDialog(QDialog):
    """Agent分组编辑对话框"""
    
    def __init__(self, group_manager: AgentGroupManager, 
                 group_id: Optional[str] = None, parent=None):
        super().__init__(parent)
        self.group_manager = group_manager
        self.group_id = group_id  # None表示创建新分组
        self.init_ui()
        if group_id:
            self.load_group_data()
    
    def init_ui(self):
        """初始化UI"""
        pass
    
    def load_group_data(self):
        """加载分组数据到表单"""
        pass
    
    def save_group(self):
        """保存分组"""
        pass
    
    def validate_form(self) -> bool:
        """验证表单数据"""
        pass
```

---

## 5. 实现计划

### 5.1 开发阶段

#### 阶段1: 数据层实现 (2-3小时)
- [ ] 创建AgentGroupManager类
- [ ] 实现数据加载/保存逻辑
- [ ] 实现分组CRUD操作
- [ ] 添加单元测试

#### 阶段2: 核心功能实现 (3-4小时)
- [ ] 实现分组应用逻辑
- [ ] 实现预设模板功能
- [ ] 实现导入/导出功能
- [ ] 实现统计信息功能

#### 阶段3: UI组件实现 (4-5小时)
- [ ] 创建AgentGroupWidget组件
- [ ] 创建AgentGroupDialog对话框
- [ ] 创建AgentGroupEditDialog对话框
- [ ] 集成到现有Agent配置页面

#### 阶段4: 测试与优化 (2-3小时)
- [ ] 功能测试
- [ ] UI/UX优化
- [ ] 性能优化
- [ ] 文档编写

### 5.2 文件结构

```
configcode_fluent.py
├── class AgentGroupManager          # 新增
├── class AgentGroupWidget           # 新增
├── class AgentGroupDialog           # 新增
├── class AgentGroupEditDialog       # 新增
├── class AgentConfigPage            # 修改：集成分组功能
└── class OhMyAgentConfigPage        # 修改：集成分组功能

~/.config/opencode/
├── opencode.json
├── oh-my-opencode.json
├── agent-groups.json                # 新增
└── backups/
    └── agent-groups-backup-*.json   # 新增
```

### 5.3 代码插入位置

在 `configcode_fluent.py` 中：

1. **AgentGroupManager类** - 插入到第200行左右（数据类定义之后）
2. **AgentGroupWidget组件** - 插入到第15000行左右（Agent配置页面之前）
3. **AgentGroupDialog对话框** - 插入到第15500行左右
4. **AgentGroupEditDialog对话框** - 插入到第16000行左右
5. **修改AgentConfigPage** - 在第16500行左右，添加分组选择器
6. **修改OhMyAgentConfigPage** - 在第17500行左右，添加分组选择器

---

## 6. 技术细节

### 6.1 分组应用逻辑

```python
def apply_group(self, group_id: str, opencode_config: Dict, omo_config: Dict):
    """应用分组配置"""
    group = self.get_group(group_id)
    if not group:
        return opencode_config, omo_config
    
    # 1. 更新OpenCode Agent配置
    if "agent" not in opencode_config:
        opencode_config["agent"] = {}
    
    for agent_cfg in group["agents"]["opencode"]:
        agent_id = agent_cfg["agent_id"]
        if agent_cfg["enabled"]:
            # 启用Agent并应用配置
            opencode_config["agent"][agent_id] = agent_cfg.get("config", {})
        else:
            # 禁用Agent（设置disable=true）
            if agent_id in opencode_config["agent"]:
                opencode_config["agent"][agent_id]["disable"] = True
    
    # 2. 更新Oh My OpenCode Agent配置
    if "agents" not in omo_config:
        omo_config["agents"] = {}
    
    for agent_cfg in group["agents"]["oh_my_opencode"]:
        agent_id = agent_cfg["agent_id"]
        if agent_cfg["enabled"]:
            # 启用Agent并应用配置
            omo_config["agents"][agent_id] = {
                "provider": agent_cfg.get("provider"),
                "model": agent_cfg.get("model")
            }
        else:
            # 禁用Agent（从配置中移除）
            if agent_id in omo_config["agents"]:
                del omo_config["agents"][agent_id]
    
    # 3. 更新使用统计
    self.update_usage_stats(group_id)
    
    return opencode_config, omo_config
```

### 6.2 配置冲突处理

当应用分组时，需要处理以下冲突：

1. **Agent参数冲突**: 分组配置覆盖现有配置
2. **Provider/Model不存在**: 显示警告，跳过该Agent
3. **分组配置不完整**: 使用默认值填充

### 6.3 备份策略

- 每次应用分组前自动备份当前配置
- 备份文件命名: `agent-groups-backup-{timestamp}.json`
- 保留最近10个备份文件

---

## 7. 用户使用场景

### 场景1: 轻量级网页设计
```
用户: "我要做一个简单的落地页"
操作: 选择"轻量级网页设计"分组 → 点击"应用"
结果: 仅启用 prometheus + sisyphus-junior，节省Token
```

### 场景2: 复杂后端开发
```
用户: "我要开发一个复杂的微服务架构"
操作: 选择"完整配置"分组 → 点击"应用"
结果: 启用所有Agent，获得完整支持
```

### 场景3: 项目定制
```
用户: "我的项目有独特的美学风格"
操作: 创建新分组 → 添加自定义Agent → 保存
结果: 针对项目优化的Agent组合
```

### 场景4: 跨项目共享
```
用户: "我想在另一个项目使用相同的Agent配置"
操作: 导出分组 → 在新项目导入
结果: 快速复用成功配置
```

---

## 8. 后续扩展

### 8.1 智能推荐
- 根据项目类型自动推荐分组
- 根据历史使用记录推荐分组

### 8.2 分组模板市场
- 社区分享分组配置
- 一键安装热门分组

### 8.3 动态分组
- 根据任务描述自动选择分组
- AI辅助创建最优分组

### 8.4 性能分析
- 统计不同分组的Token消耗
- 对比不同分组的任务完成效率

---

## 9. 总结

### 9.1 核心优势
1. **简化配置** - 一键切换，无需手动编辑JSON
2. **降低成本** - 按需启用Agent，减少Token消耗
3. **提高效率** - 针对场景优化，加快任务完成
4. **灵活定制** - 支持项目级定制和跨项目共享

### 9.2 技术亮点
1. **独立存储** - 不影响现有配置结构
2. **完整备份** - 自动备份，安全可靠
3. **预设模板** - 开箱即用，降低学习成本
4. **统计分析** - 数据驱动，持续优化

### 9.3 实现难度
- **数据层**: ⭐⭐ (简单)
- **核心功能**: ⭐⭐⭐ (中等)
- **UI组件**: ⭐⭐⭐⭐ (较复杂)
- **总体**: ⭐⭐⭐ (中等)

**预计开发时间**: 11-15小时
**预计代码量**: 1500-2000行
