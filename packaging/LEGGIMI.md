# Build del portable Windows — TRILogos 3.2.0 (PyInstaller onefile)

Questa cartella contiene la pipeline tracciata che produce il pacchetto
portable Windows e i file locali per la pubblicazione futura (nessun upload,
nessun push). `2.0.1/` non viene toccata; `dist/` e `build/` sono output di
PyInstaller ignorati da git; `portable/` e `Release/` sono ignorati da git.

## File

| File | Ruolo |
|---|---|
| `TRILogos.spec` | PyInstaller onefile (`gui.py`, `console=False`, icona, `upx=False`; hidden `rounded`, `labgui`, `pypdf`, `collect_submodules("core")`, `collect_submodules("LabGUI")`; esclusi `pymupdf, fitz, numpy, PIL, psutil, pytest, matplotlib, pandas, scipy, cv2, torch, tensorflow, PyQt5, PySide6, IPython, notebook, lxml`; datas `packaging/config.json` e `icona_trilogos.ico`) |
| `build_portable.ps1` | Pipeline completa (versione → PyInstaller → `portable\` → zip piatto in `Release\` → `.sha256` → `version.json` → copia in `Release\sito_trilogos\` → gate `verifica_release`) |
| `config.json` | Template pulito: nessun flag runtime, nessun percorso/chiave, `timeline.author` neutro, `decision.abilitato: false`, modelli `A = B = C = qwen2.5:3b` (ollama), niente `formato_risposta` |
| `LEGGIMI_Portable.txt` | Testo del LEGGIMI incluso nel pacchetto (Avvio, Requisiti, Motore interno vs client esterni, Dati, Auto-aggiornamento, Privacy, Risoluzione problemi) |
| `version_note.txt` | Note di rilascio per `version.json` (testo semplice, ≤ 2000 caratteri) |

## Requisiti di build

- Windows 10/11 x64, Python 3.9+ con `requirements.txt` (`requests`, `pypdf`).
- PyInstaller **non** è in `requirements.txt` (è solo uno strumento di build):

```powershell
pip install pyinstaller
```

## Comando

Da `4_PROGETTO_TRILogos\`:

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_portable.ps1
```

Parametri facoltativi: `-Data "2026-12-19"` (default: data odierna),
`-Note "..."` (default: contenuto di `packaging\version_note.txt`).

## Cosa produce

1. `dist\TRILogos.exe` (onefile, finestra, icona) — usato solo come sorgente.
2. `portable\` con i 9 file di `FILE_ATTESI`: `TRILogos.exe`, `README.md`,
   `TUTORIAL.md`, `TUTORIAL_EN.md`, `CHANGELOG.md`, `LICENSE`,
   `icona_trilogos.ico`, `LEGGIMI_Portable.txt`, `config.json`.
3. `Release\TRILogos_<versione>_portable_win64.zip` (zip **piatto**, 9 voci,
   deflate livello 9, timestamp fisso, ordine deterministico) + `.sha256`
   (`<sha256 minuscolo>  <nome>`).
4. `Release\version.json` (7 campi: versione, data, pacchetto, pacchetto_riserva,
   sha256, dimensione, note; URL primario GitHub, riserva AlterVista).
5. Copie per l'upload in `Release\sito_trilogos\`: `version.json`,
   `file\<zip>`, `file\<zip>.sha256` (i `.php` e `versione.json` legacy sono
   preparati a parte con i file del sito).
6. Gate finale `verifica_release(Path("Release"))`: se la lista dei problemi
   non è vuota lo script esce con errore (non aggirare: correggere e rifare).

## Verifica minima post-build

- Il gate stampa `GATE OK: Release coerente (verifica_release = [])`.
- `python -c "from pathlib import Path; from core.aggiornamenti import verifica_release; print(verifica_release(Path('Release')))"` → `[]`.
- Test: `python Test\test_aggiornamenti.py` (include il gate sulla Release reale
  se presente), `python Test\test_percorsi.py`, `python Test\test_sanifica.py`,
  `python Test\test_metro.py`, `python Test\test_motore_mmproj.py`,
  `python Test\test_motore_usage.py`.
- Sonda di avvio del portable in **copia temporanea** con `APPDATA` e
  `TRILOGOS_HOME` temporanei (mai toccare `dati\` reali, `%APPDATA%\TRILogos`
  reale, config/sessioni/timeline del progetto), chiusura pulita e zero
  processi orfani (`TRILogos.exe`, `llama-server.exe`).

## Limiti noti

- **SmartScreen/antivirus**: l'eseguibile non è firmato e il onefile estrae in
  `%TEMP%` a ogni avvio; niente UPX per ridurre i falsi positivi. Hash SHA-256
  pubblicato in `version.json` e `.sha256`.
- **Primo avvio** più lento (estrazione onefile): tipicamente 1–3 s.
- **`%APPDATA%\TRILogos`** (modelli GGUF e log del motore) è condiviso tra
  portable e sorgente e non viene toccato dagli aggiornamenti.
- **Template e config utente**: un aggiornamento sostituisce il template
  `config.json` accanto all'exe, mai `dati\config.json`; eventuali nuove chiavi
  di prodotto andranno gestite con una migrazione dedicata.
- **Pubblicazione**: `Release\` e `Release\sito_trilogos\` restano locali;
  pubblicare esattamente lo zip verificato dal gate (non ricostruirlo dopo).
  `2.0.1/` e il sito locale non vengono toccati da questa pipeline.
