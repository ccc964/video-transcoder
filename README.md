# 视频转码 + 直播录制 + 守播

基于 ffmpeg 的视频批量转码/转封装 + 直播源录制工具。**交付只要一个 exe（13.1MB）**，
换电脑拷过去双击即用，首次运行点一下「一键下载 ffmpeg」即可（约 82MB，实测 8 秒下完）。

**直播录制支持抖音直播间直接开录**：粘贴直播间链接、房间号、App 分享短链或用户主页链接，
工具自动解析出推流地址再录制，不用自己去抓流。

**守播**：填个抖音号挂着就行，开播自动录、下播自动收尾、然后继续等下一场，不用掐点守着。

**可以同时挂好几个主播**，每个独立守播、各自显示状态与今日产出。

**实时转写**：勾上就能边录边把直播语音转成文字，录完附一份同名 `.txt` 文稿；
用本机 Whisper（显卡加速），不联网、不上传。

界面是**网页渲染**的（pywebview + WebView2）：圆角卡片、真实阴影、过渡动画，
浅灰底 + 白卡 + 系统蓝，视觉按 macOS 系统外观做，不再是 Windows 原生控件的拼贴。
执行日志按结果着色（成功绿、失败红、警告橙），默认收在底部，点一下展开。

## 下载 / 安装

**直接下载 exe（推荐，无需 Python）**

👉 [VideoTranscoder.exe](https://github.com/ccc964/video-transcoder/releases/latest/download/VideoTranscoder.exe)（v3.1，13.1 MB）

**国内直连 github.com 通常连接被重置**，下载同一条链接请套加速代理：

```bash
curl -L -o VideoTranscoder.exe "https://gh-proxy.com/https://github.com/ccc964/video-transcoder/releases/latest/download/VideoTranscoder.exe"
```

首次运行点界面上的「一键下载 ffmpeg」即可，不需要单独装 Python 或 ffmpeg。

**从源码跑**

```bash
git clone https://github.com/ccc964/video-transcoder.git
cd video-transcoder
pip install -r requirements.txt
```

Windows 下直接双击 `启动程序.bat`（会自动用本地 `.venv`）；想自己打包 exe 双击 `打包exe.bat`。

> 国内直连 github.com 可能超时，clone/推送可套加速代理，例如把地址换成
> `https://ghfast.top/https://github.com/ccc964/video-transcoder.git`。

## ffmpeg 从哪来（重要）

- 程序启动会按顺序找 ffmpeg：**exe 同目录 → 同目录 ffmpeg\ 文件夹 → 系统 PATH → Chocolatey**。
- 找不到就点顶部 **「一键下载 ffmpeg」**，自动下载并装到 `exe同目录\ffmpeg\`，
  装完自动使用、自动验证版本；整个文件夹拷走即带走 ffmpeg。

### 下载地址是怎么拿的（不会因为版本更新就失效）

没有用"写死版本号"的链接，而是四层保险，按顺序自动尝试、失败自动换下一个：

| 层 | 做法 | 说明 |
|---|---|---|
| 1 | **GitHub API 动态解析** | 请求 `https://api.github.com/repos/BtbN/FFmpeg-Builds/releases/tags/latest`，从资产清单里用正则 `^ffmpeg-(master\|n\d+\.\d+)-latest-win64-gpl-shared(-\d+)?\.zip$` 挑体积最小的包。上游改版本号、改资产名也能自动跟上 |
| 2 | **固定别名** | BtbN 的资产名本身不含版本号（`ffmpeg-master-latest-win64-gpl-shared.zip`），发新版是**同名覆盖**，`latest` 这个 tag 永久存在 → 不会变成死链 |
| 3 | **gyan.dev 别名 + 版本页** | `ffmpeg-release-essentials.zip` 是官方"永远最新"别名；另外解析它的 builds 页面，取页面里版本号最大的 `ffmpeg-x.y.z-essentials_build.zip` |
| 4 | **手动兜底** | 全部失败时界面会弹出输入框，让你直接粘贴任意 zip 直链；命令行用 `--ffmpeg-url` |

加速源（都会套在上面第 1、2 层上）：`gh-proxy.com` → `ghfast.top` → GitHub 直连（放最后，国内多超时）。
实测：gh-proxy 走 API 解析 200，ghfast 的 API 返回 403（所以它主要靠固定别名），GitHub API 直连偶尔可通。

实测日志（故意先给一个坏地址，验证会自动跳到下一个源）：
```
尝试：自定义地址            → 失败：Tunnel connection failed: 502
尝试：gh-proxy 加速 动态解析 → ffmpeg-master-latest-win64-gpl-shared.zip（82MB）
已下载 80 MB / 82 MB        → 已安装 9 个文件
```

关于清华源：清华镜像站（mirrors.tuna.tsinghua.edu.cn）**没有**收录 Windows 版 ffmpeg 二进制
——它的 github-release 目录里没有 BtbN/FFmpeg-Builds，也没有单独的 ffmpeg 目录（已实测 404）。
需要多台机器离线用时，先在一台能联网的机器点「一键下载 ffmpeg」，然后把生成的 `ffmpeg\`
文件夹连同 exe 一起拷过去即可（文件夹即全部依赖，无需再下第二遍）。

## 界面（双击 视频转码.exe）

界面是**网页渲染的**（pywebview + WebView2），不是传统 Windows 控件拼贴：
圆角卡片、真实阴影、过渡动画，视觉按 macOS 系统外观做。后端仍是本地 Python，
不联网、不开端口。

布局是**左侧主播列表 + 右侧操作面板**，因为实际用法就是「挂几个主播、看谁在播」：

```
┌────────────────┬──────────────────────────────────┐
│ 直播录制台      │  Xx                    [目录] [设置]│
│ 我的主播        ├──────────────────────────────────┤
│ ● Xx  录制中    │  ● 录制中  02:14:32               │
│ ○ 普洱老仓 等待 │  鹤壁最锋利的剑（帮粉丝做33版）    │
│ ○ 茶山直供 下播 │                             [停止]│
│ + 添加主播      ├──────────┬──────────┬────────────┤
│                │ 今天场次  │ 今日占用  │ 累计占用   │
│                ├──────────┴──────────┴────────────┤
│                │ 实时转写（边录边出字）             │
│ 视频处理       ├──────────────────────────────────┤
│ 视频管理       │ 录制文件（定位 / 打开目录）        │
│ ffmpeg 就绪     │                                  │
│ D 盘剩余 143 GB ├──────────────────────────────────┤
│                │ ⌄ 执行日志                        │
└────────────────┴──────────────────────────────────┘
```

侧栏头像用的是**抖音真实头像**：添加主播时从直播间页面里抓下来存在本地，
下次打开不用联网也能显示；抓不到才退回昵称首字。

### 添加主播

点侧栏 **「+ 添加主播」**，粘贴抖音直播间链接或直接填**抖音号**（`Gxq_0325` 这种）。
工具会解析出昵称，把你加进「我的主播」列表 —— **每个主播独立守播，可以同时挂好几个**。

### 移除主播（右键）

在侧栏「我的主播」上**点右键**，弹出菜单：

| 菜单项 | 作用 |
|---|---|
| **移除主播** | 停止守播并从列表移除（**已录好的视频不会被删**）。会二次确认 |
| 复制推流地址 | 打开推流地址窗口，点任意一条即复制，可直接用于转播 |
| 打开录制目录 | 打开录制保存文件夹 |

菜单在鼠标左键点别处、按 `Esc`、窗口失焦或侧栏滚动时自动收起；
贴近屏幕边缘时会自动翻转方向，不会被裁掉。

### 守播

点主播 → 右侧 **「开始守播」**。之后不用管：

- 没开播就每 30 秒查一次，开播了自动开录
- 下播自动无损封装成 mp4，回到监听等下一场
- 状态在侧栏和主面板实时更新（等待开播 / 录制中 02:14:32 / 正在收尾）

### 保存位置

在 **设置** 里选一个文件夹就行，**不用起文件名**：

```
你选的文件夹\主播名\主播名-日期.mp4
例：D:\直播\正茶司掌柜\正茶司掌柜-2026-12-07.mp4
```

同一天同一主播录第二场自动加 `_1`、`_2`，不会覆盖。主播昵称里的 `/ : * ?` 会自动清理。

### 实时转写（边录边转）

设置里勾上 **实时转写**，录制的同时把直播语音转成文字：

- 用**本机已装的识别引擎**，不联网、不上传任何数据
- 每 20 秒切一段音频转写，主面板实时显示最近几句
- 录完自动生成**同名 .txt**（和 mp4 放一起），带时间码
- 内置茶行业词表（正茶司、普洱、古树、易武…），压住同音错字
- 固定幻觉（"欢迎订阅我的频道"这类）自动剔除

三个引擎可切换（设置 → 识别引擎）：

| 引擎 | 体积 | 跑在哪 | 实测速度 | 特点 |
|---|---|---|---|---|
| **Qwen3-ASR-1.7B** | 4.7 GB | 显卡 | 430–1324 ms / 6s（6.7× 实时） | **默认首选** · 中文专名最准（易武/弯弓/汤感都能写对） |
| **SenseVoice** | 239 MB | 纯 CPU | 106–178 ms / 6s（**55× 实时**） | 没装 Qwen 时的自动备胎 · 界面里可一键搭建 |
| **Whisper large-v3** | 3 GB | 显卡 | 216–464 ms / 6s | 兜底，通用，中文专名偏弱 |

**选引擎的规则**：

1. 默认用 **Qwen3**（显卡 · 中文最准）
2. **检测不到 Qwen3 就自动改用 SenseVoice**（纯 CPU，没显卡也能转）
3. 你在设置里手动选过某个引擎 → 优先听你的；但选的那个没装，同样自动降级并在日志里说明

> 引擎是**懒加载**的：只有真的开始录制、或者在设置里打开「实时转写」时才起，
> 平时不占显存。

没装的引擎在设置里点 **「一键搭建」** 即可自动装好（建 venv → 装依赖 → 下模型 → 自检）。
SenseVoice 全流程实测 **31 秒**完成（含 228 MB 模型下载）。

转写是可选的：不开就不占显存，录制照常。

> **关于乱码**：转写进程是**外部 Python** 跑起来的，中文 Windows 上它的 stdout 默认是
> GBK，而主程序按 UTF-8 解码，两边一错配，界面上就是一串「�」，存盘的 .txt 也全废。
> 现在 worker 启动时把标准输入输出**钉死成 UTF-8**，输出又改成纯 ASCII 的 JSON
> （`\uXXXX` 转义），两边怎么变都不会错。中文路径也一并修好了 ——
> 以前 wav 文件名带中文，worker 按 GBK 读会直接找不到文件，转写就永远出不来。

## 视频处理 与 视频管理（两件事，分开做）

侧栏底部两个入口，**刻意做成两个独立视图**，互不跳转：

| | 视频处理 | 视频管理 |
|---|---|---|
| 干什么 | **参数配置台**：设画质/格式/输出目录，手动往队列里塞文件 | **文件清单**：扫硬盘上已录好的视频，勾选后一键处理 |
| 适合 | 手上有几个文件要精细转码 | 录完一堆，想批量出文稿/字幕 |
| 操作 | 转码 / 转写 分段切换 → 加文件 → 开始 | 搜索/排序 → 勾选 → 批量转写 / 批量转码 |

**视频管理**的关键点：

- 递归扫描**保存目录下的所有视频**，不依赖主播是否还在列表里
  （删掉主播，它的录像照样在、照样管）
- 每条显示 **文件名 / 所属主播目录 / 大小 / 时长 / 录制时间**，已有文稿或字幕会标绿
- 时长直接从 mp4 容器头（`moov`/`mvhd`）解析，**不启动 ffprobe** ——
  几百个文件也能秒开（实测 4 个文件 0.68 ms，ffprobe 要 620 ms）
- 一键转写/转码的产物**落在源文件旁边**，不跟随「视频处理」的输出目录设置
- 处理进度显示在视频管理顶部，处理完列表自动刷新
- 点「切换目录」可以管理任意文件夹，不只是录制保存位置


## 命令行

```
视频转码.exe --cli -m copy -f mp4 "C:\视频\9.9录屏.ts"

视频转码.exe --cli --install-ffmpeg -o D:\目标目录

视频转码.exe --cli --record "https://xxx/live.m3u8" -o D:\录制.mp4 --limit 120

# 抖音直播间直接录（画质自动取最高）
视频转码.exe --cli --record 123456789 -o D:\正茶司_直播.mp4

# 先看看有哪些画质，再按时长和画质录
视频转码.exe --cli --record https://live.douyin.com/123456789 --list
视频转码.exe --cli --record 123456789 --quality or4 --limit 180 --transcode h265

# 主播还没开播：挂着等，开播自动开始录（等一场）
视频转码.exe --cli --record 123456789 --wait
视频转码.exe --cli --record 123456789 --wait 3600

# 守播：一直守着，一场录完自动等下一场（抖音号也能直接填）
视频转码.exe --cli --watch Gxq_0325 -o D:\正茶司\直播 --interval 30
```

转码参数：
- `-m copy`   无损转封装（默认，不重编码、零画质损失、速度最快）
- `-m h264`   H.264 重编码（优先 NVENC 硬件加速，没有则自动退回 libx264）
- `-m h265`   H.265 重编码（体积最小，优先 NVENC）
- `-f mp4`    输出容器：mp4 / mkv / mov
- `--cq 23`   重编码质量 16-32，越小越清晰（默认 23）
- `-o 目录`   输出目录（默认与源文件同目录）

录制参数：
- `--record URL`   直播源：抖音直播间链接 / 房间号 / 分享短链 / 主页链接，或 m3u8 / flv / rtmp
- `-o 文件`        保存位置（.mp4/.ts/.mkv/.flv），填目录则自动按 `主播名/主播名-日期` 命名
- `--limit 120`    最长录制分钟数，0=不限
- `--quality NAME` 录制画质：`auto`（默认，最高可用）/ `or4` / `uhd` / `hd` / `sd` / `ld`
- `--list`         只解析并列出可用画质，不录制
- `--wait [SEC]`   未开播时等待开播再录；SEC 可选，不写=不限时长
- `--transcode MODE` 录完自动重编码：`h264` / `h265`

守播参数：
- `--watch TARGET`  抖音号 / 直播间链接 / 固定流地址
- `--interval 30`   检测间隔秒数（默认 30）
- `-o 目录`         产出目录（注意是目录，不是文件名）
- `--limit 120`     单场最长分钟数，0=不限
- `--quality NAME`  录制画质，同 `--record`
- `Ctrl+C`          停止（会等本场收尾封装完再退出）

安装参数：
- `--install-ffmpeg`          下载安装 ffmpeg 到 exe 同目录 ffmpeg\（-o 可指定目标目录）
- `--ffmpeg-url URL`          配合 --install-ffmpeg：手动指定 zip 直链（自动源全失败时用）

## 抖音直播源解析怎么做的

解析逻辑全在 `douyin.py`，**纯 Python 标准库，不引入任何第三方依赖**，
因此 exe 体积几乎没变化（不打包浏览器内核）。

### 支持哪些输入

| 输入 | 示例 | 是否需要额外组件 |
|---|---|---|
| 房间号 | `123456789` | 不需要 |
| 直播间链接 | `https://live.douyin.com/123456789` | 不需要 |
| App 分享短链 | `https://v.douyin.com/xxxxx/` | 不需要 |
| 带文案的分享文本 | `8.88 复制打开抖音… https://v.douyin.com/xxx/` | 不需要 |
| 用户主页链接 | `https://www.douyin.com/user/MS4wLjAB…` | **需要本机有 Edge / Chrome** |

前四种走纯 HTTP，速度快、零依赖。**用户主页链接**是唯一需要渲染 JS 的场景：
抖音主页是 SPA，直接抓 HTML 只能拿到约 72KB 的空壳。
这时工具会调用本机自带的 Edge / Chrome 的 headless 模式取渲染后的 DOM：

```
msedge.exe --headless=new --disable-gpu --user-data-dir=<临时目录> \
           --virtual-time-budget=8000 --dump-dom "https://www.douyin.com/user/<sec_uid>"
```

Windows 默认自带 Edge，所以**不需要为此下载任何东西**（这也是不打包 Chromium 内核的原因，
那会多出约 700MB）。可以用环境变量 `DOUYIN_BROWSER=0` 关掉这个兜底。

### 提取策略（三级）

1. **结构化提取**：从页面 `RENDER_DATA` 里解析 `flv_pull_url` / `hls_pull_url_map`
2. **全页文本搜索**：正则匹配 `or4.flv` / `hd.flv` / `*.m3u8` 等后缀
3. **Webcast API 兜底**：前两步拿不全时，调抖音接口补齐

解析出多种画质（原画 OR4 / 超清 UHD / 高清 HD / 标清 SD / 流畅 LD）和两种协议
（FLV / HLS）。录制默认优先 FLV —— 它是连续流，配合 `-c copy` 录制更省事。

> **长录制注意**：抖音推流地址带签名有效期。如果超长录制中途遇到签名过期导致断流，
> 停止后重新点一次录制即可（工具默认会自动重连 10 次以内的抖动）。


## 转码模式怎么选

| 场景 | 模式 | 原因 |
|---|---|---|
| ts 录屏转 mp4 存档 | 无损转封装 | 秒级完成，画质/音质 100% 原样 |
| 发给别人 / 剪辑软件不认 | H.264 重编码 | 兼容性最好，CQ 22-24 即可 |
| 手机空间不够 | H.265 重编码 | 同画质体积约省 40%，速度稍慢 |

## 防呆规则

- 输出文件已存在 → 自动改名 `xxx_1.mp4`，绝不覆盖源文件
- 输出与源同名（mp4→mp4 同目录）→ 自动改名 `_conv`
- 失败或取消的 0 字节残留文件自动清理
- 录制中断（断网/断电）ts 中间文件仍可播放
- 配置记忆在 exe 同目录 `vt_config.json`

## 源码运行（改代码用）

```
安装环境.bat   → 首次运行，创建 .venv 并装依赖
启动程序.bat   → 开图形界面
调试启动.bat   → 带控制台调试
打包exe.bat    → 重新打包 exe 到 dist\（自动内置 ffmpeg）
selftest.py    → 引擎自检
test_douyin.py → 抖音解析测试
record_test.py → 直播录制测试
```

### 文件职责

| 文件 | 作用 |
|---|---|
| `core.py` | 转码引擎 + ffmpeg 查找/下载 + `prepare_record_source()` 录制源解析 + 命名规则 + `media_duration_fast()`（解析 mp4 容器头拿时长，不起进程） |
| `douyin.py` | 抖音直播源解析 + 主播头像抓取（**纯标准库**，可单独使用） |
| `watcher.py` | **守播循环**：等开播 → 录 → 巡检下播 → 收尾封装 → 继续等下一场 |
| `server.py` | **界面后端**：pywebview 窗口 + 暴露给前端的 JS API（多主播、文件、视频库、设置） |
| `transcriber.py` | **转写引擎调度**：探测 SenseVoice / Qwen3 / Whisper 哪个可用，驱动常驻 worker |
| `tools/asr_worker.py` | 统一转写 worker（用**外部 Python** 跑，模型不打包进 exe）；标准输入输出钉死 UTF-8，避免中文乱码 |
| `tools/whisper_worker.py` | 旧版 faster-whisper worker（同样钉死 UTF-8） |
| `installer.py` | **一键搭建转写引擎**：建 venv → 装依赖 → 下模型 → 自检 |
| `web/` | **前端**：`index.html` + `style.css` + `library.css` + `app.js`（纯原生，无框架） |
| `cli.py` | 命令行入口 |
| `main.py` | 统一入口：无参数开界面 / `--cli` / `--smoke` 自检 |
| `selftest.py` / `test_douyin.py` | 引擎自检 / 抖音解析测试 |
| `cdp.py` / `devtest.py` / `devtest_ctx.py` | **开发工具**：用 Chrome DevTools Protocol 驱动界面做 DOM 级断言（49 项 + 13 项） |
| `devtest_encoding.py` / `devtest_speech.py` | **编码回归**：worker 管道的中文往返 + 真实语音转写（抓乱码） |
| `devtest_engine.py` | **引擎选择回归**：默认 Qwen3 → 没装则退 CPU；用户选过则听用户的 |
| `repair_transcript.py` | **修复被写坏的文稿**：把乱码的 .txt / .srt 重新转一遍（复用 App 自己的切片与 SRT 代码，产出格式一致） |

> 旧版的 `app.py`（tkinter 界面）和 `ui.py`（圆角控件库）已在 Web 版重构中移除，
> 需要回溯可看 git 历史。

`douyin.py` 不依赖本项目任何东西，想单独拿去做别的用途直接拷走即可：

```python
import douyin
room = douyin.DouyinLiveExtractor().resolve("123456789")
print(room["nickname"], douyin.available_qualities(room["streams"]))
quality, url = douyin.pick_url(room["streams"])      # 自动取最高画质
```

跑测试：

```bash
python test_douyin.py                     # 离线用例（输入识别 / 画质选择 / 直链透传）
python test_douyin.py 123456789           # 加上真实解析
python test_douyin.py 123456789 --record  # 再录 6 秒验证能出流
```

## 常用 ffmpeg 命令速查（本工具等价命令）

```bash
# 无损转封装（ts→mp4，画面声音原样拷贝）
ffmpeg -i 输入.ts -map 0 -c copy 输出.mp4

# H.264 硬编（RTX 显卡 NVENC）
ffmpeg -i 输入.ts -c:v h264_nvenc -rc vbr -cq 23 -b:v 0 -c:a aac -b:a 192k 输出.mp4

# H.265 硬编（更小的体积）
ffmpeg -i 输入.ts -c:v hevc_nvenc -rc vbr -cq 24 -b:v 0 -tag:v hvc1 -c:a aac 输出.mp4

# 录制直播源（断流重连，ts 中间文件防损坏）
ffmpeg -reconnect 1 -reconnect_streamed 1 -i 直播源.m3u8 -map 0 -c copy -y 录制.ts

# 压缩 mp4 但画质几乎不变（CPU 慢编，质量上限更高）
ffmpeg -i 输入.mp4 -c:v libx264 -crf 20 -preset slow -c:a copy 输出.mp4

# 只截取片段（00:01:30 起，剪 60 秒，无损）
ffmpeg -ss 00:01:30 -i 输入.mp4 -t 60 -c copy 片段.mp4

# 提取音频为 m4a
ffmpeg -i 输入.mp4 -vn -c:a copy 输出.m4a

# 查看文件信息（编码器、码率、时长）
ffprobe -v error -show_format -show_streams 输入.mp4
```

## 排错

- **双击 bat 报「系统找不到指定的路径 / 文件」**：还没装运行环境。先双击 `安装环境.bat`，
  完成后才能用 `启动程序.bat` / `调试启动.bat` / `打包exe.bat`（这三个脚本已加前置检查，会明确提示）。
- **`启动程序.bat` 双击没反应，或报 `No module named 'tkinter'`**：用来建虚拟环境的 Python
  不含 tkinter。本程序是图形界面必须有它，而**微软商店版 / 精简版 / 某些软件自带的 Python
  都不带 tkinter**。`安装环境.bat` 会自动按 `py -3.13 → 3.12 → 3.11 → 3.10 → python`
  顺序挑选**第一个通过 tkinter 检测**的解释器；若全军覆没会给出明确提示。
  手工排查：`python -c "import tkinter"`，报错就换成
  [python.org 官方安装包](https://www.python.org/downloads/)（勾选 Add Python to PATH），
  然后重跑 `安装环境.bat`（它会自动重建不合格的 .venv）。
- 换电脑后提示找不到 ffmpeg：确认 `ffmpeg\ffmpeg.exe` 和 exe 在同一文件夹；也可在界面手动指定。
- 录制没有数据：地址失效或需要特定 Referer 的源暂不支持，换个源试试。
- 抖音链接解析失败：
  - 提示「未开播」→ 主播确实没开播，勾上「未开播时自动等待开录」或先用 `--list` 确认状态。
  - 提示找不到 Edge / Chrome → 只有**用户主页链接**需要浏览器渲染，改用直播间链接、房间号或
    App 分享短链即可（这三种纯 HTTP 可解）。也可装个 Edge 后重试。
  - 提示「未能解析到直播间」→ 链接可能无效，或抖音改了页面结构，用 `--list` 看详细输出。
- 打包后闪退：运行 `视频转码.exe --smoke D:\smoke.txt`，看报告里的 FAIL 项。
- **实时转写出来是「�」乱码**：这是编码错配 —— 中文 Windows 上转写进程的输出是 GBK，
  主程序按 UTF-8 解码。新版已修（worker 钉死 UTF-8 + 纯 ASCII JSON）。
  旧版 exe 存下来的 .txt / .srt 也是乱码，**那些稿子要重新转一遍才能用**。
- **侧栏底部的「视频处理 / 视频管理」看不见**：窗口太矮时那一块会被顶到视口外面。
  新版已改成底部块固定、只有主播列表伸缩；把窗口拉高一点也能立刻看见。
- 无损模式报错：个别容器/编码组合不能直接转封装，改用 H.264 模式或输出为 mkv。
