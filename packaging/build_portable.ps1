# TRILogos 3.2.0 - build del pacchetto portable Windows (PyInstaller onefile)
# Uso:  powershell -ExecutionPolicy Bypass -File packaging\build_portable.ps1
# Pipeline: coerenza versione -> PyInstaller -> staging portable\ -> zip
# piatto in Release\ -> .sha256 -> version.json -> copia in
# Release\sito_trilogos\ -> gate verifica_release. Nessuna rete.
param(
    [string]$Data = (Get-Date -Format "yyyy-MM-dd"),
    [string]$Note = ""
)
$ErrorActionPreference = "Stop"
$qui = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $qui
Set-Location $root

# (1) Controllo coerenza versione: core/__init__.py, gui.py, pyproject.toml
$pyVersione = @'
import pathlib, re, sys
root = pathlib.Path(sys.argv[1])
core = re.search(r'^__version__ = "([^"]+)"', (root / "core" / "__init__.py").read_text(encoding="utf-8"), re.M).group(1)
gui = re.search(r'^VERSIONE = "([^"]+)"', (root / "gui.py").read_text(encoding="utf-8"), re.M).group(1)
pyproject = re.search(r'^version = "([^"]+)"', (root / "pyproject.toml").read_text(encoding="utf-8"), re.M).group(1)
if not (core == gui == pyproject):
    print("VERSIONE INCOERENTE: core=%s gui=%s pyproject=%s" % (core, gui, pyproject), file=sys.stderr)
    sys.exit(1)
print(core)
'@
$versione = ($pyVersione | python - $root | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or -not $versione) { throw "controllo versione fallito" }
Write-Host "Versione coerente: $versione"

# (2) PyInstaller onefile (spec in packaging\)
& python -m PyInstaller --noconfirm --clean (Join-Path $qui "TRILogos.spec")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller fallito" }
$exe = Join-Path $root "dist\TRILogos.exe"
if (-not (Test-Path $exe)) { throw "dist\TRILogos.exe non prodotto" }

# (3) Staging portable\ con i 9 file alla radice (nessun file in eccesso)
$portable = Join-Path $root "portable"
if (Test-Path $portable) { Remove-Item $portable -Recurse -Force }
New-Item -ItemType Directory -Path $portable | Out-Null
Copy-Item $exe $portable -Force
foreach ($doc in @("README.md", "TUTORIAL.md", "TUTORIAL_EN.md", "CHANGELOG.md", "LICENSE", "icona_trilogos.ico")) {
    $sorgente = Join-Path $root $doc
    if (-not (Test-Path $sorgente)) { throw "file di progetto mancante: $doc" }
    Copy-Item $sorgente $portable -Force
}
Copy-Item (Join-Path $qui "LEGGIMI_Portable.txt") $portable -Force
Copy-Item (Join-Path $qui "config.json") $portable -Force
$attesi = @("TRILogos.exe", "README.md", "TUTORIAL.md", "TUTORIAL_EN.md", "CHANGELOG.md", "LICENSE", "icona_trilogos.ico", "LEGGIMI_Portable.txt", "config.json")
foreach ($nome in $attesi) {
    if (-not (Test-Path (Join-Path $portable $nome))) { throw "file mancante in portable\: $nome" }
}
$presenti = @(Get-ChildItem $portable | ForEach-Object { $_.Name })
if ($presenti.Count -ne $attesi.Count) { throw "portable\ contiene file in eccesso: $($presenti -join ', ')" }

# (4)-(7) Zip piatto deterministico, .sha256, version.json, copie sito
$release = Join-Path $root "Release"
New-Item -ItemType Directory -Force -Path $release | Out-Null
$noteText = $Note
if (-not $noteText) {
    $fileNote = Join-Path $qui "version_note.txt"
    if (Test-Path $fileNote) { $noteText = (Get-Content $fileNote -Raw -Encoding UTF8).Trim() }
}
if (-not $noteText) { throw "note di rilascio mancanti (packaging\version_note.txt o -Note)" }
$pyRelease = @'
import hashlib, json, pathlib, shutil, sys, zipfile
root = pathlib.Path(sys.argv[1])
release = pathlib.Path(sys.argv[2])
versione, data, note = sys.argv[3], sys.argv[4], sys.argv[5]
nomi = ["TRILogos.exe", "README.md", "TUTORIAL.md", "TUTORIAL_EN.md", "CHANGELOG.md", "LICENSE", "icona_trilogos.ico", "LEGGIMI_Portable.txt", "config.json"]
if len(note) > 2000:
    note = note[:2000]
portable = root / "portable"
zip_name = "TRILogos_%s_portable_win64.zip" % versione
zip_path = release / zip_name
if zip_path.exists():
    zip_path.unlink()
with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archivio:
    for nome in nomi:
        sorgente = portable / nome
        info = zipfile.ZipInfo(nome, date_time=(2026, 12, 19, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        with open(sorgente, "rb") as f:
            dati = f.read()
        archivio.writestr(info, dati, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
dati_zip = zip_path.read_bytes()
sha = hashlib.sha256(dati_zip).hexdigest()
(release / (zip_name + ".sha256")).write_bytes(("%s  %s\n" % (sha, zip_name)).encode("ascii"))
version = {
    "versione": versione,
    "data": data,
    "pacchetto": "https://github.com/Strugiss/TRILogos/releases/latest/download/%s" % zip_name,
    "pacchetto_riserva": "https://n47lab.altervista.org/trilogos/file/%s" % zip_name,
    "sha256": sha,
    "dimensione": len(dati_zip),
    "note": note,
}
(release / "version.json").write_text(json.dumps(version, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
sito = release / "sito_trilogos"
(sito / "file").mkdir(parents=True, exist_ok=True)
shutil.copyfile(zip_path, sito / "file" / zip_name)
shutil.copyfile(release / (zip_name + ".sha256"), sito / "file" / (zip_name + ".sha256"))
shutil.copyfile(release / "version.json", sito / "version.json")
print("zip:", zip_path)
print("sha256:", sha)
print("dimensione:", len(dati_zip))
'@
$pyRelease | python - $root $release $versione $Data $noteText
if ($LASTEXITCODE -ne 0) { throw "creazione pacchetto fallita" }

# (8) Gate di release: verifica_release(Release) deve restituire []
$pyGate = @'
import sys
sys.path.insert(0, sys.argv[1])
from core.aggiornamenti import verifica_release
problemi = verifica_release(sys.argv[2])
if problemi:
    print("GATE FALLITO:")
    for problema in problemi:
        print(" -", problema)
    sys.exit(1)
print("GATE OK: Release coerente (verifica_release = [])")
'@
$pyGate | python - $root $release
if ($LASTEXITCODE -ne 0) { throw "gate verifica_release fallito" }

Write-Host "OK: $(Join-Path $release ('TRILogos_' + $versione + '_portable_win64.zip'))"
Write-Host "OK: $(Join-Path $release 'version.json')"
