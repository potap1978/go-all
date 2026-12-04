#!/usr/bin/env python3
"""Проверка целостности встроенного payload install.sh (gokaskad/dev).

Запускает tools/build_payload.py --check. Если payload устарел (например, новые
файлы скопировали в репозиторий, но забыли пересобрать install.sh), скрипт
завершается с кодом 1 и выводит правильный порядок действий.

Использование:
    python3 tools/check_payload_complete.py        из каталога gokaskad/dev
    или
    cd gokaskad/dev && python3 tools/check_payload_complete.py

Выход: 0 — payload актуален, 1 — устарел или повреждён.
"""
import subprocess
import sys
import os

# Рабочий каталог — корень gokaskad/dev (где лежат install.sh и tools/)
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SCRIPT_DIR)  # gokaskad/dev
INSTALL_SH = os.path.join(ROOT, "install.sh")
BUILD_PAYLOAD = os.path.join(SCRIPT_DIR, "build_payload.py")

if not os.path.isfile(INSTALL_SH):
    print("CHECK_PAYLOAD: не найден %s" % INSTALL_SH)
    sys.exit(1)

if not os.path.isfile(BUILD_PAYLOAD):
    print("CHECK_PAYLOAD: не найден %s" % BUILD_PAYLOAD)
    sys.exit(1)

r = subprocess.run(
    [sys.executable, BUILD_PAYLOAD, "--check"],
    cwd=ROOT,
    capture_output=True, text=True, timeout=120,
)
out = (r.stdout + r.stderr).strip()
if out:
    print(out)
if r.returncode == 0:
    print("CHECK_PAYLOAD: OK — payload актуален")
    sys.exit(0)
print("CHECK_PAYLOAD: payload УСТАРЕЛ — пропущен этап пересборки после копирования новых файлов")
print("Порядок действий:")
print("  1. Скопировать новые .py/.json файлы из upstream в репозиторий")
print("  2. python3 tools/build_payload.py   (пересобрать K3_PAYLOAD в install.sh)")
print("  3. python3 tools/build_payload.py --check   (проверить, что все файлы в архиве)")
print("  4. git add / git commit / git push")
sys.exit(1)
