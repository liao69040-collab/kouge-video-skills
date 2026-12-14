---
name: kouge-video-skills
description: 用电气扣哥确认的剪辑模板处理国网、电气考研的实拍口播、长直播、家长连线与成片审片。全程原画幅、同期原声、金陵体、双封面和逐题四件套。也可只做选题、换曲、声音质检或数据复盘。
---

# 电气扣哥视频制作

从本文件所在仓库的 [AGENTS.md](AGENTS.md) 开始。进入仓库根目录运行 `./setup.sh`。按[操作手册](docs/runbook.md)核对原片、字体、常用配乐与转写工具。只处理当前提供的文件和请求的阶段。

- 拍摄口播保留有效原话。长直播全程转写后再按题拆分。连线用扣哥有信息量的原句开头。按[选题与传播复盘](skills/kouge-editorial/SKILL.md)排序。
- 遵循[剪口](skills/kouge-cut/SKILL.md)、[版式](skills/kouge-layout/SKILL.md)和[分轨混音](skills/kouge-sound/SKILL.md)。完整源画面四边可见，禁止推近、切脸和 AI 配音。私有项目内置《NADA NEAT - ZEKEN》。用 `pick` 复用整场转写，逐题校字和定位后用 `finish` 出审片页。新歌按同长度响度差混合，不重复添加历史增益。
- [检查导出与审片](skills/kouge-review/SKILL.md)。只在真人复核材料齐备后执行 deliver。单题文件夹只含 MP4、竖横两张 JPEG 和发布信息 TXT。不自动投稿。报告具体失败项和实际核验范围。
