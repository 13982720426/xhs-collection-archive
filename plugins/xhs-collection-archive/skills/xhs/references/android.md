# 安卓操作与链接传输

下面命令中的脚本路径相对于 skill 目录。macOS 可用 `python3`，Windows 可按本机环境用 `python` 或 `py -3`。用工具提供的持续终端会话运行接收服务，保留进程直到恢复手机页面。支持时给终端会话单独命名，方便取消和清理。

## 选择设备并记录入口

1. 运行 `python scripts/android.py devices`。仅状态为 `device` 的设备可用。仅有一台可用设备时使用它。有多台时按用户给出的序列号、型号等信息匹配，仍有歧义时询问。
2. 在操作前运行 `python scripts/android.py bridge --serial SERIAL`。进程输出本机接收页 URL，并一直持有该设备的跨进程锁。若设备已被占用，等待当前任务释放，或在电脑端先处理已有分享链接。每台设备有自己的接收端口。手机操作和反向映射始终带 `adb -s SERIAL`，避免误操作另一台手机。
3. 使用 `python scripts/android.py snapshot --serial SERIAL` 读当前小红书页面。它将 UIAutomator XML 转成简明 JSON，只输出指定 App 的控件标签、边界和选中状态。查看前台也可用 `adb -s SERIAL shell dumpsys activity activities` 中的 `topResumedActivity`。在记录入口时保存页面类型、作者昵称、小红书号、合集标题，以及首页可见的合集或列表首条标题等可见信息。没有确认小红书在预期页面时先处理当前状态。

## 从主页进入指定合集

- 在作者主页「笔记」页签下找横向合集中出现的标题。若识别出了横向容器，手势起止点放在同一行的容器内部。根据新的快照继续滑，直到标题完整显示，或确认已滚到边界。避免用只露边缘的文字节点点击，边缘的可见区域有时重叠到相邻合集。
- 用可见标签或描述和本次快照得出的边界定位按钮。资源 ID 可能混淆。点击后核对新页面的合集标题和作者。如果进入了相邻合集，立即回到主页重新定位。
- 在合集列表上核对「默认」排序和「共 N 篇」。先尝试记录可见条目，按列表纵向滚动逐段取后续项，滚动前后保留重叠条目辅助确认序号。进入视频详情后，优先用「3/18篇」一类标记核对序号，并用视频文案开头或列表标题核对身份。播放页滑动有时切换不到下一篇，通过返回合集列表并重新选择更可靠。
- 作者主页分享链接优先从主页菜单取。若主页可见昵称或小红书号、但没有主页链接，可用归档时分享页返回的作者 ID 推导，前提是确认是同一作者。合集链接从合集自己的右上角分享菜单取。视频链接从单篇视频详情的分享菜单取，二者是不同链接。

## 把「复制链接」传回电脑

接收页只监听电脑本机，由 `adb reverse` 让手机访问。它只处理主动粘贴的文字，从中提取小红书 HTTPS 链接。Android 普通 ADB shell 常不能直接读取剪贴板。Chrome 地址栏也可能只保留多行分享文案的一部分，使用接收页中的多行文本框。

1. 启动 bridge 后，用手机 Chrome 打开一次这个会话的接收网址。

   ```text
   adb -s SERIAL shell am start -a android.intent.action.VIEW -d BRIDGE_URL -p com.android.chrome
   ```

   标记这个标签页用于本任务。确认页面是此端口的本机接收地址，并找到「粘贴小红书分享链接」文本框。可以用 `python scripts/android.py snapshot --serial SERIAL --package com.android.chrome` 查看地址栏。网页文字有时不出现在 UIAutomator 快照，此时用 ADB 截图核对页面和文本框的位置。以后切回同一标签页，避免每条链接都开一个标签页。
2. 每次取链接前运行 `python scripts/android.py clear BRIDGE_URL`，回到小红书，在目标页面点「分享」，等分享面板出现，点击当前面板的「复制链接」。合集和单篇菜单里「复制链接」的位置可能不同。
3. 等复制动作完成，再切到 Chrome 接收页。聚焦文本框后用 `adb -s SERIAL shell input keyevent KEYCODE_PASTE`。如设备不处理该按键，可在文本框里长按后点系统「粘贴」。只在确认前台、接收页和焦点后触发。
4. 电脑运行 `python scripts/android.py link BRIDGE_URL` 获取本次链接。用 `archive.py collection URL` 或 `archive.py note URL` 核对类型和标题。若仅复制到小红书口令，或链接指向上一条，回到原页面重试一次「复制链接」，给剪贴板留出更新时间。连续失败就记录该条的具体状态，转向其它请求条目。直接收到 `/collection/item/...` 长链接是正常情况。
5. 切回小红书可优先用安卓任务切换器。在已验证的机型上也可用 `adb -s SERIAL shell am start -n com.xingin.xhs/.index.v2.IndexActivityV2 -a android.intent.action.MAIN -c android.intent.category.LAUNCHER` 把现有任务带回前台。其他版本先查询启动 Activity，或使用任务切换器。切回后核对仍是预期的页面。避免使用分享面板中的联系人按钮。

## 收尾

取完链接后关闭本次创建的 Chrome 接收标签，切回小红书。若从主页起步，从详情退到合集、再退到同一作者主页。若从合集起步，退到同一合集即可。恢复起始页面时，尽量保留原来可见的合集栏或列表位置。用快照核对页面身份，遇到用户已手动换页时停止盲目发送返回键并在结果中说明。其后运行 `python scripts/android.py stop BRIDGE_URL`，服务只移除自己的 ADB 反向映射并释放设备锁。电脑端可继续下载。若接收进程意外断开，先确认没有另一个任务在使用设备，再恢复流程。
