"""Offline report calculations and safe display. Reads exports, never databases.

Two report families share this module:
  * couple (双人)  — the original v3.1 metric set, kept as the baseline.
  * group (群聊)   — participant / topic / todo oriented, no couple-only ratios.
"""
import argparse
from collections import Counter
from datetime import date, datetime, time, timedelta
import html
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys

SYSTEM = '__system__'
SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent

WEEK = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
TYPE_LABELS = ['图片', '语音', '视频', '文件', '小程序', '系统', '链接/文件', '链接', '动画表情', '表情',
               '合并转发', '通话', '位置', '名片', '撤回']
# 短周期群聊报告：覆盖范围不超过 6 周时，热力图只铺覆盖范围内的周。
SHORT_SPAN_DAYS = 42
GROUP_TOP = 10


def redact(value):
    value = str(value)
    value = re.sub(r'(?i)\b(?:sk-[a-z0-9_-]{8,}|eyJ[a-z0-9_-]+\.[a-z0-9_-]+\.[a-z0-9_-]+)\b', '[已打码]', value)
    value = re.sub(r'(?i)((?:token|password|secret|api[_ -]?key|密码|口令|流水号)\s*[:：=]\s*)[^\s<>"\']+', r'\1[已打码]', value)
    value = re.sub(r'(?<!\w)(?=[a-zA-Z0-9_-]{24,}(?!\w))(?=[a-zA-Z0-9_-]*[a-zA-Z])(?=[a-zA-Z0-9_-]*\d)[a-zA-Z0-9_-]+', '[已打码]', value)
    return re.sub(r'(?<!\d)\d(?:[ -]?\d){10,}[Xx]?(?!\d)', '[已打码]', value)


def H(value):
    return html.escape(redact(value), quote=True)


def js(value):
    return json.dumps(value, ensure_ascii=False).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')


class NotesParser(HTMLParser):
    allowed = {'p', 'h3', 'h4', 'b', 'strong', 'em', 'i', 'ul', 'ol', 'li', 'br', 'blockquote', 'span', 'mark'}
    blocked = {'script', 'style', 'iframe', 'object', 'svg', 'math', 'template', 'form'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.stack, self.suppressed, self.textnodes = [], [], [], []

    def handle_starttag(self, tag, attrs):
        if self.suppressed:
            if tag in self.blocked:
                self.suppressed.append(tag)
        elif tag in self.blocked:
            self.suppressed.append(tag)
        elif tag in self.allowed:
            if tag in {'p', 'h3', 'h4', 'li', 'br', 'blockquote'}:
                self.textnodes.append('\n')
            self.parts.append('<' + tag + '>')
            if tag != 'br':
                self.stack.append(tag)

    def handle_endtag(self, tag):
        if self.suppressed:
            if tag == self.suppressed[-1]:
                self.suppressed.pop()
        elif tag in self.stack:
            while self.stack:
                current = self.stack.pop()
                self.parts.append('</' + current + '>')
                if current == tag:
                    break

    def handle_data(self, data):
        if not self.suppressed:
            self.textnodes.append(data)
            self.parts.append(H(data))


def clean_notes(text):
    parser = NotesParser()
    parser.feed(text)
    parser.close()
    # Inline markup must not split a secret into individually harmless fragments.
    plain = ''.join(parser.textnodes)
    if redact(plain) != ''.join(redact(t) for t in parser.textnodes):
        return '<p>' + H(plain).replace('\n', '<br>') + '</p>'
    return ''.join(parser.parts) + ''.join('</' + x + '>' for x in reversed(parser.stack))


def mtype(content):
    for label in TYPE_LABELS:
        if content.startswith('[' + label + ']'):
            return '拍一拍' if label in {'链接/文件', '系统'} and '拍了拍' in content else label
    return '表情' if re.fullmatch(r'\[[^\]]{1,6}\]', content) else '文本'


def own_text(content):
    return re.split(r'\n\s*↳\s*回复', content, maxsplit=1)[0].strip()


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def read_rename(path):
    """--rename 文件：{导出里的名字: 报告里显示的名字}。解析阶段就改发言人，全报告口径一致。"""
    if not path:
        return {}
    mapping = read_json(path)
    if not isinstance(mapping, dict) or not mapping:
        raise ValueError('rename 需为 {导出里的名字: 显示名} 的 JSON 对象')
    for key, value in mapping.items():
        if not isinstance(key, str) or not isinstance(value, str) or not key.strip() or not value.strip():
            raise ValueError('rename 的键和值都必须是非空字符串')
        if key.strip() == SYSTEM or value.strip() == SYSTEM:
            raise ValueError('rename 不能使用保留名')
        if re.search(r'[\x00-\x1f]', key) or re.search(r'[\x00-\x1f]', value):
            raise ValueError('rename 不能包含换行或控制字符')
    return {key.strip(): value.strip() for key, value in mapping.items()}


def _tagged(text):
    """上游把类型标签写在了行首（例如 [链接/文件] 标题），说明这一行没有真正的发送人。"""
    match = re.match(r'\[([^\[\]]{1,8})\](?:\s|$)', text)
    return bool(match) and match[1] in TYPE_LABELS


def _senderless(message):
    """把上游没有发送人的行归一成系统消息：[系统] 提示，以及没有任何发送人的「拍了拍」。

    只救「拍了拍」这一种上游格式；其他解析不了的行仍然按原样报错，不放宽。
    """
    message = re.sub(r'^(\[[^\]]+\])\s*(\[系统\].*)$', rf'\1 {SYSTEM}: \2', message, flags=re.S)
    match = re.fullmatch(r'\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})?)\]\s*([^\n]*?):\s*(.*)', message, re.S)
    if match:
        if '拍了拍' in match[3] and _tagged(match[2]):
            return f'[{match[1]}] {SYSTEM}: {match[2]}: {match[3]}'
        return message
    stamp = re.match(r'\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})?)\]\s*(.*)', message, re.S)
    if stamp and '拍了拍' in stamp[2]:
        return f'[{stamp[1]}] {SYSTEM}: {stamp[2]}'
    return message


def load_export(path, group=False, rename=None):
    data = read_json(path)
    meta = data if isinstance(data, dict) else {}
    messages = data.get('messages') if isinstance(data, dict) else data
    if not isinstance(messages, list):
        raise ValueError('导出必须包含 messages 数组')
    if meta.get('failures'):
        raise ValueError('导出包含查询失败，请先修复再生成报告')
    if bool(meta.get('is_group')) != bool(group):
        if group:
            raise ValueError('这是私聊导出，不能套用群聊模板；请改用双人模板')
        raise ValueError('这是群聊导出，不能生成双人报告；请改用群聊模板')
    if meta.get('offset', 0) != 0:
        raise ValueError('导出从非零 offset 开始，请先合并完整分页')
    if meta.get('count', len(messages)) != len(messages):
        raise ValueError('导出 count 与 messages 数量不一致')
    rename = rename or {}
    rows, bad = [], 0
    for message in messages:
        if isinstance(message, str):
            message = _senderless(message)
        match = re.fullmatch(r'\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})?)\]\s*([^\n]*?):\s*(.*)', message, re.S) if isinstance(message, str) else None
        try:
            if not match:
                raise ValueError()
            stamp = datetime.strptime(match[1], '%Y-%m-%d %H:%M:%S' if len(match[1]) == 19 else '%Y-%m-%d %H:%M')
            sender = match[2]
            rows.append({'dt': stamp, 'day': stamp.date().isoformat(), 'hour': stamp.hour,
                         'src': sender, 'who': rename.get(sender, sender),
                         'c': match[3], 't': mtype(match[3])})
        except ValueError:
            bad += 1
    if bad:
        raise ValueError(f'有 {bad} 条消息无法解析，请修复导出格式；未静默丢弃')
    return sorted(rows, key=lambda r: r['dt']), meta


def boundary(value, end=False):
    if not value:
        return None
    if len(value) == 10:
        return datetime.combine(date.fromisoformat(value), time(23, 59, 59) if end else time())
    result = datetime.fromisoformat(value)
    if result.tzinfo is not None:
        raise ValueError('日期请使用 Asia/Shanghai 本地时间，不附偏移量')
    return result


def days_between(start, end):
    return [(start + timedelta(days=i)).isoformat() for i in range((end-start).days+1)]


def get_range(rows, meta, start=None, end=None):
    lo, hi = boundary(start or meta.get('start_time')), boundary(end or meta.get('end_time'), True)
    explicit = lo is not None and hi is not None
    if lo is None and rows:
        lo = datetime.combine(rows[0]['dt'].date(), time())
    if hi is None and rows:
        hi = datetime.combine(rows[-1]['dt'].date(), time(23, 59, 59))
    if lo is None or hi is None:
        raise ValueError('空导出需提供 --start 和 --end，不能猜测月份')
    if hi < lo or (hi-lo).days > 3660:
        raise ValueError('日期区间无效或超过十年')
    if meta.get('start_time') and lo < boundary(meta['start_time']):
        raise ValueError('开始早于导出覆盖，请补齐数据')
    if meta.get('end_time') and hi > boundary(meta['end_time'], True):
        raise ValueError('结束晚于导出覆盖，请补齐数据')
    return lo, hi, explicit


def _core(args, group=False):
    """Shared load + range + slice, so both report families agree on boundaries."""
    rename = read_rename(getattr(args, 'rename', None))
    rows, meta = load_export(args.export, group=group, rename=rename)
    lo, hi, explicit = get_range(rows, meta, args.start, args.end)
    selected = [r for r in rows if lo <= r['dt'] <= hi]
    return rows, meta, lo, hi, explicit, selected, rename


def _verify_stats(args, meta, group, lo, hi, selected):
    """Same-口径 stats cross-check; returns the stats dict or None."""
    if not args.stats:
        return None
    stats = read_json(args.stats)
    if not isinstance(stats, dict) or stats.get('failures') or bool(stats.get('is_group')) != bool(group):
        raise ValueError('stats 不是有效群聊统计' if group else 'stats 不是有效双人统计')
    if not meta.get('username') or stats.get('username') != meta['username']:
        raise ValueError('stats 与导出对象无法对齐')
    if stats.get('total') != len(selected):
        raise ValueError('stats 总数与本期消息数不一致')
    if boundary(stats.get('start_time')) != lo or boundary(stats.get('end_time'), True) != hi:
        raise ValueError('stats 需附与查询一致的 start_time/end_time 才能核对口径')
    return stats


def _guard_truncation(meta, rows, verified):
    if meta.get('limit') and len(rows) >= meta['limit'] and not verified:
        raise ValueError('返回数达到 limit，可能截断；请补齐分页或提供同口径 stats')


def _keywords(args, selected):
    """双人模板的「选定关键词」卡片：只有传了 --keywords 才算，不传就整张卡片不显示。"""
    if not getattr(args, 'keywords', None):
        return None
    kws = read_json(args.keywords)
    if not isinstance(kws, list) or not kws or any(not isinstance(k, str) or not k.strip() for k in kws):
        raise ValueError('keywords 必须是非空字符串组成的 JSON 数组')
    texts = [own_text(r['c']).casefold() for r in selected if r['t'] == '文本']
    keywords = sorted([(k, sum(k.casefold() in t for t in texts)) for k in dict.fromkeys(kws)], key=lambda x: -x[1])
    return [(k, v) for k, v in keywords if v][:5]


def _member_count(args):
    """--member-count：群成员总数，只用来算参与率；没给就不显示参与率。"""
    raw = getattr(args, 'member_count', None)
    if raw is None:
        return None
    text = str(raw).strip()
    if not re.fullmatch(r'[0-9]{1,7}', text) or int(text) < 1:
        raise ValueError('--member-count 需为正整数（群成员总数）')
    return int(text)


def _labels(args, full):
    labels = {}
    for label in args.label:
        key, sep, value = label.partition('=')
        if not sep or key not in full or not value.strip():
            raise ValueError('label 需为本期日期=已核实事件')
        labels[key] = value
    return labels


def _status_prefix(verified):
    return '总数已与同口径源统计核对' if verified else '导出统计草稿，完整性尚未核对'


def _status_tail(lo, hi, full, explicit, system_count, system_note):
    status = ''
    if not explicit:
        status += '；边界按可见消息推定'
    status += f'；Asia/Shanghai · 截至 {hi:%Y-%m-%d %H:%M:%S}；日均分母 {len(full)} 个自然日'
    if lo.time() != time() or hi.time() != time(23, 59, 59):
        status += '（含未完整日）'
    status += f'；含 {system_count} 条系统提示（{system_note}）'
    return status


def replacements(args):
    """双人报告：v3.1 口径原样保留。"""
    if getattr(args, 'member_count', None):
        raise ValueError('--member-count 只适用于群聊报告（参与率）')
    rows, meta, lo, hi, explicit, selected, rename = _core(args, group=False)
    # 身份与归属一律按导出里的原名（src）判定，--me 也匹配原名；显示名（who）只用于展示。
    names = {r['src'] for r in rows if r['src'] not in {args.me, SYSTEM}}
    if len(names) > 1:
        raise ValueError('检测到多个对方名称，请核实身份映射')
    you = redact(next(iter({r['who'] for r in rows if r['src'] in names}), '对方'))
    stats = _verify_stats(args, meta, group=False, lo=lo, hi=hi, selected=selected)
    verified = stats is not None
    _guard_truncation(meta, rows, verified)
    full = days_between(lo.date(), hi.date())
    mine = Counter(r['day'] for r in selected if r['src'] == args.me)
    other = Counter(r['day'] for r in selected if r['src'] not in {args.me, SYSTEM})
    system = Counter(r['day'] for r in selected if r['src'] == SYSTEM)
    total = {d: mine[d]+other[d]+system[d] for d in full}
    run = longest = 0
    for count in total.values():
        run = run+1 if count else 0
        longest = max(longest, run)
    types = Counter(r['t'] for r in selected)
    display_types = stats.get('type_breakdown', types) if verified else types
    active = [d for d in full if total[d]]
    top = sorted(sorted(active, key=lambda d: (-total[d], d))[:5])
    peak = max(full, key=lambda d: total[d])
    n, nm = len(selected), sum(mine.values())
    ctx, cmeta = load_export(args.ctx, group=False, rename=rename) if args.ctx else (selected, {})
    if args.ctx:
        if not meta.get('username') or meta.get('username') != cmeta.get('username'):
            raise ValueError('上下文与本期缺少一致的 username，无法确认同一对象')
        _guard_truncation(cmeta, ctx, False)
        clo, chi, cexplicit = get_range(ctx, cmeta, args.ctx_start or (lo.isoformat() if not ctx and not cmeta.get('start_time') else None), args.ctx_end or (hi.isoformat() if not ctx and not cmeta.get('end_time') else None))
        ctx = [r for r in ctx if clo <= r['dt'] <= chi]
        if names and any(r['src'] not in {args.me, SYSTEM, *names} for r in ctx):
            raise ValueError('上下文发送者与本期不一致')
    else:
        clo, chi, cexplicit = lo, hi, explicit
    cm = Counter(r['day'] for r in ctx if r['src'] == args.me)
    co = Counter(r['day'] for r in ctx if r['src'] not in {args.me, SYSTEM})
    cs = Counter(r['day'] for r in ctx if r['src'] == SYSTEM)
    ctxlist = [[d, cm[d]+co[d]+cs[d], cm[d], co[d], cs[d]] for d in days_between(clo.date(), chi.date())]
    hits = _keywords(args, selected)
    labels = _labels(args, full)
    timeline = ''.join(f'<li><b>{d[5:]} {WEEK[date.fromisoformat(d).weekday()]}</b> · {total[d]} 条<span>{H(labels.get(d, "高峰日（待回看原文）"))}</span></li>' for d in top) or '<li>本期无消息</li>'
    notes = clean_notes(Path(args.notes).read_text(encoding='utf-8-sig')) if args.notes else '<p>本期解读待写。</p>'
    quote = lambda who: sum('↳ 回复' in r['c'] for r in selected if (r['src'] == args.me) == who)
    # 没有发送人的拍一拍已归入系统提示，不计入「我 : 对方」。
    pats = [r for r in selected if r['t'] == '拍一拍' and r['src'] != SYSTEM]
    voices = Counter(r['day'] for r in selected if r['t'] == '语音')
    optional = ''
    if pats:
        pm = sum(r['src'] == args.me for r in pats)
        optional += f'<div class="kv"><span>拍一拍（我 : 对方）</span><b>{pm} : {len(pats)-pm}</b></div>'
    if voices:
        vd = min(voices, key=lambda d: (-voices[d], d))
        optional += f'<div class="kv"><span>语音最多的一天</span><b>{vd[5:]} · {voices[vd]} 条</b></div>'
    status = _status_prefix(verified) + _status_tail(lo, hi, full, explicit, sum(system.values()), '不归入双方发言')
    ns = sum(system.values())
    keywords = [(redact(k), v) for k, v in (hits or [])]
    # 不传 --keywords 就不显示这张卡片；网格退成单列，不留空白半边。
    keyword_rows = ''.join(f'<div class="topic"><span><span class="t-ic">{i+1}</span>{H(k)}</span><span>{v} 条</span></div>' for i, (k, v) in enumerate(hits or [])) or '<p class="sub">本期无选定关键词命中</p>'
    keyword_card = f'<div><h2>选定关键词</h2>{keyword_rows}</div>' if hits is not None else ''
    metrics = dict(total=n, mine=nm, other=n-nm-ns, system=ns, average=round(n/len(full), 2), days=len(full), current_streak=run, longest_streak=longest, types=dict(types), top_days=top, keywords=keywords)
    rep = {
        '__TITLE__': H(args.title), '__RANGE__': f'{lo:%Y-%m-%d} ~ {hi:%Y-%m-%d}', '__STATUS__': H(status),
        '__N__': str(n), '__PEAK__': str(total[peak]), '__PEAKDAY__': peak[5:] if n else '无',
        '__AVG__': f'{n/len(full):.2f}'.rstrip('0').rstrip('.'), '__STREAKCUR__': str(run), '__STREAKMAX__': str(longest),
        '__CTXCAP__': H(f'{"历史上下文" if args.ctx else "本期"} {clo:%Y-%m-%d}～{chi:%Y-%m-%d} · {len(ctx)} 条' + ('' if cexplicit else ' · 边界按可见消息推定')),
        '__RATIO__': f'{n-nm-ns} : {nm}', '__QUOTE__': f'{quote(True)} : {quote(False)}', '__OPTIONAL__': optional,
        '__DOMIN__': f'{sum(other[d]>mine[d] for d in active)} : {sum(mine[d]>other[d] for d in active)} : {sum(mine[d]==other[d] for d in active)}',
        '__NIGHT__': str(sum(r['hour'] >= 23 or r['hour'] < 7 for r in selected)) + ' 条',
        '__KWCARD__': keyword_card, '__KWGRID__': '' if hits is not None else ' solo',
        '__TL__': timeline, '__NOTES__': notes,
        '__HME__': js([sum(r['hour'] == h and r['src'] == args.me for r in selected) for h in range(24)]),
        '__HYOU__': js([sum(r['hour'] == h and r['src'] not in {args.me, SYSTEM} for r in selected) for h in range(24)]),
        '__CTX__': js(ctxlist), '__YOU__': js(you), '__TYPES__': H(' · '.join(f'{k} {v}' for k, v in display_types.items()) or '无消息'),
    }
    return rep, metrics


# ---- 群聊模板 ----

NOTE_BUCKETS = [
    ('quote', ('原话', '回看', '金句', '摘录', '引用', '原声')),
    ('todo', ('待办', '下一步', '行动', '结论', '决定', '决议', '共识', '跟进')),
    ('topic', ('话题', '讨论', '议题', '主题', '议程')),
]


def split_notes(cleaned):
    """Split cleaned notes by h3 headings. Returns [(title_text, title_html, body_html)]."""
    parts = re.split(r'(<h3>.*?</h3>)', cleaned, flags=re.S)
    sections = []
    if parts and parts[0].strip():
        sections.append(('', '', parts[0].strip()))
    for i in range(1, len(parts), 2):
        head = parts[i]
        body = parts[i+1].strip() if i+1 < len(parts) else ''
        title_html = re.sub(r'</?h3>', '', head)
        title_text = html.unescape(re.sub(r'<[^>]+>', '', title_html)).strip()
        sections.append((title_text, head, body))
    return sections


def split_title(title):
    """『标签｜标题』→ (标签, 标题)；标签超过 6 个字或没有分隔符时，整句当标题。"""
    parts = re.split(r'[｜|]', title, maxsplit=1)
    if len(parts) == 2:
        tag, rest = parts[0].strip(), parts[1].strip()
        if tag and rest and len(tag) <= 6:
            return tag, rest
    return '', title.strip()


def heading_html(title):
    """h3 标题：标签渲染成 chip，后面是标题。标题里的行内标记不再保留（标题本来就短）。"""
    tag, text = split_title(title)
    chip = f'<span class="tag">{H(tag)}</span>' if tag else ''
    return f'<h3>{chip}{H(text)}</h3>'


LEAD = re.compile(r'\A\s*<p>\s*<strong>(.*?)</strong>\s*</p>', re.S)
SPEAKERS_P = re.compile(r'<p>\s*主要发言人\s*[:：]\s*([^<]*?)\s*</p>')
SPEAKERS_LINE = re.compile(r'主要发言人\s*[:：]\s*([^<\n]*)')


def _chips(names, tag='div'):
    items = [n for n in re.split(r'[、,，/／\s]+', names) if n]
    # names 来自清洗后的 notes，& < > 已经是实体；先还原再转义一次，否则会显示成 &amp;
    return (f'<{tag} class="speakers"><span class="sp-k">主要发言人</span>'
            + ''.join(f'<span class="chip">{H(html.unescape(n))}</span>' for n in items) + f'</{tag}>')


def decorate(body):
    """notes 约定：第一段整段 <strong> → 结论行；『主要发言人：』那一行 → 一排 chip。"""
    body = LEAD.sub(lambda m: f'<p class="lead"><strong>{m[1]}</strong></p>', body, count=1)
    body = SPEAKERS_P.sub(lambda m: _chips(m[1]), body)
    return SPEAKERS_LINE.sub(lambda m: _chips(m[1], 'span'), body)


SIDE_KEYS = (('consensus', '共识'), ('split', '分歧'))


def bucket_notes(sections):
    """Route h3 sections into quote / todo / topic / consensus / split / misc buckets."""
    buckets = {k: [] for k in ('quote', 'todo', 'topic', 'consensus', 'split', 'misc')}
    for title, head, body in sections:
        if not body:
            continue
        # 「共识…」「分歧…」开头的分节先进对照卡；标题里的关键词去掉，栏目标题已经给出。
        side = next((name for name, key in SIDE_KEYS if title.startswith(key)), None)
        if side:
            rest = title[len(dict(SIDE_KEYS)[side]):].lstrip(' ：:｜|-—·、')
            buckets[side].append((heading_html(rest) if rest else '') + decorate(body))
            continue
        target = 'misc'
        for name, keys in NOTE_BUCKETS:
            if any(k in title for k in keys):
                target = name
                break
        # 原话卡的标题已经由模板给出，再带一遍 h3 会重复。
        if target == 'quote':
            buckets['quote'].append(body)
        elif not title:
            buckets['misc'].append(decorate(body))
        else:
            buckets[target].append(heading_html(title) + decorate(body))
    return {k: ''.join(v) for k, v in buckets.items()}


def _auto_quotes(selected, limit=5):
    texts = [r for r in selected if r['t'] == '文本' and len(own_text(r['c'])) >= 16]
    best = sorted(texts, key=lambda r: (-len(own_text(r['c'])), r['dt']))[:limit]
    out = []
    for r in best:
        text = own_text(r['c'])
        if len(text) > 160:
            text = text[:160] + '…'
        out.append(f'<blockquote><b>{H(r["who"])} · {r["day"][5:]}</b><br>{H(text)}</blockquote>')
    return ''.join(out)


def _parts_html(people, total, top=GROUP_TOP):
    ordered = sorted(people.items(), key=lambda kv: (-kv[1], kv[0]))
    if not ordered:
        return '<p class="sub">本期没有发言人。</p>'
    best = ordered[0][1] or 1
    rows = []
    for name, count in ordered[:top]:
        share = count / total * 100 if total else 0
        width = max(round(count / best * 100), 2)
        rows.append(f'<div class="part"><span class="p-name">{H(name)}</span><span class="p-bar"><i style="width:{width}%"></i></span><span class="p-num">{count}<em>{share:.0f}%</em></span></div>')
    if len(ordered) > top:
        rest = sum(c for _, c in ordered[top:])
        share = rest / total * 100 if total else 0
        # 合并行可能比第一名还多，长条封顶在 100%，不再溢出。
        width = min(max(round(rest / best * 100), 2), 100)
        rows.append(f'<div class="part"><span class="p-name">其他 {len(ordered)-top} 人</span><span class="p-bar"><i style="width:{width}%"></i></span><span class="p-num">{rest}<em>{share:.0f}%</em></span></div>')
    return ''.join(rows)


def _heat_span(cover_lo, cover_hi):
    """群聊热力图铺到哪：覆盖范围 ≤ 6 周时只铺所在周（周一起、周日止），否则按自然年。"""
    if (cover_hi.date() - cover_lo.date()).days + 1 <= SHORT_SPAN_DAYS:
        start = cover_lo.date() - timedelta(days=cover_lo.date().weekday())
        end = cover_hi.date() + timedelta(days=6 - cover_hi.date().weekday())
        return days_between(start, end), 'weeks'
    return days_between(date(cover_lo.year, 1, 1), date(cover_hi.year, 12, 31)), 'year'


def notices(kind, args):
    """生成前的 stderr 提醒：只提醒，不阻断。"""
    out = []
    if kind != 'group':
        return out
    if not getattr(args, 'rename', None):
        out.append('提醒：未提供 --rename，参与人显示的是导出里的名字（上游备注优先），外发前请确认是否要映射成群昵称。')
    if getattr(args, 'keywords', None):
        out.append('提醒：群聊报告不统计关键词，已忽略 --keywords；话题由 notes 的 <h3> 分节驱动。')
    return out


def group_replacements(args):
    """群聊报告：概览 → 每日消息量 → 热力图 → 参与人 → 话题 → 共识与分歧 → 待办与结论 → 原话。"""
    rows, meta, lo, hi, explicit, selected, rename = _core(args, group=True)
    member_count = _member_count(args)
    stats = _verify_stats(args, meta, group=True, lo=lo, hi=hi, selected=selected)
    verified = stats is not None
    _guard_truncation(meta, rows, verified)
    full = days_between(lo.date(), hi.date())
    people = Counter((r['who'] or '（未标注）') for r in selected if r['src'] != SYSTEM)
    system = Counter(r['day'] for r in selected if r['src'] == SYSTEM)
    perday = Counter(r['day'] for r in selected)
    total = {d: perday[d] for d in full}
    voices = {}
    for r in selected:
        if r['src'] != SYSTEM:
            voices.setdefault(r['day'], set()).add(r['who'] or '（未标注）')
    # 历史上下文（可选）只用于热力图：报告期之外的日子落上下文的消息数。
    ctx_rows, cmeta = [], {}
    if args.ctx:
        ctx_rows, cmeta = load_export(args.ctx, group=True, rename=rename)
        if not meta.get('username') or meta.get('username') != cmeta.get('username'):
            raise ValueError('上下文与本期缺少一致的 username，无法确认同一对象')
        _guard_truncation(cmeta, ctx_rows, False)
        clo, chi, _ = get_range(ctx_rows, cmeta, args.ctx_start or (lo.isoformat() if not ctx_rows and not cmeta.get('start_time') else None), args.ctx_end or (hi.isoformat() if not ctx_rows and not cmeta.get('end_time') else None))
        ctx_rows = [r for r in ctx_rows if clo <= r['dt'] <= chi]
    else:
        clo, chi = lo, hi
    cover_lo, cover_hi = min(lo, clo), max(hi, chi)
    span, mode = _heat_span(cover_lo, cover_hi)
    ctxday = Counter(r['day'] for r in ctx_rows)
    ctxvoices = {}
    for r in ctx_rows:
        if r['src'] != SYSTEM:
            ctxvoices.setdefault(r['day'], set()).add(r['who'] or '（未标注）')
    heat = [[d, total[d], len(voices.get(d, ()))] if d in total
            else [d, ctxday.get(d, 0), len(ctxvoices.get(d, ()))] for d in span]
    n = len(selected)
    active_days = [d for d in full if total[d]]
    top_days = sorted(sorted(active_days, key=lambda d: (-total[d], d))[:5])
    peak = max(full, key=lambda d: total[d])
    types = Counter(r['t'] for r in selected)
    display_types = stats.get('type_breakdown', types) if verified else types
    labels = _labels(args, full)
    daily = [[d, total[d], 1 if d in set(top_days) else 0] for d in full]
    peaks = ''.join(
        f'<li><b>{d[5:]} {WEEK[date.fromisoformat(d).weekday()]}</b>'
        f'<span>{total[d]} 条 · {total[d]/n*100:.1f}%</span>' + (f'<i>{H(labels[d])}</i>' if d in labels else '') + '</li>'
        for d in top_days) or '<li>本期无消息</li>'
    ordered = sorted(people.items(), key=lambda kv: (-kv[1], kv[0]))
    concentration = sum(c for _, c in ordered[:5]) / n if n else 0
    participation = len(people) / member_count if member_count else None
    if member_count and member_count < len(people):
        print(f'提醒：--member-count {member_count} 小于本期发言人数 {len(people)}，参与率会超过 100%，请核实群成员数。', file=sys.stderr)
    notes_raw = clean_notes(Path(args.notes).read_text(encoding='utf-8-sig')) if args.notes else ''
    buckets = bucket_notes(split_notes(notes_raw)) if notes_raw else dict.fromkeys(('quote', 'todo', 'topic', 'consensus', 'split', 'misc'), '')
    placeholder = '<p class="sub">未提供这一节，可在 notes 里用 <b>&lt;h3&gt;</b> 分节补上。</p>'
    auto = _auto_quotes(selected)
    quote_html = buckets['quote'] or (
        '<p class="sub">notes 未指定原话，下面是按字数自动挑出的候选，未经解读。</p>' + auto if auto else placeholder)
    side_placeholder = lambda key: f'<p class="sub">notes 里没有以「{key}」开头的 <b>&lt;h3&gt;</b> 分节。</p>'
    rate_row = (f'<div class="kv"><span>参与率（发言人 / 群成员）</span><b>{len(people)} / {member_count}（{participation*100:.1f}%）</b></div>'
                if member_count else '')
    caption = f'本期 {lo:%Y-%m-%d}～{hi:%Y-%m-%d} · {n} 条 · {len(people)} 位发言人'
    if args.ctx:
        caption += f'；历史上下文 {clo:%Y-%m-%d}～{chi:%Y-%m-%d}'
    caption += f'；热力图只铺 {span[0]}～{span[-1]}（按周）' if mode == 'weeks' else f'；热力图按 {cover_lo.year} 年铺开'
    if not explicit:
        caption += '；边界按可见消息推定'
    status = _status_prefix(verified) + _status_tail(lo, hi, full, explicit, sum(system.values()), '不参与发言人排行')
    metrics = dict(total=n, people=len(people), active_days=len(active_days), average=round(n/len(full), 2), days=len(full),
                   system=sum(system.values()), peak=total[peak], peak_day=peak if n else None, top_days=top_days,
                   types=dict(types), participants=[(redact(k), v) for k, v in ordered],
                   concentration=round(concentration, 4), member_count=member_count,
                   participation=None if participation is None else round(participation, 4),
                   heat_mode=mode, heat_span=[span[0], span[-1]])
    rep = {
        '__TITLE__': H(args.title), '__RANGE__': f'{lo:%Y-%m-%d} ~ {hi:%Y-%m-%d}', '__STATUS__': H(status),
        '__N__': str(n), '__PEOPLE__': str(len(people)), '__ACTIVE__': str(len(active_days)),
        '__PEAK__': str(total[peak]), '__PEAKDAY__': peak[5:] if n else '无',
        '__AVG__': f'{n/len(full):.2f}'.rstrip('0').rstrip('.'),
        '__DAILY__': js(daily), '__PEAKS__': peaks,
        '__CTXCAP__': H(caption),
        '__CALMODE__': mode, '__CALWEEKS__': str((len(span) + 6) // 7),
        '__PARTS__': _parts_html(people, n),
        '__RATE__': rate_row, '__CONC__': f'{concentration*100:.1f}%',
        '__TOPICNOTES__': buckets['topic'] + buckets['misc'] or placeholder,
        '__CONSENSUS__': buckets['consensus'] or side_placeholder('共识'),
        '__SPLIT__': buckets['split'] or side_placeholder('分歧'),
        '__TODO__': buckets['todo'] or placeholder,
        '__QUOTES__': quote_html,
        '__TYPES__': H(' · '.join(f'{k} {v}' for k, v in display_types.items()) or '无消息'),
        '__HOUR__': js([sum(r['hour'] == h for r in selected) for h in range(24)]),
        '__CTX__': js(heat),
    }
    return rep, metrics


def report_kind(export_path):
    """Which template family the export asks for."""
    data = read_json(export_path)
    meta = data if isinstance(data, dict) else {}
    return 'group' if meta.get('is_group') else 'couple'


def parse_args(argv=None):
    normalized = []
    for arg in (sys.argv[1:] if argv is None else argv):
        match = re.fullmatch(r'(--notes|--ctx|--label|--style|--rename|--member-count|--keywords|--stats)\s+(.+)', arg, re.S)
        normalized.extend([match[1], match[2]] if match else [arg])
    parser = argparse.ArgumentParser(description='聊天报告：双人 / 群聊，本地离线，日期两端包含，Asia/Shanghai')
    for name in ['export', 'title', 'output']:
        parser.add_argument(name)
    for flag in ['notes', 'ctx', 'stats', 'keywords', 'rename', 'start', 'end', 'ctx-start', 'ctx-end']:
        parser.add_argument('--' + flag)
    parser.add_argument('--member-count', dest='member_count')
    parser.add_argument('--me', default='me')
    parser.add_argument('--style', default='default')
    parser.add_argument('--label', action='append', default=[])
    return parser.parse_args(normalized)
