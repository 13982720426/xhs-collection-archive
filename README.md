# 小红书合集归档

在本地 Codex 对话中，将你拥有或获准保存的小红书合集视频下载到电脑。支持从已打开的安卓作者主页或合集选择指定视频，也可以直接提供合集及单篇分享链接。

## 安装

在装有 Codex CLI 的电脑上运行。

```sh
codex plugin marketplace add 13982720426/xhs-collection-archive
codex plugin add xhs-collection-archive@xhs-archive
```

新开一个本地 Codex 对话后，可输入「用 `$xhs` 下载手机上当前合集的第一条视频」。也可以从桌面应用的插件目录选择「小红书合集归档」安装源。

## 使用

- 电脑需要 Python 3.10 或更新版本。用手机取链接时，还需要安卓手机、ADB 和该手机对电脑的调试授权。
- 在小红书打开作者主页或合集页，告诉 Codex 合集名和范围，例如「下载商业空间设计的前 3 条」。手机只用来获取链接。
- 电脑桌面的「小红书自动下载合集」会按合集名称建文件夹，保存原笔记标题命名的 MP4 和 `README.txt`。清单包含来源链接及下载时间。

更新时运行 `codex plugin marketplace upgrade xhs-archive`，然后再次安装对应插件版本。

本项目为独立工具，与小红书官方无关联。请只下载你拥有或获准保存的视频。
