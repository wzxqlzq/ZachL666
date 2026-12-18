"""Offline-first data governance and paired replay commands."""

import argparse
from datetime import date
from pathlib import Path


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="vnpy-research govern")
    actions = parser.add_subparsers(dest="action", required=True)
    repair = actions.add_parser("build", help="构建独立的只读行情库")
    repair.add_argument("--data-dir", type=Path, default=Path("research_data"))
    repair.add_argument("--references", type=Path, required=True)
    repair.add_argument(
        "--download", action="store_true", help="联网下载缺失的参考文件"
    )
    repair.add_argument("--output", type=Path, required=True)
    cn = actions.add_parser("cn-actions", help="从 v1 重建 A 股原价与动态复权事件库")
    cn.add_argument("--data-dir", required=True, type=Path, help="v1 治理库")
    cn.add_argument("--pit", required=True, type=Path)
    cn.add_argument("--references", required=True, type=Path, help="v1 未复权参考行情")
    cn.add_argument("--events", required=True, type=Path, help="权益数据快照目录")
    cn.add_argument(
        "--download-through", type=date.fromisoformat, help="显式联网下载至 YYYY-MM-DD"
    )
    cn.add_argument("--output", required=True, type=Path)
    us = actions.add_parser("us-ndx", help="核验并发布 Nasdaq-100 日线研究库")
    us.add_argument("--data-dir", required=True, type=Path)
    us.add_argument("--index-reference", required=True, type=Path)
    us.add_argument(
        "--download-index", action="store_true", help="联网下载缺失的 NDX 参考行情"
    )
    us.add_argument("--output", required=True, type=Path)
    pit = actions.add_parser("pit", help="离线构建沪深300及纳指100历史成分和退市日线")
    for name in (
        "data-dir",
        "sources",
        "events",
        "supplement",
        "index-reference",
        "output",
    ):
        pit.add_argument("--" + name, required=True, type=Path)
    diff = actions.add_parser("compare", help="配对比较原始报告和修复后报告")
    diff.add_argument(
        "--pair",
        type=Path,
        nargs=2,
        action="append",
        required=True,
        metavar=("BEFORE", "AFTER"),
    )
    diff.add_argument(
        "--control",
        type=Path,
        action="append",
        help="可选：使用新规则回放原始缓存的报告目录，与 --pair 顺序一致",
    )
    diff.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.action == "build":
            from .build import build

            if args.download:
                from .sources import download

                download(args.data_dir, args.references)
            build(args.data_dir, args.references, args.output)
        elif args.action == "pit":
            from .pit import build_pit

            build_pit(
                args.data_dir,
                args.sources,
                args.events,
                args.supplement,
                args.index_reference,
                args.output,
            )
        elif args.action == "us-ndx":
            from .us import build_us, fetch_index

            if args.download_index and not args.index_reference.exists():
                fetch_index(args.index_reference)
            build_us(args.data_dir, args.index_reference, args.output)
        elif args.action == "cn-actions":
            from .cn import build_cn

            if args.download_through:
                from .entitlements import download as fetch_events

                symbols = sorted(
                    p.parent.name
                    for p in args.data_dir.glob("CN/*/1d")
                    if p.parent.name != "CSI300"
                )
                fetch_events(args.events, args.download_through, symbols)
            build_cn(args.data_dir, args.pit, args.references, args.events, args.output)
        else:
            from .comparison import compare

            compare(args.pair, args.output, args.control)
    except (OSError, ValueError, KeyError) as err:
        parser.error(str(err))
    print(args.output.resolve())
    return 0
