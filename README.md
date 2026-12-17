# Jarvis Media Manager

把散落在各个目录里的视频整理成一片一目录的媒体库。可以先看每个文件的去向，再决定是否写入。保留源文件，支持独立副本、硬链接、重复文件检查、本地封面和电影 NFO。

只使用 Python 3.10+ 标准库。在项目根目录运行，无需安装依赖或启动服务。以下命令以 Windows PowerShell 为例，将路径换成自己的两个独立目录。

## 先预览，再执行

```powershell
python -m jarvis_media scan "D:\Clips"
python -m jarvis_media organize "D:\Clips" "D:\Library"
```

`organize` 默认只列出计划，不创建输出目录。建议首次用少量副本试运行。核对计划后加上 `--apply`。以下命令同时加了 `--copy`，方便在输出端独立编辑视频。

```powershell
python -m jarvis_media organize "D:\Clips" "D:\Library" --apply --copy
```

省略 `--copy` 时优先创建硬链接。**硬链接共享文件内容，原地修改任一文件都会影响另一端。** 跨卷或文件系统明确不支持硬链接时尝试复制，请预留足够的磁盘空间。复制仅保留内容。工具不会把封面写入视频。

## 用本地文件描述影片

无需额外文件也能整理。默认使用文件名作为片名，并识别末尾括号中的四位年份。要提供译名、原名或其他信息，可以在视频旁放置同名 UTF-8 JSON 文件。所有字段可选，不支持的字段会报错，以免静默丢失数据。

例如，输入目录中有 `Lake Walk.mp4`、`Lake Walk-poster.jpg` 和以下 `Lake Walk.json`。

```json
{
  "title": "湖畔漫步",
  "originaltitle": "Lake Walk",
  "year": 2025,
  "director": "林一",
  "actors": ["许青"],
  "genres": ["自然", "短片"],
  "plot": "沿着木栈道记录清晨的湖面。"
}
```

执行后，输出目录中会新增这些文件。

```text
湖畔漫步 (2025)/
├── 湖畔漫步 (2025).mp4
├── 湖畔漫步 (2025).nfo
└── 湖畔漫步 (2025)-poster.jpg
```

- 封面优先选用文件名带 `-poster` 的图片，再查找与视频同名的图片。按 `.jpg`、`.jpeg`、`.png` 的顺序查找。NFO 使用本地文件名引用封面，适合 Jellyfin 或 Kodi 的电影库。
- 需要批量应用译名时，给 `organize` 添加 `--translations titles.json`，内容示例为 `{"Lake Walk": "湖畔漫步"}`。按片名精确匹配，原名写入 NFO。不调用在线翻译服务。
- 不覆盖已有视频、封面和 NFO。已有相同视频只补齐缺失的配套文件。修改元数据后如需重新生成，建议先用新输出目录核对。
- 仅处理常见视频扩展名，不解码媒体。跳过零字节文件、点号开头的文件和目录、常见临时文件、符号链接和 Windows 目录联接。请只处理可信、内容稳定的本地目录，避免在整理期间移动或修改文件。
- 源和输出目录不能相同或相互包含。相同片名和年份产生的冲突会跳过，请通过同名 JSON 给不同版本设置不同片名。

## 检查重复副本

```powershell
python -m jarvis_media duplicates "D:\Library"
```

先按大小分组，再对候选文件计算 SHA-256。指向同一文件的多个硬链接只计一次。命令只列出重复组，不删除文件。大文件的校验可能需要一些时间。

## Python 接口

```python
from pathlib import Path
from jarvis_media import organize

for item in organize(Path("Clips"), Path("Library")):
    print(item.action, item.source, item.target, item.detail)
```

`organize` 是生成器，迭代时才工作。每项操作返回 `plan`、`done`、`skip`、`conflict` 或 `error`。命令行遇到冲突或错误返回 1，参数错误返回 2。写入按单个文件提交，整批操作不回滚。中断后可重新预览并补齐缺少的文件。

## 运行测试

```powershell
python -B -m unittest discover -s tests -v
```

仅供个人学习与研究，请只处理自己有权使用的媒体文件。
