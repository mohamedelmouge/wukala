"""wukala_provider - list, check and enable hosted model providers.

    python3 manage.py wukala_provider list
    python3 manage.py wukala_provider check nvidia
    python3 manage.py wukala_provider enable

Nothing here is needed for the local Ollama setup: a provider is used only
when a role's model is written as  <provider>:<model>  in the config.
"""
from __future__ import annotations

import os

from django.conf import settings
from django.core.management.base import BaseCommand

from wk_core import remote
from wk_core.config import load_config
from wk_core.llm import LLMError
from wk_core.providers import ProviderClient, provider_table, split_model
from wk_teams.roles import ROLES


class Command(BaseCommand):
    help = "اعرض مزوّدي الموديلات الخارجيين، اتأكد من المفتاح، وافعّلهم بموافقتك"

    def add_arguments(self, parser):
        parser.add_argument(
            "action",
            nargs="?",
            default="list",
            choices=["list", "check", "enable"],
            help="list (افتراضي) أو check <اسم المزوّد> أو enable",
        )
        parser.add_argument("name", nargs="?", default="", help="اسم المزوّد لـ check")
        parser.add_argument("--config", dest="config_path", help="ملف الإعدادات")

    def handle(self, *args, **opts):
        config = load_config(opts["config_path"] or settings.WUKALA_CONFIG or None)
        action = opts["action"]
        if action == "enable":
            ok = remote.enable(config, input_fn=input, out=self.stdout.write)
            raise SystemExit(0 if ok else 1)
        if action == "check":
            self._check(config, opts["name"])
            return
        self._list(config)

    def _list(self, config) -> None:
        table = provider_table(config)
        consent = remote.has_consent(config)
        self.stdout.write(
            "الموافقة على المزوّدين الخارجيين: "
            + ("موجودة" if consent else "مش موجودة (شغّل enable)")
        )
        for name in sorted(table):
            cfg = table[name]
            env = str(cfg.get("api_key_env") or "")
            key = "موجود" if env and os.environ.get(env) else "مش موجود"
            users = [
                r.key
                for r in ROLES
                if any(
                    split_model(n, table)[0] == name
                    for n in [config.model_for(r.key)] + list(config.fallbacks_for(r.key))
                )
            ]
            self.stdout.write(
                f"{name}: {cfg.get('base_url')} | مفتاح {env}: {key} | "
                f"حد الطلبات: {cfg.get('rpm', 40)}/دقيقة | "
                + ("أدوار: " + ", ".join(users) if users else "مفيش دور بيستخدمه")
            )
        if not any(split_model(config.model_for(r.key), table)[0] for r in ROLES):
            self.stdout.write(
                'مفيش دور على مزوّد خارجي. عشان تشغّل واحد: حط في "models" '
                '"nemotron": "nvidia:nvidia/nemotron-3-ultra-550b-a55b" وفي '
                '"roles" {"architect": {"model": "nemotron"}}.'
            )

    def _check(self, config, name: str) -> None:
        table = provider_table(config)
        name = name or "nvidia"
        if name not in table:
            self.stderr.write(f"مفيش مزوّد اسمه {name}. المتاح: " + ", ".join(sorted(table)))
            raise SystemExit(2)
        cfg = table[name]
        if not remote.has_consent(config):
            self.stderr.write(
                "المزوّد مقفول لحد موافقتك: شغّل  python3 manage.py wukala_provider enable"
            )
            raise SystemExit(1)
        try:
            client = ProviderClient(
                name,
                str(cfg.get("base_url") or ""),
                str(cfg.get("api_key_env") or ""),
                rpm=cfg.get("rpm", 40),  # type: ignore[arg-type]
                timeout=cfg.get("timeout", config.request_timeout),  # type: ignore[arg-type]
                max_retries=config.max_retries + 1,
            )
            models = client.list_models()
        except LLMError as exc:
            self.stderr.write(f"NOT OK: {exc}")
            raise SystemExit(1)
        self.stdout.write(f"OK: {name} رد، {len(models)} موديل متاح:")
        for model in models[:15]:
            self.stdout.write(f"  - {model}")
        wanted = {
            split_model(config.model_for(r.key), table)[1]
            for r in ROLES
            if split_model(config.model_for(r.key), table)[0] == name
        }
        missing = sorted(m for m in wanted if m and m not in models)
        if missing:
            self.stdout.write("تحذير: الأدوار بتطلب موديلات مش في القايمة: " + ", ".join(missing))
