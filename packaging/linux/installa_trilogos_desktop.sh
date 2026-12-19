#!/bin/sh
# TRILogos - voce di menu utente per il pacchetto Linux (nessun root)
# Uso: ./installa_trilogos_desktop.sh            installa/aggiorna la voce
#      ./installa_trilogos_desktop.sh --rimuovi  rimuove la voce
set -u
APP_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)" || exit 1
if [ -z "${HOME:-}" ]; then
  echo "TRILogos: HOME non definita" >&2
  exit 1
fi
DEST_DIR="$HOME/.local/share/applications"
DEST="$DEST_DIR/trilogos.desktop"

aggiorna_cache() {
  if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$DEST_DIR" >/dev/null 2>&1 || true
  fi
}

if [ "${1:-}" = "--rimuovi" ]; then
  if [ -f "$DEST" ]; then
    rm -f "$DEST" || exit 1
    aggiorna_cache
    echo "Voce di menu rimossa: $DEST"
  else
    echo "Nessuna voce di menu da rimuovere: $DEST"
  fi
  exit 0
fi

TEMPLATE="$APP_DIR/trilogos.desktop"
if [ ! -f "$TEMPLATE" ]; then
  echo "TRILogos: template trilogos.desktop non trovato in $APP_DIR" >&2
  exit 1
fi
mkdir -p "$DEST_DIR" || exit 1

escape_sed() {
  printf '%s' "$1" | sed -e 's/[\\&|]/\\&/g'
}
EXEC_E="$(escape_sed "$APP_DIR/avvia_trilogos.sh")"
DIR_E="$(escape_sed "$APP_DIR")"
ICONA="$APP_DIR/icona_trilogos.png"
TMP="$DEST.tmp.$$"
if [ -f "$ICONA" ]; then
  ICON_E="$(escape_sed "$ICONA")"
  sed -e "s|@EXEC@|$EXEC_E|g" -e "s|@CARTELLA@|$DIR_E|g" \
      -e "s|@ICONA@|$ICON_E|g" "$TEMPLATE" > "$TMP" || { rm -f "$TMP"; exit 1; }
else
  grep -v '^Icon=' "$TEMPLATE" | \
      sed -e "s|@EXEC@|$EXEC_E|g" -e "s|@CARTELLA@|$DIR_E|g" > "$TMP" || {
    rm -f "$TMP"; exit 1; }
fi
chmod 644 "$TMP" || { rm -f "$TMP"; exit 1; }
mv -f "$TMP" "$DEST" || { rm -f "$TMP"; exit 1; }
chmod 644 "$DEST" 2>/dev/null || true
aggiorna_cache
echo "Voce di menu installata: $DEST"
exit 0
