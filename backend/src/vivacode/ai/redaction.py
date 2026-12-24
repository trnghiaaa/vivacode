"""Strip author names, emails and secrets from student code and transcripts before any prompt.

PBI-86: every prompt that carries student code or transcripts goes through here
first, so no name, email address or leaked secret reaches an AI provider (design
section 9, "Secrets"; section 15, "Data we collect").
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping

from vivacode.errors import redact_sensitive_text

_MIN_NAME_LENGTH = 3
_NOREPLY_PREFIX_RE = re.compile(r"^\d+\+(.+)$")
_TOKEN_SPLIT_RE = re.compile(r"[\s._-]+")

# Common programming keywords, builtins, math functions, and variable names
# that must never be turned into "the author" when expanding name parts or
# email local parts.
_COMMON_IDENTIFIERS: frozenset[str] = frozenset(
    {
        "abs",
        "add",
        "admin",
        "all",
        "and",
        "any",
        "api",
        "app",
        "arg",
        "args",
        "array",
        "async",
        "auth",
        "auto",
        "await",
        "base",
        "bin",
        "bit",
        "body",
        "bool",
        "break",
        "buf",
        "build",
        "byte",
        "bytes",
        "cache",
        "call",
        "case",
        "catch",
        "char",
        "check",
        "child",
        "class",
        "clean",
        "clear",
        "click",
        "close",
        "code",
        "col",
        "cols",
        "color",
        "comp",
        "conf",
        "config",
        "const",
        "copy",
        "core",
        "cos",
        "count",
        "ctx",
        "cur",
        "curr",
        "data",
        "date",
        "day",
        "days",
        "debug",
        "def",
        "default",
        "del",
        "delete",
        "demo",
        "dep",
        "deps",
        "desc",
        "dev",
        "dict",
        "diff",
        "dir",
        "dirs",
        "dist",
        "div",
        "doc",
        "docs",
        "done",
        "drop",
        "dst",
        "dummy",
        "dump",
        "edge",
        "edit",
        "elem",
        "elif",
        "else",
        "email",
        "emit",
        "empty",
        "end",
        "enum",
        "env",
        "err",
        "error",
        "eval",
        "event",
        "exec",
        "exit",
        "exp",
        "export",
        "ext",
        "fail",
        "false",
        "fetch",
        "field",
        "file",
        "files",
        "fill",
        "filter",
        "final",
        "find",
        "first",
        "fix",
        "flag",
        "flags",
        "float",
        "floor",
        "flow",
        "flush",
        "fmt",
        "for",
        "form",
        "format",
        "frame",
        "free",
        "from",
        "full",
        "func",
        "get",
        "git",
        "global",
        "grade",
        "graph",
        "grid",
        "group",
        "guard",
        "has",
        "hash",
        "head",
        "header",
        "heap",
        "help",
        "hex",
        "hide",
        "high",
        "hint",
        "home",
        "hook",
        "host",
        "hour",
        "html",
        "http",
        "https",
        "icon",
        "ids",
        "idx",
        "img",
        "import",
        "index",
        "info",
        "init",
        "inner",
        "input",
        "int",
        "into",
        "item",
        "items",
        "iter",
        "java",
        "job",
        "jobs",
        "join",
        "json",
        "jwt",
        "keep",
        "key",
        "keys",
        "kind",
        "label",
        "lang",
        "last",
        "left",
        "len",
        "let",
        "level",
        "lib",
        "limit",
        "line",
        "lines",
        "link",
        "list",
        "load",
        "local",
        "lock",
        "log",
        "login",
        "logs",
        "long",
        "loop",
        "low",
        "mail",
        "main",
        "make",
        "map",
        "mark",
        "match",
        "math",
        "max",
        "mean",
        "mem",
        "menu",
        "merge",
        "meta",
        "method",
        "mic",
        "mid",
        "min",
        "mix",
        "mock",
        "mod",
        "mode",
        "model",
        "month",
        "move",
        "msg",
        "mute",
        "name",
        "names",
        "nan",
        "nav",
        "net",
        "new",
        "next",
        "nil",
        "node",
        "nodes",
        "none",
        "norm",
        "not",
        "note",
        "now",
        "null",
        "num",
        "nums",
        "obj",
        "oct",
        "off",
        "old",
        "one",
        "open",
        "opt",
        "opts",
        "order",
        "org",
        "out",
        "outer",
        "owner",
        "pack",
        "pad",
        "page",
        "pair",
        "panel",
        "param",
        "parse",
        "part",
        "pass",
        "patch",
        "path",
        "paths",
        "pause",
        "pay",
        "pdf",
        "peek",
        "per",
        "perm",
        "pick",
        "pid",
        "pin",
        "ping",
        "pipe",
        "pkg",
        "plan",
        "play",
        "plot",
        "point",
        "poll",
        "pool",
        "pop",
        "port",
        "pos",
        "post",
        "pow",
        "pre",
        "prev",
        "price",
        "print",
        "priv",
        "prob",
        "proc",
        "prod",
        "prop",
        "props",
        "proto",
        "pub",
        "pull",
        "push",
        "put",
        "query",
        "queue",
        "quit",
        "rand",
        "range",
        "rank",
        "rate",
        "ratio",
        "raw",
        "read",
        "ready",
        "real",
        "rec",
        "rect",
        "red",
        "ref",
        "refs",
        "regex",
        "rel",
        "rem",
        "ren",
        "repo",
        "req",
        "res",
        "reset",
        "rest",
        "ret",
        "retry",
        "rev",
        "right",
        "role",
        "roles",
        "root",
        "round",
        "route",
        "row",
        "rows",
        "rule",
        "rules",
        "run",
        "runs",
        "safe",
        "salt",
        "same",
        "save",
        "scale",
        "scan",
        "schema",
        "scope",
        "score",
        "sec",
        "secs",
        "seed",
        "seek",
        "self",
        "send",
        "sent",
        "sep",
        "seq",
        "serve",
        "set",
        "sets",
        "sha",
        "shape",
        "share",
        "shift",
        "short",
        "show",
        "side",
        "sign",
        "sin",
        "site",
        "size",
        "skip",
        "sleep",
        "slice",
        "slot",
        "slots",
        "slow",
        "slug",
        "smtp",
        "snap",
        "sort",
        "span",
        "spec",
        "split",
        "sql",
        "sqrt",
        "src",
        "ssh",
        "ssl",
        "stack",
        "stage",
        "star",
        "start",
        "stat",
        "state",
        "stats",
        "std",
        "step",
        "steps",
        "stop",
        "store",
        "str",
        "strip",
        "style",
        "sub",
        "sum",
        "super",
        "swap",
        "sync",
        "sys",
        "tab",
        "table",
        "tabs",
        "tag",
        "tags",
        "tail",
        "take",
        "tan",
        "tar",
        "task",
        "tasks",
        "tax",
        "tcp",
        "team",
        "teams",
        "temp",
        "term",
        "test",
        "tests",
        "text",
        "the",
        "then",
        "this",
        "throw",
        "tick",
        "tile",
        "time",
        "timer",
        "title",
        "tls",
        "tmp",
        "todo",
        "token",
        "tool",
        "top",
        "total",
        "trace",
        "track",
        "tree",
        "trim",
        "true",
        "try",
        "ttl",
        "tuple",
        "turn",
        "turns",
        "two",
        "txt",
        "type",
        "types",
        "udp",
        "uid",
        "uint",
        "undef",
        "union",
        "uniq",
        "unit",
        "units",
        "unix",
        "unset",
        "until",
        "uri",
        "url",
        "urls",
        "use",
        "used",
        "user",
        "users",
        "utc",
        "utf",
        "util",
        "utils",
        "uuid",
        "val",
        "valid",
        "vals",
        "value",
        "var",
        "vars",
        "vec",
        "ver",
        "view",
        "views",
        "viva",
        "vivas",
        "void",
        "wait",
        "walk",
        "warn",
        "watch",
        "web",
        "week",
        "where",
        "while",
        "white",
        "who",
        "width",
        "win",
        "with",
        "word",
        "words",
        "work",
        "world",
        "wrap",
        "write",
        "xml",
        "yaml",
        "year",
        "yes",
        "yield",
        "zero",
        "zip",
        "zone",
    }
)

_PEM_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
)
_PEM_HEADER_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_KNOWN_API_KEY_RE = re.compile(
    r"\b(?:"
    r"sk-[A-Za-z0-9_-]{16,}|"
    r"gsk_[A-Za-z0-9_-]{16,}|"
    r"AIza[0-9A-Za-z_-]{20,}|"
    r"AKIA[0-9A-Z]{16}|"
    r"xox[baprs]-[0-9A-Za-z-]{10,}"
    r")\b"
)
_API_KEY_KV_RE = re.compile(
    r"(?i)(\b[A-Za-z0-9_.-]{0,64}(?:api[_-]?key|access[_-]?key|private[_-]?key|"
    r"client[_-]?secret|signing[_-]?key)[A-Za-z0-9_.-]{0,64}\s{0,8}[=:]\s{0,8})"
    r"(?:\"[^\r\n\"]{1,1024}\"|'[^\r\n']{1,1024}'|[^\s,;\"'\r\n]{1,1024})"
)


def _strip_accents(value: str) -> str:
    """Fold Unicode accents (and Vietnamese đ/Đ) so ASCII comments still match."""
    translated = value.replace("đ", "d").replace("Đ", "D")
    normalized = unicodedata.normalize("NFKD", translated)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def _is_safe_part(term: str) -> bool:
    """Reject parts that are too short, pure numbers, or common code identifiers."""
    if len(term) < _MIN_NAME_LENGTH:
        return False
    if term.isdigit():
        return False
    return term.casefold() not in _COMMON_IDENTIFIERS


def _expand_author_terms(names: Iterable[str]) -> set[str]:
    """Expand full names, name parts, accent-folded variants, and email/noreply usernames."""
    terms: set[str] = set()
    for raw in names:
        cleaned = raw.strip()
        if not cleaned:
            continue

        candidates: list[str] = []
        if "@" in cleaned:
            local = cleaned.split("@", 1)[0].strip()
            noreply = _NOREPLY_PREFIX_RE.match(local)
            if noreply:
                local = noreply.group(1)
            if local:
                candidates.append(local)
        else:
            candidates.append(cleaned)

        for candidate in candidates:
            variants = {candidate}
            folded = _strip_accents(candidate)
            if folded:
                variants.add(folded)

            for variant in variants:
                # Keep full multi-word names even if an individual part is short
                # (for example "An Nguyen" still matches as a full name).
                if " " in variant and len(variant) >= _MIN_NAME_LENGTH or _is_safe_part(variant):
                    terms.add(variant)

                for part in _TOKEN_SPLIT_RE.split(variant):
                    if _is_safe_part(part):
                        terms.add(part)
    return terms


def _name_pattern(names: Iterable[str]) -> re.Pattern[str] | None:
    """One case-insensitive, whole-word pattern matching any author name, part,
    or Git username, longest first."""
    escaped = sorted(
        (re.escape(term) for term in _expand_author_terms(names)),
        key=len,
        reverse=True,
    )
    if not escaped:
        return None
    return re.compile(r"\b(?:" + "|".join(escaped) + r")\b", re.IGNORECASE)


def redact_code_text(text: str, *, author_names: Iterable[str] = ()) -> str:
    """Mask emails, API keys, secrets, and known author names in student text."""
    return _redact_with_pattern(text, _name_pattern(author_names))


def _redact_with_pattern(text: str, pattern: re.Pattern[str] | None) -> str:
    """Redact one piece of text with an already-built author-name pattern."""
    redacted = _PEM_BLOCK_RE.sub("[REDACTED_PRIVATE_KEY]", text)
    redacted = _PEM_HEADER_RE.sub("[REDACTED_PRIVATE_KEY]", redacted)
    redacted = _KNOWN_API_KEY_RE.sub("[REDACTED_API_KEY]", redacted)
    redacted = _API_KEY_KV_RE.sub(r"\1[REDACTED]", redacted)
    redacted = redact_sensitive_text(redacted)
    if pattern is not None:
        redacted = pattern.sub("the author", redacted)
    return redacted


def redact_source_content(content: str, *, author_names: Iterable[str] = ()) -> str:
    """Redact a full source file line-by-line while preserving exact line count."""
    pattern = _name_pattern(author_names)
    return "\n".join(_redact_with_pattern(line, pattern) for line in content.splitlines())


def redact_hotspot_payload(
    hotspots: list[Mapping[str, object]],
    *,
    author_names: Iterable[str] = (),
) -> list[dict[str, object]]:
    """Redact every code line of a hot-spot payload before it reaches an AI prompt.

    Each hotspot's numbered `lines` (or a plain `snippet`) is replaced with a
    redacted copy; every other field (file path, line numbers) is kept as is.
    """
    pattern = _name_pattern(author_names)
    redacted: list[dict[str, object]] = []
    for hotspot in hotspots:
        updated = dict(hotspot)
        lines = updated.get("lines")
        if isinstance(lines, Mapping):
            updated["lines"] = {
                number: _redact_with_pattern(str(line), pattern) for number, line in lines.items()
            }
        elif "snippet" in updated:
            updated["snippet"] = _redact_with_pattern(str(updated["snippet"]), pattern)
        redacted.append(updated)
    return redacted
