"""Synthetic geometry, caption timing and FFmpeg checks without distributing any fonts."""
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from PIL import Image, ImageChops

from tools import render


class LayoutTests(unittest.TestCase):
    def test_fit_complete_frame(self):
        self.assertEqual(render.fit(dict(width=1440, height=2560)), [0, 0, 1080, 1920])
        self.assertEqual(render.fit(dict(width=720, height=576, sample_aspect_ratio="16:15")),
                         [0, 555, 1080, 810])
        self.assertEqual(render.fit(dict(width=1920, height=1080, side_data_list=[dict(rotation=90)])),
                         [0, 0, 1080, 1920])

    def test_srt_reject_overlap_and_overflow(self):
        with tempfile.TemporaryDirectory() as td:
            file = Path(td) / "captions.srt"
            file.write_text("1\n00:00:00,000 --> 00:00:00,500\n考研\n\n"
                            "2\n00:00:00,450 --> 00:00:01,000\n国网", encoding="utf-8")
            with self.assertRaises(ValueError):
                render.srt(file, 1000)
            file.write_text("1\n00:00:00,000 --> 00:00:01,015\n考研", encoding="utf-8")
            with self.assertRaises(ValueError):
                render.srt(file, 1000)

    def test_safe_areas_and_frequency(self):
        cfg = dict(hair_y=560, chin_y=1150, cover_time=0.5)
        self.assertEqual(render.geometry(cfg, 6000)[:2], (280, 1458))
        card = dict(start=0, end=2, label="先看资格", detail="再看岗位")
        with self.assertRaises(ValueError):
            render.geometry(dict(cfg, cards=[card, dict(card, start=3, end=5)]), 6000)
        with self.assertRaises(ValueError):
            render.geometry(dict(cfg, chin_y=1600), 6000)
        with self.assertRaises(ValueError):
            render.geometry(dict(cfg, smoke=[[3, 8]]), 6000)

    @unittest.skipUnless(os.environ.get("KOUGE_CAPTION_FONT") and os.environ.get("KOUGE_TITLE_FONT")
                         and shutil.which("ffmpeg") and shutil.which("ffprobe"),
                         "需本机授权字体和 FFmpeg 才能运行画面回归")
    def test_synthetic_movie(self):
        with tempfile.TemporaryDirectory() as td:
            job = Path(td)
            cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i"]
            subprocess.run(cmd + ["color=0xbea48c:s=540x960:r=30:d=4,"
                                  "drawbox=x=0:y=0:w=iw:h=ih:c=0xf9d295:t=10",
                                  "-c:v", "libx264", job / "cut.mp4"], check=True)
            subprocess.run(cmd + ["sine=f=440:r=48000:d=4", "-c:a", "aac", job / "mix.m4a"], check=True)
            cfg = dict(title=["江苏电网", "先定岗位"], highlight=["江苏", "岗位"],
                       cover=["就业去向", "先从哪里看"], hair_y=560, chin_y=1150,
                       cover_time=1, cards=[dict(start=1, end=3, label="看条件", detail="筛岗位")],
                       smoke=[[0.1, 2.3]])
            (job / "layout.json").write_text(json.dumps(cfg), encoding="utf-8")
            (job / "captions.srt").write_text("1\n00:00:00,050 --> 00:00:02,500\n先看具体要求",
                                              encoding="utf-8")
            receipt = render.render(job)
            self.assertEqual(receipt["caption_font"], "FZJinLS-B-GB")
            out = job / "export"
            video = out / render.VIDEO
            self.assertEqual(render.probe(video, "v")["nb_frames"], "120")
            for name, size in ((render.PORTRAIT, (1080, 1440)), (render.LANDSCAPE, (1920, 1080))):
                with Image.open(out / name) as cover:
                    self.assertEqual(cover.format, "JPEG")
                    self.assertEqual(cover.size, size)

            def audio_hash(path):
                return subprocess.check_output(["ffmpeg", "-v", "error", "-i", path, "-map", "0:a:0",
                                                "-c", "copy", "-f", "hash", "-"])

            self.assertEqual(audio_hash(video), audio_hash(job / "mix.m4a"))

            def sample(at):
                png = subprocess.check_output(["ffmpeg", "-v", "error", "-ss", str(at), "-i", video,
                                               "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-"])
                return Image.open(io.BytesIO(png)).convert("RGB")

            middle, tail = sample(1.6), sample(3.6)
            for xy in [(8, 950), (1070, 950), (540, 8), (540, 1910)]:
                self.assertGreater(middle.getpixel(xy)[0], 225, "四侧边线应保留")
            delta = ImageChops.difference(middle, tail).convert("L")
            for box in [(54, 85, 410, 140), (80, 1235, 1000, 1370), (78, 1400, 1002, 1510)]:
                self.assertGreater(delta.crop(box).getextrema()[1], 65)
            self.assertLess(delta.crop((78, 155, 1002, 410)).getextrema()[1], 40)


if __name__ == "__main__":
    unittest.main()
