"""Scan the source tree for likely secrets and personal identifiers.

This is a conservative repository guard, not a substitute for a dedicated
secret-scanning service. It intentionally ignores dependency/build directories
and obvious local-only placeholders in example files.
"""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable
from urllib.parse import unquote, urlsplit

PROJECT_ROOT = Path(__file__).resolve().parents[1]
EXCLUDED_DIRS = {
    ".git",
    ".idea",
    ".pytest_cache",
    ".venv",
    "__pycache__",
    "dist",
    "node_modules",
}
SENSITIVE_FILENAMES = {
    ".env",
    ".git-credentials",
    ".npmrc",
    ".pypirc",
    "authorized_keys",
    "id_ed25519",
    "id_rsa",
    "known_hosts",
}
SENSITIVE_SUFFIXES = {".key", ".p12", ".pem", ".pfx"}
PLACEHOLDER_VALUES = {
    "change_me",
    "changeme",
    "dummy",
    "example",
    "example_password",
    "finance_password",
    "local_root_password",
    "placeholder",
    "your_api_key_here",
    "your_password_here",
    "your_secret_here",
    "xxx",
}
SAFE_IPV4 = {"0.0.0.0", "127.0.0.1"}
SIMPLE_ENV_REFERENCE_RE = re.compile(
    r"^(?:\$[A-Za-z_][A-Za-z0-9_]*"
    r"|%[A-Za-z_][A-Za-z0-9_]*%"
    r"|\{[A-Za-z_][A-Za-z0-9_]*\})$"
)
BRACED_ENV_REFERENCE_RE = re.compile(
    r"^\$\{([A-Za-z_][A-Za-z0-9_]*)(?:(:?[-+?])(.*))?\}$"
)

PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("openai_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("google_api_key", re.compile(r"\bAIza[A-Za-z0-9_-]{35}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("email", re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![\w.-])")),
    ("korean_phone", re.compile(r"(?<!\d)(?:010|011|016|017|018|019)[- .]?\d{3,4}[- .]?\d{4}(?!\d)")),
    ("korean_resident_number", re.compile(r"(?<!\d)\d{6}[- ]?[1-4]\d{6}(?!\d)")),
    ("absolute_user_path", re.compile(r"(?:[A-Za-z]:\\Users\\[^\\\s]+|/Users/[^/\s]+|/home/[^/\s]+)")),
    ("aws_rds_host", re.compile(r"\b[A-Za-z0-9.-]+\.rds\.amazonaws\.com\b")),
    ("ssh_public_key", re.compile(r"\bssh-(?:rsa|ed25519)\s+[A-Za-z0-9+/=]{80,}")),
    (
        "database_url_with_credentials",
        re.compile(
            r"\b(?:mysql|mariadb|postgres(?:ql)?|mongodb|redis)"
            r"(?:\+[A-Za-z0-9]+)?://[^\s\"']+:[^\s\"']+@[^\s\"']+",
            re.IGNORECASE,
        ),
    ),
)
IPV4_RE = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
LITERAL_CREDENTIAL_RE = re.compile(
    r"^\s*(?:export\s+)?"
    r"([A-Z0-9_]*(?:PASSWORD|PASSWD|SECRET|API_KEY|ACCESS_KEY|PRIVATE_KEY|AUTH_TOKEN)[A-Z0-9_]*)"
    r"\s*[:=]\s*[\"']?([^#\"']*)",
)


@dataclass(frozen=True)
class Finding:
    kind: str
    file: str
    line: int
    value: str


def _is_excluded(path: Path) -> bool:
    return any(part in EXCLUDED_DIRS for part in path.parts)


def _looks_like_placeholder(value: str) -> bool:
    normalized = value.strip().strip('"\'').lower()
    if not normalized:
        return True
    if SIMPLE_ENV_REFERENCE_RE.fullmatch(normalized):
        return True

    env_match = BRACED_ENV_REFERENCE_RE.fullmatch(normalized)
    if env_match:
        _, operator, fallback = env_match.groups()
        if operator is None or operator in {":?", "?"}:
            return True
        return _looks_like_placeholder(fallback)

    if normalized in PLACEHOLDER_VALUES:
        return True

    # Credential-bearing example URLs are allowed only when the password
    # component itself is an explicitly recognized placeholder value.
    if "://" in normalized:
        try:
            password = urlsplit(normalized).password
        except ValueError:
            password = None
        if password is not None:
            decoded_password = unquote(password).strip()
            return _looks_like_placeholder(decoded_password)

    return False


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        try:
            return path.read_text(encoding="cp949")
        except (UnicodeDecodeError, OSError):
            return None
    except OSError:
        return None


def scan_project(root: Path = PROJECT_ROOT) -> list[Finding]:
    root = root.resolve()
    findings: list[Finding] = []

    for path in sorted(root.rglob("*")):
        if not path.is_file() or _is_excluded(path.relative_to(root)):
            continue
        relative = path.relative_to(root).as_posix()
        lower_name = path.name.lower()

        if relative == "scripts/scan_sensitive_data.py":
            continue

        if lower_name in SENSITIVE_FILENAMES or path.suffix.lower() in SENSITIVE_SUFFIXES:
            findings.append(Finding("sensitive_filename", relative, 0, path.name))
            continue

        text = _read_text(path)
        if text is None:
            continue

        for line_number, line in enumerate(text.splitlines(), start=1):
            for kind, pattern in PATTERNS:
                for match in pattern.finditer(line):
                    value = match.group(0)
                    if kind == "database_url_with_credentials" and _looks_like_placeholder(value):
                        continue
                    findings.append(Finding(kind, relative, line_number, value[:240]))

            credential_match = LITERAL_CREDENTIAL_RE.match(line)
            if credential_match:
                key, value = credential_match.groups()
                value = value.strip()
                if value and not _looks_like_placeholder(value):
                    findings.append(
                        Finding("literal_credential", relative, line_number, f"{key}={value[:200]}")
                    )

            for match in IPV4_RE.finditer(line):
                value = match.group(0)
                try:
                    octets = [int(part) for part in value.split(".")]
                except ValueError:
                    continue
                if any(part > 255 for part in octets) or value in SAFE_IPV4:
                    continue
                # SVG path data frequently contains decimal sequences that look like IPs.
                if " d=" in line or "<path" in line.lower():
                    continue
                findings.append(Finding("nonlocal_ipv4", relative, line_number, value))

    # Stable de-duplication.
    unique: list[Finding] = []
    seen: set[tuple[str, str, int, str]] = set()
    for finding in findings:
        key = (finding.kind, finding.file, finding.line, finding.value)
        if key not in seen:
            seen.add(key)
            unique.append(finding)
    return unique


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=PROJECT_ROOT)
    parser.add_argument("--json", type=Path, help="Write a JSON report to this path")
    args = parser.parse_args(list(argv) if argv is not None else None)

    findings = scan_project(args.root)
    payload = {
        "root": str(args.root.resolve()),
        "status": "PASS" if not findings else "FAIL",
        "finding_count": len(findings),
        "findings": [asdict(finding) for finding in findings],
    }
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if not findings else 1


if __name__ == "__main__":
    raise SystemExit(main())
