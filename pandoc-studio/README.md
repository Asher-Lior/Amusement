# Pandoc Studio

**万物皆可 Markdown。** 一个本地运行的可视化排版工作台：把任意文档读成 Markdown，
再排版成 Word / PDF / PPT / 电子书。左边调参数，右边实时看到成品样子，
预览和导出共用同一套样式，所以「预览好看、导出难看」这件事不会发生。

![入口页](docs/screenshots/landing.png)

## 它解决什么问题

用 Word 排版一篇长文，调标题、改行距、统一页边距，改一处要翻十个对话框；
用 LaTeX 排版，又得先学一套宏包。而真正的内容其实只有文字和结构。

所以这里的思路是：**Markdown 当中间态**。

```
docx / odt / epub / html / rtf / csv / tex / rst / org / ipynb
                          ↓  pandoc
                      Markdown
                          ↓  pandoc
        docx / pdf / pptx / epub / html / latex / markdown
```

Markdown 不是终点，是那个能装下一切的容器。进来的是什么格式不重要，
出去的是什么格式也不重要——中间那份纯文本才是你真正拥有的东西。

PDF 和扫描件是例外：它们常常没有可用的文字层。这种情况交给视觉模型按页识别，
公式转 LaTeX、表格转管道表、插图按图区裁出来，结果仍然是 Markdown。

## 三个环节

### 读进来

| 类型 | 处理方式 |
| --- | --- |
| `.md` `.markdown` `.mdown` `.mkd` `.txt` | 直接按文本读入 |
| `.pdf` | 逐页渲染成图，交给视觉模型识别成 Markdown |
| `.docx` `.odt` `.epub` `.html` `.htm` `.rtf` `.tex` `.rst` `.org` `.textile` `.ipynb` `.csv` `.tsv` `.opml` `.mediawiki` | pandoc 转成 Markdown，图片自动提取到同目录 |

打开方式有三种：入口页的大按钮、顶栏「打开」、或者直接把文件拖进来。
桌面版走 Windows 原生文件对话框，能拿到绝对路径，所以 Markdown 里写的相对路径图片
会自动按 md 所在目录解析。

### 排版

所有版式都是参数，不是模板：

- **页面**：A4 / A5 / B5 / Letter / 自定义，四边页边距，单栏 / 双栏
- **正文**：中英文字体、字号、行距、段前段后、首行缩进、对齐方式、字间距
- **标题**：六级标题各自设字号、粗斜体、颜色、段前段后，也能一键按比例重排
- **增强**：目录、表格样式、图片最大宽度、代码块高亮与底色、公式、章节自动编号
- **输出**：Word / PDF / PPT / LaTeX / HTML / EPUB，各自的专属选项按目标格式显示

同一份参数会编译成四种输出：预览用的 CSS、`reference.docx` 里的样式表、
LaTeX 导言区、以及图片宽度注入。这是「预览 = 成品」的实现方式。

### 排出去

| 目标 | 产物 | 说明 |
| --- | --- | --- |
| Word | `.docx` | 重写样式表，标题 / 正文 / 表格 / 代码各有独立样式，可在 Word 里继续编辑 |
| PDF | `.pdf` | 网页引擎直接打印，或交给 XeLaTeX 编译 |
| PPT | `.pptx` | 按标题层级自动分页 |
| LaTeX | `.tex` | 生成可直接编译的导言区 |
| HTML | `.html` | 单文件，样式与图片全部内嵌 |
| EPUB | `.epub` | 电子书，带目录 |

## 界面

![工作区](docs/screenshots/workspace.png)

左边参数、中间编辑、右边预览。窄屏时顶部会出现「参数 / 编辑 / 预览」切换。

![设置](docs/screenshots/settings.png)

通用排版统一（预设、字体、字号、配色、主题）、模型服务（Base URL / 模型 / Key）、
运行环境（pandoc、PDF 引擎、字体、输出目录）都收在设置里。

## 快速开始

### 桌面版（推荐）

从 [Releases](../../releases) 下载 `PandocStudio-Desktop-v0.1.2.exe`，双击即可。
内置 pandoc 与 PDF 渲染，不需要装 Python，也不需要装浏览器插件。

第一次启动会解压内置的 pandoc（约 5 秒，解压到 `%LOCALAPPDATA%\Pandoc Studio\runtime`），之后启动约 2 秒。

### 源码运行

```bash
# 需要 Python 3.10+ 和 pandoc（PDF 输出还需要 TeX Live 或 MiKTeX）
python server.py
```

会自动打开浏览器。常用参数：

```bash
python server.py --port 8799     # 指定端口
python server.py --no-browser    # 不自动开浏览器
```

PDF 转 Markdown 需要：`pip install pymupdf`，并在「设置 → 模型服务」里填 API Key。

### 构建桌面版

```bash
python build_desktop_exe.py            # 完整版（含 PDF → Markdown）
python build_desktop_exe.py --no-pdf   # 精简版，去掉 PyMuPDF
```

产物在 `dist/`。脚本会把 pandoc 用 LZMA 压成 `pandoc.exe.xz`（228 MB → 25 MB），
首次运行时解压到 `%LOCALAPPDATA%\Pandoc Studio\runtime`，并剔除 PyMuPDF 自带的
ONNX 版面模型、numpy、Pillow 等用不到的部分，最终单文件约 55 MB。

## 技术实现

```
server.py            纯标准库 http.server，零第三方依赖
engine/
  opts.py            参数模型、清洗、默认值
  html.py            预览 / HTML 输出的 CSS
  docx.py            重写 reference.docx 的 styles.xml
  latex.py           LaTeX 导言区
  imagefit.py        按页宽 / 栏宽注入图片宽度
  authors.py         识别并移除作者、单位、页脚等元信息
  importer.py        任意格式 → Markdown（pandoc 反向转换）
  pdf2md.py          PDF → Markdown（PyMuPDF 渲染 + 视觉模型）
  converter.py       统一调度 pandoc
static/              三栏界面（原生 HTML/CSS/JS，无框架）
desktop.py           pywebview 桌面壳
```

几个值得记下的细节：

- **参数只有一份**。预览和六种导出都从 `state.options` 编译，避免样式两处维护。
- **子进程串行**。所有外部进程（pandoc / 浏览器 / TeX）走同一把锁，用临时文件收输出，
  `stdin` 一律切断。多线程服务里用管道收输出会偶发「退出码非 0 但没有任何报错」。
- **作者信息自动剥离**。论文 PDF 常在标题下面放十几行作者与单位，左下角还有
  「通信作者 / 收稿日期 / 基金项目」。这些是元信息不是内容，排版时全部去掉。
  规则保守：只处理标题之后、摘要之前的窗口，正文里的同名文本不动。
- **图片宽度**。从 docx 导进来的图会带 Word 的固定尺寸，转换时丢掉，改由页宽统一计算。

## 更新记录

### v0.1.2

- 修复 Word 文档里的 WMF / EMF 矢量图导致 PDF 导出失败：导入和导出时先用 Windows
  自带的 GDI+ 栅格化成 PNG；少数实在转不出来的图会退化成占位文字，不再拖垮整篇。
- 输出格式新增 **Markdown**。导出的 `.md` 用 ATX 标题和管道表，引用的图片会收进
  `media/` 并一起打包下载，拿走就能直接用。

### v0.1.1

- 修掉拖拽 / 浏览器模式打开 Word 文件时满屏乱码：docx、odt、epub 本质是 zip 包，
  之前的实现把它们当纯文本读（`FileReader.readAsText`）。现在这些格式统一把字节交给
  服务端用 pandoc 转换，与「打开」按钮走系统对话框的结果一致。
- `.doc` / `.wps` / `.pages` 给出明确提示（pandoc 读不了这几种容器格式），不再静默失败。
- 网页里的文件选择框补全了 18 种扩展名，之前只能选到 md / txt / pdf。

### v0.1.0

首个公开版本。

## 已知限制

- 表格跨页、复杂合并单元格在 Word 里的表现取决于文档本身，无法完全控制。
- 双栏排版是整篇两栏，不支持「某一节单栏」。
- PDF 识别依赖视觉模型，扫描质量差或版面复杂时会有遗漏，需要人工校对。
- 页码只有开关，没有起始页 / 位置 / 字体参数。
- 从 docx 导入的公式、批注、修订会丢失（pandoc 本身的行为）。
- WMF / EMF 栅格化依赖 Windows GDI+；个别畸形图会退化成占位文字，需要在 Word 里另存为 PNG 再插入。

## 许可

MIT
