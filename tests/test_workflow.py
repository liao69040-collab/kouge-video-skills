import json, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
import work, gate, topics, studio


class ProductionChecks(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.job=Path(folder.name)
        self.plan=work.read(ROOT/'cases/plan.json')
        self.row=topics.read_rows(ROOT/'cases/topics.csv',topics.TOPICS)[1]

    def test_hook_then_explanation(self):
        seq=work.segments(self.plan,self.row,424)
        self.assertEqual(len(seq),3)
        self.assertGreater(seq[0][0],seq[1][0])
        self.plan['segments'][1]['out']+=.2
        with self.assertRaisesRegex(ValueError,'重叠'):
            work.segments(self.plan,self.row,424)

    def test_minimum_and_privacy(self):
        self.plan['segments'].pop()
        with self.assertRaisesRegex(ValueError,'40'):
            work.segments(self.plan,self.row,424)
        self.plan['post']['title']='咨询 '+'1'+'38'+'0'*8
        with self.assertRaisesRegex(ValueError,'私人号码'):
            work.post_text(self.plan)

    def test_current_review_only(self):
        j=self.job
        path=j/'incoming.json'
        record=work.read(ROOT/'templates/checks.json')
        record.update(reviewer='测试样例',build='sample')
        for key in record['items']:
            record['items'][key]='模拟复核条目 '+key
            record['confirmed'][key]=True
        work.save(path,record)
        gate.check_review(j,'sample',path)
        with self.assertRaises(ValueError):
            gate.check_review(j,'revised')
        record['open_issues']=['首字缺失']
        work.save(path,record)
        with self.assertRaises(ValueError):
            gate.check_review(j,'sample',path)
        with self.assertRaises(ValueError):
            gate.check_review(j,'sample')

    def test_flashed_and_static_subtitles(self):
        p=self.job/'captions.srt'
        for end in ('00,100','08,000'):
            p.write_text(f'1\n00:00:00,000 --> 00:00:{end}\n行')
            with self.assertRaises(ValueError):
                work.captions(p,8)

    def test_edge_comparison(self):
        a=Image.new('RGB',(270,480),'navy')
        b=a.copy()
        b.paste('white',(0,0,8,480))
        self.assertGreater(max(gate.edge_mae(a,b,[0,0,1080,1920])),8)
        self.assertEqual(max(gate.edge_mae(a,a,[0,0,1080,1920])),0)

    def test_cannot_deliver_extra_files(self):
        for name,size in [('横屏封面.jpg',(1920,1080)),('竖屏封面.jpg',(1080,1440))]:
            Image.new('RGB',size).save(self.job/name)
        for f in ('发布信息.txt','视频.mp4'):
            (self.job/f).write_text('test')
        gate.check_package(self.job)
        (self.job/'._视频.mp4').touch()
        with self.assertRaises(ValueError):
            gate.check_package(self.job)

    @unittest.skipUnless(shutil.which('ffmpeg'),'需要 FFmpeg')
    def test_silence_and_onset(self):
        for delay in (0,400):
            p=self.job/f'{delay}.wav'
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i',f'sine=d=1,adelay={delay}',p],check=True)
            self.assertAlmostEqual(delay/1000,gate.onset(p),places=2)

    @unittest.skipUnless(shutil.which('ffmpeg'),'需要 FFmpeg')
    def test_changed_transcript_archives_old_draft(self):
        j=self.job
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=s=72x128:d=2',
            '-f','lavfi','-i','sine=d=2','-c:v','libx264','-c:a','aac',j/'cut.mp4'],check=True)
        work.save(j/'edl.json',{'segments':[{'in':8,'out':10}]})
        work.save(j/'source.json',{'duration':12})
        src='1\n00:00:00,000 --> 00:00:01,800\n'
        (j/'source.srt').write_text(src+'原片')
        p=j/'other.srt'
        p.write_text(src+'原片')
        with self.assertRaises(ValueError):
            studio.transcribe(j,'cut',p)
        p.write_text(src+'第一版')
        studio.transcribe(j,'cut',p)
        p.write_text(src+'第二版')
        studio.transcribe(j,'cut',p)
        self.assertIn('第二版',(j/'captions.srt').read_text())
        self.assertIn('第一版',next((j/'history').glob('*.srt')).read_text())
