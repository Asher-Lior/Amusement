## pandoc-studio v0.1.2

### 修复：Word 里的 WMF 矢量图导致 PDF 导出失败

从 Word 导入的文档如果嵌了 WMF / EMF 矢量图，之前 pandoc 会在导出 PDF 时尝试让
LaTeX 直接读取这种格式，报 `Cannot determine size of graphic ... (no BoundingBox)`，
整篇导出失败。

现在导入和导出前都会先检查图片引用，用 Windows 自带的 GDI+ 把 WMF / EMF / WMZ / EMZ
栅格化成 PNG，再交给 pandoc。少数 GDI+ 也读不了的畸形图会变成占位文字，
并在转换日志里说明是哪几张——不再因为一张图毁掉整篇文档。

### 新增：Markdown 输出格式

输出格式里多了一个 **Markdown**。导出的 `.md` 使用 ATX 标题、管道表格、脚注和任务列表，
不做硬换行，方便继续编辑。引用的本地图片会自动收进 `media/` 并打包成 zip，
下载后解压就能直接用，不会出现图片路径失效。

### 下载

| 文件 | 说明 |
| --- | --- |
| `PandocStudio-Desktop-v0.1.2.exe` | Windows 10/11 64 位，单文件免安装 |

首次启动会解压内置 pandoc（约 5 秒），之后启动约 2 秒。
