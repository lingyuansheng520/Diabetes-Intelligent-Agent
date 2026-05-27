# 糖尿病 AI 智能助手 (Diabetes AI Assistant)

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-异步-009688?style=flat-square&logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-工作流-1C3C3C?style=flat-square)
![WeChat](https://img.shields.io/badge/微信小程序-07C160?style=flat-square&logo=wechat&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-多用户-003B57?style=flat-square&logo=sqlite&logoColor=white)

高性能、多模型糖尿病健康管理系统：**DeepSeek** 负责医学推理与工具编排，**豆包 Doubao Vision** 负责饮食图像识别。**FastAPI** 作为网关，为 **微信小程序** 提供流式对话、REST API、仪表盘与趋势图能力。

---

## 项目简介

本项目面向糖尿病患者，支持血糖记录、饮食分析、食物 GI/GL 查询与 AI 健康建议。后端采用全异步 **LangGraph** 工作流，并按用户持久化对话状态；前端为 Tab 式小程序：首页仪表盘、数据趋势、饮食分析、AI 对话与个人中心。

**当前进度：** 核心 Agent 循环、视觉识别链路、人机协同确认入库、快捷血糖写入、统计/趋势 API，以及小程序页面（index / data / diet / chat / me / login）均已可用。微信正式登录、完整 ECharts 包、RAG 自动重建等仍在规划中。

---

## 核心技术架构

| 层级 | 技术栈 | 职责 |
|------|--------|------|
| **API 网关** | FastAPI | HTTP 入口、CORS、文件上传、流式对话 |
| **编排引擎** | LangGraph（异步） | 多节点流程：加载上下文 → 视觉 → Agent → 工具 → 审计 |
| **文本大模型** | DeepSeek-V3 | 推理、工具调用、医学对话 |
| **视觉大模型** | Doubao-Vision | 餐食图像识别（Base64 Data URI） |
| **业务数据库** | SQLite（`aiosqlite`） | 血糖、饮食、用户档案、GI 百科表 |
| **检查点** | `AsyncSqliteSaver` | 按 `user_id` 持久化线程状态与对话历史 |
| **向量检索** | Chroma + HuggingFace Embeddings | 离线知识库检索（RAG） |
| **前端** | 微信小程序 | Tab 导航、流式聊天、`ec-canvas` 趋势图 |

### 双模型大脑

- **DeepSeek（文本）：** 绑定 LangChain 工具；不直接接收原始多模态图像。图像信息经图状态传递（`image_url` → `vision_result`）。
- **Doubao（视觉）：** 仅在视觉工作流节点调用；本地 `/uploads/...` 会映射到磁盘并转为 Base64 Data URI 后再请求 API。

### 人机协同（Human-in-the-Loop）

工具提议写入血糖/饮食记录时，LangGraph 触发 **interrupt**。客户端在流式回复中收到 `--INTERRUPT--` 控制载荷；用户通过 `POST /confirm` 批准或拒绝后，数据才真正入库。

### 医学安全审计

独立 **safety_audit** 节点校验用药剂量表述、危急高低血糖提示，并与 `Agent/constants.py` 中的 **12 条铁律** 系统提示对齐。未通过审计的回复会打回重写，而非直接结束。

---

## 架构示意图

```mermaid
flowchart TB
    subgraph Client["微信小程序"]
        Index[首页 / 仪表盘]
        Data[数据 / 趋势]
        Diet[饮食分析]
        Chat[AI 对话]
    end

    subgraph Gateway["FastAPI — main.py"]
        ChatAPI["POST /chat\n流式输出"]
        ConfirmAPI["POST /confirm"]
        UploadAPI["POST /upload"]
        GlucoseAPI["POST /logs/glucose"]
        StatsAPI["GET /stats/{user_id}"]
        TrendsAPI["GET /logs/trends/{user_id}"]
    end

    subgraph Agent["LangGraph — Agent/"]
        Load[load_user_context]
        Vision[vision_workflow\n豆包视觉]
        AgentNode[agent\nDeepSeek + 工具]
        Tools[health_tools]
        Audit[safety_audit\n12条铁律]
        Interrupt[interrupt / 提议入库]
        CKPT[(checkpoints.sqlite)]
    end

    subgraph Storage["SQLite 与文件"]
        DB[(health_manager.db)]
        VDB[(vector_db)]
        Uploads[/uploads/]
    end

    Index --> StatsAPI
    Index --> GlucoseAPI
    Data --> TrendsAPI
    Diet --> UploadAPI
    Diet --> ChatAPI
    Chat --> ChatAPI
    Chat --> ConfirmAPI

    ChatAPI --> AgentNode
    UploadAPI --> Uploads
    GlucoseAPI --> DB
    StatsAPI --> DB
    TrendsAPI --> DB

    AgentNode --> Load
    Load --> Vision
    Vision --> AgentNode
    AgentNode --> Tools
    Tools --> DB
    AgentNode --> Audit
    AgentNode --> Interrupt
    Interrupt --> ConfirmAPI
    AgentNode --> CKPT
    Tools --> VDB
```

---

## 目录结构

```
diabetes/
├── main.py                 # FastAPI 网关：对话流、确认、上传、日志、统计、趋势
├── uploads/                # 用户上传图片（静态访问 /uploads/...）
├── README.md
│
├── Agent/                  # LangGraph Agent 核心
│   ├── health_agent.py     # 图构建、路由、审计节点、LLM 绑定
│   ├── workflow.py         # 节点：视觉、提议记录、知识学习、保存流程
│   ├── health_tools.py     # LangChain 工具：血糖、饮食、GI、图表、Tavily 搜索
│   ├── state.py            # AgentState 状态定义
│   ├── constants.py        # 12 条铁律系统提示、审计标签
│   ├── paths.py            # 绝对路径：数据库、检查点、向量库
│   ├── health_db_init.py   # 表结构迁移与种子数据
│   ├── config.py           # API 客户端（DeepSeek、豆包等）
│   ├── rag_init.py         # Chroma / RAG 初始化（可选手动执行）
│   ├── health_manager.db   # 主业务 SQLite（运行时生成）
│   ├── checkpoints.sqlite  # LangGraph AsyncSqliteSaver
│   ├── vector_db/          # Chroma 持久化目录
│   ├── .env                # API 密钥（勿提交版本库）
│   ├── run_knowledge.txt   # RAG 知识源文本
│   └── drug_knowledge.txt  # 用药知识片段
│
└── miniprogram/            # 微信小程序
    ├── app.json            # 页面、TabBar、lazyCodeLoading
    ├── components/
    │   └── ec-canvas/      # 血糖趋势图画布组件
    └── pages/
        ├── index/          # 首页：统计、糖宝AI、应用中心、快捷记血糖
        ├── data/           # 数据页：均值/TIR、曲线、最近记录
        ├── diet/           # 饮食分析：上传识图与结果卡片
        ├── chat/           # 完整 AI 对话（流式 + 中断确认）
        ├── me/             # 个人中心（占位）
        └── login/          # 登录页（占位）
```

---

## 功能特性

### 后端与 Agent

- **图像识别（Base64）** — 小程序上传至 `/upload`；后端将本地文件转为 Data URI 供豆包识别；返回 `food_name`、`estimated_calories`。
- **实时流式对话** — `graph.astream_events(..., version="v2")`；网关仅转发 `on_chat_model_stream`，响应类型为 `text/plain` 分块流（小程序 `enableChunked`）。
- **人机协同入库** — 分隔符 `--INTERRUPT--` + `POST /confirm`（`approve` / `modify` 作拒绝）。
- **快捷血糖 API** — `POST /logs/glucose` 绕过 Agent，供首页一键记血糖。
- **统计分析 API** — `GET /stats/{user_id}`（均值/最高/最低）、`GET /logs/trends/{user_id}`（近 7 天序列）。
- **医学安全审计** — 剂量表述、危急血糖阈值、铁律合规性后置检查。
- **多用户 SQLite** — 表按 `user_id` 隔离；LangGraph `thread_id` 与 `user_id` 一致。

### 微信小程序

- **首页** — 近 24h 平均/最高/最低血糖、糖宝 AI 快问、应用中心、快捷记血糖。
- **数据页** — 平均血糖、达标率（TIR）、平滑折线图与安全区间带（3.9–10.0 mmol/L）、最近记录列表。
- **饮食分析页** — 上传图片 → 分析 → 碳水/热量结果卡片。
- **对话页** — 历史记录、文本流式输出、图片上传、中断确认弹层。

---

## API 一览

| 方法 | 路径 | 说明 |
|------|------|------|
| `POST` | `/chat` | 流式 AI 回复；可能附带 interrupt JSON |
| `POST` | `/confirm` | 恢复中断（`approve` / `modify`） |
| `POST` | `/upload` | 保存图片；返回 `/uploads/{file}` |
| `POST` | `/logs/glucose` | 直接写入血糖记录 |
| `GET` | `/stats/{user_id}` | 均值 / 最高 / 最低（`?days=1` 为 24h，`7` 为 7 天） |
| `GET` | `/logs/trends/{user_id}` | 近 7 天 `dates` + `values` 序列 |
| `GET` | `/history/{user_id}` | 检查点中的对话历史 |
| `GET` | `/health` | 健康检查 |

**本地开发基址：** `http://127.0.0.1:8000`

---

## 快速开始

### 1. 启动后端（FastAPI）

```bash
cd diabetes
# 创建虚拟环境并安装依赖（FastAPI、langgraph、langchain、aiosqlite 等）
pip install fastapi uvicorn aiosqlite langgraph langchain-core python-dotenv

# 配置密钥：编辑 Agent/.env（DeepSeek、豆包、Tavily 等）

# 初始化数据库（若尚未创建）
python -m Agent.health_db_init

# 启动服务
uvicorn main:app --reload --host 127.0.0.1 --port 8000
```

浏览器访问 `http://127.0.0.1:8000/health`，应返回 `{"ok": true}`。

### 2. 打开微信小程序

1. 打开 **微信开发者工具** → 导入项目 → 选择 `miniprogram/` 目录。
2. 在项目设置中勾选 **不校验合法域名**（本地调试）。
3. 确认各页面 JS 中 `API_BASE` 为 `http://127.0.0.1:8000`。
4. 编译预览；默认测试用户 ID 为 `test_user_001`。

### 3. 可选：重建 RAG 向量库

需要时手动执行 `Agent/rag_init.py`，从知识文件重建 Chroma（启动时不会自动执行）。

---

## 配置说明

| 配置项 | 位置 |
|--------|------|
| API 密钥 | `Agent/.env` |
| 业务库路径 | `Agent/paths.py` → `health_manager.db` |
| 对话检查点 | `Agent/checkpoints.sqlite` |
| 向量库 | `Agent/vector_db/` |
| aiosqlite 兼容 | 必要时在启动代码中对 `Connection.is_alive` 做补丁 |

---

## 待完善（Roadmap）

- 微信 `openid` 正式登录（当前硬编码 `test_user_001`）
- 生产环境域名 / HTTPS 与小程序上线配置
- 「修改后再保存」完整 UI（目前仅支持批准/拒绝）
- 视觉识别结果自动写入 `food_logs`
- 标准 SSE（`text/event-stream`），当前为纯文本分块流
- 接入官方 ECharts 包（当前为轻量 `ec-canvas` 手绘折线）

---

## 安全免责声明

**本应用提供的 AI 健康内容仅供参考与教育，不能替代专业医疗建议、诊断或治疗。**

调整用药、胰岛素剂量或饮食方案前，请务必咨询主治医生或合格医疗机构。若出现危急血糖读数或紧急症状，请立即就医。

每条 AI 建议结尾应遵循系统规范：「以上建议仅供参考，请遵医嘱。」

---

## 许可证

私有 / 课程项目 — 若开源请在此补充许可证类型。
