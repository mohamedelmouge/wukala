"""Optional remote provider (M126): OpenAI or any OpenAI-compatible API.

Local stays the default. A role uses the remote service only when its
model is written with the prefix  remote:  e.g.
    "roles": {"reviewer": {"model": "remote:gpt-4o-mini"}}
and the config has a "remote" section:
    "remote": {"base_url": "https://api.openai.com/v1", "api_key_env": "OPENAI_API_KEY"}

The API key is NEVER read from or written to any config file: only the
NAME of an environment variable lives in the config, the key is looked
up in the process environment at call time, is never stored on the
object, and never appears in logs or error text. A literal key placed in
the config is ignored and flagged by doctor.

Using it sends that role's prompts (your idea, code, reports) to a third
party and is billed by them per token. Doctor says so.
"""

from __future__ import annotations

import os
from urllib.parse import urlparse

from wk_core.llm import LLMError, OpenAICompatibleClient

PREFIX = "remote:"
WARNING_AR = (
    "تنبيه: الأدوار اللي موديلها remote: بتبعت البرومبتات (فكرتك والكود والتقارير) "
    "لشركة تانية على النت وبتتحاسب بالاستخدام (توكنز). المحلي هو الافتراضي."
)


def is_remote(model: str) -> bool:
    return str(model or "").startswith(PREFIX)


def strip(model: str) -> str:
    return model[len(PREFIX):] if is_remote(model) else model


def remote_cfg(config) -> dict:
    return dict(config.raw.get("remote") or {})


def key_env_name(cfg: dict) -> str:
    return str(cfg.get("api_key_env") or "OPENAI_API_KEY").strip()


def _https_or_loopback(url: str) -> bool:
    p = urlparse(url)
    return p.scheme == "https" or (p.hostname or "") in ("localhost", "127.0.0.1", "::1")


class RemoteClient(OpenAICompatibleClient):
    """Same wire format as the local client; the key comes from the env."""

    def __init__(self, base_url: str, key_env: str, timeout=None, max_retries: int = 3):
        if not _https_or_loopback(base_url):
            # the key would travel in clear text over http
            raise LLMError("remote.base_url لازم يبقى https (المفتاح مش هيتبعت على http).")
        self._key_env = key_env
        super().__init__(base_url, api_key="", timeout=timeout, max_retries=max_retries)

    @property
    def api_key(self) -> str:
        value = os.environ.get(self._key_env, "")
        if not value:
            raise LLMError(
                f"مفتاح الـ API مش موجود: حط المفتاح في متغير البيئة {self._key_env} على جهازك "
                "(مش في ملف الإعدادات ومش في الشات)."
            )
        return value

    @api_key.setter
    def api_key(self, _value) -> None:  # never keep a key on the object
        return


class RoutingClient:
    """Local client by default; remote: models go to the remote client."""

    def __init__(self, local, remote_factory):
        self.local = local
        self._remote_factory = remote_factory
        self._remote = None
        self.usage_log = getattr(local, "usage_log", [])
        if hasattr(local, "usage_log"):
            local.usage_log = self.usage_log

    def _consented(self) -> bool:
        return False

    def _remote_client(self):
        if self._remote is None:
            if not self._consented():
                raise LLMError(CONSENT_MSG)
            self._remote = self._remote_factory()
            self._remote.usage_log = self.usage_log
        return self._remote

    def chat(self, model, messages, *args, **kwargs):
        if is_remote(model):
            return self._remote_client().chat(strip(model), messages, *args, **kwargs)
        return self.local.chat(model, messages, *args, **kwargs)

    def list_models(self):
        return self.local.list_models()

    def __getattr__(self, name):  # anything else is the local client's
        return getattr(self.local, name)


CONSENT_MSG = (
    "الـ API الخارجي مش مفعّل بموافقتك. شغّل: wukala remote-enable واقرا التحذير ووافق صراحةً."
)
CONSENT_PHRASE = "أوافق"


def has_consent(config) -> bool:
    return remote_cfg(config).get("consent") is True


def enable(config, input_fn=input, out=print) -> bool:
    """Show the warning and record consent only on an explicit typed phrase."""
    import json
    out(WARNING_AR)
    out(f"لو موافق اكتب بالظبط: {CONSENT_PHRASE}")
    try:
        ans = input_fn("> ").strip()
    except EOFError:
        ans = ""
    if ans != CONSENT_PHRASE:
        out("اتلغى. الـ API الخارجي فضل مقفول.")
        return False
    path = config.path
    if path is None:
        out("مفيش مسار لملف الإعدادات، مش هقدر أحفظ الموافقة.")
        return False
    raw = {}
    if path.exists():
        # M154: read it the way load_config does (utf-8-sig). A config saved
        # from Notepad on Windows carries a BOM, and this command used to die
        # with a JSONDecodeError traceback before recording anything; a file
        # that is not readable JSON now gets a clear line and no change.
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError as exc:
            out(
                f"ملف الإعدادات مش مقروء ({path}، سطر {exc.lineno}، عمود {exc.colno}): "
                f"{exc.msg}. مفيش تغيير."
            )
            return False
        if not isinstance(raw, dict):
            out(f"ملف الإعدادات {path} لازم يبدأ بـ {{ }}. مفيش تغيير.")
            return False
    if not isinstance(raw.get("remote"), dict):
        raw["remote"] = {}  # "remote": null, or written as a string
    raw["remote"]["consent"] = True
    # M154: write-then-rename (the M142/M150 rule) so a crash here cannot
    # truncate the config every later command reads.
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    from .fsutil import replace_with_retry

    replace_with_retry(tmp, path)
    if not isinstance(config.raw.get("remote"), dict):
        config.raw["remote"] = {}
    config.raw["remote"]["consent"] = True
    out("اتفعّل. (المفتاح لسه من متغير البيئة بس.)")
    return True


def wrap(config, local, timeout=None):
    """Wrap the local client when the config has a remote section."""
    cfg = remote_cfg(config)
    if not cfg.get("base_url"):
        return local
    rc = RoutingClient(
        local,
        lambda: RemoteClient(str(cfg["base_url"]), key_env_name(cfg),
                             timeout=timeout if timeout is not None else config.request_timeout),
    )
    rc._consented = lambda: has_consent(config)
    return rc


def roles_using_remote(config, roles) -> list:
    out = []
    for r in roles:
        names = [config.model_for(r.key)] + list(config.fallbacks_for(r.key))
        if any(is_remote(n) for n in names):
            out.append(r.key)
    return out


def doctor_lines(config, roles) -> list:
    """Arabic doctor lines; empty when remote is not configured or used."""
    cfg = remote_cfg(config)
    used = roles_using_remote(config, roles)
    if not cfg and not used:
        return []
    lines = []
    env = key_env_name(cfg)
    if "api_key" in cfg:
        lines.append(f"تحذير: في api_key مكتوب في ملف الإعدادات: الأداة بتتجاهله. امسحه وحط المفتاح في متغير البيئة {env}.")
    if used:
        lines.append("REMOTE: الأدوار دي بتستخدم API خارجي: " + ", ".join(used))
        lines.append("REMOTE: " + WARNING_AR)
        lines.append("REMOTE: موافقتك الصريحة: " + ("موجودة" if has_consent(config) else "مش موجودة، الخارجي مقفول لحد ما تشغّل: wukala remote-enable"))
        lines.append(f"REMOTE: متغير البيئة {env}: " + ("موجود" if os.environ.get(env) else "مش موجود (الأدوار دي هتفشل أو ترجع للموديل الاحتياطي)"))
        if cfg.get("base_url") and not _https_or_loopback(str(cfg["base_url"])):
            lines.append("REMOTE: العنوان مش https: الأداة هترفض تبعت المفتاح عليه.")
    else:
        lines.append("REMOTE: متظبط بس مفيش دور بيستخدمه (اكتب remote:اسم-الموديل في موديل الدور عشان يشتغل).")
    return lines
