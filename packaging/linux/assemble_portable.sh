#!/bin/sh
# TRILogos - assembla il pacchetto portable Linux x86_64 (PL-4, PL-5)
# Uso: sh packaging/linux/assemble_portable.sh [radice_progetto] [cartella_dist] [versione]
# Output:
#   dist_linux/TRILogos-Linux-x86_64/  (12 file piatti, 755/644)
#   dist_linux/release/TRILogos_<v>_linux_x86_64.tar.gz (+ .sha256, version.json)
#   gate verifica_release_linux = []
# Nessuna rete: solo file locali.
set -eu
QUI="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)" || exit 1
ROOT="${1:-$(dirname -- "$QUI")/..}"
ROOT="$(CDPATH= cd -- "$ROOT" && pwd -P)" || exit 1
DIST="${2:-$ROOT/dist}"

if [ -z "${3:-}" ]; then
  VERSIONE="$(python3 - "$ROOT/core/__init__.py" <<'PY'
import re, sys
testo = open(sys.argv[1], encoding="utf-8").read()
print(re.search(r'^__version__ = "([^"]+)"', testo, re.M).group(1))
PY
)"
else
  VERSIONE="$3"
fi

BUNDLE="$DIST/TRILogos"
SRC="$ROOT/packaging/linux"
BASE_VERSION="$ROOT/Release/version.json"
[ -f "$BUNDLE" ] || { echo "bundle assente: $BUNDLE (esegui PyInstaller)" >&2; exit 1; }
[ -f "$SRC/icona_trilogos.png" ] || {
  echo "icona PNG assente: esegui prima python3 packaging/linux/estrai_icona.py" >&2
  exit 1; }
[ -f "$BASE_VERSION" ] || {
  echo "version.json base Windows assente: $BASE_VERSION" >&2; exit 1; }
for f in README.md TUTORIAL.md TUTORIAL_EN.md CHANGELOG.md LICENSE; do
  [ -f "$ROOT/$f" ] || { echo "documento mancante: $ROOT/$f" >&2; exit 1; }
done

STAGE="$ROOT/dist_linux/TRILogos-Linux-x86_64"
RELEASE="$ROOT/dist_linux/release"
rm -rf "$STAGE"
mkdir -p "$STAGE" "$RELEASE"

cp -f "$BUNDLE" "$STAGE/TRILogos"
for f in avvia_trilogos.sh trilogos.desktop installa_trilogos_desktop.sh \
         LEGGIMI_Linux.txt icona_trilogos.png; do
  cp -f "$SRC/$f" "$STAGE/$f"
done
for f in README.md TUTORIAL.md TUTORIAL_EN.md CHANGELOG.md LICENSE; do
  cp -f "$ROOT/$f" "$STAGE/$f"
done
cp -f "$ROOT/packaging/config.json" "$STAGE/config.json"

# D-LX7: normalizza CRLF -> LF solo nelle copie di staging dei membri
# testuali (i sorgenti tracciati non si toccano): nel tar nessun CR nei testi.
python3 - "$STAGE" <<'PY'
import pathlib
import sys

stage = pathlib.Path(sys.argv[1])
for nome in ("README.md", "TUTORIAL.md", "TUTORIAL_EN.md", "CHANGELOG.md",
             "LICENSE", "LEGGIMI_Linux.txt", "config.json",
             "avvia_trilogos.sh", "trilogos.desktop",
             "installa_trilogos_desktop.sh"):
    percorso = stage / nome
    dati = percorso.read_bytes()
    if b"\r" in dati:
        percorso.write_bytes(
            dati.replace(b"\r\n", b"\n").replace(b"\r", b"\n"))
PY

chmod 755 "$STAGE/TRILogos" "$STAGE/avvia_trilogos.sh" \
  "$STAGE/installa_trilogos_desktop.sh"
chmod 644 "$STAGE/trilogos.desktop" "$STAGE/LEGGIMI_Linux.txt" \
  "$STAGE/README.md" "$STAGE/TUTORIAL.md" "$STAGE/TUTORIAL_EN.md" \
  "$STAGE/CHANGELOG.md" "$STAGE/LICENSE" "$STAGE/icona_trilogos.png" \
  "$STAGE/config.json"

python3 - "$ROOT" "$VERSIONE" <<'PY'
import calendar
import gzip
import hashlib
import io
import json
import pathlib
import sys
import tarfile

root = pathlib.Path(sys.argv[1])
versione = sys.argv[2]
stage = root / "dist_linux" / "TRILogos-Linux-x86_64"
outdir = root / "dist_linux" / "release"
nomi = [
    "TRILogos", "avvia_trilogos.sh", "trilogos.desktop",
    "installa_trilogos_desktop.sh", "LEGGIMI_Linux.txt", "README.md",
    "TUTORIAL.md", "TUTORIAL_EN.md", "CHANGELOG.md", "LICENSE",
    "icona_trilogos.png", "config.json",
]
eseguibili = {"TRILogos", "avvia_trilogos.sh",
              "installa_trilogos_desktop.sh"}
mtime = calendar.timegm((2026, 12, 19, 0, 0, 0))
for nome in nomi:
    if not (stage / nome).is_file():
        raise SystemExit("file mancante nello staging: " + nome)
tar_name = "TRILogos_%s_linux_x86_64.tar.gz" % versione
tar_path = outdir / tar_name
with open(tar_path, "wb") as raw:
    with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0,
                       compresslevel=9) as gz:
        with tarfile.open(fileobj=gz, mode="w",
                          format=tarfile.GNU_FORMAT) as tar:
            for nome in nomi:
                dati = (stage / nome).read_bytes()
                info = tarfile.TarInfo(nome)
                info.size = len(dati)
                info.mtime = mtime
                info.mode = 0o755 if nome in eseguibili else 0o644
                info.uid = 0
                info.gid = 0
                info.uname = ""
                info.gname = ""
                info.type = tarfile.REGTYPE
                tar.addfile(info, io.BytesIO(dati))
dati_tar = tar_path.read_bytes()
sha = hashlib.sha256(dati_tar).hexdigest()
(outdir / (tar_name + ".sha256")).write_bytes(
    ("%s  %s\n" % (sha, tar_name)).encode("ascii"))
base = json.loads((root / "Release" / "version.json").read_text(
    encoding="utf-8"))
if base.get("versione") != versione:
    raise SystemExit("versione di Release/version.json diversa da " + versione)
base["linux-x86_64"] = {
    "pacchetto": ("https://github.com/Strugiss/TRILogos/releases/latest/"
                  "download/" + tar_name),
    "pacchetto_riserva": ("https://n47lab.altervista.org/trilogos/file/"
                          + tar_name),
    "sha256": sha,
    "dimensione": len(dati_tar),
}
(outdir / "version.json").write_text(
    json.dumps(base, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8", newline="\n")
print("staging:", stage)
print("tar:", tar_path)
print("sha256:", sha)
print("dimensione:", len(dati_tar))
PY

python3 - "$ROOT" "$RELEASE" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
from core.aggiornamenti import verifica_release_linux
problemi = verifica_release_linux(sys.argv[2])
if problemi:
    print("GATE LINUX FALLITO:")
    for problema in problemi:
        print(" -", problema)
    sys.exit(1)
print("GATE OK: verifica_release_linux = []")
PY
