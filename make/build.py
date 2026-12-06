"""Builds make/qoldiq_make.py: one self-contained script for Make's Code module ("Run code").

Make runs a script with its inputs in an `input` dict and takes the value of a top-level
`return` as the module's output; only the standard library and requests are available there.
The script carries the qoldiq modules it needs as text and loads them as a package, so Make runs
exactly the code the tests check. Change the code in qoldiq/, then rebuild:

    python make/build.py          # writes make/qoldiq_make.py and make/qoldiq_make_min.py
    python make/build.py --check  # exit 1 if either file is out of date (the tests check this too)

qoldiq_make_min.py is the same code packed (zlib + base64): a fallback in case Make's code
field refuses the readable script for its size.
"""
from __future__ import annotations

import base64
import hashlib
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "make" / "qoldiq_make.py"
OUT_MIN = ROOT / "make" / "qoldiq_make_min.py"

# In import order: each module only imports modules above it.
MODULES = [
    ("qoldiq", "qoldiq/__init__.py", True),
    ("qoldiq.models", "qoldiq/models.py", False),
    ("qoldiq.engine", "qoldiq/engine.py", False),
    ("qoldiq.fmt", "qoldiq/fmt.py", False),
    ("qoldiq.tools", "qoldiq/tools.py", False),
    ("qoldiq.prompt", "qoldiq/prompt.py", False),
    ("qoldiq.botcore", "qoldiq/botcore.py", False),
    ("qoldiq.sheets", "qoldiq/sheets.py", False),
    # The real sources/__init__.py imports config (python-dotenv); Make needs only moysklad.py.
    ("qoldiq.sources", None, True),
    ("qoldiq.sources.moysklad", "qoldiq/sources/moysklad.py", False),
    ("qoldiq.agent_http", "qoldiq/agent_http.py", False),
    ("qoldiq.tg", "qoldiq/tg.py", False),
    ("qoldiq.make_app", "qoldiq/make_app.py", False),
]

HEAD = '''\
# Qoldiq agenti: Make "Make Code > Run code" moduli uchun skript (Python 3.12).
# Bu faylni make/build.py yig'adi. Qo'lda o'zgartirmang: kod qoldiq/ papkasida o'zgartiriladi,
# testlardan o'tadi va qayta yig'iladi. Ichida botning o'sha modullari matn sifatida turibdi.
# Build: {build}{note}
import base64
import sys
import textwrap
import types
import zlib

BUILD = "{build}"
PACKED = {packed}

_MODULES = [
'''

TAIL = '''\
]


def _load_qoldiq():
    for name, is_package, source in _MODULES:
        module = types.ModuleType(name)
        module.__file__ = "<" + name + ">"
        module.__package__ = name if is_package else name.rpartition(".")[0]
        if is_package:
            module.__path__ = []
        sys.modules[name] = module
        parent, _, child = name.rpartition(".")
        if parent:
            setattr(sys.modules[parent], child, module)
        if PACKED:
            source = zlib.decompress(base64.b64decode(source)).decode("utf-8")
        else:  # dedent: in case the runner indents the script to wrap it in a function
            source = textwrap.dedent(source)
        exec(compile(source, module.__file__, "exec"), module.__dict__)
    return sys.modules["qoldiq.make_app"]


return _load_qoldiq().run(input)
'''


def source_of(path: str | None, name: str) -> str:
    if path is None:
        return f'"""{name}: package (only the modules the Make version needs)."""\n'
    text = (ROOT / path).read_text(encoding="utf-8")
    if "'''" in text:
        raise SystemExit(f"{path} contains ''' and cannot be embedded in a raw string")
    if text.rstrip("\n").endswith("\\"):
        raise SystemExit(f"{path} ends with a backslash")
    return text


def _packed(src: str) -> str:
    data = base64.b64encode(zlib.compress(src.encode("utf-8"), 9)).decode("ascii")
    chunks = [data[i:i + 96] for i in range(0, len(data), 96)]
    return "(\n" + "".join(f'        "{c}"\n' for c in chunks) + "    )"


def build(packed: bool = False) -> str:
    parts = [(name, source_of(path, name), is_package) for name, path, is_package in MODULES]
    digest = hashlib.sha256("".join(name + src for name, src, _ in parts).encode()).hexdigest()[:12]
    if packed:
        body = "".join(f"    ({name!r}, {is_package}, {_packed(src)}),\n" for name, src, is_package in parts)
        note = "\n# Siqilgan nusxa (zlib + base64): qoldiq_make.py bilan aynan bir xil kod, faqat hajmi kichik."
    else:
        body = "".join(f"    ({name!r}, {is_package}, r'''\n{src}'''),\n" for name, src, is_package in parts)
        note = ""
    return HEAD.format(build=digest, note=note, packed=packed) + body + TAIL


def main() -> None:
    outputs = {OUT: build(), OUT_MIN: build(packed=True)}
    if "--check" in sys.argv:
        stale = [p.name for p, text in outputs.items() if not p.exists() or p.read_text(encoding="utf-8") != text]
        if stale:
            raise SystemExit(f"out of date: {', '.join(stale)}: run python make/build.py")
        print("make/qoldiq_make.py and make/qoldiq_make_min.py are up to date")
        return
    for path, text in outputs.items():
        path.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {path.relative_to(ROOT)}: {len(text) // 1024} KB")


if __name__ == "__main__":
    main()
