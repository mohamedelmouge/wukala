"""Security steering on the build (05k).

Ported from the original pipeline (M72): static-analysis guidance
(arXiv:2611.26312) - the analyzer's alerts go to the dev as a steering
message naming the local fix, which pays off on local-fix rules at a
fraction of an iterative repair loop's tokens. Only near-zero-false-positive
rules are scanned, and a run is never blocked: whatever stays flagged is
recorded in 05k-security-steering.md. Zero model calls when the code is
clean.
"""
from __future__ import annotations

import ast
import re
from typing import List, Tuple

from wk_core.parse import extract_files

SEC_STEER_FILE = "05k-security-steering.md"


def _on(config) -> bool:
    return bool(config.raw.get("pipeline", {}).get("security_steering", True))


def security_alerts(path: str, content: str) -> List[Tuple[str, int, str]]:
    """Near-zero-false-positive security smells with a known LOCAL
    fix (static-analysis guidance, arXiv:2611.26312 - M72; the paper
    shows guidance pays off exactly on local-fix rules, so those are
    the only rules here). Returns (path, line, message) triples."""
    alerts: List[Tuple[str, int, str]] = []

    def full_name(func) -> str:
        if isinstance(func, ast.Name):
            return func.id
        parts: List[str] = []
        node = func
        while isinstance(node, ast.Attribute):
            parts.append(node.attr)
            node = node.value
        if isinstance(node, ast.Name):
            parts.append(node.id)
        return ".".join(reversed(parts))

    def kw_is(node, name, val) -> bool:
        for kw in node.keywords:
            if (
                kw.arg == name
                and isinstance(kw.value, ast.Constant)
                and kw.value.value is val
            ):
                return True
        return False

    if path.endswith(".py"):
        try:
            tree = ast.parse(content)
        except SyntaxError:
            return alerts  # the static gate owns syntax errors
        except (ValueError, RecursionError):
            return alerts  # M160: unparseable, same as a syntax error
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            full = full_name(node.func)
            if full in ("eval", "exec"):
                alerts.append((path, node.lineno,
                    "eval/exec on dynamic input - parse data with "
                    "ast.literal_eval or a real parser"))
            elif full == "os.system":
                alerts.append((path, node.lineno,
                    "os.system runs a shell - use subprocess with an "
                    "argument list"))
            elif full in ("pickle.load", "pickle.loads"):
                alerts.append((path, node.lineno,
                    "pickle deserializes arbitrary objects - use "
                    "json for data"))
            elif full == "yaml.load":
                safe = any(
                    "SafeLoader" in ast.dump(a) for a in node.args[1:]
                ) or any(
                    kw.arg == "Loader" and "SafeLoader" in ast.dump(kw.value)
                    for kw in node.keywords
                )
                if not safe:
                    alerts.append((path, node.lineno,
                        "yaml.load without SafeLoader - use "
                        "yaml.safe_load"))
            elif full.startswith("subprocess.") and kw_is(node, "shell", True):
                alerts.append((path, node.lineno,
                    "subprocess with shell=True - pass an argument "
                    "list instead"))
            elif full.startswith("requests.") and kw_is(node, "verify", False):
                alerts.append((path, node.lineno,
                    "requests with verify=False disables TLS "
                    "verification - remove the argument"))
    elif path.endswith((".js", ".jsx", ".ts", ".tsx", ".mjs")):
        for i, line in enumerate(content.splitlines(), 1):
            if re.search(r"\beval\s*\(", line):
                alerts.append((path, i,
                    "eval on dynamic input - use JSON.parse or a "
                    "real parser"))
            elif re.search(r"rejectUnauthorized\s*:\s*false", line):
                alerts.append((path, i,
                    "rejectUnauthorized:false disables TLS "
                    "verification - remove it"))
    return alerts


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "build" or not _on(engine.config):
        return output, model
    files = extract_files(output)
    if not files:
        return output, model

    def scan(text: str):
        found = []
        for p, body in extract_files(text):
            found.extend(security_alerts(p, body))
        return found

    alerts = scan(output)
    steered = False
    if alerts:
        detail = "; ".join(f"{p}:{line} - {msg}" for p, line, msg in alerts)
        rev_msgs = messages + [
            {"role": "assistant", "content": output},
            {
                "role": "user",
                "content": (
                    "SECURITY STEERING (static analysis). The analyzer flagged: "
                    + detail
                    + ". Fix each one with the local fix named above. If a flag "
                    "truly contradicts the task, leave that line and add one comment "
                    "saying why. Re-emit ALL files in full."
                ),
            },
        ]
        engine._activity(
            run,
            f"توجيه أمني: المحلل الساكن لاقى {len(alerts)} ملاحظة - المطور بيصلح",
        )
        text, model = engine._chat_with_fallback(run, "dev", model, rev_msgs, temperature)
        if text.strip() and extract_files(text):
            output = text
            steered = True
            alerts = scan(output)
    lines = ["# Security steering (static-analysis guidance, arXiv:2611.26312)", ""]
    if alerts:
        for p, line, msg in alerts:
            lines.append(f"- {p}:{line}: {msg}")
    else:
        lines.append("- (no alerts)")
    lines += ["", "Build steered by the gate: " + ("yes" if steered else "no")]
    engine._save_artifact(run, "build", SEC_STEER_FILE, "\n".join(lines))
    if alerts:
        engine._activity(
            run, "توجيه أمني: لسه فيه ملاحظات بعد الإصلاح - مسجلة في 05k ومكملين"
        )
    elif steered:
        engine._activity(run, "توجيه أمني: الكود نضيف بعد الإصلاح")
    else:
        engine._activity(run, "توجيه أمني: مفيش ملاحظات")
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("build", []).append(gate)
