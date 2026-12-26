"""Notifier plugin registry and dispatcher."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Type

from research_radar.models import Digest
from research_radar.notifiers.base import NotifierPlugin, NotifyResult, PostJsonFn
from research_radar.notifiers.email_notifier import EmailNotifier
from research_radar.notifiers.feishu import FeishuAppNotifier, FeishuLarkCliNotifier, FeishuWebhookNotifier
from research_radar.notifiers.telegram import TelegramNotifier
from research_radar.notifiers.webhook import GenericWebhookNotifier
from research_radar.notifiers.wechat import PushPlusNotifier, ServerChanNotifier
from research_radar.notifiers.wecom import WeComNotifier

NOTIFIER_REGISTRY: Dict[str, Type[NotifierPlugin]] = {
    "feishu_webhook": FeishuWebhookNotifier,
    "feishu_lark_cli": FeishuLarkCliNotifier,
    "feishu_app": FeishuAppNotifier,
    "wecom": WeComNotifier,
    "wechat_serverchan": ServerChanNotifier,
    "wechat_pushplus": PushPlusNotifier,
    "email": EmailNotifier,
    "telegram": TelegramNotifier,
    "webhook": GenericWebhookNotifier,
}


def register_notifier(notifier_type: str, plugin_cls: Type[NotifierPlugin]) -> None:
    """Register a custom NotifierPlugin class at runtime."""
    NOTIFIER_REGISTRY[notifier_type] = plugin_cls


def create_notifier(
    cfg: Dict[str, Any],
    post_fn: Optional[PostJsonFn] = None,
) -> NotifierPlugin:
    ntype = str(cfg.get("type") or "").strip().lower()
    cls = NOTIFIER_REGISTRY.get(ntype)
    if cls is None:
        raise ValueError(
            f"Unknown notifier type `{ntype}`. Available: {', '.join(sorted(NOTIFIER_REGISTRY))}"
        )
    return cls(cfg, post_fn=post_fn)


def dispatch_notifications(
    notifier_configs: List[Dict[str, Any]],
    digest: Digest,
    dry_run: bool = False,
    post_fn: Optional[PostJsonFn] = None,
) -> List[NotifyResult]:
    """Send digest to all enabled notifiers."""
    results: List[NotifyResult] = []
    for cfg in notifier_configs:
        if not cfg.get("enabled", False):
            continue
        try:
            plugin = create_notifier(cfg, post_fn=post_fn)
            results.append(plugin.send(digest, dry_run=dry_run))
        except Exception as exc:
            results.append(
                NotifyResult(
                    notifier_id=str(cfg.get("id") or "unknown"),
                    notifier_type=str(cfg.get("type") or "unknown"),
                    ok=False,
                    message=str(exc),
                    dry_run=dry_run,
                )
            )
    return results
