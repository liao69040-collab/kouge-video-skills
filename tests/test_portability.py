import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
import studio, tracks, wordcheck, work


class PortableProject(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir=Path(self.tmp.name)
        self.local=self.dir/'.local/config.json'
        for ctx in (patch.object(work,'LOCAL',self.local), patch.dict(os.environ,{},clear=False)):
            ctx.start()
            self.addCleanup(ctx.stop)
        for key in ('KOUGE_BGM','KOUGE_BGM_HASH'):
            os.environ.pop(key,None)

    def test_identical_project_file_works_without_config(self):
        path,digest,mode=tracks.resolve_music()
        self.assertEqual(mode,'project')
        self.assertFalse(path.is_symlink())
        self.assertEqual(digest,work.read(ROOT/'templates/music.json')['preferred']['sha256'])
        work.save(self.local,dict(KOUGE_BGM='missing/old.mp3',KOUGE_BGM_HASH=digest))
        self.assertEqual(tracks.resolve_music()[0],path)

    def test_no_implicit_replacement_of_custom_music(self):
        work.save(self.local,dict(KOUGE_BGM=str(self.dir/'missing.mp3'),KOUGE_BGM_HASH='f'*64))
        with self.assertRaises(ValueError):
            tracks.resolve_music()
        self.assertEqual(tracks.resolve_music('project')[2],'project')

    def test_wrong_song_same_name_is_blocked(self):
        path,digest,_=tracks.project_track()
        p=self.dir/path.name
        p.write_bytes(b'different')
        work.save(self.local,dict(KOUGE_BGM=str(p),KOUGE_BGM_HASH=digest))
        with self.assertRaisesRegex(ValueError,'变化'):
            tracks.resolve_music()

    def test_changed_file_and_forced_check(self):
        path=self.dir/'source'
        with path.open('wb') as f:
            f.truncate(33*1024*1024)
        with patch.object(work,'sha',wraps=work.sha) as h:
            first=work.source_sha(path)
            self.assertEqual(work.source_sha(path),first)
            self.assertEqual(h.call_count,1)
            self.assertEqual(work.source_sha(path,fresh=True),first)
            self.assertEqual(h.call_count,2)
            with path.open('r+b') as f:
                f.write(b'changed')
            self.assertNotEqual(first,work.source_sha(path))
            self.assertEqual(h.call_count,3)

    def test_sensitive_differences_and_line_breaks(self):
        path=self.dir/'cut.srt'
        path.write_text('1\n00:00:00,000 --> 00:00:02,500\n招生人数不超过60人',encoding='utf-8')
        self.assertFalse(wordcheck.cautions(path,[(0,1,'招生人数'),(1,2.5,'不超过60人')],2.5))
        warnings=wordcheck.cautions(path,[(0,2.5,'招聘人数超过600人')],2.5)
        self.assertEqual(len(warnings),3)
        self.assertEqual(warnings[0]['asr'],'60')
        self.assertEqual(warnings[0]['caption'],'600')

    def test_pick_one_independent_topic(self):
        source=self.dir/'all'
        source.mkdir()
        for name in ('source.srt','source.asr.json'):
            (source/name).write_text('test')
        work.save(source/'source.json',{'sha256':'虚拟示例B'})
        shutil.copyfile(ROOT/'cases/topics.csv',source/'topics.csv')
        job=self.dir/'one'
        with patch('gate.check_source',return_value={'duration':500}):
            studio.pick(source,'DEMO-02',job)
            with self.assertRaises(ValueError):
                studio.pick(source,'DEMO-02',job)
        self.assertTrue(work.read(job/'plan.json')['interview'])
        self.assertNotIn('DEMO-01',(job/'topics.csv').read_text())
        self.assertFalse((source/'source.srt').samefile(job/'source.srt'))
        self.assertFalse((job/'checks.json').read_text().count('true'))

    def test_unedited_layout_does_not_pass(self):
        shutil.copyfile(ROOT/'templates/layout.json',self.dir/'layout.json')
        with self.assertRaisesRegex(ValueError,'布局示例'):
            studio.preflight(self.dir)

    def test_failed_finish_blocks_old_preview(self):
        page=self.dir/'review.html'
        page.write_text('<title>扣哥剪辑 · 审片</title>')
        work.save(self.dir/'audit.json',{'passed':{'cut':{}}})
        with patch('gate.check'), patch('studio.preflight',side_effect=ValueError('示例未替换')):
            with self.assertRaisesRegex(ValueError,'版式与字体'):
                studio.finish(self.dir)
        self.assertIn('暂停审片',page.read_text())
        self.assertEqual(work.read(self.dir/'audit.json')['blocked'],'版式与字体')

    def test_review_invalidated_before_new_mix(self):
        page=self.dir/'review.html'
        page.write_text('older')
        studio.invalidate(self.dir,'sound')
        self.assertFalse(page.exists())
        self.assertEqual(work.read(self.dir/'audit.json')['blocked'],'sound')

    @unittest.skipUnless(shutil.which('ffmpeg'),'需要 FFmpeg')
    def test_default_mix_is_the_packed_music(self):
        f=self.dir/'cut.mp4'
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','sine=d=5:r=48000',
                        '-c:a','aac',f],check=True)
        studio.mix(self.dir,None,18)
        record=work.read(self.dir/'music.json')
        self.assertEqual(record['sha256'],work.read(ROOT/'templates/music.json')['preferred']['sha256'])
        self.assertEqual(record['source'],'project')
        import gate
        record['track']='wrong.mp3'
        work.save(self.dir/'music.json',record)
        with self.assertRaisesRegex(ValueError,'原曲名称'):
            gate.check_sound(self.dir)
        self.assertTrue(16<=work.read(self.dir/'audio.json')['measured']['gap_lu']<=22)
