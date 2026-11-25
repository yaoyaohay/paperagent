# PaperAgent

### 基于 PaperQA2 的证据驱动型多论文科研分析工作台

PaperAgent 是一个面向科研文献阅读与分析的 Web 应用，旨在帮助研究人员管理学术论文、进行文献问答、比较不同研究方法、追溯结论依据，并组织结构化科研分析报告。

项目以 [PaperQA2](https://github.com/Future-House/paper-qa)（`paper-qa==2026.8.12`）作为默认文献检索与证据获取引擎，在此基础上构建了多论文比较、事实管理、报告审核及历史报告管理等应用层工作流。

**技术栈：** Python 3.12 · FastAPI · PaperQA2 · PostgreSQL · JWT · OpenAI 兼容的大模型 API · JavaScript

---

## 产品预览（Preview）

*以下区域将在完成真实产品截图采集后更新。*

计划展示：

- Research Workspace：科研论文工作区
- Research Ask：带有可追溯引用的论文问答
- Multi-Paper Compare：多论文结构化比较报告
- Reviewer & Reports：报告审核与历史管理

---

## 核心功能（Features）

### 1. 科研论文工作区（Research Workspace）

提供个人论文管理与分析工作空间，支持上传、组织和选择学术 PDF 文献。

- PDF 上传与文档解析、索引
- 论文列表管理与状态展示
- Ask / Compare 任务的论文选择
- 基于 JWT 身份认证的用户级论文数据隔离

### 2. 证据驱动的科研问答（Evidence-Grounded Research Ask）

针对用户选定的一篇或多篇论文提出自然语言问题，获取基于文献证据的回答。

- 默认使用 PaperQA2 进行文献检索与问答
- 严格限定检索范围，仅使用当前选定的 `paper_ids`
- 回答中的 `[n]` 引用编号可点击，并映射到对应的 Evidence 证据片段
- 展示论文来源、页码及相关文本信息（具体元数据以实际解析结果为准）

### 3. 多论文结构化比较（Structured Multi-Paper Comparison）

支持同时选择 **2～5 篇论文**，围绕五个固定维度开展结构化比较：

1. **研究贡献（Innovation）**：研究目标、核心创新与主要贡献
2. **方法结构（Backbone）**：模型架构、核心模块及方法设计
3. **数据与任务（Dataset）**：数据集、实验任务与评价设置
4. **实验表现（Results）**：实验结果、评价指标与性能表现
5. **局限分析（Limitations）**：方法局限及论文中讨论的不足

Compare 采用按「论文 × 比较维度」组织的证据检索方式，通过可插拔 Evidence Provider 获取相应文献依据，默认使用 PaperQA2。

随后由 PaperAgent 的 Compare Generator 调用 LLM，生成结构化比较报告。

**PaperQA2 主要负责证据获取，而不是一次性生成整份比较报告。** 这一设计将底层文献检索与上层业务分析工作流分离。

### 4. 事实管理与报告审核（Fact Bank & Report Reviewer）

围绕结构化比较报告，提供应用层的事实管理与审核辅助能力。

- 基于规则的关键实验事实提取与注入
- 对数据集、实验指标等信息进行结构化组织（以可提取内容为准）
- 基于规则的引用与一致性检查
- 可选的 LLM 辅助报告修正

这些机制用于辅助发现报告中的引用异常、事实冲突及部分不一致问题，不能替代对原始论文的人工核查。

### 5. 报告管理（Reports）

支持生成结果的保存、回访与导出。

- 结构化比较报告展示
- 历史分析任务管理
- Markdown 格式导出
- JSON 格式导出

### 6. 完整科研分析工作流（End-to-End Workflow）

PaperAgent 将论文管理、证据检索、结构化比较和报告审核组织在同一个应用中：

**用户登录 → 上传论文 → 选择研究文献 → Research Ask → Evidence 追溯 → 五维 Compare → Reviewer → Reports**

---

## 系统架构（How It Works）

```mermaid
flowchart TD
    UI["Web 前端"] --> API["FastAPI 后端"]

    API --> WS["Research Workspace"]
    API --> ASK["Research Ask"]
    API --> CMP["Multi-Paper Compare"]

    WS --> ING["文档解析与索引"]
    ING --> PQA["PaperQA2 Engine"]

    ASK --> AR["问答证据检索"]
    AR --> PQA
    PQA --> EM["Evidence Mapping"]
    EM --> ANS["回答与引用展示"]

    CMP --> EP["Evidence Provider"]
    EP --> PQA
    EM --> GEN["Compare Generator"]
    GEN --> FACT["Fact Bank"]
    FACT --> REV["Report Reviewer"]
    REV --> REP["Reports"]

    API --> DB["PostgreSQL"]
    WS --> FS["用户文件存储"]
    REP --> DB
```

### 核心设计

- **PaperQA2 集成：** 通过 `app/engines/paperqa2/` 适配层接入 PaperQA2，复用其文献检索与证据获取能力，不直接修改上游项目源码。
- **可插拔证据检索：** Evidence Provider 支持 `legacy`、`paperqa2` 和 `dual` 三种模式，默认使用 PaperQA2。
- **检索范围隔离：** Ask / Compare 根据当前用户选择的论文限定证据检索范围。
- **结构化业务工作流：** 将证据检索、LLM 报告生成、Fact Bank 和 Reviewer 分离，降低模块间耦合。
- **持久化与用户隔离：** 结合 PostgreSQL 与用户级文件存储，管理用户信息、论文元数据及分析报告。

### 检索引擎配置

默认配置：

```env
PAPERAGENT_ENGINE=paperqa2
```

支持的引擎模式：

| 模式 | 说明 |
|---|---|
| `paperqa2` | 使用 PaperQA2 获取证据（默认） |
| `legacy` | 使用原有 FAISS / BM25 检索路径 |
| `dual` | 双引擎模式 |

Ask 和 Compare 还支持独立配置：

- `PAPERAGENT_ASK_ENGINE`
- `PAPERAGENT_COMPARE_ENGINE`

如果未单独设置，则继承全局 `PAPERAGENT_ENGINE` 配置。

PaperQA2 路径出现错误时不会静默切换到 Legacy 路径。

---

## 技术栈（Tech Stack）

| 技术层 | 使用技术 |
|---|---|
| 后端框架 | Python 3.12、FastAPI、Uvicorn |
| 文献检索引擎 | PaperQA2（`paper-qa==2026.8.12`） |
| 大模型接入 | 用户配置的 OpenAI 兼容 API |
| 数据库 | PostgreSQL、SQLAlchemy、psycopg |
| 前端 | HTML、CSS、JavaScript |
| 身份认证 | JWT |
| 原有检索路径 | FAISS、BM25、PyMuPDF 文档处理 |

---

## 快速开始（Quick Start）

### 环境要求

- Python **3.12**
- PostgreSQL
- 可访问外部模型及 Embedding 下载服务的网络环境
- 一个兼容 OpenAI API 格式的大模型服务及 API Key

### 1. 克隆项目

```bash
git clone <repository-url>
cd PaperAgent
```

### 2. 创建 Python 虚拟环境

Linux / macOS：

```bash
python3.12 -m venv .venv
source .venv/bin/activate
```

Windows：

```powershell
py -3.12 -m venv .venv
.venv\Scripts\activate
```

### 3. 安装依赖

```bash
pip install -U pip
pip install -r requirements.txt -r requirements-paperqa2.txt
```

### 4. 配置应用

根据模板创建本地配置文件。

Linux / macOS：

```bash
cp .env.example .env
cp backend/.env.example backend/.env
```

Windows PowerShell：

```powershell
Copy-Item .env.example .env
Copy-Item backend/.env.example backend/.env
```

**根目录 `.env`：**

默认使用 PaperQA2：

```env
PAPERAGENT_ENGINE=paperqa2
```

**`backend/.env`：**

根据实际配置填写 PostgreSQL 连接信息及应用密钥，例如：

- `DATABASE_URL`
- `SECRET_KEY`

请将示例密钥替换为随机生成的安全密钥，并根据本机数据库环境修改连接配置。

大模型 API Key、Base URL 和 Model ID 可在登录应用后，通过 **Settings** 页面配置。

请勿将真实 API Key、数据库密码或其他生产密钥提交到 GitHub。

### 5. 初始化数据库

确保 PostgreSQL 服务已启动，并且配置文件中的数据库连接信息正确。

执行：

```bash
python scripts/init_postgres.py
```

### 6. 启动项目

```bash
python main.py
```

浏览器访问：

- 应用首页：http://127.0.0.1:8000/
- 健康检查：http://127.0.0.1:8000/api/health

首次使用：

1. 注册并登录账号。
2. 进入 Settings，配置大模型 API Key、Base URL 和 Model ID。
3. 上传自己的学术 PDF。
4. 等待论文状态变为 `ready`。
5. 选择论文，开始 Research Ask 或 Compare。

### 可选：切换 Legacy 检索引擎

如需使用原有检索路径，可在根目录 `.env` 中设置：

```env
PAPERAGENT_ENGINE=legacy
```

如果配置了独立的 `PAPERAGENT_ASK_ENGINE` 或 `PAPERAGENT_COMPARE_ENGINE`，也需要相应调整。

修改配置后请重新启动应用。

---

## 项目结构（Project Structure）

```text
PaperAgent/
├── app/                         # 后端 API、业务工作流及 PaperQA2 适配层
├── frontend/                    # 前端页面与静态资源
├── backend/                     # 后端配置模板
├── scripts/                     # 数据库初始化脚本
├── papers/                      # 本地论文目录（不包含在发布版本中）
├── docs/                        # 预留文档及展示资源目录
├── main.py                      # 应用启动入口
├── requirements.txt             # 基础依赖
├── requirements-paperqa2.txt    # PaperQA2 相关依赖
├── .env.example                 # 根目录配置模板
├── .gitignore
└── README.md
```

---

## 致谢与开源许可（Acknowledgements & Licensing）

PaperAgent 集成了由 FutureHouse 及其贡献者开发的开源科研文献研究框架 [PaperQA2](https://github.com/Future-House/paper-qa)，其项目采用 Apache License 2.0。

本项目涉及的 PDF 处理依赖还包括：

- `paper-qa-pymupdf`：AGPL-3.0
- `PyMuPDF`：AGPL-3.0 / 商业授权双重许可

上述依赖通过 Python 包管理工具安装，本仓库不直接包含其上游源码。

**此处的许可证信息用于披露第三方依赖，不代表所有 AGPL 相关义务均已完成法律合规确认。** 具体使用、分发及网络服务场景仍需遵守相应组件的许可证要求。

PaperAgent 是独立开发的应用项目，与 FutureHouse 不存在官方隶属、合作或背书关系。

本仓库目前未单独提供 PaperAgent 项目的 LICENSE 文件。PaperAgent 自有代码仍适用默认版权规则，第三方组件继续适用其各自的许可证。

---

## 自主实现与第三方能力（What We Built vs. What We Reuse）

| PaperAgent 自主实现 | 复用的第三方能力 |
|---|---|
| Research Workspace 与论文管理界面 | PaperQA2 文献检索与证据获取引擎 |
| Ask / Compare 业务工作流 | FastAPI 后端框架 |
| JWT 用户认证与用户级数据管理 | PostgreSQL 数据库 |
| Evidence Provider 适配与 `[n]` 引用映射 | OpenAI 兼容的大模型 API |
| 五维结构化论文比较 | FAISS / BM25 等原有检索组件 |
| Fact Bank 与 Reviewer | Sentence Transformers 等 Embedding 组件 |
| Reports 报告管理与导出 | 相关 PDF 处理与解析依赖 |
