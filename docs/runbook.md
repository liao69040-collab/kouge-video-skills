# 操作手册

> 所有示例在项目根目录执行。一个 `J` 对应一道题。`jobs/`、`.local/` 只保留在本机。建议使用内部硬盘上的项目目录，原片可以通过外接盘的有效链接读取。

## 1　检查依赖

Python 3.9+、Pillow 9.2+、FFmpeg / ffprobe（建议 6 或更新版本，含 libx264、AAC、loudnorm、alimiter）。已有运行环境可直接执行 `./setup.sh`。没有 Pillow 时可在项目根目录另建虚拟环境。

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
./setup.sh
```

脚本检测环境、验证项目内原曲并运行虚构案例。macOS 上会尝试识别系统宋体、剪映缓存中唯一匹配的方正粗金陵简体，以及已安装的本地转写工具与模型。不能自动识别时再绑定。转写支持本地 [whisper.cpp](https://github.com/ggml-org/whisper.cpp) 的 `whisper-cli` 与多语模型，或者从剪映等本机工具导入 UTF-8 SRT。准备好的路径可一次绑定，也可分开设置。下例请换成本机已有文件。

```bash
python3 tools/studio.py bind --caption-font "/实际路径/FZCuJinLJW.ttf" --title-font "/实际路径/Songti.ttc"
python3 tools/studio.py bind --bgm project  # 清除旧的本机配乐绑定，恢复项目原曲
python3 tools/studio.py bind --whisper "/实际路径/whisper-cli" --model "/实际路径/ggml-large-v3.bin"
./setup.sh --strict
```

`--strict` 检查完整环境。导入 SRT 时可跳过本机语音识别依赖，改用普通检查。`.local/config.json` 不进版本控制。曲目优先级从高到低为本次 `--music`、环境变量 `KOUGE_BGM`、`bind --bgm` 本机绑定、项目原曲。指定的曲目缺失会提示处理，原曲校验失败时从可信的私有包恢复，不能用同名文件顶替。脚本不安装字体或下载模型。

## 2　全片转写与选题

```bash
J=jobs/01
python3 tools/studio.py init "$J" "/实际路径/原片.mp4"
python3 tools/studio.py asr "$J" source
python3 tools/gate.py "$J" source
```

已有**对应整场**转写时第二行识别命令可改成 `python3 tools/studio.py asr "$J" source --srt "/实际路径/原始转写.srt"`。原片编号取 init 打印的 SHA-256 前 12 位。多题时可把上方 `J` 设为 `jobs/整场`，填完该场的 `topics.csv` 后执行 `python3 tools/studio.py pick jobs/整场 V-01 jobs/01`，再设 `J=jobs/01`。请替换为真实题号。该命令复用已验证的完整转写和指定题目，保留原表。逐题填写保留片段与布局。

对照[示范](../cases/topics.csv)和[字段说明](../skills/kouge-editorial/SKILL.md)，把每个问答写入 `$J/topics.csv`。虚拟案例的 source 只是占位。所有时间是原始文件从 0 开始的秒数，不能把墙上时钟当素材时码。填写 `$J/plan.json`，参照[前置句示例](../cases/plan.json)。`post.title` 是最终发布题，`description` 为可选简介，`tags` 是词组数组。节目内标题与封面另在布局文件设置。

```bash
python3 tools/topics.py rank "$J/topics.csv"
python3 tools/gate.py "$J" plan
python3 tools/studio.py cut "$J"
python3 tools/studio.py asr "$J" cut
```

用外部识别时，对当前 `cut.mp4` 重新识别，最后一条改成 `python3 tools/studio.py asr "$J" cut --srt "/实际路径/剪后本轮转写.srt"`。只校改 `$J/captions.srt`。如果 `cut.srt` 与原片稿或旧版相同且剪点改变，检查文件选取，必要时用本地直接识别。用语义断句，不依赖模型自动断行。例如一句可独立成意的台词按以下格式保存。

```srt
1
00:00:00,060 --> 00:00:01,970
先看考的科目是不是一样
```

## 3　混音与版式

**推荐一步出样**　先按本节末尾说明实测、修改 `layout.json` 并校对 `captions.srt`，然后运行 `python3 tools/studio.py finish "$J" --music project`。它会先查参数与字体，再混音、渲染、检查导出，直接进入第 4 节。用作逐步诊断时才需要以下分步命令。

```bash
python3 tools/gate.py "$J" cut
python3 tools/audio.py probe "$J/cut.mp4"
python3 tools/studio.py mix "$J"
python3 tools/gate.py "$J" sound
```

需要改用备用曲时把 mix 命令改为 `python3 tools/studio.py mix "$J" --music builtin`。新曲先测 `python3 tools/audio.py probe "/实际路径/新曲.wav"`，再执行 `python3 tools/studio.py mix "$J" --music "/实际路径/新曲.wav" --gap 18`。检查 [分轨与终混标准](../skills/kouge-sound/SKILL.md)，热闹曲目可试 `--gap 20`。

对照[示例布局](../templates/layout.json)，实测当前镜头的发顶与下巴，改 `$J/layout.json` 的所有文字、选帧和时段。坐标相对于 1080×1920 等比适配后的完整画面。`highlight` 与 `title` 每行对应，关键词必须出现在原行，可设为空数组。`cover_time`、`cards`、`smoke` 均为**剪后**秒数。没有图解或檀香就用 `[]`。

```bash
python3 tools/studio.py render "$J"
python3 tools/gate.py "$J" export
```

结果为内部试看，审片页打开方式为双击工程中的 `review.html`。页面直接读取同目录视频和音频，请勿单独移动。若系统不支持浏览器播放本地媒体，用本机播放器依照表上时间复听。

## 4　复核与交付

[审片单](../skills/kouge-review/SKILL.md)的每一项应记录真实观察，实查后再勾选。点击“下载本版复核记录”，在下方替换为本次文件路径。也可以直接编辑 `checks.json`，按本版码填写 reviewer、items、confirmed、open_issues。保留未解决事项时程序会阻止交付。使用同版新记录会更新旧复核状态。

```bash
python3 tools/gate.py "$J" review --notes "/实际路径/checks-本版编号.json"
python3 tools/gate.py "$J" deliver --to "jobs/剪辑成片/01_电气择校"
```

`--to` 填不存在的新目录，已存在则停止。建档、人工复核和交付均重新读取原片计算摘要。中间检查对大文件使用本地索引，核对文件信息和头、中、尾采样，避免同一场直播反复读盘。脚本不会自动在平台投稿。改了剪点从 cut 重做，改了音乐从 mix 重做，改字幕或标题从 render 重做，都需要重新看本版。要保留多个正式方案时先分开工程。

## 5　复盘与测试

从 [空表](../templates/review.csv) 建立本地 CSV。按平台定义采集同观察时长的计数，无数据留空。不要混用百分比与人数。可用 `python3 tools/topics.py review cases/review.csv` 先看虚拟演示，换成真实文件再做决策。

```bash
python3 -m unittest discover -s tests -v
```

测试用临时合成音画。实渲测试需额外导出环境变量 `KOUGE_TITLE_FONT` 和 `KOUGE_CAPTION_FONT` 指向有权使用的本机字体。没有对应字体会清楚标记跳过。没有素材时可完整演练选题、复盘和混音测试。

### 常见退回

- **没有现场声音**　先查录屏原始音轨、静音设备、双声道和录音文件。不用 AI 造一轨。
- **字体不匹配**　检查金陵体字族和授权，系统同名近似字不能冒充。
- **脚本没有放行**　查看 `audit.json` 中的失败阶段，优先改最早出现的问题。数字疑点、争议表述和授权事项要查来源，不能直接勾选通过。
- **只改了几个字**　审片基于导出内容和输入摘要，输入与成片不一致时须重新渲染。
- **只想看结果**　工程内 `export/` 是机器生成目录。对外只取通过复核后 `deliver` 复制的单题文件夹。
