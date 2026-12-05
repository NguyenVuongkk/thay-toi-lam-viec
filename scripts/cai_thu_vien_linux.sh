#!/usr/bin/env bash
# Cai thu vien do hoa ma PySide6 (Qt 6) can de chay test giao dien tren may chu Linux khong man hinh.
# Thieu cac goi nay se bao loi: "ImportError: libEGL.so.1: cannot open shared object file".
# Dung: bash scripts/cai_thu_vien_linux.sh   roi   QT_QPA_PLATFORM=offscreen python -m pytest tests -q
set -euo pipefail
SUDO=""
if [ "$(id -u)" -ne 0 ]; then SUDO="sudo"; fi
$SUDO apt-get update -qq
$SUDO apt-get install -y -qq --no-install-recommends \
  libegl1 libgl1 libopengl0 libxkbcommon0 libfontconfig1 libfreetype6 libdbus-1-3 libglib2.0-0 \
  fonts-dejavu-core
echo "Da cai xong thu vien do hoa cho Qt."
