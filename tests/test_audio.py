"""使用临时波形运行 FFmpeg，无需个人素材。"""

import array
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from tools import audio


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "需要 FFmpeg 与 ffprobe")
class MixTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.cut = self.signal("原声 01.wav", "sine=f=433:d=4.6")
        self.music = self.signal("music.wav", "sine=f=757:d=1.6")
        self.out = self.root / "audio"

    def signal(self, name, spec):
        path = self.root / name
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", spec, path], check=True)
        return path

    def test_mix_loop_fade_and_probe(self):
        report = audio.mix(self.cut, self.music, self.out)
        self.assertEqual(set(x.name for x in self.out.iterdir()), set(audio.EXPORTS))
        self.assertEqual(report, json.loads((self.out / "audio.json").read_text("utf-8")))
        self.assertEqual(report["sha256"]["music"], hashlib.sha256(self.music.read_bytes()).hexdigest())
        self.assertAlmostEqual(report["music"]["first_join_s"], 1.25, places=3)
        stats = report["measured"]
        self.assertAlmostEqual(stats["gap_lu"], 18, delta=.3)
        self.assertAlmostEqual(stats["voice"]["lufs"], -16, delta=.3)
        self.assertAlmostEqual(stats["mix"]["seconds"], 4.6, delta=.03)
        self.assertLessEqual(stats["mix"]["dbtp"], -1)
        # 第二个循环仍有信号，音乐尾端单独淡出。
        data = subprocess.check_output(["ffmpeg", "-v", "error", "-i", self.out / "bed.wav",
                                        "-ac", "1", "-f", "s16le", "-"])
        samples = array.array("h", data)
        if sys.byteorder == "big":
            samples.byteswap()
        self.assertAlmostEqual(len(samples) / audio.RATE, 4.6, delta=.001)
        later = max(map(abs, samples[3 * audio.RATE:3 * audio.RATE + 480]))
        self.assertGreater(later, 100)
        self.assertLess(max(map(abs, samples[-480:])), later * .04)
        probe = subprocess.check_output([sys.executable, audio.__file__, "probe", self.out / "mix.m4a"])
        self.assertEqual(json.loads(probe), stats["mix"])

    def test_truncate_and_flag_wrong_stem(self):
        report = audio.mix(self.music, self.cut, self.out, gap=20)
        self.assertIsNone(report["music"]["first_join_s"])
        self.assertAlmostEqual(report["measured"]["gap_lu"], 20, delta=.4)
        metrics, issues = audio.audit(self.out / "voice.wav", self.out / "voice.wav",
                                      self.out / "mix.m4a")
        self.assertEqual(metrics["gap_lu"], 0)
        self.assertTrue(any("相差" in issue for issue in issues))

    def test_keep_whole_bars(self):
        report = audio.mix(self.cut, self.music, self.out, seamless=True)
        self.assertEqual(report["music"]["overlap_s"], 0)
        self.assertAlmostEqual(report["music"]["first_join_s"], 1.6, places=3)
        self.assertAlmostEqual(report["measured"]["bed"]["seconds"], 4.6, places=3)

    def test_silence_and_input_collision(self):
        silent = self.signal("silent.wav", "anullsrc=r=48000:cl=stereo:d=2")
        self.out.mkdir()
        old = self.out / "mix.m4a"
        old.write_bytes(b"old export")
        with self.assertRaisesRegex(ValueError, "静音"):
            audio.mix(silent, self.music, self.out)
        self.assertEqual(old.read_bytes(), b"old export")
        with self.assertRaisesRegex(ValueError, "冲突"):
            audio.mix(old, self.music, self.out)
        with self.assertRaisesRegex(ValueError, "同一文件"):
            audio.mix(self.cut, self.cut, self.out)
        with self.assertRaises(ValueError):
            audio.mix(self.cut, self.music, self.out, gap=4)

    def test_exact_loop_with_crossfade(self):
        # 检查完整周期逐样本一致。周期起点 16800 非解码帧边界。
        song, out = self.root / "source.wav", self.root / "loop.wav"
        length = audio._prepare(self.music, song)
        timing = audio._music(song, out, length, round(4.6 * audio.RATE), False)
        self.assertEqual(timing["join_times_s"], [1.25, 2.5, 3.75])
        pcm = subprocess.check_output(["ffmpeg", "-v", "error", "-i", out, "-f", "f32le", "-"])
        first = int(.35 * audio.RATE) * 8
        period = round(1.25 * audio.RATE) * 8
        self.assertEqual(pcm[first:first+period], pcm[first+period:first+2*period])

    def test_quiet_tail_only_removed_when_looping(self):
        song = self.signal("song.wav", "sine=d=10:r=48000,apad=pad_dur=2")
        src = self.root / "source.wav"
        n = audio._prepare(song, src)
        loop = audio._music(src, self.root/"long.wav", n, n+audio.RATE, False)
        self.assertAlmostEqual(loop["loop_trim_s"], 2, delta=.11)
        self.assertAlmostEqual(loop["first_join_s"], 9.65, delta=.11)
        exact = audio._music(src, self.root/"same.wav", n, n, False)
        self.assertEqual(exact["loop_trim_s"], 0)
        self.assertEqual(exact["join_times_s"], [])

    def test_limiter_recovers_voice_without_changing_acceptance(self):
        burst = self.signal("峰值.wav",
            r"aevalsrc=0.05*sin(950*t)+if(lt(mod(t\,0.8)\,0.003)\,0.9*sin(25000*t)\,0):s=48000:d=4")
        result = audio.mix(burst, self.music, self.out)
        self.assertGreater(result["levels"]["voice"]["limiter_retries"], 0)
        self.assertAlmostEqual(result["measured"]["voice"]["lufs"], -16, delta=.35)
        self.assertLessEqual(result["measured"]["mix"]["dbtp"], -1)

    def test_quiet_intro_flag(self):
        voice = self.signal("quiet.wav", "sine=r=48000:d=10,volume=0.1:enable='lt(t,5)'")
        music = self.signal("loud.wav", "sine=f=700:r=48000:d=10")
        report = audio.mix(voice, music, self.out)
        self.assertLess(report["intro"]["gap_lu"], 16)
        self.assertIn("listen", report["intro"])
        self.assertAlmostEqual(report["measured"]["gap_lu"], 18, delta=.25)

    def test_gap_boundaries(self):
        for gap in (16, 22):
            result = audio.mix(self.cut, self.music, self.out, gap=gap)
            measured = result["measured"]["gap_lu"]
            self.assertTrue(16 <= measured <= 22)
            self.assertAlmostEqual(measured, gap, delta=.35)
