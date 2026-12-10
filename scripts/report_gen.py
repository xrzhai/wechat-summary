"""聊天报告生成器：单文件离线 HTML，双人 / 群聊自动分派，三套风格。

用法：
  python report_gen.py export.json 标题 out.html [--style default|ink|paper]
可选：--notes notes.html --ctx ctx.json --stats stats.json --keywords keywords.json
      --start/--end/--ctx-start/--ctx-end/--label/--me
"""
import base64
import hashlib
import html
import os
from pathlib import Path
import re
import sys

from report_core import (js, notices, parse_args, redact, replacements,
                         group_replacements, report_kind)

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / 'report_assets'
HEAT = '["#eff1f4","#c9d8f2","#8fb3e8","#2f6fdb"]'

# 三套风格共用同一套 DOM 与排版，只换颜色、字体和少量形状规则。
# css 在模板自带的基线样式之后注入，所以只写差异；每套都自带打印规则。
STYLES = {
    'default': {
        'bg': '#fff',
        'label': '白底淡雅（基线）',
        'heat': ['#eff1f4', '#c9d8f2', '#8fb3e8', '#2f6fdb'],
        'me': '#c07f3e', 'you': '#4a86d4',
        'me_area': 'rgba(192,127,62,.08)', 'you_area': 'rgba(74,134,212,.08)',
        'axis': '#e5e5ea', 'grid': '#f2f2f7', 'ink': '#1f2329',
        'print': ('#eff1f4', '#c9d8f2', '#8fb3e8', '#2f6fdb', '#1f2329', '#e5e5ea', '#f2f2f7',
                  '#c07f3e', '#4a86d4', 'rgba(192,127,62,.08)', 'rgba(74,134,212,.08)'),
        'css': """
@media print{
  :root{--bg:#fff;--ink:#111;--mark:#fff1b8;--mark-ink:#111}
  body{font-size:12px}
  .wrap{max-width:none;padding:0 8mm}
  .card{break-inside:avoid;page-break-inside:avoid;margin-bottom:22px}
  .cal{min-width:0}
  .calendar-scroll{overflow:visible}
  .statsbar,.notes blockquote,ul.peaks li{break-inside:avoid}
  footer{color:#666}
}
""",
    },
    'ink': {
        'bg': '#101318',
        'label': '夜读深色',
        'heat': ['#1b2029', '#23405a', '#2f6f9e', '#5aa9ec'],
        'me': '#e0a06a', 'you': '#5aa9ec',
        'me_area': 'rgba(224,160,106,.14)', 'you_area': 'rgba(90,169,236,.14)',
        'axis': '#2b3444', 'grid': '#20262f', 'ink': '#dfe4ee',
        'print': ('#eff1f4', '#c9d8f2', '#8fb3e8', '#2f6fdb', '#1f2329', '#e5e5ea', '#f2f2f7',
                  '#c07f3e', '#4a86d4', 'rgba(192,127,62,.08)', 'rgba(74,134,212,.08)'),
        'css': """
:root{--bg:#101318;--ink:#e8ebf2;--mut:#8b93a4;--line:#262b36;--blue:#5aa9ec;--blue-m:#7fbcf0;--blue-lt:#1a2433;--me:#e0a06a;--mark:#4d3a22;--mark-ink:#ffdcae}
body{background:var(--bg)}
.statsbar{background:#151a22;border-color:var(--line)}
.card h2,.topline h2{color:var(--ink)}
.notes p,.notes li,.notes h3,.notes h4{color:#c6ccda}
.notes blockquote{background:#1a2433;border-left-color:#5aa9ec;color:#c6ccda}
.notes blockquote b,.notes blockquote strong{color:#7fbcf0}
.notes h3{border-bottom:1px solid var(--line);padding-bottom:6px}
.notes p.lead{background:#1a2433}
.topic .t-ic{background:#1a2433;color:#7fbcf0}
.warn{color:#79808f;border-top-color:#262b36}
footer{color:#5a6273}
.part .p-bar{background:#1c222c}
.part .p-bar i{background:#5aa9ec}
.part .p-num em{color:#8b93a4}
.cal{filter:saturate(.95)}
@media print{
  :root{--bg:#fff;--ink:#111;--mut:#666;--line:#ddd;--blue:#2f6fdb;--blue-lt:#eef3fb;--mark:#fff1b8;--mark-ink:#111}
  body{background:#fff}
  .notes p,.notes li,.notes h3,.notes h4{color:#222}
  .notes blockquote{background:#eef3fb;color:#222}
  .notes p.lead{background:#eef3fb}
  .statsbar{background:#fff}
  .legend .sq:nth-of-type(1){background:#eff1f4!important}
  .legend .sq:nth-of-type(2){background:#c9d8f2!important}
  .legend .sq:nth-of-type(3){background:#8fb3e8!important}
  .legend .sq:nth-of-type(4){background:#2f6fdb!important}
  .wrap{max-width:none;padding:0 8mm}
  .card{break-inside:avoid;page-break-inside:avoid;margin-bottom:22px}
  .cal{min-width:0}
  .calendar-scroll{overflow:visible}
  ul.peaks li{break-inside:avoid}
  footer{color:#666}
}
""",
    },
    'paper': {
        'bg': '#fbf7f0',
        'label': '暖纸杂志',
        'heat': ['#f4eee3', '#e2d0b6', '#c49a6f', '#8c5a33'],
        'me': '#8c5a33', 'you': '#6b7f5e',
        'me_area': 'rgba(140,90,51,.10)', 'you_area': 'rgba(107,127,94,.10)',
        'axis': '#ded3c2', 'grid': '#ece3d5', 'ink': '#2b2620',
        'print': ('#f4eee3', '#e2d0b6', '#c49a6f', '#8c5a33', '#2b2620', '#ded3c2', '#ece3d5',
                  '#8c5a33', '#6b7f5e', 'rgba(140,90,51,.10)', 'rgba(107,127,94,.10)'),
        'css': """
:root{--bg:#fbf7f0;--ink:#2b2620;--mut:#8a7f6f;--line:#e6dccb;--blue:#8c5a33;--blue-m:#6b7f5e;--blue-lt:#f1e8da;--me:#6b7f5e;--mark:#f3e3a2;--mark-ink:#2b2620}
body{background:var(--bg);font-family:Georgia,"Songti SC","Noto Serif SC","Times New Roman",serif}
.statsbar{background:#fdfaf4;border-radius:2px;border-color:#e6dccb}
.statsbar b{font-weight:600}
.card h2,.topline h2{letter-spacing:.02em}
.card h2{border-bottom:1px solid #e6dccb;padding-bottom:8px}
.topline{border-bottom:2px solid #2b2620;padding-bottom:10px}
.sub{font-style:italic}
.topic .t-ic{border-radius:2px;background:#f1e8da;color:#8c5a33}
.topic,.kv{border-bottom:1px dotted #d9cdba}
.notes blockquote{background:#f4ede1;border-left:3px solid #8c5a33;border-radius:0;font-family:Georgia,"Songti SC",serif}
.notes p.lead{background:#f4ede1;border-radius:0}
.notes p,.notes li{line-height:1.9;color:#332e27}
.notes h3{font-family:Georgia,"Songti SC",serif}
.tl li::before{background:#8c5a33;box-shadow:0 0 0 3px #efe4d3}
ul.tl::before{background:#e6dccb}
.part .p-bar{background:#ece3d5}
.part .p-bar i{background:#8c5a33}
footer{color:#a99c88;font-style:italic}
@media print{
  :root{--bg:#fff;--blue:#6b4423;--line:#d8cebd;--mark:#f6e9b0;--mark-ink:#111}
  body{background:#fff}
  .statsbar{background:#fff}
  .wrap{max-width:none;padding:0 10mm}
  .card{break-inside:avoid;page-break-inside:avoid;margin-bottom:22px}
  .cal{min-width:0}
  .calendar-scroll{overflow:visible}
  ul.peaks li{break-inside:avoid}
  footer{color:#666}
}
""",
    },
}


def style_tokens(name):
    spec = STYLES[name]
    tokens = {
        '__STYLE__': '<style>' + spec['css'] + '</style>',
        '__HEATJS__': js(spec['heat']),
        '__MECOLOR__': spec['me'], '__YOUCOLOR__': spec['you'],
        '__MEAREA__': spec['me_area'], '__YOUAREA__': spec['you_area'],
        '__AXISCOLOR__': spec['axis'], '__GRIDCOLOR__': spec['grid'], '__CELLBORDER__': spec['bg'],
        '__INKCOLOR__': spec['ink'],
    }
    for token, color in zip(['__HEATA__', '__HEATB__', '__HEATC__', '__HEATD__'], spec['heat']):
        tokens[token] = color
    heat = spec['print'][:4]
    ink, axis, grid, me, you, me_area, you_area = spec['print'][4:]
    tokens.update({
        '__PRINTHEATJS__': js(list(heat)), '__PRINTINK__': ink, '__PRINTAXIS__': axis,
        '__PRINTGRID__': grid, '__PRINTMECOLOR__': me, '__PRINTYOUCOLOR__': you,
        '__PRINTMEAREA__': me_area, '__PRINTYOUAREA__': you_area,
    })
    return tokens


def template_for(kind):
    name = 'template_group.html' if kind == 'group' else 'template.html'
    page = (ASSETS / name).read_text(encoding='utf-8')
    if '__ECHARTS__' not in page or '<!--CSP-->' not in page:
        raise ValueError('模板缺少必要占位符：' + name)
    return page


def _vendor():
    vendor = (ASSETS / 'echarts-5.5.1.min.js').read_text(encoding='utf-8')
    if 'Apache' not in vendor[:2000] or len(vendor) < 100000 or re.search(r'</script', vendor, re.I):
        raise ValueError('本地图表依赖无效')
    return vendor


def render(args):
    kind = report_kind(args.export)
    if kind == 'group':
        rep, metrics = group_replacements(args)
    else:
        rep, metrics = replacements(args)
    style = getattr(args, 'style', None) or 'default'
    if style not in STYLES:
        raise ValueError('未知风格：' + str(style) + '；可选 ' + ' / '.join(STYLES))
    rep = dict(rep)
    rep['__ECHARTS__'] = _vendor()
    tokens = style_tokens(style)
    for key, value in tokens.items():
        if key in rep:
            raise ValueError('模板占位符与样式令牌冲突：' + key)
    rep.update(tokens)
    page = template_for(kind)
    rendered = re.sub(r'__[A-Z]+__', lambda m: rep[m[0]], page)
    hashes = [base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() for s in re.findall(r'<script>(.*?)</script>', rendered, re.S)]
    csp = "default-src 'none'; script-src " + ' '.join("'sha256-"+h+"'" for h in hashes) + "; style-src 'unsafe-inline'; img-src data:; connect-src 'none'; font-src 'none'; base-uri 'none'; form-action 'none'"
    rendered = rendered.replace('<!--CSP-->', '<meta http-equiv="Content-Security-Policy" content="'+html.escape(csp, quote=True)+'">', 1)
    return rendered, metrics


def guard_output(output, inputs):
    """Keep reports out of source trees, Git worktrees, sync disks and share paths."""
    if output.is_relative_to(ROOT) or output.is_relative_to(ROOT.parent):
        raise ValueError('报告不能写入源码目录或 Git 工作树，请使用本地资料目录')
    if any((p/'.git').exists() for p in output.parents):
        raise ValueError('报告不能写入源码目录或 Git 工作树，请使用本地资料目录')
    sync_roots = [Path(v).resolve() for k, v in os.environ.items() if k.lower().startswith('onedrive') and v]
    if output.drive.upper() == 'G:' or output.drive.startswith('\\\\') or any(output.is_relative_to(p) for p in sync_roots):
        raise ValueError('报告不能写入同步盘或网络共享')
    if output in inputs or output.suffix.lower() != '.html':
        raise ValueError('输出须为独立 HTML 文件，不能覆盖输入')


def main():
    args = parse_args()
    try:
        output = Path(args.output).resolve()
        inputs = [Path(p).resolve() for p in [args.export, args.notes, args.ctx, args.stats, args.keywords, args.rename] if p]
        guard_output(output, inputs)
        for note in notices(report_kind(args.export), args):
            print(note, file=sys.stderr)
        rendered, _ = render(args)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered, encoding='utf-8')
        print('已生成本地离线报告：' + str(output))
    except (ValueError, OSError, KeyError, TypeError) as error:
        print('生成失败：'+redact(str(error)), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
