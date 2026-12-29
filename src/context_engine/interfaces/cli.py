"""`ctxe` -- the operator-facing interface over the Context Engine."""

from __future__ import annotations

from .. import __version__

import argparse
import json
import sys
import threading
from pathlib import Path

from ..config import Config, default_config, dsh_preset, load_config, openclaw_preset
from ..distill.compress import load_student
from ..distill.dataset import auto_queries, build_records, write_jsonl
from ..distill.evaluate import evaluate_compression
from ..distill.integrity import verify_preservation
from ..errors import ProtectionError
from ..distill.train import train as train_model
from ..engine import ContextEngine
from ..evolution import EvolutionDisabled, EvolutionError
from ..ir import Kind
from ..tokenizer import count_tokens
from . import http as http_api
from . import mcp as mcp_api


def _common() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("-c", "--config", default=argparse.SUPPRESS, help="path to context-engine.toml")
    parser.add_argument("--root", default=argparse.SUPPRESS, help="directory used for config discovery")
    parser.add_argument("--version", action="version", version=f"ctxe {__version__}")
    parser.add_argument("--preset", default=argparse.SUPPRESS, choices=["openclaw", "dsh", "default"])
    parser.add_argument("--home", default=argparse.SUPPRESS, help="workspace root for --preset openclaw; DSH deployment root for --preset dsh")
    parser.add_argument(
        "--cache",
        default=argparse.SUPPRESS,
        help="SQLite cache file for the chunk index (default: none; also [engine] cache_path)",
    )
    parser.add_argument(
        "--state",
        default=argparse.SUPPRESS,
        help="index cache file: load it (refreshing only changed files) and save it after a build",
    )
    return parser


def _config(args: argparse.Namespace) -> Config:
    preset = getattr(args, "preset", None)
    if preset == "openclaw":
        return openclaw_preset(getattr(args, "home", None))
    if preset == "dsh":
        return dsh_preset(getattr(args, "home", None))
    if preset == "default":
        return default_config(getattr(args, "root", "."))
    return load_config(getattr(args, "config", None), root=getattr(args, "root", "."))


def _engine(args: argparse.Namespace) -> ContextEngine:
    cfg = _config(args)
    cache = getattr(args, "cache", None)
    if cache:
        cfg.engine.cache_path = str(cache)
    engine = ContextEngine.from_config(cfg)
    state = getattr(args, "state", None)
    if state:
        loaded = _load_state(engine, state)
        if loaded is not None:
            return loaded
    engine.index()
    if state:
        engine.save(state)
    return engine


def _load_state(engine: ContextEngine, state: str):
    """Restore a saved index and catch up on changed files only.

    The saved file signatures travel with the chunks, so refresh() re-reads the
    handful of sessions that grew instead of rebuilding the whole corpus; that
    is what turns an ~11s cold start into roughly the files that changed.
    """
    path = Path(state).expanduser()
    if not path.exists():
        return None
    try:
        engine.load(path)
    except (OSError, ValueError, KeyError):
        return None
    if not engine.chunks:
        return None
    engine.refresh(force=True)
    return engine


def _print(payload) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def cmd_init(args: argparse.Namespace) -> int:
    out_dir = Path(args.dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / "context-engine.toml"
    if target.exists() and not args.force:
        print(f"refusing to overwrite {target}; pass --force", file=sys.stderr)
        return 2
    cfg = (
        openclaw_preset(getattr(args, "home", None))
        if getattr(args, "preset", None) == "openclaw"
        else dsh_preset(getattr(args, "home", None))
        if getattr(args, "preset", None) == "dsh"
        else default_config(out_dir)
    )
    target.write_text(cfg.to_toml(), encoding="utf-8")
    print(target)
    return 0


def cmd_sources(args: argparse.Namespace) -> int:
    engine = _engine(args)
    specs = engine.sources_report()
    if args.json:
        _print(specs)
        return 0
    for spec in specs:
        paths = spec["path"] if isinstance(spec["path"], list) else [spec["path"]]
        chunks = spec.get("chunks", 0)
        tokens = spec.get("tokens", 0)
        print(
            f"{spec['type']:<8} class={spec['class']:<7} scope={spec['scope']:<10}"
            f" priority={spec['priority']:.2f} chunks={chunks} tokens={tokens}"
        )
        for path in paths:
            if path:
                print(f"         {path}")
    return 0


def cmd_retrievers(args: argparse.Namespace) -> int:
    engine = _engine(args)
    payload = {
        "available": engine.available_retrievers(),
        "configured": engine.config.retrieval.to_dict(),
    }
    _print(payload)
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    _print(_engine(args).stats())
    return 0


def cmd_evolution(args: argparse.Namespace) -> int:
    engine = _engine(args)
    try:
        if args.promote:
            payload = engine.evolution_promote()
        elif args.preview:
            payload = engine.evolution_preview()
        else:
            payload = engine.evolution_snapshot()
    except (EvolutionDisabled, EvolutionError) as exc:
        print(f"evolution: {exc}", file=sys.stderr)
        return 2
    _print(payload)
    return 0


def cmd_style_evolve(args: argparse.Namespace) -> int:
    from ..style_evolution.evolve import Evolver

    ev_cfg = _config(args).style_evolution
    if not ev_cfg.enabled and not args.status and args.rollback is None:
        print("style-evolution 未开启（[style_evolution] enabled = true）", file=sys.stderr)
        return 2
    evolver = Evolver(ev_cfg, log=lambda msg: print(f"context-engine: {msg}", file=sys.stderr, flush=True))
    if args.status:
        payload = evolver.status()
    elif args.rollback is not None:
        payload = evolver.rollback(args.rollback)
    else:
        payload = evolver.run_once(force=args.force or args.once)
    if args.json:
        _print(payload)
        return 0 if payload.get("status") != "error" else 2
    status = payload.get("status")
    print(
        f"style-evolution: {status}"
        + (f" version={payload.get('version')}" if payload.get("version") else "")
        + (f" samples={payload.get('samples')}" if payload.get("samples") else "")
    )
    if payload.get("errors"):
        for err in payload["errors"]:
            print(f"  rejected: {err}", file=sys.stderr)
    if payload.get("error"):
        print(f"  {payload['error']}", file=sys.stderr)
    if payload.get("reason"):
        print(f"  reason: {payload['reason']}")
    if payload.get("profile"):
        sys.stdout.write(payload["profile"])
    return 0 if status != "error" else 2


def _start_style_evolution(cfg: Config) -> None:
    from ..style_evolution.evolve import start_worker

    start_worker(
        cfg.style_evolution,
        log=lambda msg: print(f"context-engine: {msg}", file=sys.stderr, flush=True),
    )


def cmd_index(args: argparse.Namespace) -> int:
    engine = _engine(args)
    stats = engine.stats()
    if args.save:
        path = engine.save(args.save)
        stats["saved_to"] = str(path)
    _print(stats)
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    engine = _engine(args)
    hits = engine.search(
        args.query,
        limit=args.limit,
        kinds=args.kind,
        scope=args.scope,
        strategies=args.strategy,
        classes=args.source_class,
    )
    if args.json:
        _print([h.to_dict() for h in hits])
        return 0
    if not hits:
        print("no matches")
        return 0
    for hit in hits:
        c = hit.chunk
        location = c.provenance.path or c.provenance.source
        print(f"{hit.score:.3f}  [{c.kind.value}] {c.title}  ({location})")
        if args.explain and hit.explain:
            print(f"       {json.dumps(hit.explain, ensure_ascii=False)}")
        first = c.content.strip().splitlines()[0][:120]
        print(f"       {first}")
    return 0


def cmd_pack(args: argparse.Namespace) -> int:
    engine = _engine(args)
    bundle = engine.assemble(
        args.query,
        budget_tokens=args.budget,
        kinds=args.kind,
        scope=args.scope,
        on_protected_overflow="raise" if args.strict else "warn",
        available_tools=args.tool,
        strategies=args.strategy,
        min_score=args.min_score,
        classes=args.source_class,
    )
    if args.json:
        _print(bundle.to_dict())
    elif args.messages:
        _print(bundle.to_messages())
    else:
        sys.stdout.write(bundle.render())
    if args.out:
        Path(args.out).expanduser().write_text(bundle.render(), encoding="utf-8")
    return 0


def cmd_compress(args: argparse.Namespace) -> int:
    engine = _engine(args)
    if args.file:
        text = Path(args.file).expanduser().read_text(encoding="utf-8")
    else:
        if not args.query:
            print("pass --query or --file", file=sys.stderr)
            return 2
        text = engine.assemble(args.query, budget_tokens=args.budget).render()
    try:
        result = engine.compress(
            text,
            max_tokens=args.max_tokens,
            model=args.model,
            query=args.query or "",
            allow_overflow=args.allow_overflow,
        )
    except ProtectionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    compressed = result["text"]
    if args.out:
        Path(args.out).expanduser().write_text(compressed, encoding="utf-8")
    sys.stdout.write(compressed.rstrip() + "\n")
    if result["restorable"]:
        print(
            f"archive_id={result['id']} restorable=true "
            f"({result['source_tokens']} -> {result['compressed_tokens']} tokens); "
            f"compressor={result.get('compressor', '?')} "
            f"fallback_used={result.get('fallback_used')}; "
            f"restore with: ctxe decompress {result['id']}",
            file=sys.stderr,
        )
    else:
        print("archive_dir 未配置：压缩不可还原（upstream 行为）", file=sys.stderr)
    if args.metrics:
        _print(result["metrics"])
    return 0


def cmd_bench(args: argparse.Namespace) -> int:
    from ..bench import run_bench

    report = run_bench(
        seed=args.seed,
        per_persona=args.per_persona,
        budget=args.budget,
        limit=args.limit,
    )
    if args.json:
        _print(report.summary())
    else:
        sys.stdout.write(report.to_markdown())
    if args.out:
        target = Path(args.out).expanduser()
        target.write_text(report.to_markdown(), encoding="utf-8")
        print(f"wrote {target}", file=sys.stderr)
    if args.details:
        _print([r.as_dict() for r in report.results])
    return 0 if report.recall_at.get(5, 0.0) >= args.min_recall else 1


def cmd_cache(args: argparse.Namespace) -> int:
    from ..session_stats import cache_report

    home = args.home or str(Path.home() / ".dsh")
    report = cache_report(home, days=args.days, limit=args.limit)
    if args.json:
        _print(report)
        return 0
    if not report["requests"]:
        print(f"no usage samples under {home}/sessions (last {args.days}d)")
        return 0
    print(
        f"prompt cache (provider-reported): {report['hit_rate'] * 100:.1f}% over "
        f"{report['requests']} requests / {report['sessions']} sessions"
    )
    print(
        f"  cached {report['cache_read_tokens']:,} of {report['billed_prompt_tokens']:,} billed prompt tokens"
        f" | prefix breaks: {report['prefix_breaks']}"
    )
    for row in report["top_sessions"]:
        print(
            f"  {row['session'][:38]:38} {row['requests']:>5} req  "
            f"{row['hit_rate'] * 100:5.1f}%  last {row['last_hit_rate'] * 100:5.1f}%  breaks {row['prefix_breaks']}"
        )
    return 0


def cmd_decompress(args: argparse.Namespace) -> int:
    engine = _engine(args)
    text = engine.decompress(args.archive_id)
    if not text:
        print(f"no archive entry {args.archive_id!r}", file=sys.stderr)
        return 2
    if args.out:
        Path(args.out).expanduser().write_text(text, encoding="utf-8")
        print(f"wrote {len(text)} chars to {args.out}", file=sys.stderr)
        return 0
    sys.stdout.write(text)
    return 0


def cmd_archive(args: argparse.Namespace) -> int:
    engine = _engine(args)
    archive = engine.archive
    if archive is None:
        print("archive_dir 未配置（[engine] archive_dir）", file=sys.stderr)
        return 2
    if args.stats:
        _print(archive.stats())
        return 0
    if not args.query:
        print("pass a query, or --stats", file=sys.stderr)
        return 2
    hits = engine.archive_search(args.query, limit=args.limit)
    if args.json:
        _print(hits)
        return 0
    for hit in hits:
        head = " ".join(hit["text"].split())[:120]
        print(f"{hit['score']:.3f}  {hit['id']}  {hit['source_tokens']}t->{hit['compressed_tokens']}t  {hit['query']}")
        print(f"       {head}")
    return 0


def cmd_distill(args: argparse.Namespace) -> int:
    engine = _engine(args)
    queries: list[str] = list(args.query or [])
    if args.queries_file:
        text = Path(args.queries_file).expanduser().read_text(encoding="utf-8")
        queries.extend(line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#"))
    if not queries:
        queries = auto_queries(engine, limit=args.limit or 32)
    teacher = load_student(args.teacher)
    records = build_records(
        engine,
        queries,
        teacher,
        target_tokens=args.target_tokens,
        budget_tokens=args.budget,
        limit=args.limit,
        require_integrity=args.require_integrity,
        include_exact=args.include_exact,
    )
    n = write_jsonl(records, args.out)
    summary = {
        "dataset": str(Path(args.out).expanduser()),
        "records": n,
        "queries": len(queries),
        "teacher": getattr(teacher, "name", teacher.__class__.__name__),
        "target_tokens": args.target_tokens,
    }
    if n == 0:
        print("warning: no records produced (empty index?)", file=sys.stderr)
    _print(summary)
    return 0


def cmd_eval(args: argparse.Namespace) -> int:
    original = Path(args.original).expanduser().read_text(encoding="utf-8")
    if args.compressed:
        compressed = Path(args.compressed).expanduser().read_text(encoding="utf-8")
    else:
        student = load_student(args.model, allow_overflow=args.allow_overflow)
        try:
            compressed = student.compress(original, args.max_tokens)
        except ProtectionError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    report = evaluate_compression(original, compressed)
    report["integrity"] = verify_preservation(original, compressed)
    _print(report)
    return 0


def cmd_train(args: argparse.Namespace) -> int:
    ns = argparse.Namespace(
        dataset=args.dataset,
        model=args.model,
        out=args.out,
        epochs=args.epochs,
        lr=args.lr,
        max_seq_len=args.max_seq_len,
        lora_r=args.lora_r,
        batch_size=args.batch_size,
        grad_accum=args.grad_accum,
        cpu=args.cpu,
        dry_run=args.dry_run,
    )
    try:
        report = train_model(ns)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    _print(report)
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    engine = _engine(args)
    _start_style_evolution(_config(args))
    if args.watch:
        watch_classes = args.watch_class or engine._auto_refresh_classes()

        def loop() -> None:
            while True:
                report = engine.refresh(force=True, classes=watch_classes)
                if report.get("changed"):
                    print(
                        f"context-engine: refreshed {report['changed']} file(s), "
                        f"{report['chunks']} chunks",
                        flush=True,
                    )
                time.sleep(max(0.2, args.watch_interval))

        import time

        threading.Thread(target=loop, daemon=True).start()
    http_api.serve(
        engine,
        host=args.host,
        port=args.port,
        token=getattr(args, "token", None),
        allow_origin=getattr(args, "allow_origin", None),
        access_log=bool(getattr(args, "access_log", False)),
        max_concurrent=getattr(args, "max_concurrent", None),
        max_body=getattr(args, "max_body", 2_000_000),
    )
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    engine = _engine(args)
    _start_style_evolution(_config(args))
    mcp_api.serve(engine)
    return 0


def cmd_selftest(args: argparse.Namespace) -> int:
    engine = _engine(args)
    bundle = engine.assemble(args.query, budget_tokens=args.budget)
    source = bundle.render()
    compressed = load_student("heuristic", allow_overflow=True).compress(source, args.max_tokens)
    report = {
        "chunks": len(engine.chunks),
        "bundle_chunks": len(bundle.chunks),
        "bundle_tokens": bundle.used_tokens,
        "violations": bundle.violations,
        "compression": evaluate_compression(source, compressed),
        "integrity": verify_preservation(source, compressed),
    }
    _print(report)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ctxe",
        description="Context Engine: one abstraction for memory, skills, sessions and docs.",
        parents=[_common()],
    )
    parser.set_defaults(config=None, root=".", preset=None, home=None)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", parents=[_common()], help="write a context-engine.toml")
    p.add_argument("--dir", default=".")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("sources", parents=[_common()], help="list configured sources")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_sources)

    p = sub.add_parser("index", parents=[_common()], help="build the in-memory index (optionally persist)")
    p.add_argument("--save")
    p.set_defaults(func=cmd_index)

    p = sub.add_parser("stats", parents=[_common()], help="index statistics")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser(
        "evolution",
        parents=[_common()],
        help="opt-in self-evolution: show state, preview, or promote learned weights",
    )
    p.add_argument("--preview", action="store_true", help="compute candidate weights without applying")
    p.add_argument("--promote", action="store_true", help="apply candidate weights and bump the version")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_evolution)

    p = sub.add_parser(
        "style-evolve",
        parents=[_common()],
        help="learn the user's speaking style and sync it to AGENTS.md",
    )
    p.add_argument("--once", action="store_true", help="run one step now (still saves history/state)")
    p.add_argument("--force", action="store_true", help="ignore interval / new-message throttles")
    p.add_argument("--status", action="store_true", help="show the current profile version and history")
    p.add_argument("--rollback", type=int, metavar="VERSION", help="restore a previous profile version")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_style_evolve)

    p = sub.add_parser("retrievers", parents=[_common()], help="list retrieval strategies and fusion config")
    p.set_defaults(func=cmd_retrievers)

    p = sub.add_parser("search", parents=[_common()], help="ranked search across all context kinds")
    p.add_argument("query")
    p.add_argument("-k", "--limit", type=int, default=8)
    p.add_argument("--kind", action="append", choices=[k.value for k in Kind])
    p.add_argument("--scope")
    p.add_argument("--strategy", action="append", help="retrieval strategy override (repeatable)")
    p.add_argument(
        "--class",
        dest="source_class",
        action="append",
        choices=["static", "dynamic"],
        help="restrict to static or dynamic inputs (repeatable)",
    )
    p.add_argument("--explain", action="store_true", help="show per-strategy score contributions")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("pack", parents=[_common()], help="assemble a budgeted context pack")
    p.add_argument("query")
    p.add_argument("--budget", type=int)
    p.add_argument("--kind", action="append", choices=[k.value for k in Kind])
    p.add_argument("--scope")
    p.add_argument("--json", action="store_true")
    p.add_argument("--messages", action="store_true", help="emit OpenAI-style messages")
    p.add_argument("--out")
    p.add_argument("--strict", action="store_true", help="fail if protected content cannot fit")
    p.add_argument("--tool", action="append", help="available tool name (repeatable); filters skills that need others")
    p.add_argument("--strategy", action="append", help="retrieval strategy override (repeatable)")
    p.add_argument("--min-score", type=float, default=0.0, help="drop ranked chunks below this fused score")
    p.add_argument(
        "--class",
        dest="source_class",
        action="append",
        choices=["static", "dynamic"],
        help="restrict to static or dynamic inputs (repeatable)",
    )
    p.set_defaults(func=cmd_pack)

    p = sub.add_parser("bench", parents=[_common()], help="run the offline retrieval benchmark")
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--per-persona", type=int, default=30, help="records per simulated user")
    p.add_argument("--budget", type=int, default=400)
    p.add_argument("--limit", type=int, default=None, help="cap the number of tasks")
    p.add_argument("--min-recall", type=float, default=0.0, help="exit non-zero when recall@5 is below this")
    p.add_argument("--json", action="store_true")
    p.add_argument("--details", action="store_true", help="dump per-task results")
    p.add_argument("--out", help="also write the markdown report here")
    p.set_defaults(func=cmd_bench)

    p = sub.add_parser("cache", parents=[_common()], help="prompt-cache hit rate from DSH session logs")
    p.add_argument("--days", type=float, default=7.0)
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_cache)

    p = sub.add_parser("decompress", parents=[_common()], help="restore a compressed original from the archive")
    p.add_argument("archive_id")
    p.add_argument("--out")
    p.set_defaults(func=cmd_decompress)

    p = sub.add_parser("archive", parents=[_common()], help="inspect or search compressed-context originals")
    p.add_argument("query", nargs="?")
    p.add_argument("--limit", type=int, default=5)
    p.add_argument("--json", action="store_true")
    p.add_argument("--stats", action="store_true")
    p.set_defaults(func=cmd_archive)

    p = sub.add_parser("compress", parents=[_common()], help="compress a pack with a student model")
    p.add_argument("--query")
    p.add_argument("--file")
    p.add_argument("--budget", type=int)
    p.add_argument("--max-tokens", type=int, default=400)
    p.add_argument("--model", default=None, help="heuristic | llm | command | checkpoint; default = [engine.compress].model")
    p.add_argument("--metrics", action="store_true")
    p.add_argument("--allow-overflow", action="store_true", help="return the original pack instead of failing")
    p.add_argument("--out")
    p.set_defaults(func=cmd_compress)

    p = sub.add_parser("distill", parents=[_common()], help="export context-compression SFT data")
    p.add_argument("--query", action="append")
    p.add_argument("--queries-file")
    p.add_argument("--out", required=True)
    p.add_argument("--target-tokens", type=int, default=320)
    p.add_argument("--budget", type=int)
    p.add_argument("--limit", type=int, default=32)
    p.add_argument("--teacher", default="heuristic")
    p.add_argument("--require-integrity", action="store_true", help="refuse samples that lost protected content")
    p.add_argument("--include-exact", action="store_true", help="include skills/rules in compression targets (not recommended)")
    p.set_defaults(func=cmd_distill)

    p = sub.add_parser("eval", parents=[_common()], help="compression ratio + fact recall")
    p.add_argument("--original", required=True)
    p.add_argument("--compressed")
    p.add_argument("--model", default=None, help="heuristic | llm | command | checkpoint; default = [engine.compress].model")
    p.add_argument("--max-tokens", type=int, default=400)
    p.add_argument("--allow-overflow", action="store_true")
    p.set_defaults(func=cmd_eval)

    p = sub.add_parser("train", parents=[_common()], help="LoRA SFT for the context small model")
    p.add_argument("--dataset", required=True)
    p.add_argument("--model", default="Qwen/Qwen2.5-0.5B-Instruct")
    p.add_argument("--out", default="checkpoints/ctx-distiller")
    p.add_argument("--epochs", type=float, default=3.0)
    p.add_argument("--lr", type=float, default=2e-4)
    p.add_argument("--max-seq-len", type=int, default=2048)
    p.add_argument("--lora-r", type=int, default=16)
    p.add_argument("--batch-size", type=int, default=1)
    p.add_argument("--grad-accum", type=int, default=8)
    p.add_argument("--cpu", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_train)

    p = sub.add_parser("serve", parents=[_common()], help="HTTP/JSON interface")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8787)
    p.add_argument("--watch", action="store_true", help="incrementally re-index changed files")
    p.add_argument("--watch-interval", type=float, default=2.0)
    p.add_argument(
        "--watch-class",
        action="append",
        choices=["static", "dynamic"],
        help="source class the watch loop rescans (default: only dynamic inputs)",
    )
    p.add_argument(
        "--token",
        default=None,
        help="require 'Authorization: Bearer <token>' on every route except health (env CTXE_TOKEN)",
    )
    p.add_argument(
        "--allow-origin",
        default=None,
        help="send Access-Control-Allow-Origin for this origin (off by default)",
    )
    p.add_argument("--access-log", action="store_true", help="log one line per request to stderr")
    p.add_argument(
        "--max-concurrent",
        type=int,
        default=None,
        help="bound concurrent assemble/compress calls (default: CPU count); extra requests get 429",
    )
    p.add_argument(
        "--max-body",
        type=int,
        default=2_000_000,
        help="maximum request body in bytes (default 2000000); larger bodies get 413",
    )
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("mcp", parents=[_common()], help="MCP stdio server")
    p.set_defaults(func=cmd_mcp)

    p = sub.add_parser("selftest", parents=[_common()], help="assemble + compress a demo query")
    p.add_argument("query", nargs="?", default="context engine design")
    p.add_argument("--budget", type=int, default=1200)
    p.add_argument("--max-tokens", type=int, default=800)
    p.set_defaults(func=cmd_selftest)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except FileNotFoundError as exc:
        print(f"ctxe: no such file: {exc.filename}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(f"ctxe: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
