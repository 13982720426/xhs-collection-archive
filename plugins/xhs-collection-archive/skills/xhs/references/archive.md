# 电脑归档与 README

在任务临时目录放 UTF-8 的 `manifest.json`。保留 App 的绝对合集序号，即使只下载部分视频。

```json
{
  "collection_title": "示例设计合集",
  "collection_url": "https://www.xiaohongshu.com/collection/item/000000000000000000000001",
  "author": "示例作者",
  "profile_url": "https://www.xiaohongshu.com/user/profile/000000000000000000000002",
  "scope": "默认顺序第 1 条",
  "entries": [
    {"index": 1, "title": "示例视频标题", "url": "此处填从 App 取得并核对的单篇分享链接"}
  ]
}
```

`collection_url` 与 `entries` 必填。推荐填写从 App 核对过的原始标题和作者。拿不到主页链接时可留空，脚本会尝试从笔记公开作者信息补上。图文或无法取得分享链接的条目可写 `{"index": 2, "title": "实际标题", "skip": true, "error": "图文笔记"}`，取链接失败时省略 `skip` 并把原因写入 `error`，其合集序号仍保留。只有分享链接、尚未知单篇标题时可省略 `title`，脚本会使用分享页实际标题。

```text
python scripts/archive.py collection COLLECTION_SHARE_URL
python scripts/archive.py note NOTE_SHARE_URL
python scripts/archive.py archive manifest.json
```

测试可加 `--desktop TEMP_DESKTOP_DIRECTORY`。实际下载默认用系统桌面目录。macOS 使用系统 Desktop 标准目录，Windows 读取当前用户 DesktopDirectory（包括配置过的重定向）。输出由「小红书自动下载合集」和合集名组成。同名不同合集并存时，第二个合集目录追加合集 ID。

脚本请求用户提供的公开分享链接，在移动版分享页的状态里读取作品元数据和站点提供的 MP4 媒体流。保存前核对标题和链接类型，从电脑写出临时文件，检查 MP4 的容器结构与页面声明的长度再落盘。系统有 AVFoundation、ffprobe 或等效工具时，可追加一轮读取视频轨道和时长的核对。只做了容器检查时按实际验证程度汇报。页面未提供可用视频流时记录失败，不创建空 MP4。

同一文件夹的 README 更新使用跨进程锁和原子替换。已存在且验证通过的文件可复用。新文件的「下载时间」记录为带时区的电脑本地时间。重复执行保留已记录的下载时间。早期导入的文件没有原始下载记录时，单独写「已有文件时间」，避免把补清单的时间记成下载时间。每次保存更新「清单更新时间」。电脑终端的 JSON 结果提供输出路径、新下载数、复用数、跳过数和未完成数。若返回部分失败，读取 README 里的状态，并和用户请求的范围逐条核对。
