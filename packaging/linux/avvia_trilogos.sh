#!/bin/sh
# TRILogos - avvio portable Linux (POSIX sh)
# Avvia il bundle onefile ./TRILogos accanto a questo script; se il bundle
# non c'e', prova l'avvio da sorgente con python3 (tkinter + requests).
# Non avvia server, non scarica nulla, non tocca file utente.
set -u
BASE="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)" || exit 1
cd "$BASE" || exit 1

# best effort: il bit di esecuzione perso in copie/estrazioni manuali
if [ -f ./TRILogos ]; then
  chmod +x ./TRILogos 2>/dev/null || true
fi
if [ -f ./llama.cpp/llama-server ]; then
  chmod +x ./llama.cpp/llama-server 2>/dev/null || true
fi

if [ -f ./TRILogos ] && [ -x ./TRILogos ]; then
  exec ./TRILogos "$@"
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "TRILogos: serve python3 oppure il bundle ./TRILogos accanto a questo script." >&2
  echo "Installa: sudo apt install python3 python3-tk python3-requests" >&2
  exit 1
fi
if ! python3 -c "import tkinter, requests" >/dev/null 2>&1; then
  echo "TRILogos: mancano tkinter o requests per l'avvio da sorgente." >&2
  echo "Installa: sudo apt install python3-tk python3-requests" >&2
  exit 1
fi
if [ ! -f ./gui.py ]; then
  echo "TRILogos: bundle ./TRILogos non eseguibile e gui.py assente in $BASE" >&2
  exit 1
fi
exec python3 ./gui.py "$@"
