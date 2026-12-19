# Packaging Linux x86_64 — TRILogos 3.2.0

PyInstaller non cross-compila: il bundle Linux si costruisce **nella VM**
(`LinuxCAD-Dev`, Ubuntu 22.04, Python 3.10, PyInstaller 6.22.3, python3-tk).
Nessuna dipendenza nuova a runtime: `requests` + `pypdf` + stdlib + Tk.

## File in `packaging/linux/`

| File | Ruolo |
|---|---|
| `TRILogos.spec` | PyInstaller onefile: solo GUI (`console=False`), datas `packaging/config.json` + `icona_trilogos.ico` + `icona_trilogos.png`; stessi esclusi di Windows (`psutil` escluso) |
| `estrai_icona.py` | Estrae il PNG 256x256 dall'ICO esistente in `packaging/linux/icona_trilogos.png` (sola stdlib; exit != 0 se manca) |
| `avvia_trilogos.sh` | Launcher POSIX sh: `chmod +x` best effort, `exec ./TRILogos`; fallback avvio da sorgente con `python3` (tkinter + requests) |
| `trilogos.desktop` | Template desktop entry con `@EXEC@`, `@CARTELLA@`, `@ICONA@` |
| `installa_trilogos_desktop.sh` | Genera `~/.local/share/applications/trilogos.desktop` (percorsi assoluti, `chmod 644`, `update-desktop-database` se c'è); `--rimuovi`; nessun root |
| `LEGGIMI_Linux.txt` | Guida Linux del pacchetto (entra nel tar) |
| `assemble_portable.sh` | Staging 12 file + tar.gz deterministico (owner 0/0, mtime 2026-12-19 00:00:00 UTC, 755/644) + `.sha256` + `version.json` esteso + gate `verifica_release_linux` |
| `LEGGIMI.md` | Questo documento |

## Sync della copia di lavoro in VM

Oltre a `core/`, `Test/` (senza `collaudi/`), `packaging/`, `gui.py`,
`cli.py`, `rounded.py`, `LabGUI/`, `README.md`, `TUTORIAL.md`,
`TUTORIAL_EN.md`, `CHANGELOG.md`, `LICENSE`, `icona_trilogos.ico` e
`config.json` template `packaging/config.json`, la copia di lavoro in VM
(`~/TRILogos`) deve contenere:

- `AGENTS.md` e `pyproject.toml`: richiesti da `Test/test_linux.py`
  (`test_documentazione_menziona_linux`) e `Test/test_aggiornamenti.py`
  (`test_coerenza_versione_core_gui_pyproject`);
- la cartella `Release/` completa: `TRILogos_<v>_portable_win64.zip`,
  `TRILogos_<v>_portable_win64.zip.sha256` e `version.json` (senza
  `sito_trilogos/`), base di `assemble_portable.sh` e richiesta da
  `test_gate_release_reale_se_presente` (con `Release/` parziale il test
  viene saltato con motivo, non fallisce).

## Build nella VM

Da `~/TRILogos` (copia di lavoro del progetto):

```sh
python3 packaging/linux/estrai_icona.py
# -> packaging/linux/icona_trilogos.png (256x256, estratto da icona_trilogos.ico)

python3 -m PyInstaller --noconfirm --clean packaging/linux/TRILogos.spec
# -> dist/TRILogos (onefile GUI)

sh packaging/linux/assemble_portable.sh "$HOME/TRILogos" "$HOME/TRILogos/dist" 3.2.0
# -> dist_linux/TRILogos-Linux-x86_64/   (12 file piatti)
# -> dist_linux/release/TRILogos_3.2.0_linux_x86_64.tar.gz (+ .sha256, version.json)
# -> gate verifica_release_linux = []
```

`assemble_portable.sh` legge i 7 campi Windows da `Release/version.json`
(base prodotta dalla build Windows) e vi aggiunge `linux-x86_64` (pacchetto
GitHub `releases/latest/download/TRILogos_<v>_linux_x86_64.tar.gz`, riserva
AlterVista `https://n47lab.altervista.org/trilogos/file/TRILogos_<v>_linux_x86_64.tar.gz`,
sha256, dimensione). Ordine: **prima** la build Windows (`packaging\build_portable.ps1`)
**poi** la build Linux (R3: la build Windows riscrive `Release/version.json`
senza la sezione Linux; se si ricostruisce Windows, rieseguire la build Linux
prima del gate/pubblicazione).

## Contenuto del tar (12 file piatti)

`TRILogos` (755), `avvia_trilogos.sh` (755), `trilogos.desktop` (644),
`installa_trilogos_desktop.sh` (755), `LEGGIMI_Linux.txt` (644), `README.md`,
`TUTORIAL.md`, `TUTORIAL_EN.md`, `CHANGELOG.md`, `LICENSE`,
`icona_trilogos.png`, `config.json` (644). Niente `llama-server`, niente
modelli, niente `icona_trilogos.ico` nel tar (l'ICO resta solo dentro il
bundle come datas). `assemble_portable.sh` normalizza CRLF→LF solo nelle
copie di staging dei membri testuali (`README.md`, `CHANGELOG.md`,
`TUTORIAL*.md`, `LICENSE`, `config.json`, script/desktop/guida): nel tar i
testi hanno LF, i sorgenti tracciati non vengono toccati.

## Smoke (VM)

```sh
timeout 15 xvfb-run -a ./dist_linux/TRILogos-Linux-x86_64/TRILogos   # exit 124, log vuoto
timeout 15 xvfb-run -a ./dist_linux/TRILogos-Linux-x86_64/avvia_trilogos.sh
cd dist_linux/TRILogos-Linux-x86_64 && ./installa_trilogos_desktop.sh
desktop-file-validate ~/.local/share/applications/trilogos.desktop  # exit 0
./installa_trilogos_desktop.sh --rimuovi
```

## Limiti

- `/tmp` montato `noexec`: il onefile non parte (raro; `runtime_tmpdir` o
  one-folder sarebbero un cambio confinato a spec/allowlist).
- `console=False` su Linux non nasconde i messaggi se avviato da terminale.
- Il collaudo VM copia `Release\TRILogos_3.2.0_linux_x86_64.tar.gz` e gli
  altri artefatti in `Release\` e `Release\sito_trilogos\` sul host in un
  passo successivo (nessuna pubblicazione automatica).
