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

DEFAULT_KEYWORDS = ['旅行', '签证', '工作', '面试', '论文', '研究', '宠物', 'memory']
WEEK = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']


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
    allowed = {'p', 'h3', 'h4', 'b', 'strong', 'em', 'i', 'ul', 'ol', 'li', 'br', 'blockquote', 'span'}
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
    for label in ['图片', '语音', '视频', '文件', '小程序', '系统', '链接/文件', '链接', '动画表情', '表情', '合并转发', '通话', '位置', '名片', '撤回']:
        if content.startswith('[' + label + ']'):
            return '拍一拍' if label in {'链接/文件', '系统'} and '拍了拍' in content else label
    return '表情' if re.fullmatch(r'\[[^\]]{1,6}\]', content) else '文本'


def own_text(content):
    return re.split(r'\n\s*↳\s*回复', content, maxsplit=1)[0].strip()


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def load_export(path, group=False):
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
    rows, bad = [], 0
    for message in messages:
        if isinstance(message, str):
            message = re.sub(r'^(\[[^\]]+\])\s*(\[系统\].*)$', rf'\1 {SYSTEM}: \2', message, flags=re.S)
        match = re.fullmatch(r'\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})?)\]\s*([^\n]*?):\s*(.*)', message, re.S) if isinstance(message, str) else None
        try:
            if not match:
                raise ValueError()
            stamp = datetime.strptime(match[1], '%Y-%m-%d %H:%M:%S' if len(match[1]) == 19 else '%Y-%m-%d %H:%M')
            rows.append({'dt': stamp, 'day': stamp.date().isoformat(), 'hour': stamp.hour, 'who': match[2], 'c': match[3], 't': mtype(match[3])})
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
    rows, meta = load_export(args.export, group=group)
    lo, hi, explicit = get_range(rows, meta, args.start, args.end)
    selected = [r for r in rows if lo <= r['dt'] <= hi]
    return rows, meta, lo, hi, explicit, selected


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
    kws = read_json(args.keywords) if args.keywords else DEFAULT_KEYWORDS
    if not isinstance(kws, list) or any(not isinstance(k, str) or not k.strip() for k in kws):
        raise ValueError('keywords 必须是非空字符串组成的 JSON 数组')
    texts = [own_text(r['c']).casefold() for r in selected if r['t'] == '文本']
    keywords = sorted([(k, sum(k.casefold() in t for t in texts)) for k in dict.fromkeys(kws)], key=lambda x: -x[1])
    return [(k, v) for k, v in keywords if v][:5]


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
    rows, meta, lo, hi, explicit, selected = _core(args, group=False)
    names = {r['who'] for r in rows if r['who'] not in {args.me, SYSTEM}}
    if len(names) > 1:
        raise ValueError('检测到多个对方名称，请核实身份映射')
    you = redact(next(iter(names), '对方'))
    stats = _verify_stats(args, meta, group=False, lo=lo, hi=hi, selected=selected)
    verified = stats is not None
    _guard_truncation(meta, rows, verified)
    full = days_between(lo.date(), hi.date())
    mine = Counter(r['day'] for r in selected if r['who'] == args.me)
    other = Counter(r['day'] for r in selected if r['who'] not in {args.me, SYSTEM})
    system = Counter(r['day'] for r in selected if r['who'] == SYSTEM)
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
    ctx, cmeta = load_export(args.ctx, group=False) if args.ctx else (selected, {})
    if args.ctx:
        if not meta.get('username') or meta.get('username') != cmeta.get('username'):
            raise ValueError('上下文与本期缺少一致的 username，无法确认同一对象')
        _guard_truncation(cmeta, ctx, False)
        clo, chi, cexplicit = get_range(ctx, cmeta, args.ctx_start or (lo.isoformat() if not ctx and not cmeta.get('start_time') else None), args.ctx_end or (hi.isoformat() if not ctx and not cmeta.get('end_time') else None))
        ctx = [r for r in ctx if clo <= r['dt'] <= chi]
        if names and any(r['who'] not in {args.me, SYSTEM, *names} for r in ctx):
            raise ValueError('上下文发送者与本期不一致')
    else:
        clo, chi, cexplicit = lo, hi, explicit
    cm = Counter(r['day'] for r in ctx if r['who'] == args.me)
    co = Counter(r['day'] for r in ctx if r['who'] not in {args.me, SYSTEM})
    cs = Counter(r['day'] for r in ctx if r['who'] == SYSTEM)
    ctxlist = [[d, cm[d]+co[d]+cs[d], cm[d], co[d], cs[d]] for d in days_between(clo.date(), chi.date())]
    keywords = _keywords(args, selected)
    labels = _labels(args, full)
    timeline = ''.join(f'<li><b>{d[5:]} {WEEK[date.fromisoformat(d).weekday()]}</b> · {total[d]} 条<span>{H(labels.get(d, "高峰日（待回看原文）"))}</span></li>' for d in top) or '<li>本期无消息</li>'
    notes = clean_notes(Path(args.notes).read_text(encoding='utf-8-sig')) if args.notes else '<p>本期解读待写。</p>'
    quote = lambda who: sum('↳ 回复' in r['c'] for r in selected if (r['who'] == args.me) == who)
    pats = [r for r in selected if r['t'] == '拍一拍']
    voices = Counter(r['day'] for r in selected if r['t'] == '语音')
    optional = ''
    if pats:
        pm = sum(r['who'] == args.me for r in pats)
        optional += f'<div class="kv"><span>拍一拍（我 : 对方）</span><b>{pm} : {len(pats)-pm}</b></div>'
    if voices:
        vd = min(voices, key=lambda d: (-voices[d], d))
        optional += f'<div class="kv"><span>语音最多的一天</span><b>{vd[5:]} · {voices[vd]} 条</b></div>'
    status = _status_prefix(verified) + _status_tail(lo, hi, full, explicit, sum(system.values()), '不归入双方发言')
    ns = sum(system.values())
    metrics = dict(total=n, mine=nm, other=n-nm-ns, system=ns, average=round(n/len(full), 2), days=len(full), current_streak=run, longest_streak=longest, types=dict(types), top_days=top, keywords=[(redact(k), v) for k, v in keywords])
    rep = {
        '__TITLE__': H(args.title), '__RANGE__': f'{lo:%Y-%m-%d} ~ {hi:%Y-%m-%d}', '__STATUS__': H(status),
        '__N__': str(n), '__PEAK__': str(total[peak]), '__PEAKDAY__': peak[5:] if n else '无',
        '__AVG__': f'{n/len(full):.2f}'.rstrip('0').rstrip('.'), '__STREAKCUR__': str(run), '__STREAKMAX__': str(longest),
        '__CTXCAP__': H(f'{"历史上下文" if args.ctx else "本期"} {clo:%Y-%m-%d}～{chi:%Y-%m-%d} · {len(ctx)} 条' + ('' if cexplicit else ' · 边界按可见消息推定')),
        '__RATIO__': f'{n-nm-ns} : {nm}', '__QUOTE__': f'{quote(True)} : {quote(False)}', '__OPTIONAL__': optional,
        '__DOMIN__': f'{sum(other[d]>mine[d] for d in active)} : {sum(mine[d]>other[d] for d in active)} : {sum(mine[d]==other[d] for d in active)}',
        '__NIGHT__': str(sum(r['hour'] >= 23 or r['hour'] < 7 for r in selected)) + ' 条',
        '__TOPICS__': ''.join(f'<div class="topic"><span><span class="t-ic">{i+1}</span>{H(k)}</span><span>{v} 条</span></div>' for i, (k, v) in enumerate(keywords)) or '<p class="sub">本期无选定关键词命中</p>',
        '__TL__': timeline, '__NOTES__': notes,
        '__HME__': js([sum(r['hour'] == h and r['who'] == args.me for r in selected) for h in range(24)]),
        '__HYOU__': js([sum(r['hour'] == h and r['who'] not in {args.me, SYSTEM} for r in selected) for h in range(24)]),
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


def bucket_notes(sections):
    """Route h3 sections into quote / todo / topic / misc buckets."""
    buckets = {'quote': [], 'todo': [], 'topic': [], 'misc': []}
    for title, head, body in sections:
        if not body:
            continue
        target = 'misc'
        for name, keys in NOTE_BUCKETS:
            if any(k in title for k in keys):
                target = name
                break
        # 原话卡的标题已经由模板给出，再带一遍 h3 会重复。
        buckets[target].append(body if target == 'quote' else head + body)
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


def _parts_html(people, total):
    ordered = sorted(people.items(), key=lambda kv: (-kv[1], kv[0]))
    if not ordered:
        return '<p class="sub">本期没有发言人。</p>'
    top = ordered[0][1] or 1
    rows = []
    for name, count in ordered[:8]:
        share = count / total * 100 if total else 0
        width = max(round(count / top * 100), 2)
        rows.append(f'<div class="part"><span class="p-name">{H(name)}</span><span class="p-bar"><i style="width:{width}%"></i></span><span class="p-num">{count}<em>{share:.0f}%</em></span></div>')
    if len(ordered) > 8:
        rest = sum(c for _, c in ordered[8:])
        share = rest / total * 100 if total else 0
        width = max(round(rest / top * 100), 2)
        rows.append(f'<div class="part"><span class="p-name">其他 {len(ordered)-8} 人</span><span class="p-bar"><i style="width:{width}%"></i></span><span class="p-num">{rest}<em>{share:.0f}%</em></span></div>')
    return ''.join(rows)


def group_replacements(args):
    """群聊报告：概览、参与人、话题、待办与结论、值得回看的原话。"""
    rows, meta, lo, hi, explicit, selected = _core(args, group=True)
    stats = _verify_stats(args, meta, group=True, lo=lo, hi=hi, selected=selected)
    verified = stats is not None
    _guard_truncation(meta, rows, verified)
    full = days_between(lo.date(), hi.date())
    people = Counter((r['who'] or '（未标注）') for r in selected if r['who'] != SYSTEM)
    system = Counter(r['day'] for r in selected if r['who'] == SYSTEM)
    perday = Counter(r['day'] for r in selected)
    total = {d: perday[d] for d in full}
    voices = {}
    for r in selected:
        if r['who'] != SYSTEM:
            voices.setdefault(r['day'], set()).add(r['who'] or '（未标注）')
    # 群聊热力图按自然年铺开，只有报告期落色，避免一个月的区间被拉成横条。
    span = days_between(date(lo.year, 1, 1), date(hi.year, 12, 31))
    heat = [[d, total.get(d, 0), len(voices.get(d, ()))] for d in span]
    n = len(selected)
    active_days = [d for d in full if total[d]]
    peak = max(full, key=lambda d: total[d])
    types = Counter(r['t'] for r in selected)
    display_types = stats.get('type_breakdown', types) if verified else types
    keywords = _keywords(args, selected)
    notes_raw = clean_notes(Path(args.notes).read_text(encoding='utf-8-sig')) if args.notes else ''
    buckets = bucket_notes(split_notes(notes_raw)) if notes_raw else {'quote': '', 'todo': '', 'topic': '', 'misc': ''}
    placeholder = '<p class="sub">未提供这一节，可在 notes 里用 <b>&lt;h3&gt;</b> 分节补上。</p>'
    quote_html = buckets['quote'] or (
        '<p class="sub">notes 未指定原话，下面是按字数自动挑出的候选，未经解读。</p>' + _auto_quotes(selected)
        if _auto_quotes(selected) else placeholder)
    midnight = sum(1 for r in selected if r['hour'] >= 23 or r['hour'] < 7)
    quiet = sum(1 for _, c in people.items() if c <= 2)
    status = _status_prefix(verified) + _status_tail(lo, hi, full, explicit, sum(system.values()), '不参与发言人排行')
    metrics = dict(total=n, people=len(people), active_days=len(active_days), average=round(n/len(full), 2), days=len(full), system=sum(system.values()), peak=total[peak], peak_day=peak if n else None, types=dict(types), keywords=[(redact(k), v) for k, v in keywords], participants=sorted(((redact(k), v) for k, v in people.items()), key=lambda kv: (-kv[1], kv[0])), quiet=quiet)
    rep = {
        '__TITLE__': H(args.title), '__RANGE__': f'{lo:%Y-%m-%d} ~ {hi:%Y-%m-%d}', '__STATUS__': H(status),
        '__N__': str(n), '__PEOPLE__': str(len(people)), '__ACTIVE__': str(len(active_days)),
        '__PEAK__': str(total[peak]), '__PEAKDAY__': peak[5:] if n else '无',
        '__AVG__': f'{n/len(full):.2f}'.rstrip('0').rstrip('.'),
        '__CTXCAP__': H(f'本期 {lo:%Y-%m-%d}～{hi:%Y-%m-%d} · {n} 条 · {len(people)} 位发言人；热力图按 {lo.year} 年铺开，颜色只落在报告期' + ('' if explicit else '；边界按可见消息推定')),
        '__PARTS__': _parts_html(people, n),
        '__TOPICS__': ''.join(f'<div class="topic"><span><span class="t-ic">{i+1}</span>{H(k)}</span><span>{v} 条</span></div>' for i, (k, v) in enumerate(keywords)) or '<p class="sub">本期无选定关键词命中</p>',
        '__TOPICNOTES__': buckets['topic'] + buckets['misc'],
        '__TODO__': buckets['todo'] or placeholder,
        '__QUOTES__': quote_html,
        '__NOTES__': buckets['misc'],
        '__TYPES__': H(' · '.join(f'{k} {v}' for k, v in display_types.items()) or '无消息'),
        '__HOUR__': js([sum(r['hour'] == h for r in selected) for h in range(24)]),
        '__CTX__': js(heat),
        '__MIDNIGHT__': str(midnight) + ' 条',
        '__QUIET__': str(quiet),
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
        match = re.fullmatch(r'(--notes|--ctx|--label|--style)\s+(.+)', arg, re.S)
        normalized.extend([match[1], match[2]] if match else [arg])
    parser = argparse.ArgumentParser(description='聊天报告：双人 / 群聊，本地离线，日期两端包含，Asia/Shanghai')
    for name in ['export', 'title', 'output']:
        parser.add_argument(name)
    for flag in ['notes', 'ctx', 'stats', 'keywords', 'start', 'end', 'ctx-start', 'ctx-end']:
        parser.add_argument('--' + flag)
    parser.add_argument('--me', default='me')
    parser.add_argument('--style', default='default')
    parser.add_argument('--label', action='append', default=[])
    return parser.parse_args(normalized)
