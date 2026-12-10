"""Synthetic-only regressions for the group template, styles and dispatch."""
import json
import re
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(ROOT))
from report_core import clean_notes, group_replacements, mtype, parse_args, replacements, report_kind, split_notes
from report_gen import STYLES, render


class GroupReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='wechat-group-test-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.data = {'chat': '合成群', 'username': 'synthetic@chatroom', 'is_group': True,
                     'start_time': '2026-09-01', 'end_time': '2026-09-03', 'count': 5,
                     'offset': 0, 'limit': 1000, 'messages': [
            '[2026-09-01 09:00] 甲: 场地定了吗',
            '[2026-09-01 09:05] 乙: 定了，还是三楼那间，椅子不够要找老周去借四把',
            '[2026-09-01 21:30] 我: 我带插排',
            '[2026-09-02 12:00:00] 丙: [语音]',
            '[2026-09-03 10:00] [系统] <sysmsg>丙撤回了一条消息</sysmsg>',
        ]}

    def args(self, extra=(), data=None):
        inp = self.root / 'group.json'
        inp.write_text(json.dumps(data if data is not None else self.data, ensure_ascii=False), encoding='utf-8')
        return parse_args([str(inp), '合成群演示', str(self.root / 'out.html'), '--me', '我', *extra])

    def write(self, name, text):
        path = self.root / name
        path.write_text(text, encoding='utf-8')
        return str(path)

    def test_group_metrics_ignore_couple_ratios(self):
        rep, metrics = group_replacements(self.args())
        self.assertEqual(metrics['total'], 5)
        self.assertEqual(metrics['people'], 4)
        self.assertEqual(metrics['system'], 1)
        self.assertEqual(metrics['active_days'], 3)
        self.assertEqual(metrics['average'], round(5 / 3, 2))
        self.assertEqual(metrics['quiet'], 4)  # 每人都只发了 1 条
        self.assertEqual(sorted(name for name, _ in metrics['participants']), sorted(['甲', '乙', '丙', '我']))
        self.assertNotIn('__RATIO__', rep)
        self.assertNotIn('__DOMIN__', rep)
        self.assertEqual(rep['__PEOPLE__'], '4')
        self.assertEqual(rep['__ACTIVE__'], '3')

    def test_system_notice_excluded_from_participants(self):
        rep, metrics = group_replacements(self.args())
        self.assertNotIn('__system__', rep['__PARTS__'])
        self.assertIn('系统提示', rep['__STATUS__'])
        self.assertEqual(sum(c for _, c in metrics['participants']), metrics['total'] - 1)

    def test_group_notes_routed_into_sections(self):
        notes = self.write('notes.html', '<p>开场补充</p><h3>话题：场地</h3><p>只讨论了三楼。</p>'
                                        '<h3>待办</h3><p>甲去借椅子。</p><h3>结论</h3><p>周四不变。</p>'
                                        '<h3>值得回看的原话</h3><blockquote>乙：还是三楼。</blockquote>')
        rep, _ = group_replacements(self.args(['--notes', notes]))
        self.assertIn('只讨论了三楼', rep['__TOPICNOTES__'])
        self.assertIn('甲去借椅子', rep['__TODO__'])
        self.assertIn('周四不变', rep['__TODO__'])
        self.assertIn('还是三楼', rep['__QUOTES__'])
        self.assertNotIn('<h3>值得回看的原话</h3>', rep['__QUOTES__'])
        self.assertIn('开场补充', rep['__TOPICNOTES__'])

    def test_quote_fallback_when_notes_have_no_quotes(self):
        notes = self.write('notes.html', '<h3>待办</h3><p>甲去借椅子。</p>')
        rep, _ = group_replacements(self.args(['--notes', notes]))
        self.assertIn('按字数自动挑出', rep['__QUOTES__'])
        self.assertIn('椅子不够要找老周去借四把', rep['__QUOTES__'])

    def test_missing_sections_show_placeholder(self):
        notes = self.write('notes.html', '<p>只有一段总述。</p>')
        rep, _ = group_replacements(self.args(['--notes', notes]))
        self.assertIn('未提供这一节', rep['__TODO__'])
        self.assertIn('只有一段总述', rep['__TOPICNOTES__'])

    def test_many_participants_collapse_into_other(self):
        messages = [f'[2026-09-01 10:{i:02d}] 成员{i}: 第 {i} 条消息' for i in range(12)]
        data = {**self.data, 'messages': messages, 'count': len(messages), 'end_time': '2026-09-01'}
        rep, metrics = group_replacements(self.args(data=data))
        self.assertEqual(metrics['people'], 12)
        self.assertIn('其他 4 人', rep['__PARTS__'])
        self.assertEqual(rep['__PARTS__'].count('class="part"'), 9)

    def test_group_rejects_private_export_and_vice_versa(self):
        with self.assertRaisesRegex(ValueError, '私聊导出'):
            group_replacements(self.args(data={**self.data, 'is_group': False}))
        with self.assertRaisesRegex(ValueError, '群聊导出'):
            replacements(self.args())

    def test_group_stats_cross_check(self):
        stats = self.write('stats.json', json.dumps({'username': 'synthetic@chatroom', 'is_group': True,
                                                     'start_time': '2026-09-01', 'end_time': '2026-09-03',
                                                     'total': 5}, ensure_ascii=False))
        rep, _ = group_replacements(self.args(['--stats', stats]))
        self.assertIn('已与同口径', rep['__STATUS__'])
        bad = self.write('bad.json', json.dumps({'username': 'synthetic@chatroom', 'is_group': True,
                                                 'start_time': '2026-09-01', 'end_time': '2026-09-03',
                                                 'total': 4}, ensure_ascii=False))
        with self.assertRaises(ValueError):
            group_replacements(self.args(['--stats', bad]))

    def test_group_rejects_incomplete_export_and_bad_message(self):
        for patch in [{'failures': ['合成失败']}, {'count': 999}, {'offset': 2}, {'limit': 5}]:
            with self.subTest(patch=patch):
                with self.assertRaises(ValueError):
                    group_replacements(self.args(data={**self.data, **patch}))
        broken = {**self.data, 'messages': self.data['messages'] + ['不是消息'], 'count': 6}
        with self.assertRaisesRegex(ValueError, '无法解析'):
            group_replacements(self.args(data=broken))

    def test_group_render_uses_group_template_and_three_styles(self):
        notes = self.write('notes.html', '<h3>待办</h3><p>甲去借椅子。</p>')
        pages = {}
        for style in STYLES:
            page, _ = render(self.args(['--notes', notes, '--style', style]))
            pages[style] = page
            self.assertIn('群聊月报', page)
            self.assertIn('参与人', page)
            self.assertIn('待办与结论', page)
            self.assertIn('Content-Security-Policy', page)
            self.assertIn('@media print', page)
            markup = re.sub(r'<script>.*?</script>', '', page, flags=re.S)
            self.assertFalse(re.findall(r'(?:src|href)\s*=\s*["\']', markup), style + ' 不应有外链资源')
            self.assertEqual(page.count('<link'), 0)
            self.assertNotIn('__STYLE__', page)
            self.assertNotIn('__PRINTINK__', page)
        self.assertNotEqual(pages['default'], pages['ink'])
        self.assertNotEqual(pages['default'], pages['paper'])
        self.assertNotEqual(pages['ink'], pages['paper'])

    def test_couple_still_selects_couple_template(self):
        data = {'username': 'synthetic', 'start_time': '2026-09-01', 'end_time': '2026-09-01',
                'messages': ['[2026-09-01 10:00] 我: 你好', '[2026-09-01 10:01] 对方: 在']}
        inp = self.root / 'couple.json'
        inp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        self.assertEqual(report_kind(str(inp)), 'couple')
        args = parse_args([str(inp), '合成', str(self.root / 'c.html'), '--me', '我'])
        page, _ = render(args)
        self.assertIn('聊天月报', page)
        self.assertIn('昼夜心电图', page)
        self.assertNotIn('群聊月报', page)

    def test_unknown_style_is_rejected(self):
        with self.assertRaisesRegex(ValueError, '未知风格'):
            render(self.args(['--style', 'neon']))

    def test_group_notes_are_cleaned(self):
        notes = self.write('notes.html', '<h3>结论</h3><script>evil()</script><p onclick="x()">卡号 123456789012345678</p>')
        rep, _ = group_replacements(self.args(['--notes', notes]))
        self.assertNotIn('<script>', rep['__TODO__'])
        self.assertNotIn('123456789012345678', rep['__TODO__'])
        self.assertIn('已打码', rep['__TODO__'])

    def test_split_notes_keeps_heading_text(self):
        sections = split_notes('<p>前言</p><h3>待办与结论</h3><p>正文</p>')
        self.assertEqual([(t, b) for t, _, b in sections], [('', '<p>前言</p>'), ('待办与结论', '<p>正文</p>')])
        cleaned = clean_notes('<h3>原话</h3><p>text</p><ul><li>a</li></ul>')
        self.assertIn('<h3>', cleaned)


if __name__ == '__main__':
    unittest.main()
