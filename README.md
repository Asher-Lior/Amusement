# Amusement

放一些不务正业的小工具。每个目录是一个独立项目，有各自的 README，互不依赖。

| 项目 | 说明 | 版本 |
| --- | --- | --- |
| [pandoc-studio](pandoc-studio/) | 万物皆可 Markdown —— 把任意文档读成 Markdown，再排版成 Word / PDF / PPT / Markdown / 电子书 | v0.1.2 |

桌面版直接下：[pandoc-studio v0.1.2 Release](https://github.com/Asher-Lior/Amusement/releases/tag/v0.1.2)（Windows 单文件 exe，免安装）。

## 为什么叫 Amusement

纯粹是因为写这些东西的过程比较有意思，不为了交付什么，也不保证工程规范。
有用的部分拿走用，觉得不合适就改。

## 目录约定

```
Amusement/
├── README.md          # 你正在看的这份
└── pandoc-studio/     # 第一个项目：Markdown 可视化排版工作台
    ├── README.md
    ├── server.py      # 零依赖本地服务
    ├── engine/        # 参数模型 + 各输出格式的样式生成
    ├── static/        # 三栏界面
    └── docs/          # 截图
```

## 许可

各项目自带说明；没有特别声明的按 MIT 理解，随便用。
