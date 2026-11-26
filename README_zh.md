# Mac Agent（macOS 本地 AI 终端助手）

[English](README.md) | [简体中文](README_zh.md)

一个隐私优先、模块化架构的 macOS 本地终端 AI 助手，用自然语言即可指挥本地模型完成文件管理、文档读取/转换、应用控制、真实联网检索与视频创作者查找。

底层通过本机 [Ollama](https://ollama.com) 调用 Qwen 模型，**零外部 pip 依赖**（仅使用 Python 3 标准库 + 内置 `vendor/pypdf`）。本地文件内容仅发送给本机 Ollama，绝不上传云端。

## 核心特性

- **纯本地、零外部依赖**：仅依赖 Python 3.9+ 标准库与内置 `vendor/pypdf`，安全可控。
- **专业模块化工程结构**：拆分为 `qwen_agent/` 核心包（配置、工具 Schema、Ollama 客户端、路径安全、守卫路由、4 大工具子模块）与 `tests/` 离线单元测试集，保留 `agent.py` 轻量入口。
- **名单外网站模糊官网解析**：不仅支持预设常见站点，直接说任意未预设的网站名（如「打开 洛谷」「打开 豆瓣」「打开 掘金」「打开 少数派」「打开 HuggingFace」「打开 arXiv」）也能约 250ms 自动联网检索真实官网并打开，自动过滤百度百科、维基百科、知乎问答与 SEO 仿站，并缓存 10 分钟。
- **真实联网检索 + 本地未命中自动回退**：`search_web` 直接返回解包后的真实标题、网址与摘要（Bing + DuckDuckGo 自动回退）；当 `search_text` 或 `read_file` 在本地未找到目标脚本/文件时，自动联网检索相关结果并按需打开首条网页。
- **全链路极速响应优化**：
  - 零模型确定性快车道（简单「打开/关闭/查书签/读剪贴板」跳过 7B 推理，约 20ms 直达）；
  - 13 个精细化按需工具组（压缩 60%~70% Prompt Token）；
  - 纯聊天流式输出（Streaming）+ Ollama `keep_alive=15m` 内存常驻；
  - `os.scandir` 并行文件名/全文检索、并发本地代理探测、120 秒内存 TTL 缓存。
- **面向 7B 模型的反幻觉守卫**：拦截伪造 JSON、编造图片链接、未调工具却声称“已打开/已找到/已播放”、误拒读取系统目录及半途而废等问题，并配对裁剪对话历史。
- **默认安全边界**：写/改/删仅限 `--root` 与主目录 `~/`，所有修改操作需输入 `y` 确认，删除只进废纸篓 `~/.Trash`，全程写入 `~/.local-file-agent/audit.log`，不开放任意 Shell 执行。

## 项目结构

```text
Mac_agent/
├── agent.py                 # 轻量 CLI 入口与向后兼容导出
├── qwen_agent/
│   ├── __init__.py          # 包对外导出
│   ├── config.py            # 环境变量、限额、站点/应用别名、精细意图正则
│   ├── schemas.py           # 30 个工具的 Function Calling Schema
│   ├── ollama_client.py     # 流式 Ollama 客户端、keep_alive、自动拉起
│   ├── paths.py             # 路径解析、写权限边界、模糊文件名匹配、确认门、审计日志
│   ├── guards.py            # 轻/重模式分流、反幻觉守卫、成对历史裁剪
│   ├── core.py              # Agent 状态机、零模型快车道、run_turn 主循环、REPL
│   └── tools/
│       ├── __init__.py      # 工具注册表与并发调度（PARALLEL_TOOLS）
│       ├── files.py         # os.scandir 扫描、文件名+全文并行检索与联网回退、zip、备份
│       ├── documents.py     # PDF(pypdf)、Word(.docx 原生 + LibreOffice)、RTF、sips 图片
│       ├── system.py        # 剪贴板、长期记忆、应用开关（支持简称与安全转义）、本地书签
│       └── web.py           # 模糊官网解析、真实网页检索、正文抓取、视频与创作者查找
├── tests/test_agent.py      # 19 项零依赖 unittest 回归测试
├── verify_network.py        # 真实联网端到端自检脚本
├── install.sh               # 部署到 ~/.local/share/qwen-agent 并软链到 ~/.local/bin
├── run-agent                # run 命令包装器
└── vendor/                  # 内置 pypdf + typing_extensions
```

## 安装与启动

1. 安装 [Ollama](https://ollama.com) 并拉取模型：

```zsh
ollama pull qwen2.5:7b-instruct-q4_K_M
```

2. 克隆并安装（可选安装 `yt-dlp`、LibreOffice、`ripgrep` 解锁视频检索与文档转换）：

```zsh
git clone https://github.com/kadaberu/Mac_agent.git
cd Mac_agent
./install.sh
```

3. 直接使用：

```zsh
agent                                         # 进入交互模式（自动拉起 Ollama）
agent "打开 洛谷"                              # 名单外网站自动模糊查官网并打开
agent "打开 Safari"                            # 零模型快车道 ~20ms 直达
agent "找一下本地有没有清理缓存脚本，没有就网上找并打开"
agent "帮我检索一下 Python 官网并总结要点"
agent "读取 桌面/报告.pdf，总结核心要点"
agent "把 合同.docx 转成 PDF 保存到 桌面/合同.pdf"
agent "搜索B站播放量最高的钢琴视频"
```

## 环境变量配置

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `QWEN_AGENT_MODEL` | `qwen2.5:7b-instruct-q4_K_M` | Ollama 模型名 |
| `QWEN_AGENT_OLLAMA_URL` | `http://127.0.0.1:11434` | 本机 Ollama 地址 |
| `QWEN_AGENT_KEEP_ALIVE` | `15m` | Ollama 模型常驻内存时长 |
| `QWEN_AGENT_PROXY` | 自动探测 | 可选 HTTP 代理（未设置时自动并发探测 7890/7897 等本地端口） |
| `QWEN_AGENT_AUDIT` | `~/.local-file-agent/audit.log` | 审计日志路径 |
| `QWEN_AGENT_MEMORY` | `~/.local-file-agent/memory.md` | 长期记忆文件路径 |
| `QWEN_AGENT_BOOKMARKS` | `~/.local-file-agent/bookmarks.json` | 本地书签文件路径 |

## 开发与测试

```zsh
python3 -m unittest discover -s tests -v   # 运行 19 项离线单元测试
python3 verify_network.py                  # 运行联网功能端到端验证
./install.sh                               # 重新部署到 ~/.local/bin
```

## 开源协议

MIT License，详见 [LICENSE](LICENSE)。
