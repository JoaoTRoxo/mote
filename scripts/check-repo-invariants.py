#!/usr/bin/env python3
"""Check what AGENTS.md asks of Mote's code and the compiler can't see.

It reads the source as text, without types, so it only knows the forms Mote
uses; REVIEW.md has what's left for a person to look at.
"""

import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

CHAR = r"'(?:\\(?:x[0-9a-fA-F]{2}|u\{[^}]*\}|.)|[^\\'\n])'"
STRING = r'\b(?:br|cr|r)(?P<h>#*)".*?"(?P=h)|(?:\b[bc])?"(?:\\.|[^"\\])*"'
COMMENT = r"//[^\n]*|/\*.*?\*/"
TOKEN_RE = re.compile(f"(?P<comment>{COMMENT})|{STRING}|{CHAR}", re.S)

TLS_OPTION_RE = re.compile(r'"tls-verify"(?:\s*,\s*"(?P<value>[^"]*)")?')

SECRET = r"(?:access_token|token|cookie|password|secret|auth_header|mpv_header)"
OUTPUT_RE = re.compile(
    r"\b(?:e?print(?:ln)?|write(?:ln)?|dbg|g_\w+)!\s*(?=\()"
    r"|\b(?:Err|map_err|toast|show_error|print_literal|printerr_literal)\s*(?=\()"
)
SECRET_RE = re.compile(rf"\b{SECRET}\b")
SECRET_CAPTURE_RE = re.compile(rf"\{{{SECRET}\b")
SECRET_HEADER_RE = re.compile(r'"(?:Authorization|Cookie)"', re.I)
TOKEN_IN_URL_RE = re.compile(r"\bapi_?key\b", re.I)
MPV_HEADER_RE = re.compile(r"\.\s*mpv_header\s*\(")
MPV_HEADER_OPTION_RE = re.compile(
    r'"http-header-fields"\s*,\s*&\s*\w+\s*\.\s*mpv_header\s*\('
)

CLIENT_METHOD_RE = re.compile(r"\bpub fn (\w+)\(\s*&self[^{;]*?\)\s*->\s*Result<")
WORKER_RE = re.compile(r"\b(?P<name>spawn_blocking|run|run_result)\s*(?=\()")
CLIENT_FN_RE = re.compile(r"\bfn \w+\([^{;]*?\b(?:api|seerr)::Client\b[^{;]*\{")
WAIT_RE = re.compile(r"\b(?:thread::sleep|block_on|recv_blocking|send_blocking)\s*\(")

BODY_RE = re.compile(
    r"\bfn\s+\w+[^{;]*\{|(?P<closure>\|[^|{};]*\|)\s*(?:->[^{;]*)?\{"
)
RENDERER_NEW_RE = re.compile(r"\bRenderer::new\s*\(")
DROPPED = r"\s*\.\s*(?:(?:borrow_mut\(\)\s*\.\s*)?take\(\)|borrow_mut\(\)\s*=\s*None)"
RENDERER_DROP_RE = re.compile(rf"\brenderer{DROPPED}")
MPV_DROP_RE = re.compile(rf"\bmpv{DROPPED}")

CFG_RE = re.compile(r"#\[cfg(?=\()")
UNIX_ONLY_RE = re.compile(
    r"\bstd::os::(?:unix|linux|fd)\b"
    r"|\b(?:glib|gio)::[Uu]nix\w*"
    r"|\bgdk_(?:wayland|x11)_\w+"
    r"|\bgdk4?_?(?:wayland|x11)::"
    r"|\begl[A-Z]\w+"
    r"|\blibc::(?:dlopen|dlsym|mallopt|malloc_trim|kill|fork|mmap|getuid|geteuid)\b"
)

IGNORED_TEST_RE = re.compile(r"#\[\s*ignore\b")
ACTION_RE = re.compile(r"^\s*(?:-\s+)?uses:\s*(?P<ref>\S+)")
PINNED_ACTION_RE = re.compile(r"^(?:\./\S+|[^@\s]+@[0-9a-f]{40})$")

Span = tuple[int, int]


def blank(text: str) -> str:
    return re.sub(r"[^\n]", " ", text)


def closing(code: str, start: int) -> int:
    """Where the bracket opened at `start` closes."""
    depth = 0
    for at in range(start, len(code)):
        if code[at] in "([{":
            depth += 1
        elif code[at] in ")]}":
            depth -= 1
            if depth == 0:
                return at
    return len(code)


def arguments(code: str, start: int) -> list[Span]:
    """The arguments between the bracket at `start` and where it closes."""
    end = closing(code, start)
    spans, depth, begin = [], 0, start + 1
    for at in range(start + 1, end):
        if code[at] in "([{":
            depth += 1
        elif code[at] in ")]}":
            depth -= 1
        elif code[at] == "," and depth == 0:
            spans.append((begin, at))
            begin = at + 1
    return [*spans, (begin, end)]


def inside(at: int, spans: list[Span]) -> bool:
    return any(start <= at < end for start, end in spans)


@dataclass
class Source:
    """A Rust file, its comments (`text`) and also its strings (`code`) blanked
    out, with everything else where it was."""

    path: str
    raw: str

    @cached_property
    def text(self) -> str:
        return TOKEN_RE.sub(lambda m: blank(m[0]) if m["comment"] else m[0], self.raw)

    @cached_property
    def code(self) -> str:
        return TOKEN_RE.sub(lambda m: blank(m[0]), self.raw)

    def at(self, offset: int) -> str:
        return f"{self.path}:{self.raw.count(chr(10), 0, offset) + 1}"


def check_tls(sources: list[Source]) -> Iterator[str]:
    """mpv takes any certificate unless told otherwise; ureq checks them."""
    options = 0
    for source in sources:
        for option in TLS_OPTION_RE.finditer(source.text):
            options += 1
            if option["value"] != "yes":
                yield f'{source.at(option.start())}: "tls-verify" has to be "yes"'
        for off in re.finditer(r"\bdisable_verification\b", source.code):
            yield f"{source.at(off.start())}: certificates have to be checked"
    if not options:
        yield 'src: nothing sets mpv\'s "tls-verify" to "yes"'


def check_credentials(sources: list[Source]) -> Iterator[str]:
    """The Jellyfin token and Seerr's cookie go only to their own server."""
    for source in sources:
        for output in OUTPUT_RE.finditer(source.code):
            start, end = output.end(), closing(source.code, output.end())
            if SECRET_RE.search(source.code, start, end) or SECRET_CAPTURE_RE.search(
                source.text, start, end
            ):
                yield (
                    f"{source.at(output.start())}: a token, cookie or password in"
                    " output or an error message"
                )
        for name in TOKEN_IN_URL_RE.finditer(source.text):
            # Takes them out of mpv's log
            if source.path == "src/mpv/log.rs":
                continue
            yield (
                f"{source.at(name.start())}: the token goes in a header, never in an"
                " address"
            )
        if source.path == "src/api.rs" or source.path.startswith("src/seerr/"):
            continue
        for header in SECRET_HEADER_RE.finditer(source.text):
            yield (
                f"{source.at(header.start())}: only src/api.rs and src/seerr send"
                f" {header[0]}"
            )
        allowed = [m.span() for m in MPV_HEADER_OPTION_RE.finditer(source.text)]
        for use in MPV_HEADER_RE.finditer(source.code):
            if not inside(use.start(), allowed):
                yield (
                    f"{source.at(use.start())}: mpv gets the token only through"
                    ' "http-header-fields"'
                )


def worker_spans(code: str) -> list[Span]:
    """What runs on a worker thread: the work given to spawn_blocking, run and
    run_result (there or by name), and functions that are given a client."""
    spans = [
        (m.start(), closing(code, m.end() - 1)) for m in CLIENT_FN_RE.finditer(code)
    ]
    for call in WORKER_RE.finditer(code):
        args = arguments(code, call.end())
        position = 0 if call["name"] == "spawn_blocking" else 1
        if position >= len(args):
            continue
        start, end = args[position]
        spans.append((start, end))
        name = code[start:end].strip()
        if re.fullmatch(r"\w+", name):
            closure = re.compile(rf"\blet {name} = (?:move )?\|[^|]*\|\s*(?=\{{)")
            bound = [m for m in closure.finditer(code, 0, call.start())]
            if bound:
                spans.append((bound[-1].start(), closing(code, bound[-1].end())))
    return spans


def check_main_thread(sources: list[Source]) -> Iterator[str]:
    """The clients block, so the UI calls them on worker threads."""
    methods = {"sign_out"}
    for source in sources:
        if source.path == "src/api.rs" or source.path.startswith("src/seerr/"):
            methods.update(CLIENT_METHOD_RE.findall(source.code))
    call_re = re.compile(
        r"(?:\b(?:client|c|j|jellyfin|seerr)|\bclient\(\)\??)"
        rf"\s*\.\s*(?:{'|'.join(sorted(methods))})\s*\("
        r"|\bseerr::(?:sign_in|find)\s*\("
    )
    for source in sources:
        workers = worker_spans(source.code)
        if source.path.startswith("src/ui/"):
            for call in call_re.finditer(source.code):
                if not inside(call.start(), workers):
                    yield (
                        f"{source.at(call.start())}: a blocking call on the main"
                        " thread: use ui::run, ui::run_result or gio::spawn_blocking"
                    )
        for wait in WAIT_RE.finditer(source.code):
            if not inside(wait.start(), workers):
                yield (
                    f"{source.at(wait.start())}: wait for the event or a glib timeout,"
                    " not by blocking the thread"
                )


def enclosing(code: str, at: int) -> tuple[Span | None, Span | None]:
    """The function around `at`, and the outermost closure in it around `at`."""
    function = closure = None
    for body in BODY_RE.finditer(code, 0, at):
        span = (body.end() - 1, closing(code, body.end() - 1))
        if not inside(at, [span]):
            continue
        if not body["closure"]:
            function, closure = span, None
        elif closure is None:
            closure = span
    return function, closure


def check_render_context(sources: list[Source]) -> Iterator[str]:
    """mpv's render context needs the GLArea's OpenGL context current when it's
    made and freed, and has to go before its Mpv."""
    made = freed = ended = 0
    for source in sources:
        code = source.code
        if not source.path.startswith("src/ui/"):
            continue
        new = list(RENDERER_NEW_RE.finditer(code))
        drops = list(RENDERER_DROP_RE.finditer(code))
        made, freed = made + len(new), freed + len(drops)
        for use in [*new, *drops]:
            function, closure = enclosing(code, use.start())
            start, end = closure or function or (0, 0)
            if "make_current()" not in code[start:end]:
                yield (
                    f"{source.at(use.start())}: mpv's render context made or freed"
                    " without the GLArea's make_current()"
                )
        for drop in MPV_DROP_RE.finditer(code):
            ended += 1
            function, _ = enclosing(code, drop.start())
            start = function[0] if function else 0
            if not any(start < d.start() < drop.start() for d in drops):
                yield (
                    f"{source.at(drop.start())}: the Renderer has to be dropped before"
                    " its Mpv"
                )
    if not (made and freed and ended):
        yield (
            "src/ui: found no Renderer made, Renderer dropped or Mpv dropped; if the"
            " player changed form, update check_render_context"
        )


def on_windows(predicate: str) -> bool | None:
    """Whether a cfg predicate holds on Windows; None when it can be either."""
    predicate = predicate.strip()
    if group := re.fullmatch(r"(all|any|not)\s*(\(.*\))", predicate, re.S):
        inner = group[2]
        parts = [inner[start:end] for start, end in arguments(inner, 0)]
        values = [on_windows(part) for part in parts if part.strip()]
        if group[1] == "not":
            return None if values[0] is None else not values[0]
        decisive = group[1] == "any"
        if decisive in values:
            return decisive
        return None if None in values else not decisive
    if system := re.fullmatch(r'target_(?:os|family)\s*=\s*"(\w+)"', predicate):
        return system[1] == "windows"
    return {"unix": False, "windows": True}.get(predicate)


def item_end(code: str, start: int) -> int:
    """Where the item, statement or block that begins at `start` ends."""
    at = start
    while at < len(code):
        if code[at] in "([{":
            opened = code[at]
            at = closing(code, at)
            if opened == "{":
                return at + 1
        elif code[at] in ")]};":
            return at
        at += 1
    return at


def check_unix_only(sources: list[Source]) -> Iterator[str]:
    """CI on Linux doesn't see that Windows lacks these: its own job does."""
    left_out: dict[str, list[Span]] = {}
    modules: list[str] = []
    for source in sources:
        spans = left_out[source.path] = []
        for cfg in CFG_RE.finditer(source.code):
            end = closing(source.code, cfg.end())
            if on_windows(source.text[cfg.end() + 1 : end]) is not False:
                continue
            start = closing(source.code, cfg.start() + 1) + 1
            spans.append((start, item_end(source.code, start)))
            module = re.search(r"\bmod (\w+)\s*$", source.code[slice(*spans[-1])])
            if module:
                file = Path(source.path)
                top = file.name in ("main.rs", "lib.rs", "mod.rs")
                folder = file.parent if top else file.with_suffix("")
                modules.append((folder / module[1]).as_posix())
    gated = tuple(part for module in modules for part in (f"{module}.rs", f"{module}/"))
    for source in sources:
        if source.path.startswith(gated):
            continue
        for name in UNIX_ONLY_RE.finditer(source.code):
            if not inside(name.start(), left_out[source.path]):
                yield (
                    f"{source.at(name.start())}: {name[0]} isn't on Windows: keep it"
                    " behind a Unix cfg"
                )


def check_ignored_tests(sources: list[Source]) -> Iterator[str]:
    for source in sources:
        for ignored in IGNORED_TEST_RE.finditer(source.code):
            yield f"{source.at(ignored.start())}: fix the test, don't ignore it"


def check_workflow_pins(workflows: list[Path]) -> Iterator[str]:
    """A tag can be moved to other code, a commit can't."""
    for path in workflows:
        for number, line in enumerate(path.read_text("utf-8").splitlines(), start=1):
            action = ACTION_RE.match(line)
            if action and not PINNED_ACTION_RE.match(action["ref"]):
                yield (
                    f"{path.relative_to(ROOT)}:{number}: pin {action['ref']} to a full"
                    " commit SHA"
                )


def main() -> int:
    sources = [
        Source(path.relative_to(ROOT).as_posix(), path.read_text("utf-8"))
        for path in sorted((ROOT / "src").rglob("*.rs"))
    ]
    workflows = sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))
    errors = [
        *check_tls(sources),
        *check_credentials(sources),
        *check_main_thread(sources),
        *check_render_context(sources),
        *check_unix_only(sources),
        *check_ignored_tests(sources),
        *check_workflow_pins(workflows),
    ]
    for error in errors:
        print(f"error: {error}", file=sys.stderr)
    if errors:
        return 1
    print(
        f"repo-invariants check: {len(sources)} Rust files and {len(workflows)}"
        " workflows checked"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
