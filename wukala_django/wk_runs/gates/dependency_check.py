"""Every third-party import must be one the design named (05i).

Ported from the original pipeline (M68): package-hallucination guard
(Spracklen et al., arXiv:2406.10279). An invented package name is not only a
broken install - an attacker can publish it and turn the import into a
supply-chain hole - so the check is a named-set policy against the design,
not a registry lookup. Fully local; drift costs one targeted repair; a run is
never blocked, whatever stays unnamed is recorded in 05i-dependency-check.md.
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path
from typing import Dict, Set

from wk_core.parse import extract_files

DEP_CHECK_FILE = "05i-dependency-check.md"

# import-name -> package-name aliases, so a design naming the package still
# clears the import.
DEP_ALIASES = {
    "yaml": "pyyaml",
    "pil": "pillow",
    "cv2": "opencv-python",
    "sklearn": "scikit-learn",
    "bs4": "beautifulsoup4",
    "crypto": "pycryptodome",
    "dotenv": "python-dotenv",
    "jose": "python-jose",
    "docx": "python-docx",
}
NODE_BUILTINS = {
    "assert", "buffer", "child_process", "cluster", "console",
    "crypto", "dgram", "dns", "events", "fs", "http", "http2",
    "https", "module", "net", "os", "path", "perf_hooks", "process",
    "querystring", "readline", "repl", "stream", "string_decoder",
    "timers", "tls", "tty", "url", "util", "v8", "vm", "zlib",
}
JS_IMPORT_RE = re.compile(
    r"(?:import(?:\s+[^'\"]+?\s+from)?|require\()\s*['\"]([^'\"]+)['\"]"
)


def _on(config) -> bool:
    return bool(config.raw.get("pipeline", {}).get("dependency_check", True))


def third_party_imports(path: str, content: str, local_stems: Set[str]) -> Set[str]:
    """Third-party packages one deliverable file imports.

    Python: top-level module of absolute imports, minus stdlib and sibling
    modules. JS/TS: the package of bare import/require specifiers, minus node
    builtins and relative paths. Any other language returns empty: the gate
    only judges what it can parse with near-zero false positives."""
    deps: Set[str] = set()
    if path.endswith(".py"):
        try:
            tree = ast.parse(content)
        except SyntaxError:
            return deps  # the static gate owns syntax errors
        except (ValueError, RecursionError):
            return deps  # unparseable, same as a syntax error
        names: Set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names.add(node.module.split(".")[0])
        stdlib = sys.stdlib_module_names
        deps = {n for n in names if n not in stdlib and n not in local_stems}
    elif path.endswith((".js", ".jsx", ".ts", ".tsx", ".mjs")):
        for spec in JS_IMPORT_RE.findall(content):
            if spec.startswith("node:"):
                spec = spec[5:]
            if spec.startswith("."):
                continue
            first = spec.split("/")[0]
            if first in NODE_BUILTINS:
                continue
            if spec.startswith("@"):
                deps.add("/".join(spec.split("/")[:2]))
            else:
                deps.add(first)
    return deps


def unnamed_dependencies(deps: Set[str], design_text: str) -> Set[str]:
    """Imported packages the design never named."""
    low = design_text.lower()
    out: Set[str] = set()
    for dep in deps:
        names = {dep.lower()}
        alias = DEP_ALIASES.get(dep.lower())
        if alias:
            names.add(alias)
        if not any(
            re.search(r"(?<![\w-])" + re.escape(n) + r"(?![\w-])", low) for n in names
        ):
            out.add(dep)
    return out


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage != "build" or not _on(engine.config):
        return output, model
    design = engine._artifact_text(run, "design")
    if not design.strip() or not extract_files(output):
        return output, model

    def scan(text: str):
        parsed = extract_files(text)
        local = {Path(p).stem for p, _ in parsed if p.endswith(".py")}
        by_file: Dict[str, Set[str]] = {}
        for p, body in parsed:
            deps = third_party_imports(p, body, local)
            if deps:
                by_file[p] = deps
        flat: Set[str] = set()
        for deps in by_file.values():
            flat |= deps
        return by_file, unnamed_dependencies(flat, design)

    by_file, violations = scan(output)
    repaired = False
    if violations:
        rev_msgs = messages + [
            {"role": "assistant", "content": output},
            {
                "role": "user",
                "content": (
                    "DEPENDENCY CHECK FAILED (package-hallucination guard). These "
                    "imports were never named in the design: "
                    + ", ".join(sorted(violations))
                    + ". Replace them with the dependencies the design named or with "
                    "the standard library, then re-emit ALL files in full. If the "
                    "design truly forgot a required dependency, use the standard "
                    "library instead."
                ),
            },
        ]
        engine._activity(
            run,
            "فحص الحزم: استيرادات مش متسمية في التصميم ("
            + ", ".join(sorted(violations))
            + ") - المطور بيصلح",
        )
        text, model = engine._chat_with_fallback(run, "dev", model, rev_msgs, temperature)
        if text.strip() and extract_files(text):
            output = text
            repaired = True
            by_file, violations = scan(output)
    lines = ["# Dependency check (package hallucination, arXiv:2406.10279)", ""]
    if by_file:
        for p in sorted(by_file):
            lines.append("- " + p + ": " + ", ".join(sorted(by_file[p])))
    else:
        lines.append("- (no third-party imports found)")
    lines += [
        "",
        "Unnamed in the design: "
        + (", ".join(sorted(violations)) if violations else "none"),
        "Build repaired by the gate: " + ("yes" if repaired else "no"),
    ]
    engine._save_artifact(run, "build", DEP_CHECK_FILE, "\n".join(lines))
    if violations:
        engine._activity(
            run, "فحص الحزم: لسه فيه استيرادات مش متسمية في التصميم - مسجل في 05i ومكملين"
        )
    elif repaired:
        engine._activity(run, "فحص الحزم: كل الاستيرادات من التصميم بعد الإصلاح")
    else:
        engine._activity(run, "فحص الحزم: كل الاستيرادات مطابقة للتصميم")
    return output, model


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    gates.setdefault("build", []).append(gate)
