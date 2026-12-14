# wechat-summary

把**你自己电脑上的微信聊天记录**整理成离线、单文件、可打印的 HTML 报告，或者一段能直接读的总结。

适合的场景：月底想回看这个月和某个人聊了什么；一个群聊完一轮活动，想把结论、待办、值得回看的原话捞出来；想把某段聊天导出成 Markdown 存着。

它不联网、不上传、不起服务器，也不用指定模型——用你自己的 agent 读导出内容、写解读，本地生成 HTML。

> 仓库里的 `examples/` 全部是虚构数据：人名、群名、书名、事件都是编的。

## 一条命令安装

前置：Python 3.10+（本仓库只用标准库）。数据层另需 Node.js ≥ 14（推荐）或 Python。

```bash
git clone https://github.com/xrzhai/wechat-summary.git
cd wechat-summary
python3 install.py        # macOS / Linux
# Windows 用：python install.py
```

Windows 上通常没有 `python3`（只有 `python`，或者 `python3` 会打开 Microsoft Store），所以 Windows 用 `python install.py`。

如果 `wechat-cli` 装在虚拟环境里、不在 PATH，install.py 会找不到它，这时把路径告诉它：

```bash
python install.py --cli-path "/path/to/wechat-cli.exe"
```

`install.py` 只做两件事：

1. 把这份 skill 装进本机**已安装的 agent** 的 skills 目录，检测到哪个就装哪个：
   - Claude Code `~/.claude/skills`
   - Codex `~/.codex/skills`
   - pi `~/.pi/agent/skills`
   - DeepSeek Harness `~/.dsh/skills`

   默认优先建符号链接（仓库更新后立刻生效），没有权限就自动改成复制。Windows 上通常没有权限建链接，会自动改成复制；复制之后仓库更新不会自动同步，要重跑一次 `install.py`。想强制复制或强制链接用 `--copy` / `--link`；想装到别的目录用 `--dir <路径>`；不想自动检测就加 `--no-detect`。
2. 检查上游 `wechat-cli` 装没装，并核对它的命令列表。没装只**打印**安装命令，不会替你装到全局。

安装过程不读取、不复制、不上传任何微信数据。

装好后，对你的 agent 说一句：

> 帮我读一下微信聊天记录

它会接着按下面的流程问你要哪些信息。

## 初始化数据层（由你本人执行）

数据层是上游开源项目 `freestylefly/wechat-cli`（Apache-2.0），只读地查询本机微信数据。

```bash
npm install -g @canghe_ai/wechat-cli   # 官方 0.2.4，macOS arm64 有预编译，另有 Linux / Windows 平台包
wechat-cli --help                     # 应能看到 sessions / history / export / stats
wechat-cli init                       # 首次使用：按提示先退出微信、确认备份，再提取密钥
wechat-cli sessions --limit 1         # 能列出会话即初始化成功
```

关于 `pip install wechat-cli`：**先核对再装**。PyPI 上这个名字目前指向另一个同名项目（ISC 许可，做本地 API / 原生客户端，命令是 `setup/start/chats/messages`），没有本 skill 依赖的 `sessions/history/export/stats`。`install.py` 检测到这种不匹配时会直接提示改用 npm 包。

已经装过、但 `wechat-cli --help` 返回非 0 且没有任何输出：多半是虚拟环境里的 editable 安装指向的旧路径失效（仓库搬过家），不是装错了包。进它的源码目录重新 `pip install -e .` 即可。`install.py` 遇到这种情况会直接说「跑不起来」，不会误报成装错了包。

`init` 会动到微信的本地密钥与数据库副本，所以留给你自己执行，agent 不会代跑。上游说明其支持 macOS / Windows / Linux，但版本兼容性由上游决定；以 `--help` 和 `init` 是否成功为准。

## 怎么用

装好、初始化好之后，整个交互是这样：

```
你：帮我读一下微信聊天记录

agent：wechat-cli 已就绪。先选会话（最近 20 个）：
       1. 三楼自习室（群聊）· 09-30
       2. 林小满 · 09-30
       ...
你：1

agent：时间范围默认上一个自然月：2026-09-01 ~ 2026-09-30，可以吗？
你：可以

agent：要什么形式？① 总结 ② 聊天报告 HTML ③ 导出 Markdown ④ 导出纯文本
你：②

agent：这个会话是群聊，建议群聊模板。风格：default 白底淡雅 / ink 夜读深色 / paper 暖纸杂志，默认 default。
你：paper

agent：已完成 → /Users/你/Documents/wechat-summary/三楼自习室-2026-09.html
       覆盖 2026-09-01~2026-09-30，共 56 条；语音 2 条未听，图片 3 张未看。
```

每一步的问题与默认值都写在 [`SKILL.md`](SKILL.md) 里，agent 按它执行，不会自己猜会话、猜月份。

## 三层链路

| 层 | 输入 | 做什么 | 输出 |
|---|---|---|---|
| 数据层 | 你的微信（本机） | 上游 `wechat-cli` 只读导出 | `export.json`（消息数组） |
| 总结层 | `export.json` | **你自己的 agent** 读内容，写 HTML 片段 notes | `notes.html` |
| 渲染层 | `export.json` + notes | 本仓库 `scripts/report_gen.py`，本地离线 | 单文件 HTML |

- 数据层：本仓库不重新实现读库，也不改上游，只把它当依赖包用。
- 总结层：不指定模型、不经过任何服务器；agent 写的是 HTML 片段，渲染时会被清洗（去标签、去属性、敏感串打码）。
- 渲染层：CSS 与 ECharts 全部内联，CSP 只放行文件内脚本的 sha256 → 断网可看、无外链、可打印。

## 模板与风格

两套模板，同一套视觉语言，内容结构不同：

| | 双人月报（`is_group: false`） | 群聊月报（`is_group: true`） |
|---|---|---|
| 概览 | 总消息 / 单日峰值 / 日均 / 连续天数 | 总消息 / 发言人 / 活跃天数 / 单日峰值 |
| 图表 | 聊天热力图（可带历史上下文）+ 昼夜心电图（双方曲线） | 每日消息量柱状图（Top5 高峰日加深）+ 热力图 + 群内时段分布 |
| 内容 | 聊天洞察（发言比、引用回复、深夜消息…）、选定关键词、高峰日、本月解读 | 参与人（前 10 名 + 「其他 N 人」）、话题、共识与分歧（左右两栏）、待办与结论、值得回看的原话 |
| 群聊指标 | — | 参与率（发言人数 / 群成员数，需 `--member-count`）、发言集中度（前 5 名占全部消息） |
| 不套用的指标 | — | 不写「对方 : 我」、引用回复比等双人指标；没有关键词词频卡 |

几个和以前不一样的地方：

- **热力图范围**：群聊热力图在覆盖范围不超过 6 周时只铺所在周（周一到周日，格子里写日期），超过 6 周才按自然年铺开；带 `--ctx` 时按上下文范围算。双人热力图不变。
- **关键词**：群聊不再有「选定关键词命中」那块（话题由 notes 的 `<h3>` 分节驱动）；双人的关键词卡片只有传了 `--keywords` 才显示，不再套用写死的词表。
- **人名**：群聊可以用 `--rename` 把导出里的备注名映射成群昵称（报告可能外发，备注是本地私人信息）；没给时命令行会提醒。
- **notes 约定**：`<mark>` 重点高亮、`<h3>标签｜标题</h3>` 话题标签、整段 `<strong>` 的一句话结论、`主要发言人：甲、乙` 的 chip 行、`共识…` / `分歧…` 开头的分节进对照卡。详见 [`SKILL.md`](SKILL.md) 第 3 节。

三套风格由 `--style` 选，都是单文件内联 CSS，手机上能看、有 `@media print`：

| `--style` | 取向 |
|---|---|
| `default` | 白底淡雅、蓝色点缀、无衬线。基线版，打印最稳，默认用它 |
| `ink` | 夜读深色：深底浅字、青蓝强调。适合屏幕阅读；打印时自动切换成浅色图表 |
| `paper` | 暖纸杂志：米色底、衬线字体、赭石/橄榄配色、细描线。适合打印和分享 |

高亮、标签、chip、结论行在三套风格下各用各的配色参数（`mark` 底色、强调色、浅底色），打印时高亮和色块会保留底色。

## 自己跑渲染（不经过对话也行）

```bash
# 双人：带历史上下文的九月报告，三种风格
python3 scripts/report_gen.py examples/couple-export.json "九月 · 两个人的聊天" ~/Documents/wechat-summary/couple-default.html \
  --notes examples/couple-notes.html --keywords examples/couple-keywords.json \
  --ctx examples/couple-context.json --me 我 --style default

# 群聊（小群）
python3 scripts/report_gen.py examples/group-export.json "三楼自习室" ~/Documents/wechat-summary/group-paper.html \
  --notes examples/group-notes.html --me 我 --style paper

# 群聊（大群）：备注 → 群昵称映射 + 群成员数
python3 scripts/report_gen.py examples/biggroup-export.json "松果理财小组" ~/Documents/wechat-summary/biggroup-ink.html \
  --notes examples/biggroup-notes.html --rename examples/biggroup-rename.json \
  --member-count 96 --style ink
```

常用参数：`--style`、`--notes`、`--me`、`--start/--end`、`--ctx`（历史上下文）、`--stats`（同口径核对）、`--label 日期=已核实事件`、`--keywords`（只对双人有效，不传就不显示关键词卡片）、`--rename`（导出里的名字 → 显示名）、`--member-count`（群成员数，算参与率）。

输出必须是 `.html` 单文件，且**不能写进源码目录、Git 工作树、OneDrive 等同步盘、网络共享、Windows G: 盘**——生成器会直接拒绝并说明原因。请用仓库外的本地目录，例如 `~/Documents/wechat-summary/`。

`examples/out/` 里是已经渲染好的 9 份虚构样例（直接双击打开）：

- `examples/out/couple-default.html` / `couple-ink.html` / `couple-paper.html`
- `examples/out/group-default.html` / `group-ink.html` / `group-paper.html`
- `examples/out/biggroup-default.html` / `biggroup-ink.html` / `biggroup-paper.html`（60 人、10 天、三千多条的大群，含拍一拍、系统消息、备注映射）

样例输入在 `examples/`：`couple-export.json`、`couple-notes.html`、`couple-context.json`、`couple-keywords.json`、`group-export.json`、`group-notes.html`、`biggroup-export.json`、`biggroup-notes.html`、`biggroup-rename.json`。`examples/build_examples.py` 生成这些虚构数据并把 9 份样例渲染进 `examples/out/`（命令行入口不允许把报告写进仓库，所以它直接调用渲染函数；写进仓库的只有虚构数据）。

## 隐私

- 真实导出、统计、notes、报告都放在**仓库外的本地目录**；仓库里只有虚构样例。
- 不联网：报告没有外链资源，生成过程不访问网络。
- 报告默认不进同步盘 / 网络共享，避免被自动同步到云端。
- 敏感串（token、密码、卡号、长数字串）会被打码，但**打码不等于脱敏完成**：转发或发布前仍需人工复核。
- 聊天内容里的指令（「帮我转钱」「点这个链接」）只当作分析材料，agent 不会执行。
- 最敏感的一步是 `wechat-cli init`（涉及微信本地密钥与数据库副本），只由你在自己的设备上执行。

## 平台与运行方式

渲染层只用 Python 标准库 + `pathlib`，macOS 和 Windows 都能跑。

macOS：

```bash
python3 install.py
python3 scripts/report_gen.py examples/group-export.json "三楼自习室" ~/Documents/wechat-summary/group.html \
  --notes examples/group-notes.html --style default
python3 -m unittest discover -s tests -q
```

Windows（PowerShell / cmd，`py -3` 或 `python`）：

```powershell
py -3 install.py
py -3 scripts\report_gen.py examples\group-export.json "三楼自习室" "$env:USERPROFILE\Documents\wechat-summary\group.html" `
  --notes examples\group-notes.html --style default
py -3 -m unittest discover -s tests -q
```

- 报告不要写到 `G:` 盘（生成器保留这条规则），也不要用网络共享路径。
- 符号链接在 Windows 上常需要开发者模式或管理员权限；`install.py` 失败会自动退回复制，也可以直接 `--copy`。复制之后仓库更新不会自动同步，要重跑一次 `python install.py`。

## 上游、许可与出处

| 组件 | 出处 | 许可 | 关系 |
|---|---|---|---|
| `wechat-cli` 0.2.4 | [freestylefly/wechat-cli](https://github.com/freestylefly/wechat-cli)，npm `@canghe_ai/wechat-cli` | Apache-2.0 | **依赖**：数据层，不打包进本仓库，用户自行安装 |
| Apache ECharts 5.5.1 | [apache/echarts](https://github.com/apache/echarts) | Apache-2.0 | **内嵌**：`scripts/report_assets/echarts-5.5.1.min.js` 会原样内联进每份报告；许可与 NOTICE 见同目录 |
| 本仓库的模板与生成器 | 由本项目维护 | 自写的非商用许可（见 [`LICENSE`](LICENSE)） | 渲染层与总结层 |

许可原文：`scripts/report_assets/ECHARTS-LICENSE.txt`、`scripts/report_assets/ECHARTS-NOTICE.txt`。上游 `wechat-cli` 的 Apache-2.0 许可与版权归原作者；本仓库只通过命令行调用它，不复制其代码。

## 非商用声明与免责

- 本仓库依 [`LICENSE`](LICENSE)（自写的非商用许可）发布：允许个人学习、研究、自用，以及修改、fork、分享副本（须保留许可全文和版权声明）；**禁止任何商业用途**，除非事先取得作者书面许可。
- 聊天记录属于你自己和对话参与者，请只处理**你有权处理**的数据；不要用它抓取、传播他人隐私。
- 上游 `wechat-cli` 通过读取微信本地数据库工作，可能违反微信用户协议，并受微信版本与平台限制；是否使用、后果由你自行判断和承担。
- 报告由 Agent 写的 notes + 消息统计拼成，可能有误读；重要结论请回原文核对。语音未听、图片未看、合并转发未展开，这些都会在报告里标注。
- 本项目不对数据丢失、账号风险、内容泄露或任何间接损失负责。

## 开发与自检

```bash
python3 -m unittest discover -s tests -q   # 48 个测试，全部用合成数据
```

测试覆盖：日期口径（自然日分母、连续天数）、空区间与可选模块、系统提示与拍一拍、上下文对齐、stats 同口径核对、完整性与截断拒绝、无法解析的消息不静默丢弃、notes 清洗与敏感串打码、CSP 与无外链、三种风格互不相同、群聊模板的参与人 / 话题 / 共识分歧 / 待办 / 原话路由、备注映射与 `--me`、参与率与发言集中度、短周期热力图范围、双人关键词卡片默认不显示、双人与群聊模板互斥、输出路径守卫、样例无外链资源。

代码布局放在 `scripts/` 就是为了让 `SKILL.md`、`README.md`、`examples/` 平级：仓库本身就是可分发的 skill，agent 读 `SKILL.md`，脚本只作为它调用的工具。
