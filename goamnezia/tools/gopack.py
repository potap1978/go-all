#!/usr/bin/env python3
"""goAmnezia pro — компонент для goInstaller (ТЗ установки выходного узла, К5.3): gopack.json, gopack.sha256 и
тексты условий использования docs/terms.{ru,en}.txt.

  python3 tools/gopack.py --write   пересобрать все четыре файла
  python3 tools/gopack.py --check   свежие ли они (тест tests/test_key_install_dryrun.sh); 0 — да, 1 — нет

Компонент — ровно файлы из gopack.sha256 (К5.3): загрузчик bootstrap.sh, его списки FILES и FILES_OPTIONAL (то, что
ставится на ноду), gopack.json и тексты условий. Тесты и документация в компонент не входят. Тексты условий — те же
строки словаря, что показывает мастер установки (show_disclaimer в lib/common.sh), в том же порядке: узел показывает
их пользователю перед галочкой «принимаю» (К3.4 terms).
"""
import hashlib
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Режимы и возможности, которые ставятся по ключу (решение заказчика 10.11; lite_site и pro — EXIT-NODE-KEY-2: сайт
# из <pkg_dir>/site-template, домен, сертификат, панель).
MODES = ["lite", "lite_site", "pro"]
FEATURES = ["family6"]
# Действия моста сверх установки и отката (ТЗ U1 + безголовое обновление goinstall-mcp): выдача и удаление выходов
# на стоящем продукте и --action=upgrade. Список статический: gopack.json — неизменяемый файл поставки с суммами.
CAPS = ["key-user-add", "key-user-del", "upgrade"]
CONTRACT = [1]
TERMS = {"ru": "docs/terms.ru.txt", "en": "docs/terms.en.txt"}

# Порядок и группы — как в show_disclaimer (lib/common.sh): заголовок, вступление, три раздела, примечание.
TERMS_LAYOUT = [
    ["disclaimer_title"],
    ["disclaimer_intro"],
    ["disclaimer_uses_header", "disclaimer_uses_1", "disclaimer_uses_2", "disclaimer_uses_3", "disclaimer_uses_4"],
    ["disclaimer_legal_header", "disclaimer_legal_1", "disclaimer_legal_2", "disclaimer_legal_3",
     "disclaimer_legal_4"],
    ["disclaimer_prohibited_header", "disclaimer_prohibited_1", "disclaimer_prohibited_2",
     "disclaimer_prohibited_3"],
    ["disclaimer_anonymity_note"],
]


def read_array(text, name):
    """Массив NAME=( "a" "b" ) из bootstrap.sh — тот же разбор, что у tests/check_bootstrap_files.py."""
    m = re.search(r'^%s=\(\s*(.*?)^\)' % re.escape(name), text, re.S | re.M)
    if not m:
        return []
    out = []
    for line in m.group(1).splitlines():
        line = line.split('#', 1)[0].strip()
        if line:
            out.extend(re.findall(r'"([^"]+)"', line))
    return out


def version():
    m = re.search(r'^GOAMNEZIA_VERSION="([0-9][0-9A-Za-z.+-]*)"', (ROOT / "lib/common.sh").read_text("utf-8"), re.M)
    if not m:
        raise SystemExit("gopack: нет GOAMNEZIA_VERSION в lib/common.sh")
    return m.group(1)


def dictionary(lang):
    out = {}
    for ln in (ROOT / ("lib/lang/%s.sh" % lang)).read_text("utf-8").splitlines():
        m = re.match(r'^I18N\[([a-z0-9_]+)\]="(.*)"\s*$', ln)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def terms_text(lang):
    d = dictionary(lang)
    blocks = []
    for group in TERMS_LAYOUT:
        lines = []
        for key in group:
            v = d.get(key)
            if not v or any(c in v for c in '\\$`"'):
                raise SystemExit("gopack: строки %s нет в lib/lang/%s.sh или в ней знаки подстановки" % (key, lang))
            lines.append(v)
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + "\n"


def gopack_json():
    data = {"gopack": 1, "id": "goamnezia", "version": version(), "contract": CONTRACT, "entry": "bootstrap.sh",
            "modes": MODES, "features": FEATURES, "caps": CAPS, "terms": TERMS, "deps": []}
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n"


def component_files():
    text = (ROOT / "bootstrap.sh").read_text("utf-8")
    files = read_array(text, "FILES") + read_array(text, "FILES_OPTIONAL")
    if not files:
        raise SystemExit("gopack: не разобраны FILES=() в bootstrap.sh")
    # gopack.sha256 загрузчик тоже раскладывает (FILES_OPTIONAL, Н-73), но сам себя список не перечисляет: goInstaller
    # такой список отвергает (gopack_sums_ok).
    return sorted(set(["bootstrap.sh", "gopack.json"] + list(TERMS.values()) + files) - {"gopack.sha256"})


def component_bytes(rel):
    """Байты файла компонента в том виде, как они лежат в git (LF), независимо от EOL рабочего дерева.
    На Windows checkout с core.autocrlf=true даёт CRLF; в репозиторий и в gopack.sha256 идёт LF."""
    return (ROOT / rel).read_bytes().replace(b"\r\n", b"\n")


def expected():
    """{путь: байты} — что должно лежать в репозитории (gopack.sha256 считается по готовым остальным)."""
    out = {"gopack.json": gopack_json().encode("utf-8")}
    for lang, rel in TERMS.items():
        out[rel] = terms_text(lang).encode("utf-8")
    lines = []
    for rel in component_files():
        data = out.get(rel)
        if data is None:
            p = ROOT / rel
            if not p.is_file():
                raise SystemExit("gopack: нет файла компонента %s" % rel)
            data = component_bytes(rel)
        lines.append("%s  %s\n" % (hashlib.sha256(data).hexdigest(), rel))
    out["gopack.sha256"] = "".join(lines).encode("ascii")
    return out


def main(argv):
    if argv not in (["--write"], ["--check"]):
        sys.stderr.write(__doc__)
        return 64
    want = expected()
    if argv == ["--write"]:
        for rel, data in want.items():
            p = ROOT / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        print("gopack: записано %s" % ", ".join(sorted(want)))
        return 0
    stale = [rel for rel, data in sorted(want.items())
             if not (ROOT / rel).is_file() or component_bytes(rel) != data]
    if stale:
        print("✗ gopack устарел: %s — python3 tools/gopack.py --write" % ", ".join(stale))
        return 1
    print("✓ gopack.json, gopack.sha256 и тексты условий свежие (файлов компонента: %d)"
          % (len(want["gopack.sha256"].splitlines())))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
