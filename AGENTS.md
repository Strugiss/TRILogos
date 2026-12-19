# AGENTS.md — TRILogos (N47Lab)

## Cos'è
TRILogos — orchestratore locale a tre voci (A · B · C) con risposta verificata: dibattito → sintesi → risposta univoca → cross-check → verdetto (CONFERMATA / DA_CORREGGERE / NON_CONCLUSO). Versione corrente: 3.2.0 (ARCA Engine).

## Vincoli non negoziabili
- **VINCOLO PRODOTTO (N47, 04/10/2026)**: TRILogos è un'applicazione **per gli utenti generici**, non sviluppata intorno a N47. Niente personalizzazioni, dati o contesti personali hardcoded; ogni contenuto specifico (contesti di progetto, profili) è caricato dall'utente (ADD / profili). Il branding N47Lab come autore/produttore resta legittimo.
- **PRECETTO PRIVACY**: prompt, domande, sessioni e timeline dell'utente restano SOLO sul PC — mai nel repository pubblico, nelle release, nelle relazioni o in rete, né per errore. Esclusioni git già attive: `.env`, `sessioni/*`, `timeline.json`, `clienti.json`, `stato.json`, `profili_locali.json`, `profili_n47lab.json` (legacy), `dev/`, `Documenti/`, `Immagini/`, `Backup/`, log, `portable/`, `Release/`, `Aggiornamenti/`.
- **CHIAVI**: cloud → solo il NOME della variabile d'ambiente nel `.env`; clienti custom → chiave reale ammessa SOLO nel registro locale `clienti.json` (gitignored) oppure `env:NOME`; mai nei file tracciati.
- **PRECETTO ORDINE**: ogni file nel proprio contenitore (`Documenti/`, `Immagini/`, `Test/`, `Backup/`, …); nessun file orfano; niente duplicati.
- **PROCESSO_RELEASE** (F0–F10) per ogni rilascio; standard visivo del laboratorio (`LabGUI`) per la UI; misure e verifiche su disco, mai memoria.
- **AGGIORNAMENTI**: solo su richiesta esplicita (nessuna rete all'avvio); host consentiti `github.com` e `n47lab.altervista.org` (https, `http://127.0.0.1` solo test); il pacchetto di aggiornamento sostituisce solo i 9 file del programma e il template, mai `dati\` né `%APPDATA%\TRILogos`.

## Struttura
- `core/` — logica (17 moduli): `canale.py` (flusso 6 passi), `modelli.py` (adapter), `clienti.py` (rilevamento clienti), `timeline.py` (eventi research-timeline), `agenti.py` (squadra Ricerca), `motore.py` + `profiler.py` + `piano.py` + `runner_llama.py` + `downloader.py` (motore interno llama.cpp), `pulizia.py` (modalità pulita), `perimetro.py` (perimetro cartella progetto), `stato.py` (flag runtime), `decisione.py` (decision model Ollama), `metro.py` (contatore tok/s), `percorsi.py` (percorsi portable-first: `cartella_dati`, `percorso_dati`, `resource_path`, `TRILOGOS_HOME`), `aggiornamenti.py` (controllo/download/estrazione/script `.cmd`/esito/pulizia/gate `verifica_release`; solo stdlib + `requests`, nessun tkinter)
- `gui.py` — UI Tk (TRIVOICE + Ricerca; Opzioni → `⬆ Aggiornamenti…` + `FinestraAggiornamenti` + dialoghi dettagli/progresso/pronto, i18n 7 lingue `TESTI`/`_MOTORE_TESTI`/`_AGG_TESTI`) · `LabGUI/` — widget condivisi · `rounded.py` — pulsanti
- `cli.py` — test da terminale · `Test/` — test locali (`test_metro.py`, `test_sanifica.py`, `test_motore_mmproj.py`, `test_motore_usage.py`, `test_percorsi.py`, `test_aggiornamenti.py`, incluso `test_pulizia.py`) · `dev/` — script E2E (locale, gitignored)
- `packaging/` — build portable: `TRILogos.spec` (PyInstaller onefile, `console=False`, icona, niente UPX, `psutil` escluso), `build_portable.ps1`, `config.json` (template pulito: A=B=C `qwen2.5:3b`, niente `formato_risposta`), `LEGGIMI_Portable.txt`, `version_note.txt`, `LEGGIMI.md`
- `portable/` — staging build (gitignored, 9 file) · `Release/` — zip + `.sha256` + `version.json` + `sito_trilogos/` (gitignored, pronta per l'upload; nessuna pubblicazione automatica)
- `Documenti/` — checklist e design (locale, gitignored) · `sessioni/` — dati utente (MAI pubblicati)
- `config.json` — profili e modelli · `.env` — chiavi BYOK (gitignored)
- `dati\` (portable, accanto a `TRILogos.exe`) — dati utente del portable (`config.json` seminato dal template al primo avvio, `.env`, `clienti.json`, `stato.json`, `timeline.json`, `sessioni\`, `Aggiornamenti\`); fallback `%LOCALAPPDATA%\TRILogos`; override `TRILOGOS_HOME`
- `%APPDATA%\TRILogos\modelli\` — modelli del motore interno (fuori dal repo, mai pubblicati)

## Comandi (da `4_PROGETTO_TRILogos\`)
| Azione | Comando |
|--------|---------|
| GUI | `python gui.py` |
| CLI | `python cli.py` |
| Test percorsi | `python Test\test_percorsi.py` |
| Test aggiornamenti | `python Test\test_aggiornamenti.py` |
| Test sanitizzazione | `python Test\test_sanifica.py` |
| Test metro | `python Test\test_metro.py` |
| Test motore | `python Test\test_motore_mmproj.py` · `python Test\test_motore_usage.py` |
| Test pulizia | `python Test\test_pulizia.py file <...> \| live [N] \| nonconsenso [N] \| flusso [turni] [config\|veloce]` |
| Build portable | `pip install pyinstaller` poi `powershell -ExecutionPolicy Bypass -File packaging\build_portable.ps1` |
| Gate release | `python -c "from pathlib import Path; from core.aggiornamenti import verifica_release; print(verifica_release(Path('Release')))"` |
| Avvio Windows | `AvviaTRILogos.bat` |

Motore interno (opzionale): richiede `llama-server` — `winget install ggml.llamacpp`
oppure `TRILOGOS_LLAMA_DIR` sulla cartella che contiene `llama-server.exe`
(anche `llama.cpp\` accanto a `TRILogos.exe` nel portable; nessun backend né
modello è incluso nel pacchetto).

Auto-aggiornamento: versione da `core.__version__`; `version.json` (7 campi:
`versione, data, pacchetto, pacchetto_riserva, sha256, dimensione, note`), URL
versione primario `https://n47lab.altervista.org/trilogos/version.json`,
riserva `https://github.com/Strugiss/TRILogos/releases/latest/download/version.json`;
pacchetto primario GitHub `.../latest/download/TRILogos_3.2.0_portable_win64.zip`,
riserva `https://n47lab.altervista.org/trilogos/file/TRILogos_3.2.0_portable_win64.zip`;
9 file attesi piatti (`TRILogos.exe`, `README.md`, `TUTORIAL.md`,
`TUTORIAL_EN.md`, `CHANGELOG.md`, `LICENSE`, `icona_trilogos.ico`,
`LEGGIMI_Portable.txt`, `config.json`).
