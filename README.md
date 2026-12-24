# AI 报价审核系统

把客户发来的文字、PDF 或 Excel 整理成可编辑的报价单。审核人员可以逐项对照原文，查看哪些信息缺失、哪一笔金额对不上，补充或修正后再确认。

`Python` `FastAPI` `Pydantic` `SQLAlchemy` `SQLite` `JavaScript`

[产品界面](#产品界面) · [系统架构](#系统架构) · [快速运行](#快速运行) · [测试与验证](#测试与验证)

## 核心功能

| 业务环节 | 系统处理 |
| --- | --- |
| 报价录入 | 支持粘贴自然语言文本，或导入 TXT、Markdown、文字型 PDF、XLSX。识别前可预览和修改文本。 |
| 明细提取 | 从一份资料中识别多项产品，分别提取规格、材质、数量、单价和表面处理要求。 |
| 原文核对 | 在字段旁显示对应的原文片段，缺少依据的信息留空，供人工补录。 |
| 金额审核 | 逐项复算并汇总，标出与填报金额的差额。关键字段缺失或金额不符时阻止确认。 |
| 人工复核 | 支持编辑明细、保存草稿、重新校验和最终确认。非关键字段缺失时提示审核人员核对。 |
| 历史记录 | 保存客户原文、历次提取结果和确认记录。已确认报价如需修订，可复制为关联原记录的新草稿。 |

## 产品界面

### 金额差异拦截

审核台并列显示客户填报金额、程序复算金额和差额。出现不一致时，审核人员可以先保存草稿，回到明细中核实数量和单价。

![审核台显示两项金额相差 300 元，并提示整单金额不一致](assets/screenshots/03-quotation-review.png)

### 资料录入与历史记录

左侧输入客户提供的原始需求，识别后逐项核实。历史记录按客户展示审核状态、异常数量和复算总额。

| 录入原始报价 | 查看审核记录 |
| :---: | :---: |
| [![录入两种零件的规格和报价](assets/screenshots/01-quotation-input.png)](assets/screenshots/01-quotation-input.png) | [![历史列表中的已确认、待复核和金额异常记录](assets/screenshots/04-review-history.png)](assets/screenshots/04-review-history.png) |

<details>
<summary>查看完整的多产品识别与人工复核页面</summary>

工作台保留客户原文，右侧按产品拆分明细。审核人员可逐项核对规格、数量、单价及每个字段下方的原文依据。

![两项产品的识别结果、原文片段及金额复算](assets/screenshots/02-ai-extraction.png)

</details>

截图使用虚构的客户和报价资料，识别模型为 DeepSeek 4.1 Flash。

## 系统架构

```mermaid
flowchart TD
    A["报价工作台 · Jinja2 / JavaScript"] --> B["FastAPI"]
    B --> C["文本录入与文件解析"]
    C --> D["大模型提取多产品明细"]
    D --> E["Pydantic 校验与原文核对"]
    E --> F["Decimal 金额复算"]
    F --> G["人工复核"]
    G -->|修改明细| F
    G -->|确认前重新校验| H["确认记录"]
    B -->|原文与识别记录| DB[("SQLite")]
    G -->|保存草稿| DB
    H --> DB
```

## 关键技术实现

- **结构化提取**　通过兼容 OpenAI Chat Completions 的接口发起工具调用，用 Pydantic 定义客户、产品、金额及原文依据的结构。支持解析工具调用结果及 JSON 正文，格式异常时尝试一次修复。
- **字段核对**　检查引用片段是否出现在原文中，并核对数字与原文是否一致。相同的数值可能出现在多个产品中，因此保留人工复核环节。
- **金额计算**　后端使用 `Decimal` 计算明细金额及整单总额。缺少任一明细的关键数值时，不把部分小计当成整单总额。确认时重新校验最新草稿。
- **失败恢复**　识别失败后保留原始资料，支持重试或手动录入。重新识别可能覆盖人工编辑时，先征求确认。已确认版本保持只读。

## 快速运行

在项目根目录打开 PowerShell，使用 Python 3.11 创建虚拟环境。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

打开 [报价审核工作台](http://127.0.0.1:8001/) · [API 文档](http://127.0.0.1:8001/docs) · [健康检查](http://127.0.0.1:8001/api/health)

默认使用 `mock` 模式，无需密钥。它按固定字段规则解析格式明确的样例，可用于体验复核流程。首次启动自动创建本地数据库 `instance/quotes.db`。

### 接入大模型

将 [.env.example](.env.example) 复制为项目根目录的 `.env`，填写服务商提供的接口、密钥和模型名，重启服务后即可识别自然语言报价。

```dotenv
AI_PROVIDER=openai
OPENAI_BASE_URL=https://your-provider.example/v1
OPENAI_API_KEY=your_api_key
OPENAI_MODEL=your_model_name
```

模型服务需支持 Chat Completions 和函数工具调用。程序会在基础地址后追加 `/chat/completions`。若服务商要求额外的会话请求头，需要通过兼容网关或客户端适配。接入真实模型后，待识别文本会发送至配置的模型服务。

## 测试与验证

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

公开版离线回归通过 **34 项 Python 测试**。覆盖多产品提取、原文依据检查、小数金额计算、异常拦截、文件解析、草稿保护、历史修订和模型接口异常。

测试使用临时数据库、模拟提取器和模拟 HTTP 响应。真实模型的识别质量需结合实际报价样本评估。

## 项目结构

```text
app/
  main.py          Web 入口、报价接口与确认流程
  file_import.py   文件解析及输入限制
  extractor.py     模型调用、输出解析与原文核对
  schemas.py       请求及报价数据结构
  review.py        金额计算与审核规则
  db.py            报价记录与持久化
templates/         审核工作台页面
static/            样式与交互逻辑
tests/             离线测试
```

## 当前边界

- 本机单用户应用，未提供多人权限管理和并发编辑控制。
- 单文件不超过 5 MB，提取文本不超过 30,000 字符，PDF 不超过 30 页。仅保存解析文本，不保存原始文件。
- 暂不支持扫描件 OCR 和旧版 XLS。XLSX 公式依赖文件已保存的计算结果。
- 金额规则覆盖数量、单价、明细金额和整单总额，不含税费、折扣及运费计算。
