## pandoc-studio v0.1.0

首个公开版本：把一份 Markdown 和一组排版参数，编译成多种格式的专业文档。

### 下载

| 文件 | 说明 |
| --- | --- |
| `PandocStudio-Desktop-v0.1.0.exe` | Windows 10/11 64 位，单文件免安装（55 MB） |

双击即可运行，无需另装 Python 或 Pandoc。首次启动会把内置的 pandoc 解压到 `%LOCALAPPDATA%\Pandoc Studio\runtime\`（约 4.8 秒），之后启动约 2.3 秒。

### 主要能力

- **一份参数，多格式输出**：PDF / DOCX / HTML / PPTX / EPUB / LaTeX 等，字体、页边距、页码、封面、目录、代码高亮等参数统一管理
- **实时预览**：右栏 iframe 所见即所得，改参数即时重排
- **多格式导入**：把 docx / odt / epub / html / rtf / tex / rst / org / ipynb / csv 等 18 种文件先转成干净 Markdown，再进入排版流程
- **作者信息自动剥离**：论文、稿件里的作者行、单位行、脚注自动识别并删除，避免重复署名
- **中英文字体分栈**：正文与标题各自设置 Latin / CJK 字体，回退链自动去空去重
- **模型服务**：可接入 DeepSeek 做改写与润色（设置页填写 base_url / model / key）
- **桌面壳**：pywebview 窗口 + 系统原生文件选择器，也能直接在浏览器打开工作

### 已知限制

- PDF 输出需要本机有可用的 LaTeX 引擎（如 TeX Live / MiKTeX）；没有时可只出 DOCX / HTML
- 仅提供 Windows 构建；macOS / Linux 需要用户自行 `python server.py`

### 截图

见仓库 `pandoc-studio/docs/screenshots/`：入口页、工作台、设置页。
