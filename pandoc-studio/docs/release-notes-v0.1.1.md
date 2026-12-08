## pandoc-studio v0.1.1

修一个把自己的脸打肿的 bug：**拖 Word 文件进来，满屏乱码。**

### 原因

`docx` / `odt` / `epub` 本质都是 zip 包。旧版前端在「拖拽」和「网页里的文件选择框」
这两条路上，把所有非 PDF、非图片的文件都当成纯文本读（`FileReader.readAsText`），
于是你看到的其实是压缩包的字节：

```
PK\x03\x04\x14\x00\x00\x08\x08\x00...   ← 这就是「乱码」
```

pandoc 本身没问题，转换链路也没问题 —— 走「打开」按钮（系统对话框，有绝对路径）
一直是正常的。

### 修法

- 新增 `POST /api/open-upload`：前端把文件字节交给服务端，落到 `inbox/`（文件名带内容哈希，
  同一个文件反复拖只会复用一份），再走和「打开」完全相同的 pandoc 转换。
- 前端 `importFiles` 按扩展名分流：纯文本仍在前端直接读，18 种容器格式一律走服务端。
- `.doc` / `.wps` / `.pages` 给出人话提示 —— pandoc 读不了这些容器，请另存为 `.docx`。
- 浏览器里的文件选择框补全 accept 列表，之前只能选到 md / txt / pdf。
- 顺手把「首次启动解压 pandoc 约 1 秒」的文案改成实测的 5 秒。

### 下载

| 文件 | 说明 |
| --- | --- |
| `PandocStudio-Desktop-v0.1.1.exe` | Windows 10/11 64 位，单文件免安装（55 MB） |

首次启动解压内置 pandoc 到 `%LOCALAPPDATA%\Pandoc Studio\runtime\`（约 5 秒），之后启动约 2 秒。

### 验证

- `t.docx`（中文标题 / 加粗 / 表格）：本地路径与上传两条链路，输出 48 个中文字符，无乱码
- `带图.docx`：图片正确提取到 `imports/<hash>_<stem>/media/`，重复上传落到同一目录
- 空文件 → `没有收到文件内容`；`.doc` → 另存为 docx 的提示；`.xyz` → 不支持格式提示
