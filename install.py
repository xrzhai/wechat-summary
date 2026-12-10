#!/usr/bin/env python3
"""wechat-summary 安装入口：只用标准库，macOS / Windows 都能跑。

  python3 install.py            检测已安装的 agent，把 skill 链接/复制进它的 skills 目录
  python3 install.py --copy     强制复制（Windows 无权建符号链接时也会自动改成复制）
  python3 install.py --link     强制符号链接（失败就报错，不偷偷改成复制）
  python3 install.py --dir DIR  额外安装到指定目录（可重复）
  python3 install.py --cli-name wechat-cli   检查上游命令的名字

它只做两件事：把本仓库作为 skill 放进 agent 的 skills 目录；检查上游 wechat-cli 是否可用。
不初始化 wechat-cli，不读取、不复制、不上传任何微信数据。
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
SKILL_NAME = 'wechat-summary'
MARKER = '.wechat-summary-install'
IGNORE = shutil.ignore_patterns('.git', '__pycache__', '*.pyc', 'local-data', 'out', '.venv', 'venv', '.DS_Store')

AGENTS = [
    ('Claude Code', Path('.claude') / 'skills'),
    ('Codex', Path('.codex') / 'skills'),
    ('pi', Path('.pi') / 'agent' / 'skills'),
    ('DeepSeek Harness (DSH)', Path('.dsh') / 'skills'),
]


def is_skill_dir(path: Path) -> bool:
    parent = path.parent
    return parent.is_dir()


def detect_targets() -> list[tuple[str, Path]]:
    found = []
    home = Path.home()
    for name, relative in AGENTS:
        skills = home / relative
        if is_skill_dir(skills):
            found.append((name, skills))
    return found


def is_own_install(target: Path) -> bool:
    if target.is_symlink():
        try:
            return target.resolve() == ROOT
        except OSError:
            return False
    return (target / MARKER).is_file() and (target / 'SKILL.md').is_file()


def remove_target(target: Path) -> None:
    if target.is_symlink() or target.is_file():
        target.unlink()
    elif target.is_dir():
        shutil.rmtree(target)


def link_or_copy(target: Path, mode: str) -> str:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() or target.is_symlink():
        if not is_own_install(target):
            raise RuntimeError(f'目标已存在且不是本 skill 安装的，先手动处理：{target}')
        remove_target(target)
    if mode == 'link':
        os.symlink(ROOT, target, target_is_directory=True)
        return '符号链接'
    shutil.copytree(ROOT, target, ignore=IGNORE)
    (target / MARKER).write_text(str(ROOT) + '\n', encoding='utf-8')
    return '复制'


def install_into(name: str, skills: Path, mode: str) -> str:
    target = skills / SKILL_NAME
    if mode == 'auto':
        try:
            return link_or_copy(target, 'link')
        except (OSError, NotImplementedError):
            return link_or_copy(target, 'copy')
    return link_or_copy(target, mode)


EXPECTED_COMMANDS = ('sessions', 'history', 'export', 'stats')


def probe_cli(cli: str, cli_path: str = None):
    """Return (path or None, set of expected read-only commands, whether --help ran, its return code)."""
    exe = cli_path or shutil.which(cli)
    if not exe or not Path(exe).is_file():
        return None, set(), False, None
    try:
        result = subprocess.run([exe, '--help'], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return exe, set(), False, None
    if result.returncode != 0:
        return exe, set(), False, result.returncode
    text = (result.stdout or '') + (result.stderr or '')
    found = {name for name in EXPECTED_COMMANDS if re.search(r'(?m)^\s+' + name + r'\b', text)}
    return exe, found, True, 0


def main() -> int:
    parser = argparse.ArgumentParser(description='把 wechat-summary 装进本机 agent 的 skills 目录，并检查上游 wechat-cli')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--copy', action='store_const', dest='mode', const='copy', help='强制复制而不是链接')
    group.add_argument('--link', action='store_const', dest='mode', const='link', help='强制符号链接')
    parser.add_argument('--dir', action='append', default=[], metavar='DIR', help='额外安装到指定 skills 目录，可重复')
    parser.add_argument('--no-detect', action='store_true', help='不自动检测 agent，只用 --dir 指定的目录')
    parser.add_argument('--cli-name', default='wechat-cli', help='上游命令名，默认 wechat-cli')
    parser.add_argument('--cli-path', default=None, help='上游 wechat-cli 可执行文件的完整路径（不在 PATH 时用）')
    parser.set_defaults(mode='auto')
    args = parser.parse_args()

    print(f'仓库位置：{ROOT}')
    print('安装 skill（不碰任何微信数据）：')
    targets = [] if args.no_detect else detect_targets()
    if not targets and not args.no_detect:
        print('  没有检测到已安装的 agent。可以手动复制到下面的目录，或用 --dir 指定：')
        for name, relative in AGENTS:
            print(f'    {name:<22} {Path.home() / relative}')
    installed = 0
    for name, skills in targets:
        try:
            how = install_into(name, skills, args.mode)
            installed += 1
            print(f'  ✓ {name}: {skills / SKILL_NAME}（{how}）')
        except (OSError, RuntimeError, NotImplementedError) as error:
            print(f'  ✗ {name}: {error}', file=sys.stderr)
    for extra in args.dir:
        skills = Path(extra).expanduser().resolve()
        try:
            how = install_into('自定义目录', skills, args.mode)
            installed += 1
            print(f'  ✓ 自定义目录: {skills / SKILL_NAME}（{how}）')
        except (OSError, RuntimeError, NotImplementedError) as error:
            print(f'  ✗ 自定义目录 {skills}: {error}', file=sys.stderr)
    if installed == 0:
        print('  没有装成任何位置；上面的报错说明了原因。')

    print('检查上游数据层：')
    exe, found, ran, code = probe_cli(args.cli_name, args.cli_path)
    if exe and len(found) == len(EXPECTED_COMMANDS):
        print(f'  ✓ 已找到 {args.cli_name}（{exe}），读库命令齐全。')
        print(f'    首次使用先初始化："{exe}" init')
    elif exe and not ran:
        detail = f'--help 返回码 {code}' if code is not None else '--help 无法执行'
        print(f'  ! 找到的 {args.cli_name}（{exe}）跑不起来：{detail}，没有正常输出。')
        print('    多半是安装损坏，不是装错了包。常见原因：虚拟环境是 editable 安装，指向的源码目录搬过家；')
        print('    进它的源码目录重新 `pip install -e .` 即可。修好（或改用官方 npm 包）后重跑本脚本。')
    elif exe:
        print(f'  ! 找到的 {args.cli_name}（{exe}）缺少读库命令：'
              f'{"、".join(sorted(set(EXPECTED_COMMANDS) - found)) or "全部"}')
        print('    PyPI 上的 wechat-cli 目前是另一个同名项目（ISC 许可，方向是本地 API / 原生客户端），')
        print('    它没有 sessions / history / export / stats，本 skill 的数据层用不了它。')
        print('    请改用官方 npm 包（Apache-2.0，即本 skill 依据的 0.2.4）：')
        print('      npm install -g @canghe_ai/wechat-cli')
    else:
        print(f'  ✗ 没有找到可用的 {args.cli_name}。自行安装，不会自动装到全局：')
        print('      npm install -g @canghe_ai/wechat-cli   # 官方 0.2.4，macOS arm64 有预编译')
        print(f'      pip install {args.cli_name}                  # 需要先核对：PyPI 同名包可能不是这个项目')
        print(f'    装好后核对命令列表，再跑一次初始化：{args.cli_name} --help && {args.cli_name} init')

    print('下一步：让自己的 agent 说「帮我读一下微信聊天记录」，它会按 SKILL.md 的流程先问你选哪个会话。')
    return 0 if installed else 1


if __name__ == '__main__':
    sys.exit(main())
