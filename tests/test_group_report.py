"""Synthetic-only regressions for the group template, styles and dispatch."""
import json
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(ROOT))
from report_core import (bucket_notes, clean_notes, group_replacements, mtype, notices, parse_args,
                         replacements, report_kind, split_notes, split_title)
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
        self.assertEqual(metrics['concentration'], 0.8)  # 4 条发言 / 5 条消息
        self.assertIsNone(metrics['participation'])
        self.assertEqual(sorted(name for name, _ in metrics['participants']), sorted(['甲', '乙', '丙', '我']))
        self.assertNotIn('__RATIO__', rep)
        self.assertNotIn('__DOMIN__', rep)
        self.assertEqual(rep['__PEOPLE__'], '4')
        self.assertEqual(rep['__ACTIVE__'], '3')
        self.assertEqual(rep['__RATE__'], '')
        self.assertEqual(rep['__CONC__'], '80.0%')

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
        self.assertIn('其他 2 人', rep['__PARTS__'])
        self.assertEqual(rep['__PARTS__'].count('class="part"'), 11)
        # 大群：前 10 名 + 其余合并，长条封顶不溢出
        messages = [f'[2026-09-01 10:{i:02d}] 成员{i}: 第 {i} 条消息' for i in range(10)]
        messages += [f'[2026-09-01 11:{i:02d}] 成员{i}: ' + '话' * (i + 1) for i in range(10, 40)]
        data = {**self.data, 'messages': messages, 'count': len(messages), 'end_time': '2026-09-01'}
        rep, metrics = group_replacements(self.args(data=data))
        self.assertEqual(metrics['people'], 40)
        self.assertIn('其他 30 人', rep['__PARTS__'])
        self.assertEqual(rep['__PARTS__'].count('class="part"'), 11)
        self.assertIn('<i style="width:100%">', rep['__PARTS__'].split('其他 30 人')[1])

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

    # ---- issue #2：拍一拍、rename、参与率、集中度、热力图范围、notes 约定 ----

    def test_senderless_pat_is_a_system_notice(self):
        messages = self.data['messages'] + [
            '[2026-09-02 16:12] [链接/文件] "甲" 拍了拍 "乙" relax👻',
            '[2026-09-02 16:20] [链接/文件] 提醒: "甲" 拍了拍 "乙" 的肩膀',
        ]
        data = {**self.data, 'messages': messages, 'count': len(messages)}
        rep, metrics = group_replacements(self.args(data=data))
        self.assertEqual(metrics['total'], 7)
        self.assertEqual(metrics['system'], 3)  # 1 条系统 + 2 条没发送人的拍一拍
        self.assertEqual(metrics['people'], 4)  # 拍一拍不生成假发言人
        self.assertEqual(metrics['types']['拍一拍'], 2)
        self.assertNotIn('__system__', rep['__PARTS__'])
        self.assertIn('含 3 条系统提示', rep['__STATUS__'])
        # 其他解析不了的行仍然报错，不放宽
        broken = {**data, 'messages': messages + ['[2026-09-02 17:00] 没有人名的行'], 'count': len(messages) + 1}
        with self.assertRaisesRegex(ValueError, '无法解析'):
            group_replacements(self.args(data=broken))

    def test_pat_with_sender_stays_a_message(self):
        messages = self.data['messages'] + ['[2026-09-02 20:00] 我: [链接/文件] 我拍了拍"乙"的肩膀']
        data = {**self.data, 'messages': messages, 'count': len(messages)}
        rep, metrics = group_replacements(self.args(data=data))
        self.assertEqual(metrics['people'], 4)
        self.assertEqual(metrics['types']['拍一拍'], 1)
        self.assertIn('我', rep['__PARTS__'])

    def test_rename_maps_display_names_and_keeps_me(self):
        mapping = self.write('rename.json', json.dumps({'乙': '乙的群昵称'}, ensure_ascii=False))
        rep, metrics = group_replacements(self.args(['--rename', mapping]))
        self.assertIn('乙的群昵称', rep['__PARTS__'])
        self.assertNotIn('>乙<', rep['__PARTS__'])
        self.assertEqual(dict(metrics['participants'])['乙的群昵称'], 1)
        self.assertEqual(metrics['people'], 4)
        # 双人：--me 仍然匹配导出里的原名
        couple = {'username': 'synthetic', 'start_time': '2026-09-01', 'end_time': '2026-09-01',
                  'messages': ['[2026-09-01 10:00] 我: 你好', '[2026-09-01 10:01] 对方: 在']}
        inp = self.root / 'couple.json'
        inp.write_text(json.dumps(couple, ensure_ascii=False), encoding='utf-8')
        rename = self.write('rename2.json', json.dumps({'我': '小满', '对方': '阿树'}, ensure_ascii=False))
        args = parse_args([str(inp), '合成', str(self.root / 'c.html'), '--me', '我', '--rename', rename])
        crep, cmetrics = replacements(args)
        self.assertEqual(cmetrics['mine'], 1)
        self.assertEqual(cmetrics['other'], 1)
        self.assertIn('阿树', crep['__YOU__'])
        self.assertNotIn('"对方"', crep['__YOU__'])
        for bad in ['[]', '{"甲": 1}', '{"甲": ""}', '{"甲": "__system__"}']:
            path = self.write('bad.json', bad)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                group_replacements(self.args(['--rename', path]))

    def test_member_count_participation_and_validation(self):
        rep, metrics = group_replacements(self.args(['--member-count', '20']))
        self.assertEqual(metrics['member_count'], 20)
        self.assertEqual(metrics['participation'], 0.2)
        self.assertIn('4 / 20（20.0%）', rep['__RATE__'])
        page, _ = render(self.args(['--member-count', '20']))
        self.assertIn('参与率', page)
        for bad in ['0', '-3', 'abc', '2.5', '']:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                group_replacements(self.args(['--member-count', bad]))
        # 没给就只显示发言人数，不显示参与率
        rep, metrics = group_replacements(self.args())
        self.assertEqual(rep['__RATE__'], '')
        self.assertIsNone(metrics['member_count'])
        page, _ = render(self.args())
        self.assertNotIn('参与率（发言人 / 群成员）', page)
        # 双人报告不吃这个参数
        couple = {'username': 'synthetic', 'start_time': '2026-09-01', 'end_time': '2026-09-01',
                  'messages': ['[2026-09-01 10:00] 我: 你好', '[2026-09-01 10:01] 对方: 在']}
        inp = self.root / 'couple.json'
        inp.write_text(json.dumps(couple, ensure_ascii=False), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '群聊'):
            replacements(parse_args([str(inp), '合成', str(self.root / 'c.html'), '--me', '我', '--member-count', '20']))

    def test_concentration_is_top5_share_of_all_messages(self):
        messages = [f'[2026-09-01 10:{i:02d}] 甲: 第 {i} 条' for i in range(10)]
        messages += [f'[2026-09-01 11:{i:02d}] 乙: 第 {i} 条' for i in range(10)]
        messages += [f'[2026-09-01 12:{i:02d}] 丙: 第 {i} 条' for i in range(10)]
        messages += [f'[2026-09-01 13:{i:02d}] 丁: 第 {i} 条' for i in range(10)]
        messages += [f'[2026-09-01 14:{i:02d}] 戊: 第 {i} 条' for i in range(10)]
        messages += [f'[2026-09-01 15:{i:02d}] 己: 第 {i} 条' for i in range(10)]
        data = {**self.data, 'messages': messages, 'count': len(messages), 'end_time': '2026-09-01'}
        rep, metrics = group_replacements(self.args(data=data))
        self.assertEqual(metrics['concentration'], round(50 / 60, 4))
        self.assertEqual(rep['__CONC__'], '83.3%')

    def test_heatmap_span_is_weekly_for_short_periods(self):
        # 9-01（周二）～ 9-03（周四）：只铺所在周，9-01 起的周一到 9-03 所在周的周日
        rep, metrics = group_replacements(self.args())
        self.assertEqual(metrics['heat_mode'], 'weeks')
        self.assertEqual(metrics['heat_span'], ['2026-08-31', '2026-09-06'])
        heat = json.loads(rep['__CTX__'])
        self.assertEqual(len(heat), 7)
        self.assertEqual(rep['__CALMODE__'], 'weeks')
        page, _ = render(self.args())
        self.assertIn('cal-weeks', page)
        self.assertNotIn('cal-year', page)
        # 超过 6 周：仍按自然年
        messages = [f'[2026-01-05 10:00] 甲: 第 {i} 条' for i in range(1)]
        messages += [f'[2026-09-03 10:00] 甲: 第 {i} 条' for i in range(1)]
        data = {**self.data, 'messages': messages, 'count': len(messages), 'start_time': '2026-01-01', 'end_time': '2026-09-03'}
        rep, metrics = group_replacements(self.args(data=data))
        self.assertEqual(metrics['heat_mode'], 'year')
        self.assertEqual(len(json.loads(rep['__CTX__'])), 365)
        self.assertEqual(rep['__CALMODE__'], 'year')

    def test_group_has_no_keyword_block(self):
        kws = self.write('kws.json', json.dumps(['场地'], ensure_ascii=False))
        rep, _ = group_replacements(self.args(['--keywords', kws]))
        self.assertNotIn('__TOPICS__', rep)
        page, _ = render(self.args(['--keywords', kws]))
        self.assertNotIn('选定关键词', page)
        self.assertNotIn('关键词命中', page)
        self.assertEqual(notices('group', self.args(['--keywords', kws]))[-1][:2], '提醒')
        self.assertEqual(notices('couple', self.args()), [])

    def test_rename_notice_only_without_rename(self):
        self.assertEqual(len(notices('group', self.args())), 1)
        self.assertIn('备注', notices('group', self.args())[0])
        mapping = self.write('rename.json', json.dumps({'乙': '乙的群昵称'}, ensure_ascii=False))
        self.assertEqual(notices('group', self.args(['--rename', mapping])), [])

    def test_mark_is_allowed_and_attributes_are_stripped(self):
        notes = self.write('notes.html', '<h3>话题：场地</h3><p>椅子<mark class="x" onclick="evil()">不够</mark>，<u>下划线</u>去掉</p>')
        rep, _ = group_replacements(self.args(['--notes', notes]))
        html = rep['__TOPICNOTES__']
        self.assertIn('<mark>不够</mark>', html)
        self.assertNotIn('onclick', html)
        self.assertNotIn('class="x"', html)
        self.assertNotIn('<u>', html)
        page, _ = render(self.args(['--notes', notes, '--style', 'ink']))
        self.assertIn('mark{background:var(--mark)', page)

    def test_title_tag_split(self):
        self.assertEqual(split_title('行情｜降息预期'), ('行情', '降息预期'))
        self.assertEqual(split_title('行情|降息预期'), ('行情', '降息预期'))
        self.assertEqual(split_title('没有标签的标题'), ('', '没有标签的标题'))
        self.assertEqual(split_title('标签太长了七个字｜标题'), ('', '标签太长了七个字｜标题'))
        self.assertEqual(split_title('｜只有标签'), ('', '｜只有标签'))
        notes = self.write('notes.html', '<h3>行情｜降息预期</h3><p>正文</p>')
        rep, _ = group_replacements(self.args(['--notes', notes]))
        self.assertIn('<h3><span class="tag">行情</span>降息预期</h3>', rep['__TOPICNOTES__'])

    def test_consensus_and_split_routing(self):
        notes = self.write('notes.html',
                           '<h3>共识：椅子靠借</h3><p>不新增采购。</p>'
                           '<h3>分歧｜换不换场地</h3><p>两派意见。</p>'
                           '<h3>本月共识</h3><p>不在开头的共识仍归待办。</p>'
                           '<h3>待办</h3><p>甲去借椅子。</p>')
        rep, _ = group_replacements(self.args(['--notes', notes]))
        self.assertIn('不新增采购', rep['__CONSENSUS__'])
        self.assertIn('<h3>椅子靠借</h3>', rep['__CONSENSUS__'])
        self.assertIn('两派意见', rep['__SPLIT__'])
        self.assertIn('<h3>换不换场地</h3>', rep['__SPLIT__'])
        self.assertIn('不在开头的共识', rep['__TODO__'])
        self.assertNotIn('两派意见', rep['__TOPICNOTES__'])
        # 两栏都没写时给出提示，而不是空白
        empty = self.write('empty.html', '<h3>待办</h3><p>甲去借椅子。</p>')
        rep, _ = group_replacements(self.args(['--notes', empty]))
        self.assertIn('没有以「共识」开头', rep['__CONSENSUS__'])
        self.assertIn('没有以「分歧」开头', rep['__SPLIT__'])

    def test_notes_conventions_lead_and_speakers(self):
        notes = self.write('notes.html',
                           '<h3>话题｜场地</h3><p><strong>椅子不够，先借四把。</strong></p>'
                           '<p>详细论述。</p><p>主要发言人：老周、阿青</p>')
        rep, _ = group_replacements(self.args(['--notes', notes]))
        html = rep['__TOPICNOTES__']
        self.assertIn('<p class="lead"><strong>椅子不够，先借四把。</strong></p>', html)
        self.assertIn('<div class="speakers"><span class="sp-k">主要发言人</span><span class="chip">老周</span><span class="chip">阿青</span></div>', html)
        self.assertNotIn('主要发言人：', html)
        # 只有第一段整段 strong 才算结论行
        notes = self.write('notes2.html', '<h3>话题</h3><p>普通段落 <strong>局部加粗</strong>。</p>')
        rep, _ = group_replacements(self.args(['--notes', notes]))
        self.assertNotIn('class="lead"', rep['__TOPICNOTES__'])

    def test_speaker_names_with_entities_are_not_double_escaped(self):
        notes = self.write('notes-amp.html', '<h3>话题</h3><p>主要发言人：A&B、小&lt;王&gt;</p>')
        rep, _ = group_replacements(self.args(['--notes', notes]))
        html = rep['__TOPICNOTES__']
        self.assertIn('<span class="chip">A&amp;B</span>', html)
        self.assertIn('<span class="chip">小&lt;王&gt;</span>', html)
        self.assertNotIn('&amp;amp;', html)
        self.assertNotIn('&amp;lt;', html)

    def test_daily_chart_and_peak_list(self):
        rep, metrics = group_replacements(self.args())
        daily = json.loads(rep['__DAILY__'])
        self.assertEqual([d[0] for d in daily], ['2026-09-01', '2026-09-02', '2026-09-03'])
        self.assertEqual([d[1] for d in daily], [3, 1, 1])
        self.assertEqual(metrics['top_days'], ['2026-09-01', '2026-09-02', '2026-09-03'])
        self.assertEqual([d[2] for d in daily], [1, 1, 1])  # 活跃天数不足 5 天，全部标为高峰日
        self.assertEqual(rep['__PEAKS__'].count('<li>'), 3)
        self.assertIn('09-01 周二', rep['__PEAKS__'])
        self.assertIn('3 条 · 60.0%', rep['__PEAKS__'])
        page, _ = render(self.args())
        self.assertIn('每日消息量', page)
        self.assertIn('Top5 高峰日', page)
        # 10 天：只有条数最多的 5 天被标出
        messages = [f'[2026-09-{d:02d} 10:00] 甲: 第 {d} 条' for d in range(1, 11)]
        messages += [f'[2026-09-{d:02d} 11:00] 甲: 再来一条' for d in range(1, 4)]
        data = {**self.data, 'messages': messages, 'count': len(messages), 'end_time': '2026-09-10'}
        rep, metrics = group_replacements(self.args(data=data))
        daily = json.loads(rep['__DAILY__'])
        self.assertEqual(sum(d[2] for d in daily), 5)
        self.assertEqual([d[0][-2:] for d in daily if d[2]], ['01', '02', '03', '04', '05'])
        self.assertEqual(rep['__PEAKS__'].count('<li>'), 5)

    def test_group_footer_and_template_version(self):
        page, _ = render(self.args())
        self.assertIn('—— 群聊月报 · 模板 v1.0 ——', page)
        self.assertNotIn('样板模板', page)

    def test_group_context_only_extends_the_heatmap(self):
        ctx = {**self.data, 'username': 'synthetic@chatroom', 'start_time': '2026-06-01', 'end_time': '2026-09-03',
               'messages': ['[2026-06-05 10:00] 甲: 上个月的'], 'count': 1}
        path = self.root / 'ctx.json'
        path.write_text(json.dumps(ctx, ensure_ascii=False), encoding='utf-8')
        rep, metrics = group_replacements(self.args(['--ctx', str(path)]))
        self.assertEqual(metrics['total'], 5)  # 本期口径不变
        self.assertEqual(metrics['heat_mode'], 'year')  # 覆盖超过 6 周
        heat = {d[0]: d[1] for d in json.loads(rep['__CTX__'])}
        self.assertEqual(heat['2026-06-05'], 1)
        self.assertEqual(heat['2026-09-01'], 3)
        # 短上下文：覆盖不超过 6 周，只铺所在周
        ctx['start_time'] = '2026-08-01'
        ctx['messages'] = ['[2026-08-05 10:00] 甲: 上个月的']
        path.write_text(json.dumps(ctx, ensure_ascii=False), encoding='utf-8')
        rep, metrics = group_replacements(self.args(['--ctx', str(path)]))
        self.assertEqual(metrics['heat_mode'], 'weeks')
        heat = {d[0]: d[1] for d in json.loads(rep['__CTX__'])}
        self.assertEqual(heat['2026-08-05'], 1)
        self.assertEqual(heat['2026-09-01'], 3)
        with self.assertRaisesRegex(ValueError, 'username'):
            bad = {**ctx, 'username': 'other@chatroom'}
            path.write_text(json.dumps(bad, ensure_ascii=False), encoding='utf-8')
            group_replacements(self.args(['--ctx', str(path)]))

    def test_cli_reminds_when_group_has_no_rename(self):
        self.args()  # 先把导出写进临时目录
        result = subprocess.run([sys.executable, str(ROOT / 'report_gen.py'), str(self.root / 'group.json'), '合成群',
                                 str(self.root / 'out.html')], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('备注', result.stderr)
        mapping = self.write('rename.json', json.dumps({'乙': '乙的群昵称'}, ensure_ascii=False))
        result = subprocess.run([sys.executable, str(ROOT / 'report_gen.py'), str(self.root / 'group.json'), '合成群',
                                 str(self.root / 'out2.html'), '--rename', mapping], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('备注', result.stderr)

    def test_examples_are_self_contained_and_hide_remarks(self):
        examples = Path(__file__).resolve().parents[1] / 'examples'
        pages = sorted((examples / 'out').glob('*.html'))
        self.assertEqual([p.name for p in pages], sorted([
            'couple-default.html', 'couple-ink.html', 'couple-paper.html',
            'group-default.html', 'group-ink.html', 'group-paper.html',
            'biggroup-default.html', 'biggroup-ink.html', 'biggroup-paper.html']))
        for page in pages:
            text = page.read_text(encoding='utf-8')
            markup = re.sub(r'<script>.*?</script>', '', text, flags=re.S)
            self.assertFalse(re.findall(r'(?:src|href)\s*=\s*["\']', markup), page.name + ' 不应有外链资源')
            self.assertNotIn('<link', markup)
            self.assertNotIn('http://', markup)
            self.assertNotIn('https://', markup)
            self.assertIn('Content-Security-Policy', text)
        for name in ['couple-export.json', 'group-export.json', 'biggroup-export.json', 'couple-notes.html',
                     'group-notes.html', 'biggroup-notes.html', 'biggroup-rename.json']:
            self.assertNotIn('http', (examples / name).read_text(encoding='utf-8'), name)
        big = (examples / 'out' / 'biggroup-default.html').read_text(encoding='utf-8')
        for remark in ['老同学 阿树', '骑行队 小满', '公司同事 北岸', '读书会 青柠', 'wxid_syn7q2m']:
            self.assertNotIn(remark, big)
        self.assertIn('阿树', big)
        self.assertIn('参与率', big)
        self.assertIn('共识与分歧', big)


if __name__ == '__main__':
    unittest.main()
