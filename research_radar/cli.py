"""Command-line interface for Research Radar."""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from research_radar import __version__
from research_radar.config import (
    AppConfig,
    default_config_dict,
    load_env_file,
    load_config,
    save_config,
    write_env_file,
)
from research_radar.llm import LLMClient, LLM_PRESETS, get_preset
from research_radar.models import Digest, DigestHighlight, DigestItem
from research_radar.notifiers import create_notifier
from research_radar.obsidian import ObsidianWikiWriter
from research_radar.pipeline import RadarPipeline
from research_radar.scheduler import (
    RadarDaemon,
    install_schedule,
    render_schedule,
    uninstall_schedule,
)


def _prompt(text: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        ans = input(f"{text}{suffix}: ").strip()
    except EOFError:
        return default
    return ans if ans else default


def _prompt_bool(text: str, default: bool = False) -> bool:
    hint = "Y/n" if default else "y/N"
    ans = _prompt(f"{text} ({hint})", "").lower()
    if not ans:
        return default
    return ans in ("y", "yes", "1", "true")


def _sample_digest(config: AppConfig) -> Digest:
    app_name = str(config.app.get("name") or "AI 热点日报")
    lang = str(config.app.get("language") or "zh-CN")
    sample_item = DigestItem(
        title="Research Radar Self-Check Sample Paper",
        link="https://arxiv.org/abs/2601.00001",
        summary="This is a dry-run verification item to validate formatting and Obsidian wiki rendering.",
        source_name="ArXiv cs.AI",
        category="cs.AI",
        takeaway="Verifies end-to-end formatting without contacting external notification endpoints.",
        topics=["Self Check"],
        tags=["self-check"],
        concepts=["Research Radar", "Automated Monitoring"],
        canonical_id="arxiv:2601.00001",
        published="2026-01-01",
    )
    digest = Digest(
        date="2026-01-01",
        app_name=app_name,
        language=lang,
        highlights=[
            DigestHighlight(
                title="Research Radar 自检样例",
                summary="验证 Markdown、飞书富文本 post、企业微信/微信/邮件/Telegram 与 Obsidian Wiki 模板。",
                links=[sample_item.link],
            )
        ],
        sections={"ArXiv cs.AI": [sample_item]},
        conclusion="Self-check sample digest generated locally.",
        raw_items_count=1,
        selected_items_count=1,
        generated_by="self_check",
    )
    from research_radar.llm.summarizer import render_digest_markdown

    digest.markdown = render_digest_markdown(digest)
    return digest


# ---------------------------------------------------------------------------
# Subcommand: init
# ---------------------------------------------------------------------------
def cmd_init(args: argparse.Namespace) -> int:
    cfg_path = Path(args.config).expanduser().resolve()
    env_path = Path(args.env).expanduser().resolve() if args.env else cfg_path.parent / ".env"

    if cfg_path.exists() and not args.force:
        if args.non_interactive:
            print(f"Config already exists: {cfg_path} (use --force to overwrite)", file=sys.stderr)
            return 1
        if not _prompt_bool(f"{cfg_path} already exists. Overwrite?", default=False):
            print("Aborted.")
            return 0

    cfg = default_config_dict()
    env_updates: Dict[str, str] = {}

    if not args.non_interactive:
        print("=== Research Radar Interactive Setup ===\n")
        cfg["app"]["name"] = _prompt("1) Digest title", cfg["app"]["name"])
        cfg["app"]["language"] = _prompt("   Language (zh-CN / en)", cfg["app"]["language"])
        cfg["app"]["timezone"] = _prompt("   Timezone", cfg["app"]["timezone"])

        # Topics
        print("\n2) Research topics & keywords (leave blank to monitor all items from sources)")
        topic_name = _prompt("   Primary topic name (optional)", "")
        if topic_name:
            kw_raw = _prompt("   Keywords (comma-separated, e.g. agent, reasoning, RL)", "")
            kws = [k.strip() for k in kw_raw.split(",") if k.strip()]
            cfg["topics"] = [
                {
                    "id": re.sub(r"[^a-z0-9]+", "-", topic_name.lower()).strip("-") or "topic-1",
                    "name": topic_name,
                    "keywords": kws,
                    "exclude_keywords": [],
                    "max_items": 8,
                    "tags": [],
                    "wiki_folder": "Topics",
                }
            ]

        # Sources
        print("\n3) Information sources")
        cats_raw = _prompt("   ArXiv categories (comma-separated, blank to disable)", "cs.AI, cs.LG, cs.CL")
        rss_url = _prompt("   Primary RSS feed URL (blank to skip)", "https://openai.com/news/rss.xml")
        sources: List[Dict[str, Any]] = []
        cats = [c.strip() for c in cats_raw.split(",") if c.strip()]
        if cats:
            sources.append(
                {
                    "id": "arxiv-core",
                    "type": "arxiv",
                    "name": "ArXiv",
                    "enabled": True,
                    "categories": cats,
                    "query": "",
                    "max_items_per_cat": 12,
                    "prefer_new": True,
                }
            )
        if rss_url:
            sources.append(
                {
                    "id": "primary-rss",
                    "type": "rss",
                    "name": _prompt("   RSS source display name", "OpenAI Blog"),
                    "enabled": True,
                    "url": rss_url,
                    "max_items": 10,
                }
            )
        if sources:
            cfg["sources"] = sources

        # LLM
        print("\n4) LLM Summarizer")
        providers = "/".join(list(LLM_PRESETS.keys()) + ["none"])
        provider = _prompt(f"   Provider ({providers})", "deepseek").lower()
        if provider == "none":
            cfg["llm"]["enabled"] = False
        else:
            preset = get_preset(provider)
            cfg["llm"]["enabled"] = True
            cfg["llm"]["provider"] = provider
            cfg["llm"]["protocol"] = preset["protocol"]
            cfg["llm"]["base_url"] = _prompt("   Base URL", preset["base_url"])
            cfg["llm"]["model"] = _prompt("   Model", preset["model"])
            if preset.get("api_key_required"):
                key = _prompt("   API Key (stored in .env, leave blank to fill later)", "")
                if key:
                    env_updates["LLM_API_KEY"] = key

        # Obsidian
        print("\n5) Obsidian Knowledge Base (LLM Wiki)")
        if _prompt_bool("   Enable Obsidian Wiki sync?", default=False):
            vpath = _prompt("   Local Obsidian Vault path", "")
            cfg["obsidian"]["enabled"] = True
            cfg["obsidian"]["vault_path"] = "${OBSIDIAN_VAULT_PATH}"
            cfg["obsidian"]["root_folder"] = _prompt("   Subfolder inside Vault", "Research Radar")
            cfg["obsidian"]["write_mode"] = _prompt(
                "   Write mode (full_wiki / topic_wiki / daily_only)", "full_wiki"
            )
            if vpath:
                env_updates["OBSIDIAN_VAULT_PATH"] = vpath

        # Notifiers
        print("\n6) Notification Channels (comma-separated: feishu_webhook, feishu_lark_cli, wecom, wechat_serverchan, wechat_pushplus, telegram, email, none)")
        ch_raw = _prompt("   Channels to enable", "feishu_webhook")
        channels = [c.strip().lower() for c in ch_raw.split(",") if c.strip() and c.strip().lower() != "none"]
        notifiers: List[Dict[str, Any]] = []
        for ch in channels:
            if ch == "feishu_webhook":
                notifiers.append(
                    {
                        "id": "feishu-bot",
                        "type": "feishu_webhook",
                        "enabled": True,
                        "webhook_url_env": "FEISHU_WEBHOOK_URL",
                        "secret_env": "FEISHU_WEBHOOK_SECRET",
                        "format": "post",
                    }
                )
                url = _prompt("   Feishu Webhook URL (saved to .env, blank for later)", "")
                if url:
                    env_updates["FEISHU_WEBHOOK_URL"] = url
            elif ch == "feishu_lark_cli":
                notifiers.append(
                    {
                        "id": "feishu-lark-cli",
                        "type": "feishu_lark_cli",
                        "enabled": True,
                        "chat_id_env": "FEISHU_CHAT_ID",
                        "cli_path": "lark-cli",
                    }
                )
                cid = _prompt("   Feishu Chat ID (saved to .env, blank for later)", "")
                if cid:
                    env_updates["FEISHU_CHAT_ID"] = cid
            elif ch == "wecom":
                notifiers.append(
                    {"id": "wecom-bot", "type": "wecom", "enabled": True, "webhook_url_env": "WECOM_WEBHOOK_URL"}
                )
                url = _prompt("   WeCom Webhook URL (saved to .env, blank for later)", "")
                if url:
                    env_updates["WECOM_WEBHOOK_URL"] = url
            elif ch == "wechat_serverchan":
                notifiers.append(
                    {"id": "wechat-serverchan", "type": "wechat_serverchan", "enabled": True, "sendkey_env": "SERVERCHAN_SENDKEY"}
                )
                sk = _prompt("   ServerChan SendKey (saved to .env, blank for later)", "")
                if sk:
                    env_updates["SERVERCHAN_SENDKEY"] = sk
            elif ch == "wechat_pushplus":
                notifiers.append(
                    {"id": "wechat-pushplus", "type": "wechat_pushplus", "enabled": True, "token_env": "PUSHPLUS_TOKEN"}
                )
                tk = _prompt("   PushPlus Token (saved to .env, blank for later)", "")
                if tk:
                    env_updates["PUSHPLUS_TOKEN"] = tk
            elif ch == "telegram":
                notifiers.append(
                    {
                        "id": "telegram-bot",
                        "type": "telegram",
                        "enabled": True,
                        "bot_token_env": "TELEGRAM_BOT_TOKEN",
                        "chat_id_env": "TELEGRAM_CHAT_ID",
                    }
                )
                bt = _prompt("   Telegram Bot Token (saved to .env, blank for later)", "")
                tc = _prompt("   Telegram Chat ID (saved to .env, blank for later)", "")
                if bt:
                    env_updates["TELEGRAM_BOT_TOKEN"] = bt
                if tc:
                    env_updates["TELEGRAM_CHAT_ID"] = tc
            elif ch == "email":
                notifiers.append(
                    {
                        "id": "email-smtp",
                        "type": "email",
                        "enabled": True,
                        "smtp_host_env": "SMTP_HOST",
                        "smtp_port_env": "SMTP_PORT",
                        "smtp_user_env": "SMTP_USER",
                        "smtp_password_env": "SMTP_PASSWORD",
                        "from_env": "EMAIL_FROM",
                        "to_env": "EMAIL_TO",
                        "use_ssl": True,
                    }
                )
        cfg["notifiers"] = notifiers

        # Schedule
        print("\n7) Schedule")
        cfg["schedule"]["mode"] = _prompt("   Mode (combined / split)", "combined")
        send_time = _prompt("   Daily send time (HH:MM)", "09:00")
        cfg["schedule"]["send"]["times"] = [t.strip() for t in send_time.split(",") if t.strip()]
        if cfg["schedule"]["mode"] == "split":
            fetch_time = _prompt("   Daily fetch time (HH:MM)", "08:30")
            cfg["schedule"]["fetch"]["times"] = [t.strip() for t in fetch_time.split(",") if t.strip()]

    save_config(cfg, cfg_path)
    if env_updates or not env_path.exists():
        # Seed empty placeholders for common keys if creating fresh .env
        if not env_path.exists():
            env_updates.setdefault("LLM_API_KEY", "")
        write_env_file(env_path, env_updates)

    print(f"\nCreated config: {cfg_path}")
    print(f"Created/updated env: {env_path}")
    print("\nNext steps:")
    print(f"  1. Fill any remaining secrets in {env_path}")
    print(f"  2. Run self-check: research-radar test --config {cfg_path}")
    print(f"  3. Dry-run pipeline: research-radar run --config {cfg_path} --dry-run")
    return 0


# ---------------------------------------------------------------------------
# Subcommand: test
# ---------------------------------------------------------------------------
def cmd_test(args: argparse.Namespace) -> int:
    try:
        config = load_config(args.config, args.env)
    except Exception as exc:
        print(f"[FAIL] Config load error: {exc}", file=sys.stderr)
        return 1

    all_ok = True
    print(f"=== Research Radar Self-Check (v{__version__}) ===")
    print(f"Config: {config.config_path}")
    print(f"Env:    {config.env_path} ({'exists' if config.env_path.exists() else 'missing'})\n")

    # 1. Config schema validation
    errors, warnings = config.validate()
    if errors:
        all_ok = False
        for e in errors:
            print(f"[FAIL] Config: {e}")
    else:
        print("[PASS] Config schema valid.")
    for w in warnings:
        print(f"[WARN] Config: {w}")

    # 2. .env permissions check
    if config.env_path.exists() and os.name == "posix":
        mode = stat.S_IMODE(config.env_path.stat().st_mode)
        if mode & 0o077:
            print(f"[WARN] .env permissions are {oct(mode)}; recommended: chmod 600 {config.env_path}")
        else:
            print(f"[PASS] .env permissions secure ({oct(mode)}).")

    # 3. LLM check
    llm_client = LLMClient(config.llm)
    llm_ok, llm_msg = llm_client.health_check(live=bool(args.live_llm))
    print(f"[{'PASS' if llm_ok else 'FAIL'}] LLM: {llm_msg}")
    if not llm_ok:
        all_ok = False

    # 4. Obsidian check
    obs_writer = ObsidianWikiWriter(config.obsidian)
    obs_ok, obs_msg = obs_writer.health_check()
    print(f"[{'PASS' if obs_ok else 'FAIL'}] Obsidian: {obs_msg}")
    if not obs_ok:
        all_ok = False
    elif obs_writer.enabled:
        sample = _sample_digest(config)
        obs_rep = obs_writer.write_digest(sample, dry_run=True)
        print(
            f"       Obsidian dry-run plan: {len(obs_rep.created)} create(s), "
            f"{len(obs_rep.updated)} update(s), {len(obs_rep.skipped_duplicates)} skip(s)."
        )

    # 5. Notifiers check (dry-run by default!)
    enabled_notifiers = [n for n in config.notifiers if n.get("enabled", False)]
    if not enabled_notifiers:
        print("[WARN] Notifiers: no channels enabled.")
    else:
        sample = _sample_digest(config)
        dry_run = not bool(args.live_notify)
        for ncfg in enabled_notifiers:
            try:
                plugin = create_notifier(ncfg)
                res = plugin.send(sample, dry_run=dry_run)
                tag = "PASS" if res.ok else "FAIL"
                print(f"[{tag}] Notifier `{res.notifier_id}` ({res.notifier_type}): {res.message}")
                if not res.ok:
                    all_ok = False
            except Exception as exc:
                all_ok = False
                print(f"[FAIL] Notifier `{ncfg.get('id', '?')}`: {exc}")

    print("\nResult:", "ALL CHECKS PASSED" if all_ok else "ISSUES FOUND")
    return 0 if all_ok else 1


# ---------------------------------------------------------------------------
# Subcommand: fetch / run / send
# ---------------------------------------------------------------------------
def cmd_fetch(args: argparse.Namespace) -> int:
    config = load_config(args.config, args.env)
    pipeline = RadarPipeline(config)
    items, errors = pipeline.fetch(
        save_cache=not args.no_cache,
        include_seen=bool(args.include_seen),
    )
    elapsed = (
        pipeline.last_fetch_report.elapsed_seconds
        if pipeline.last_fetch_report is not None
        else None
    )
    if args.json:
        payload: Dict[str, Any] = {
            "count": len(items),
            "errors": errors,
            "items": [i.to_dict() for i in items],
        }
        if elapsed is not None:
            payload["elapsed_seconds"] = elapsed
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        timing = f" in {elapsed:.2f}s" if elapsed is not None else ""
        print(f"Fetched {len(items)} item(s){timing}.")
        for err in errors:
            print(f"[WARN] {err}", file=sys.stderr)
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    config = load_config(args.config, args.env)
    pipeline = RadarPipeline(config)
    report = pipeline.run(
        dry_run=bool(args.dry_run),
        from_cache=bool(args.from_cache),
        skip_llm=bool(args.skip_llm),
        skip_obsidian=bool(args.skip_obsidian),
        skip_notify=bool(args.skip_notify),
        include_seen=bool(args.include_seen),
        date_str=args.date,
    )
    _print_run_report(report, print_markdown=bool(args.print_markdown or args.dry_run))
    return 0


def cmd_send(args: argparse.Namespace) -> int:
    config = load_config(args.config, args.env)
    pipeline = RadarPipeline(config)
    report = pipeline.send_latest(
        dry_run=bool(args.dry_run),
        skip_llm=bool(args.skip_llm),
        skip_obsidian=bool(args.skip_obsidian),
    )
    _print_run_report(report, print_markdown=bool(args.dry_run))
    return 0


def _print_run_report(report, print_markdown: bool = False) -> None:
    prefix = "[DRY-RUN] " if report.dry_run else ""
    d = report.digest
    print(
        f"{prefix}Digest {d.date} ({d.selected_items_count} items, generator={d.generated_by})"
    )
    if getattr(report, "fetch_elapsed_seconds", None) is not None:
        err_note = f", {len(report.fetch_errors)} source warning(s)" if report.fetch_errors else ""
        print(f"{prefix}Fetch: {report.fetch_elapsed_seconds:.2f}s{err_note}")
    if report.digest_path:
        print(f"Saved digest: {report.digest_path}")
    for err in report.fetch_errors:
        print(f"[WARN] Source: {err}", file=sys.stderr)
    if report.obsidian_report:
        obs = report.obsidian_report
        print(
            f"{prefix}Obsidian: {len(obs.created)} created, {len(obs.updated)} updated, "
            f"{len(obs.skipped_duplicates)} skipped duplicates"
        )
    for res in report.notify_results:
        tag = "OK" if res.ok else "FAIL"
        print(f"[{tag}] {res.notifier_id} ({res.notifier_type}): {res.message}")
    if print_markdown:
        print("\n--- Digest Markdown Preview ---\n")
        print(d.markdown)


# ---------------------------------------------------------------------------
# Subcommand: daemon / schedule / migrate
# ---------------------------------------------------------------------------
def cmd_daemon(args: argparse.Namespace) -> int:
    config = load_config(args.config, args.env)
    pipeline = RadarPipeline(config)
    dry_run = bool(args.dry_run)
    last_config_mtime = config.config_path.stat().st_mtime_ns
    last_env_mtime = config.env_path.stat().st_mtime_ns if config.env_path.exists() else None

    def refresh_config() -> Optional[AppConfig]:
        nonlocal pipeline, last_config_mtime, last_env_mtime
        config_mtime = config.config_path.stat().st_mtime_ns
        env_mtime = config.env_path.stat().st_mtime_ns if config.env_path.exists() else None
        if (config_mtime, env_mtime) == (last_config_mtime, last_env_mtime):
            return None
        try:
            load_env_file(config.env_path, override=True)
            updated = load_config(config.config_path, config.env_path)
            errors, _ = updated.validate()
            if errors:
                raise ValueError("Invalid updated configuration")
        except (OSError, ValueError) as exc:
            print(f"Config reload skipped: {type(exc).__name__}", file=sys.stderr)
            return None
        pipeline = RadarPipeline(updated)
        last_config_mtime, last_env_mtime = config_mtime, env_mtime
        return updated

    print(
        f"Starting Research Radar daemon (mode={config.schedule.get('mode')}, "
        f"tz={config.app.get('timezone')}, dry_run={dry_run})..."
    )
    daemon = RadarDaemon(
        config=config,
        on_fetch=lambda: pipeline.fetch(save_cache=not dry_run),
        on_send=lambda: pipeline.send_latest(dry_run=dry_run),
        on_run=lambda: pipeline.run(dry_run=dry_run),
        poll_seconds=int(args.poll_seconds),
        refresh_config=refresh_config,
    )
    daemon.run_forever()
    return 0


def cmd_config_api(args: argparse.Namespace) -> int:
    from research_radar.config_backend import serve

    serve(Path(args.config), Path(args.env) if args.env else None, port=args.port)
    return 0


def cmd_schedule(args: argparse.Namespace) -> int:
    config = load_config(args.config, args.env)
    action = args.action
    backend = args.backend
    if action == "show":
        resolved, text = render_schedule(config, backend=backend)
        print(f"=== Schedule ({resolved}) ===\n")
        print(text)
        return 0
    if action == "install":
        ok, msg = install_schedule(config, backend=backend, dry_run=bool(args.dry_run))
        print(msg)
        return 0 if ok else 1
    if action == "uninstall":
        ok, msg = uninstall_schedule(config, backend=backend, dry_run=bool(args.dry_run))
        print(msg)
        return 0 if ok else 1
    return 1


def cmd_migrate(args: argparse.Namespace) -> int:
    """Inspect legacy fetch_ai_news.py and generate a compatible config.yaml without altering legacy scripts."""
    base_dir = Path(args.source_dir).expanduser().resolve()
    legacy_fetch = base_dir / "fetch_ai_news.py"
    cats = ["cs.AI", "cs.LG", "cs.CL"]
    openai_rss = "https://openai.com/news/rss.xml"
    window_days = 7

    if legacy_fetch.exists():
        src = legacy_fetch.read_text(encoding="utf-8", errors="ignore")
        m_cats = re.search(r"ARXIV_CATS\s*=\s*\[([^\]]+)\]", src)
        if m_cats:
            found = re.findall(r'"([^"]+)"|\'([^\']+)\'', m_cats.group(1))
            parsed_cats = [a or b for a, b in found if (a or b)]
            if parsed_cats:
                cats = parsed_cats
        m_rss = re.search(r'OPENAI_RSS\s*=\s*"([^"]+)"', src)
        if m_rss:
            openai_rss = m_rss.group(1)
        m_win = re.search(r"WINDOW_DAYS\s*=\s*(\d+)", src)
        if m_win:
            window_days = int(m_win.group(1))

    cfg = default_config_dict()
    cfg["app"]["window_days"] = window_days
    cfg["sources"] = [
        {
            "id": "arxiv-core",
            "type": "arxiv",
            "name": "ArXiv",
            "enabled": True,
            "categories": cats,
            "query": "",
            "max_items_per_cat": 12,
            "prefer_new": True,
        },
        {
            "id": "openai-blog",
            "type": "rss",
            "name": "OpenAI Blog",
            "enabled": True,
            "url": openai_rss,
            "max_items": 12,
        },
    ]
    cfg["llm"]["enabled"] = False
    cfg["notifiers"] = [
        {
            "id": "feishu-lark-cli",
            "type": "feishu_lark_cli",
            "enabled": True,
            "chat_id_env": "FEISHU_CHAT_ID",
            "cli_path": "lark-cli",
        },
        {
            "id": "feishu-bot",
            "type": "feishu_webhook",
            "enabled": False,
            "webhook_url_env": "FEISHU_WEBHOOK_URL",
            "secret_env": "FEISHU_WEBHOOK_SECRET",
            "format": "post",
        },
    ]

    out_path = Path(args.output).expanduser().resolve()
    save_config(cfg, out_path)
    print(f"Migrated legacy settings ({', '.join(cats)} + OpenAI Blog + Feishu) -> {out_path}")
    print("Legacy `fetch_ai_news.py` and `build_post.py` were NOT modified.")
    return 0


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="research-radar",
        description="Customizable research & tech news radar with LLM summarization, multi-channel notifications, and Obsidian Wiki sync.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    sub = parser.add_subparsers(dest="command", required=True)

    # init
    p_init = sub.add_parser("init", help="Interactive setup wizard creating config.yaml and .env")
    p_init.add_argument("--config", default="config.yaml")
    p_init.add_argument("--env", default=None)
    p_init.add_argument("--non-interactive", action="store_true")
    p_init.add_argument("--force", action="store_true")
    p_init.set_defaults(func=cmd_init)

    # test
    p_test = sub.add_parser("test", help="Self-check config, LLM, Obsidian vault, and notifiers (dry-run by default)")
    p_test.add_argument("--config", default="config.yaml")
    p_test.add_argument("--env", default=None)
    p_test.add_argument("--live-llm", action="store_true", help="Send a real tiny ping to the configured LLM API")
    p_test.add_argument("--live-notify", action="store_true", help="Actually send a test message to enabled channels")
    p_test.set_defaults(func=cmd_test)

    # fetch
    p_fetch = sub.add_parser("fetch", help="Fetch and filter items from enabled sources")
    p_fetch.add_argument("--config", default="config.yaml")
    p_fetch.add_argument("--env", default=None)
    p_fetch.add_argument("--json", action="store_true", help="Print fetched items as JSON")
    p_fetch.add_argument("--no-cache", action="store_true")
    p_fetch.add_argument("--include-seen", action="store_true")
    p_fetch.set_defaults(func=cmd_fetch)

    # run
    p_run = sub.add_parser("run", help="Run full pipeline: fetch -> summarize -> Obsidian -> notify")
    p_run.add_argument("--config", default="config.yaml")
    p_run.add_argument("--env", default=None)
    p_run.add_argument("--dry-run", action="store_true", help="Do not write vault/state or send external notifications")
    p_run.add_argument("--from-cache", action="store_true", help="Use cached items from last `fetch` instead of fetching")
    p_run.add_argument("--skip-llm", action="store_true")
    p_run.add_argument("--skip-obsidian", action="store_true")
    p_run.add_argument("--skip-notify", action="store_true")
    p_run.add_argument("--include-seen", action="store_true")
    p_run.add_argument("--date", default=None, help="Override digest date (YYYY-MM-DD)")
    p_run.add_argument("--print-markdown", action="store_true")
    p_run.set_defaults(func=cmd_run)

    # send
    p_send = sub.add_parser("send", help="Summarize cached fetch (or latest digest) and dispatch notifications")
    p_send.add_argument("--config", default="config.yaml")
    p_send.add_argument("--env", default=None)
    p_send.add_argument("--dry-run", action="store_true")
    p_send.add_argument("--skip-llm", action="store_true")
    p_send.add_argument("--skip-obsidian", action="store_true")
    p_send.set_defaults(func=cmd_send)

    # daemon
    p_daemon = sub.add_parser("daemon", help="Run built-in cross-platform scheduler loop")
    p_daemon.add_argument("--config", default="config.yaml")
    p_daemon.add_argument("--env", default=None)
    p_daemon.add_argument("--dry-run", action="store_true")
    p_daemon.add_argument("--poll-seconds", type=int, default=20)
    p_daemon.set_defaults(func=cmd_daemon)

    p_api = sub.add_parser("config-api", help="Serve the loopback-only local settings UI and API")
    p_api.add_argument("--config", required=True)
    p_api.add_argument("--env", default=None)
    p_api.add_argument("--port", type=int, default=8765)
    p_api.set_defaults(func=cmd_config_api)

    # schedule
    p_sched = sub.add_parser("schedule", help="Show, install, or uninstall OS scheduler (launchd / cron / windows)")
    p_sched.add_argument("action", choices=["show", "install", "uninstall"])
    p_sched.add_argument("--config", default="config.yaml")
    p_sched.add_argument("--env", default=None)
    p_sched.add_argument("--backend", default="auto", choices=["auto", "launchd", "cron", "windows", "daemon"])
    p_sched.add_argument("--dry-run", action="store_true")
    p_sched.set_defaults(func=cmd_schedule)

    # migrate
    p_mig = sub.add_parser("migrate", help="Generate config.yaml from legacy fetch_ai_news.py / build_post.py")
    p_mig.add_argument("--source-dir", default=".")
    p_mig.add_argument("--output", default="config.yaml")
    p_mig.set_defaults(func=cmd_migrate)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
