"""Command-line entry point for Jarvis Media Manager."""

import argparse
from collections import Counter
from pathlib import Path
import sys

from .library import duplicates, organize, scan
from .metadata import read_mapping


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m jarvis_media", description="Jarvis Media Manager · 离线媒体库整理")
    commands = parser.add_subparsers(dest="command", required=True)
    for command, help_text in [("scan", "列出视频"), ("duplicates", "查找重复副本"), ("organize", "预览或执行整理")]:
        sub = commands.add_parser(command, help=help_text)
        sub.add_argument("source", type=Path, help="输入目录")
    sub = commands.choices["organize"]
    sub.add_argument("output", type=Path, help="独立的输出目录")
    sub.add_argument("--apply", action="store_true", help="执行写入，默认仅预览")
    sub.add_argument("--copy", action="store_true", help="始终创建独立副本")
    sub.add_argument("--translations", type=Path, help="本地片名翻译表（JSON）")
    args = parser.parse_args()
    try:
        if args.command == "scan":
            count = 0
            for count, path in enumerate(scan(args.source), 1):
                print(path)
            print(f"视频数 {count}")
        elif args.command == "duplicates":
            count = 0
            for count, group in enumerate(duplicates(args.source), 1):
                print(f"重复组 {count}")
                for path in group:
                    print(f"  {path}")
            print(f"共 {count} 组，未删除文件")
        else:
            titles = read_mapping(args.translations) if args.translations else {}
            if not all(isinstance(v, str) and v.strip() for v in titles.values()):
                raise ValueError("翻译表的译名必须为非空字符串")
            print("执行整理" if args.apply else "预览 · 未写入文件，添加 --apply 才会执行")
            counts = Counter()
            for result in organize(args.source, args.output, apply=args.apply, copy=args.copy, translations=titles):
                counts[result.action] += 1
                target = f" -> {result.target}" if result.target else ""
                print(f"[{result.action}] {result.source}{target}  {result.detail}")
            print("  ".join(f"{k} {v}" for k, v in counts.items()) or "未发现视频")
            if counts["conflict"] or counts["error"]:
                return 1
    except (OSError, ValueError, RecursionError) as exc:
        print(f"无法完成操作 · {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
