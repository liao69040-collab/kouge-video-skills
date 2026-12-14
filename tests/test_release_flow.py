"""Offline tests for review, draft forms, version changes and seam previews."""
import html.parser
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
import gate, preview, work


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.job=Path(tmp.name)
        self.cut=dict(duration=50,listen_again=[],review_fast_s=[],review_gaps_s=[],
                      repeat_s=[],changed_words=[dict(at=1.1,label='核对数字')])
        self.layout=dict(cards=[dict(start=10,end=15)],smoke=[])
        self.music=dict(first_join_s=22,join_times_s=[22,44])

    def page(self):
        j=self.job
        (j/'export').mkdir(exist_ok=True)
        (j/'export/发布信息.txt').write_text('<标题>',encoding='utf8')
        work.save(j/'music.json',dict(track='测试.mp3'))
        work.save(j/'layout.json',self.layout)
        work.save(j/'audio.json',dict(music=self.music,intro=dict(gap_lu=13.7,listen="开头<复听>")))
        work.save(j/'edl.json',dict(kept_seconds=[20,30]))
        metrics=dict(export=dict(build='current',title_y=270,caption_y=1450,
                     final=dict(lufs=-16,dbtp=-3),samples=[{}]),
                     sound=dict(voice=dict(lufs=-16),bed=dict(lufs=-34)),cut=self.cut)
        preview.create(j,metrics)
        return (j/'review.html').read_text(encoding='utf8')

    def test_jump_buttons_for_every_loop_and_old_record(self):
        at=preview.markers(50,[20,30],self.layout,self.cut,self.music)
        for entry in [(19.5,'接缝 1'),(20,'音乐接续 1'),(42,'音乐接续 2'),(14.7,'图解退出')]:
            self.assertIn(entry,at)
        old=preview.markers(3,[3],{},self.cut,dict(first_join_s=2))
        self.assertIn((0,'音乐接续 1'),old)
        self.assertTrue(all(0<=t<3 for t,_ in old))

    def test_old_records_not_reused_and_drafts_are_versioned(self):
        data=work.read(ROOT/'templates/checks.json')
        data.update(build='old',reviewer='上一版签字')
        work.save(self.job/'checks.json',data)
        page=self.page()
        html.parser.HTMLParser().feed(page)
        self.assertNotIn('上一版签字',page)
        self.assertIn('&lt;标题&gt;',page)
        self.assertIn('核对数字',page)
        self.assertEqual(page.count('type="checkbox"'),12)
        data.update(build='current',reviewer='本版签字')
        work.save(self.job/'checks.json',data)
        page2=self.page()
        self.assertIn('本版签字',page2)
        draft=lambda s:re.search('data-draft="([^"]+)"',s).group(1)
        self.assertNotEqual(draft(page),draft(page2))

    def test_intro_listening_flag(self):
        work.save(self.job/'checks.json',work.read(ROOT/'templates/checks.json'))
        page=self.page()
        self.assertIn('13.7 LU', page)
        self.assertIn('开头&lt;复听&gt;',page)
        self.assertIn('回听开头', page)

    def test_review_rereads_source_and_replaces_stale_player(self):
        work.save(self.job/'checks.json',work.read(ROOT/'templates/checks.json'))
        self.page()
        for stage,fresh in [('export',False),('review',True)]:
            with patch.object(gate,'check_source',side_effect=ValueError('问题 <测试>')) as source:
                with self.assertRaisesRegex(ValueError,'原片未通过'):
                    gate.check(self.job,stage)
                source.assert_called_once_with(self.job,fresh=fresh)
            page=(self.job/'review.html').read_text(encoding='utf8')
            self.assertIn('暂停审片',page)
            self.assertIn('&lt;测试&gt;',page)
            self.assertNotIn('<video',page)
            self.assertEqual(work.read(self.job/'audit.json')['blocked'],'source')

    def test_multiple_segments_sample_both_sides_without_unbounded_decoding(self):
        parts=[2]*40
        at=gate.sample_points(80,self.layout,parts)
        for stamp in (1.92,2.08,39.92,40.08,77.92,78.08,12.5):
            self.assertIn(stamp,at)
        self.assertLessEqual(len(at),11)

    def test_swapped_segment_lengths_fail_even_when_totals_match(self):
        j=self.job
        work.save(j/'source.json',dict(sha256='src'))
        work.save(j/'plan.json',dict(segments=[]))
        work.save(j/'edl.json',dict(source='src',cut='clip',segments=[],kept_seconds=[12,38]))
        with patch.object(gate,'probe',return_value=dict(duration=50,fps=30)),patch.object(gate,'sha',return_value='clip'):
            with self.assertRaisesRegex(ValueError,'逐段时长'):
                gate.check_cut(j,[(0,20),(20,50)])

    def test_new_issue_revokes_approval_even_if_checkbox_format_wrong(self):
        j=self.job
        record=work.read(ROOT/'templates/checks.json')
        record.update(reviewer='复测样例',build='test')
        for k in record['items']:
            record['items'][k]='测试记录 '+k
            record['confirmed'][k]=True
        work.save(j/'checks.json',record)
        gate.check_review(j,'test')
        record.update(confirmed=[],open_issues=['仍需回听'])
        work.save(j/'input.json',record)
        with self.assertRaises(ValueError):
            gate.check_review(j,'test',j/'input.json')
        with self.assertRaises(ValueError):
            gate.check_review(j,'test')
