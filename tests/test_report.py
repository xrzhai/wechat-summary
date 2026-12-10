"""Synthetic-only regressions for the couple template; no real chat fixtures."""
import json
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(ROOT))
from report_core import clean_notes, mtype, own_text, parse_args, replacements
from report_gen import render


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='wechat-report-test-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.data = {'username': 'synthetic', 'start_time': '2026-09-01', 'end_time': '2026-09-04', 'messages': [
            '[2026-09-01 10:00:00] me: 旅行\n明天讨论\n  ↳ 回复 Friend: memory\nquoted extra',
            '[2026-09-03 01:00:00] Friend: [语音]',
            '[2026-09-03 12:00:00] me: [图片]',
        ]}

    def args(self, extra=()):
        inp = self.root/'input.json'
        inp.write_text(json.dumps(self.data, ensure_ascii=False), encoding='utf-8')
        return parse_args([str(inp), '合成数据演示', str(self.root/'out.html'), *extra])

    def test_calendar_denominator_streak_and_types(self):
        rep, metrics = replacements(self.args())
        self.assertEqual(metrics['average'], .75)
        self.assertEqual(metrics['current_streak'], 0)
        self.assertEqual(metrics['longest_streak'], 1)
        self.assertEqual(metrics['types'], {'文本': 1, '语音': 1, '图片': 1})
        self.assertEqual(metrics['top_days'], ['2026-09-01','2026-09-03'])
        self.assertEqual(rep['__NIGHT__'], '1 条')
        self.assertEqual(metrics['keywords'], [])  # 不传 --keywords 就不算关键词
        self.assertEqual(rep['__KWCARD__'], '')
        self.assertEqual(metrics['mine']+metrics['other'], metrics['total'])

    def test_keyword_card_only_with_keywords(self):
        page, _ = render(self.args())
        self.assertNotIn('选定关键词', page)
        self.assertIn('grid2 solo', page)
        kws = self.root/'keywords.json'
        kws.write_text(json.dumps(['旅行', 'memory'], ensure_ascii=False), encoding='utf-8')
        args = self.args(['--keywords', str(kws)])
        rep, metrics = replacements(args)
        self.assertEqual(metrics['keywords'], [('旅行', 1)])  # memory 只在引用里，不命中
        self.assertIn('选定关键词', rep['__KWCARD__'])
        self.assertEqual(rep['__KWGRID__'], '')
        page, _ = render(args)
        self.assertIn('选定关键词', page)
        self.assertNotIn('grid2 solo', page)
        for bad in ['[]', '{"a":1}', '[""]']:
            kws.write_text(bad, encoding='utf-8')
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                replacements(self.args(['--keywords', str(kws)]))

    def test_empty_period_and_optional_modules(self):
        self.data['messages'] = []
        rep, metrics = replacements(self.args())
        self.assertEqual(metrics['total'], 0)
        self.assertEqual(rep['__OPTIONAL__'], '')
        self.assertIn('无消息', rep['__TL__'])
        page, _ = render(self.args())
        self.assertNotIn('选定关键词', page)
        kws = self.root/'keywords.json'
        kws.write_text(json.dumps(['旅行'], ensure_ascii=False), encoding='utf-8')
        page, _ = render(self.args(['--keywords', str(kws)]))
        self.assertIn('本期无选定关键词命中', page)

    def test_no_voice(self):
        self.data['messages'] = self.data['messages'][:1]
        rep, _ = replacements(self.args())
        self.assertEqual(rep['__OPTIONAL__'], '')

    def test_cli_minute_precision(self):
        self.data['messages'] = ['[2026-09-01 10:00] me: hello', '[2026-09-03 12:15] Friend: [图片]']
        rep, metrics = replacements(self.args())
        self.assertEqual(metrics['total'], 2)
        self.assertEqual(metrics['types'], {'文本': 1, '图片': 1})

    def test_senderless_system_notice(self):
        self.data['messages'].append('[2026-09-02 12:00] [系统] <sysmsg>撤回了一条消息</sysmsg>')
        rep, metrics = replacements(self.args())
        self.assertEqual(metrics['total'], 4)
        self.assertEqual(metrics['system'], 1)
        self.assertEqual(metrics['mine']+metrics['other']+metrics['system'], 4)
        self.assertEqual(json.loads(rep['__CTX__'])[1][1:], [1,0,0,1])

    def test_empty_context(self):
        ctx = self.root/'ctx.json'
        ctx.write_text(json.dumps({'username': 'synthetic', 'messages': []}), encoding='utf-8')
        rep, _ = replacements(self.args(['--ctx', str(ctx)]))
        self.assertIn('0 条', rep['__CTXCAP__'])

    def test_multiline_reply_preserves_new_english(self):
        self.assertEqual(own_text('memory\nresearch\n ↳ 回复 Friend: quote\nmore'), 'memory\nresearch')
        self.assertEqual(mtype('[通话]'), '通话')

    def test_separate_and_legacy_arguments(self):
        notes = self.root/'notes with spaces.html'
        notes.write_text('<h3>合成解读</h3><p>正文</p>', encoding='utf-8')
        a = render(self.args(['--notes', str(notes), '--label', '2026-09-03=示例事件']))[0]
        b = render(self.args(['--notes '+str(notes), '--label 2026-09-03=示例事件']))[0]
        self.assertEqual(a, b)
        self.assertIn('合成解读', a)

    def test_incomplete_exports_rejected(self):
        for patch in [{'failures':['synthetic failure']}, {'count':999}, {'offset':5}, {'limit':3}, {'is_group':True}]:
            with self.subTest(patch=patch):
                original = dict(self.data)
                self.data.update(patch)
                with self.assertRaises(ValueError):
                    replacements(self.args())
                self.data = original

    def test_invalid_message_not_silently_dropped(self):
        self.data['messages'].append('invalid message')
        with self.assertRaisesRegex(ValueError, '1 条消息无法解析'):
            replacements(self.args())

    def test_verified_stats_require_identity_range_and_total(self):
        stats = self.root/'stats.json'
        valid = dict(username='synthetic', start_time='2026-09-01', end_time='2026-09-04', total=3)
        stats.write_text(json.dumps(valid), encoding='utf-8')
        rep, _ = replacements(self.args(['--stats',str(stats)]))
        self.assertIn('已与同口径', rep['__STATUS__'])
        for k,v in [('total',4),('username','wrong'),('start_time',None)]:
            stats.write_text(json.dumps({**valid,k:v}), encoding='utf-8')
            with self.assertRaises(ValueError):
                replacements(self.args(['--stats',str(stats)]))

    def test_range_cannot_exceed_export_coverage(self):
        with self.assertRaises(ValueError):
            replacements(self.args(['--end','2026-09-05']))

    def test_context_identity(self):
        ctx = self.root/'ctx.json'
        ctx.write_text(json.dumps({**self.data,'username':'wrong'}), encoding='utf-8')
        with self.assertRaises(ValueError):
            replacements(self.args(['--ctx',str(ctx)]))

    def test_safe_notes_and_sensitive_display(self):
        sensitive = '123456789012345678'
        notes = self.root/'notes.html'
        notes.write_text('<p onclick="evil()">卡号 '+sensitive+'</p><script>evil()</script><img src="https://invalid.test/x"><a href="https://invalid.test">说明</a><p>token=syntheticSecretValue</p>', encoding='utf-8')
        args = self.args(['--notes',str(notes)])
        args.title = '<img src=x onerror=evil()> '+sensitive
        page, _ = render(args)
        self.assertNotIn(sensitive, page)
        self.assertNotIn('syntheticSecretValue', page)
        self.assertNotIn('<script>evil()', page)
        markup = re.sub(r'<script>.*?</script>', '', page, flags=re.S)
        self.assertTrue('<img src=' not in markup)
        self.assertNotIn('https://invalid.test', page)
        self.assertIn('Content-Security-Policy', page)
        self.assertNotIn('<script src=', page)
        split = clean_notes('<p>卡号 <b>12345678</b>9012345678</p>')
        self.assertNotIn('12345678', split)
        self.assertIn('已打码', split)

    def test_name_script_breakout_and_template_token(self):
        self.data['messages'] = ['[2026-09-01 10:00:00] </script><script>alert(1)</script>: hello']
        args = self.args()
        args.title = '__N__'
        page, _ = render(args)
        self.assertNotIn('</script><script>alert(1)',page)
        self.assertIn('\\u003c/script\\u003e',page)
        self.assertIn('<title>__N__',page)  # values are never recursively substituted

    def test_output_cannot_overwrite_input_or_write_repo(self):
        args = self.args()
        result = subprocess.run([sys.executable,str(ROOT/'report_gen.py'),args.export,'test',str(ROOT/'reports/forbidden.html')],capture_output=True)
        self.assertEqual(result.returncode,2)
        self.assertFalse((ROOT/'reports/forbidden.html').exists())


if __name__ == '__main__':
    unittest.main()
