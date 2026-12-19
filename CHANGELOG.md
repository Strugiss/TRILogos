# Changelog

Registro delle versioni di TRILogos — tutte le modifiche rilevanti.

## [3.2.0] - 2026-12-19 — chiusura ramo tre-voci (soli fix)

### Correzioni
- **Messaggio d'errore del controllo aggiornamenti** (collaudo portable
  3.2.0, D1): un solo prefisso davanti ai dettagli tecnici in IT e EN
  («Controllo non riuscito: server non raggiungibili.» / «Check failed:
  servers unreachable.»; «File di versione non valido.» / «Invalid version
  file.»); `EsitoControllo.dettaglio` separato da `messaggio`, tentativi senza
  prefisso ripetuto. Test sul testo esatto IT/EN.
- **Decimali della dimensione nella lingua attiva** (collaudo portable 3.2.0,
  D2): `formatta_dimensione(byte, lingua)` usa la virgola per it/fr/es/de/pt
  e il punto per en/zh (dettaglio aggiornamento e barra di progresso). Test
  IT/EN/FR.
- **Barra tok/s dopo il cross-check manuale** (collaudo portable 3.2.0, D3):
  il segnaposto `⚡ …` non viene più memorizzato in `_tok_ultimo`; a riposo
  resta l'ultimo tok/s numerico con Σ aggiornato. Test GUI.
- **Sanificazione (`_sanifica`)**: preserva l'indentazione del codice e delle
  liste (normalizza solo gli spazi interni alla riga): niente più
  `IndentationError` sul codice generato (collaudo GUI 01/12/2026). Test di
  regressione `Test/test_sanifica.py`.
- **Risposta univoca a testo unico** come gli altri client: rimosse le
  etichette `RISPOSTA:`/`FORMULA:` dall'output; il vincolo di formato resta
  nel canale come punto unico (sempre vuoto). `Test/test_pulizia.py` aggiornato
  (pattern C9).
- **Cross-check automatico silenzioso** (flusso completo e Ricerca): verdetto
  e punti non vengono più scritti in zona C; restano registrati
  (`ultimo_verdetto`, `ultimo_punti`, versione pulita) e si mostrano solo dal
  pulsante 🛡 Cross-check (manuale).
- **Contatore tok/s e Σ sempre visibili** nella status bar: a riposo resta
  l'ultimo valore noto (`⚡ 0,0 tok/s · Σ 0`).
- **Pulizia rapida hardware** (⚡ Pulisci rapido / Pulizia rapida): dalla status
  bar analizza, seleziona i soli server di modelli (`llama-server`), chiede una
  conferma secca, chiude con gentilezza e ri-misura il guadagno; la finestra
  guidata resta in Opzioni → Pulisci hardware.
- **Motore interno (`core/motore.py`)**: rinominato l'attributo d'istanza
  `_mmproj` in `_mmproj_percorso` per non ombreggiare il metodo `_mmproj()`
  (`TypeError: 'NoneType' object is not callable` su ogni voce `(motore)`;
  collaudo GUI 19/12/2026, D1; allineato al fix di `mono-4.0`). Test di
  regressione `Test/test_motore_mmproj.py`.
- **Finestra Opzioni**: pulsanti distribuiti su due barre dedicate
  (`barra_clienti`, `barra_motore`) così `✖ Chiudi` resta dentro il bordo e
  cliccabile a 720 px (collaudo GUI 19/12/2026, D2).
- **Contatore tok/s e S con il motore interno**: lo streaming di
  `ModelloOpenAICompat` chiede l'usage con `stream_options.include_usage`
  (llama-server restituisce il chunk finale `usage`, letto come
  `prompt_tokens`/`completion_tokens` o `input_tokens`/`output_tokens`): il
  contatore di sessione si aggiorna con i token reali. Test offline
  `Test/test_motore_usage.py` (collaudo GUI 19/12/2026, D5).
- **Finestra API Key (BYOK)**: il pulsante `✖ Chiudi` è in una barra dedicata
  impacchettata prima del `Text` con espansione: resta dentro il bordo ed è
  cliccabile alla sua dimensione (collaudo GUI 19/12/2026, D6).

### Portable Windows e auto-aggiornamento
- **Portable onefile** (`packaging/`): `TRILogos.spec` (PyInstaller onefile,
  `console=False`, icona, niente UPX, `psutil` escluso), `build_portable.ps1`
  (coerenza versione → PyInstaller → staging `portable\` → zip piatto
  `Release\TRILogos_3.2.0_portable_win64.zip` → `.sha256` → `version.json` →
  copie in `Release\sito_trilogos\` → gate `verifica_release`), `config.json`
  template pulito (modelli `A = B = C = qwen2.5:3b`, niente
  `formato_risposta`, nessun flag runtime né percorsi/chiavi),
  `LEGGIMI_Portable.txt`, `LEGGIMI.md`, `version_note.txt`.
- **Percorsi portable-first (`core/percorsi.py`)**: da sorgente la radice del
  progetto (comportamento storico); da congelato `dati\` accanto all'exe se
  scrivibile, altrimenti `%LOCALAPPDATA%\TRILogos`; override `TRILOGOS_HOME`;
  `resource_path`; semina del solo `config.json` se manca (mai `.env`,
  `clienti.json`, `stato.json`, `timeline.json`, `sessioni\`). Adottato da
  `gui.py` (CONFIG, `.env`, profili locali, icona), `core/stato.py`,
  `timeline.py`, `canale.py`, `clienti.py`, `agenti.py`, `runner_llama.py`,
  `cli.py`; le costanti pubbliche restano invariate.
- **Guardia `sys.stdout`/`sys.stderr`** in `gui.py` (build windowed con
  `console=False`).
- **Auto-aggiornamento (`core/aggiornamenti.py`, solo stdlib + `requests`)**:
  controllo SOLO su richiesta (nessuna rete all'avvio), `version.json` a 7
  campi con URL incrociati sito (primario per la versione) ↔ GitHub (primario
  per il pacchetto), limiti (JSON 64 KiB, pacchetto 256 MiB, estratto 512 MiB,
  file 128 MiB, note 2000 caratteri) e timeout `(5, 10)`/`(10, 30)` s;
  download `.part` con SHA-256 incrementale e fallback alla riserva
  (l'annullamento utente non attiva il fallback); estrazione sicura con
  allowlist piatta dei 9 file (staging `.tmp` → `<versione>\`); script `.cmd`
  ASCII puro con variabili `TL_*` (attesa uscita `TRILogos.exe` max 120 s,
  backup, copia con tentativi + `fc /b`, rollback, esito JSON, log, riavvio;
  `cmd.exe /d /c` + `CREATE_NO_WINDOW`, mai `shell=True`); consumo unico
  dell'esito e pulizia residui; gate `verifica_release` (solo disco).
- **GUI aggiornamenti**: barra dedicata in Opzioni (`⬆ Aggiornamenti…`),
  `FinestraAggiornamenti` (versione, «Controlla aggiornamenti», privacy,
  stato, Chiudi; nessuna rete all'apertura), dialoghi dettagli (note,
  SHA-256 completa, URL, Annulla default) / progresso (barra, Annulla
  download) / pronto (portable: Annulla / Riavvia e aggiorna con conferme;
  sorgente: Apri cartella / Chiudi), worker demoni + coda UI, annullo alla
  chiusura, esito all'avvio; i18n `_AGG_TESTI` completo nelle 7 lingue con
  fallback italiano per chiave.
- **Config**: `formato_risposta` rimossa da `config.json` di progetto e dal
  template (il parametro resta accettato da `Canale` come no-op
  retro-compatibile).
- **Test**: nuovi `Test/test_percorsi.py` e `Test/test_aggiornamenti.py`
  (server HTTP locale `127.0.0.1:0` con guardia host, nessuna rete reale,
  sandbox `.cmd` ok/rollback, gate, i18n, GUI con mock, sonda layout Opzioni
  nelle 7 lingue); `Test/test_sanifica.py` autosufficiente con fixture inline
  e controllo opzionale non fallente sul file reale. Adattati a entrambe le
  piattaforme `Test/test_percorsi.py` (XDG) e `Test/test_aggiornamenti.py`
  (script/sandbox `.cmd`/`.sh`, 50 controlli invariati); nuovo
  `Test/test_linux.py`.

### Port Linux x86_64 (stessa versione 3.2.0)
- **Core multipiattaforma**: `core/percorsi.py` con `_cartella_locale()` XDG
  su POSIX (`${XDG_DATA_HOME:-~/.local/share}/TRILogos`, `XDG_DATA_HOME` solo
  se assoluto) e nuova `cartella_dati_app()` per modelli/log
  (`%APPDATA%\TRILogos` su Windows, `~/.local/share/TRILogos` su Linux);
  `core/runner_llama.py` (candidati POSIX `TRILOGOS_LLAMA_DIR` → PATH →
  `llama.cpp/` accanto, `X_OK`, `LD_LIBRARY_PATH` con la dir dell'eseguibile,
  guida Linux senza winget, log in `cartella_dati_app()/log`); `profiler.py`
  (`/proc/meminfo` + fallback `sysconf`, `/proc/cpuinfo`, `top_ram` da
  `/proc/<pid>/status` o psutil); `pulizia.py` (`/proc/<pid>/comm`,
  `os.kill(pid, 0)`, `SIGTERM` gentile mai `SIGKILL`, whitelist Linux e
  protetti `python/python3/trilogos/llama-server` + PID corrente, log in
  `cartella_dati_app()/log/pulizia.log`); `downloader.py` via
  `cartella_dati_app()`; `clienti.py` con `avvio_linux`/`comando_linux`
  (Ollama: `curl -fsSL https://ollama.com/install.sh | sh`, niente menu
  Start/winget su Linux).
- **GUI multipiattaforma**: `font_famiglia(mono=False)` in `LabGUI/labgui.py`
  (Segoe UI/Consolas su Windows; DejaVu Sans/Mono su Linux) usato da labgui
  (10 occorrenze), `gui.py` (46) e `rounded.py` (3, misura e disegno
  coerenti); icona con `_imposta_icona` (`iconphoto` PNG su POSIX, `iconbitmap`
  ICO invariato su Windows, PNG 256x256 estratto dall'ICO in build);
  `_apri_nel_file_manager` (`os.startfile` su Windows, `xdg-open` Popen con
  `start_new_session` e fallback `webbrowser.open` su Linux); rotella
  `<Button-4>/<Button-5>` accanto a `<MouseWheel>` (`_rotella`); helper
  `_suggerimento_installazione` (niente winget/PowerShell/menu Start su
  Linux); `_nome_file_modello` (percorsi Windows/POSIX); `gui.py` usa
  `portable = in_eseguibile()`, `file_attesi_piattaforma()`, `nome_script()`,
  `info_pacchetto` per dettaglio/progresso, `TL_TAR`/`TL_PID`/
  `TL_PID_GENITORE`/`avvia_trilogos.sh` su Linux, stato
  `pacchetto_assente`; `_AGG_TESTI` con 5 nuove chiavi nelle 7 lingue
  (`agg_pronto_testo_linux`, `agg_pronto_manuale_linux`,
  `agg_esito_errore_linux`, `agg_stato_pacchetto_assente`,
  `agg_err_piattaforma`), testi Windows invariati; `cli.py` con guardia
  stdout/stderr.
- **Aggiornamenti Linux (`core/aggiornamenti.py`)**: `version.json` esteso con
  sezione opzionale `linux-x86_64` {pacchetto, pacchetto_riserva, sha256,
  dimensione} validata come i 7 campi Windows (malformata -> file rifiutato,
  client Windows 3.2.0 continua a leggere il file); `InfoPiattaforma`,
  `InfoVersione.linux`, `piattaforma_pacchetto()`,
  `file_attesi_piattaforma()`, `nome_script()`, `nome_archivio()`,
  `info_pacchetto()`, `STATO_PACCHETTO_ASSENTE`, download per piattaforma;
  estrazione sicura `estrai_pacchetto_tar` (12 file piatti
  `FILE_ATTESI_LINUX`, rifiuto dir/link/hardlink/device/FIFO/traversal/
  extra/mancanti/duplicati/oversize, staging `.tmp`, permessi 755 per
  `TRILogos`/`avvia_trilogos.sh`/`installa_trilogos_desktop.sh` e 644 per gli
  altri); script `/bin/sh` `applica_aggiornamento.sh` (variabili `TL_*`,
  attesa `TL_PID`+`TL_PID_GENITORE` max 120 s, backup `cp -p`, 5 tentativi +
  `cmp -s`, `copiati.txt`, rollback, esito JSON, log, riavvio via
  `avvia_trilogos.sh`; `Popen` `/bin/sh` con `start_new_session`, mai
  `shell=True`); `pulisci_residui` rimuove anche `.sh` e `.tar.gz`; nuova
  `verifica_release_linux` (gate tar/permessi/URL), `verifica_release`
  Windows invariata. I parametri `piattaforma` hanno default che riproducono
  il ramo Windows.
- **Packaging Linux (`packaging/linux/`)**: `TRILogos.spec` (PyInstaller
  onefile solo GUI, `console=False`, `upx=False`, datas config+ico+png,
  esclusi come Windows), `estrai_icona.py` (PNG 256x256 dall'ICO, sola
  stdlib), `avvia_trilogos.sh` (launcher POSIX con fallback sorgente
  `python3`), `trilogos.desktop` (template), `installa_trilogos_desktop.sh`
  (voce utente `~/.local/share/applications/trilogos.desktop`, `--rimuovi`,
  nessun root), `LEGGIMI_Linux.txt`, `assemble_portable.sh` (staging 12 file
  + `TRILogos_<v>_linux_x86_64.tar.gz` deterministico 755/644, owner 0/0,
  mtime fisso + `.sha256` + `version.json` esteso + gate
  `verifica_release_linux`), `LEGGIMI.md`. Build nella VM Linux (PyInstaller
  6.22.3); niente `llama-server` né modelli nel tar; niente pubblicazione.
- **Test Linux**: `Test/test_linux.py` (percorsi XDG, runner/profiler/pulizia/
  clienti POSIX con mock, sezione linux, controllo/download locale, tar
  sicuro con rifiuti e permessi, script `/bin/sh` mock e sandbox POSIX, gate
  Linux, helper GUI/font, packaging, i18n). 105 controlli esistenti verdi su
  Windows + nuovi; i test sandbox `/bin/sh` sono saltati solo su Windows.

### Fix del collaudo Linux (19/12/2026, D-LX1–D-LX9)
- **D-LX1 (bloccante)**: `font_misura()` in `LabGUI/labgui.py`, Font Tk di
  misura condiviso per root (cache sulla root, creato una volta e mai
  distrutto finche' vive l'app) usato da `rounded.PulsanteRotondo` (init,
  disegno, configure) e da `Pill`: niente Font temporanei per pulsante;
  elimina il SIGSEGV di Tk 8.6.12 in `metrics("linespace")` aprendo Opzioni
  su Linux; misure/geometrie invariate su Windows.
- **D-LX2**: `_sandbox_sh` (`Test/test_linux.py`) imposta 755/644 espliciti
  sui file dello staging e del target: test verdi anche con umask 0002.
- **D-LX3**: sync VM (§6.3 punto 2 e `packaging/linux/LEGGIMI.md`) esteso a
  `AGENTS.md`, `pyproject.toml` e `Release/` completa (zip Windows, `.sha256`,
  `version.json`, senza `sito_trilogos/`).
- **D-LX4**: `test_gate_release_reale_se_presente` salta con motivo se
  `Release/` e' parziale (manca il pacchetto Windows o il `.sha256`), esegue
  il gate se completa.
- **D-LX5**: `test_percorsi` isola `os.makedirs` nella verifica di
  `cartella_utente("sessioni")` da sorgente: nessuna `sessioni/` creata nel
  progetto.
- **D-LX7**: `assemble_portable.sh` normalizza CRLF→LF nelle copie di staging
  dei membri testuali (README, CHANGELOG, TUTORIAL, LICENSE, ...): zero CR
  nei testi del tar, sorgenti tracciati non toccati.
- **D-LX8**: `.gitignore` include `dist_linux/`.
- **D-LX9**: `core/runner_llama.py` apre il log `llama-server-<porta>.log` in
  append con riga di intestazione di avvio (niente troncamento a ogni avvio).

### Fix del retest Linux (19/12/2026, D-LX11–D-LX12)
- **D-LX12 (bloccante funzionale)**: `core/aggiornamenti.py` `ambiente_rilancio()`:
  lo script di aggiornamento (`avvia_script_aggiornamento`) riceve un ambiente
  ripulito dalle variabili del bootloader PyInstaller (`_PYI_*`, `_MEIPASS2`) e
  con `LD_LIBRARY_PATH` ripristinato dal valore originale (`LD_LIBRARY_PATH_ORIG`,
  se presente) senza voci `_MEI*` residue. Il bundle rilanciato da `riavvia()`
  dopo «Riavvia e aggiorna» non eredita più la `_MEI` cancellata del processo
  corrente e riparte da solo (prima: `[PYI-…:ERROR] Failed to load Python
  shared library`, rc 255 silenzioso). Test unitari su ambiente sporco e sul
  Popen; valido anche per Windows.
- **D-LX11 (basso)**: `gui.py` `_AGG_TESTI`: newline reali (`\n`) in
  `agg_pronto_testo_linux` e `agg_pronto_manuale_linux` nelle 7 lingue
  (prima doppio escape `\\n` visibile nei dialoghi di pronto Linux). Test i18n:
  nessun backslash-n letterale nelle chiavi `agg_*`.

### Manutenzione
- `.gitignore`: `Test/collaudi/` (evidenze di collaudo locali) escluso dal repo;
  aggiunti `portable/`, `dist_linux/`, `Release/`, `Aggiornamenti/`.

## [3.1.0] - 2026-10-06

### Novità
- **Contatore tok/s live + totale di sessione Σ** nella status bar
  (`⚡ 42,3 tok/s · Σ 12.345`): stima dal flusso reale, media del passo
  dall'`eval_count`, reset a Svuota/nuova sessione.
- **Decision models Ollama** (`/v1/systemone`, A14): valutatore **D** nel
  percorso Ricerca, in affiancamento e **default spento**; non incide su
  confidenza e soglia.
- **Risposte dei tre modelli "forbite"**: registro curato, zero
  auto-presentazioni, nessun riferimento al processo (canale e agenti).

### Correzioni
- **Fix critico "Svuota" → nuova domanda**: dopo Svuota il campo supervisore
  torna pronto (focus nel campo, placeholder rimosso al primo tasto/incolla);
  la nuova domanda entra sempre e il flusso riparte, anche dopo ⏹ Interrompi.

## [3.0.0] - 2026-10-06 — TRILogos 3.0 «ARCA Engine»

### Migliorie eclatanti
- **Motore interno "ARCA Engine"**: TRILogos esegue i modelli GGUF in casa, senza
  clienti esterni — Profiler hardware (VRAM/RAM/CPU/disco, sola lettura), Piano
  risorse (ngl/KV/thread/margine/budget RAM, dalle regole misurate ARCA), runner
  `llama-server` (localizzazione eseguibile, readiness, streaming, stop pulito
  senza orfani) e downloader modelli con **catalogo per fascia hardware**
  (0,5B/3B/7B/14B + **vision con mmproj**), **coda multi-selezione**,
  **checksum SHA256** e **ripresa** dai file `.parziale`; modelli in
  `%APPDATA%\TRILogos\modelli\`.
- **Primo avvio guidato**: finestra guidata del motore (installazione llama.cpp
  + download del modello adatto all'hardware rilevato); se il motore non è
  disponibile, **fallback sui clienti esterni** (Ollama, LM Studio, Jan, cloud
  BYOK) senza interrompere l'utente.
- **Modalità pulita "🧹 Pulisci hardware"**: analisi VRAM/RAM per processo con
  guadagno stimato, selezione a checkbox e conferma esplicita; MAI chiusure
  automatiche, mai kill forzato, whitelist di sistema e blacklist python/TRILogos.
- **Profilo "Ricerca" con squadra di agenti**: A/B/C pianificano la squadra
  (piano JSON type-safe), la eseguono e discernono la risposta con **soglia di
  ottimo 8,99/10** sul **minimo delle tre voci** (max 3 iterazioni, cap dedicato
  200 chiamate); pannello **🔎 Agenti** e riga **[CONFIDENZA: …]** nella zona C.
- **Velocizzazione (misure reali)**: flusso completo da **784 s → 504 s**,
  dibattito **−44,7%** — dibattito A+B **parallelo**, **limiti token per passo**,
  **keep_alive** (modello mai scaricato tra i turni), preset **Veloce**,
  **warmup** in background, **num_ctx 8192**.
- **Risposta univoca pulita**: sezioni **RISPOSTA + FORMULA** per i profili
  rigorosi e zona C **sempre pulita** — anche nel NON-CONSENSO, senza blocchi
  "Posizione" né meta-testo.
- **Perimetro cartella progetto**: i risultati si scrivono SOLO in
  `<cartella progetto>\TRILogos_output\`, con **nomi univoci** mai sovrascritti;
  ADD e letture restano liberi (anche senza cartella progetto).

### Migliorie rilevanti
- **Pulsante contestuale ⏹ Interrompi** (7 lingue): durante l'elaborazione
  "Svuota" diventa "Interrompi" (stesso posto, equivalente a Esc); torna "Svuota"
  a fine lavoro.
- **Risultati copiabili**: riquadri in sola selezione con menu tasto destro
  (Copia / Copia tutto / Seleziona tutto).
- **Status bar composta**: messaggio di stato + cronometro (passo/totale), 📁
  progetto e **🧹 Pulisci HW** sempre visibile.
- **13° pulsante 🔎 Agenti**: pannello della squadra di ricerca, attivo anche
  durante l'elaborazione.
- **Avvio GUI asincrono**: la finestra appare subito; il rilevamento dei clienti
  avviene in background (solo porte locali, mai rete esterna).
- **stato.json**: flag runtime (primo_flusso_ok, byok_splash) fuori dal
  config.json tracciato; scrittura atomica, file gitignored.
- **Timeout configurabili** (config.json → rete): 10 s connessione / 120 s lettura.
- **Author timeline neutro**: default "Utente" in config.json → timeline.author.
- **profili_locali.json con fallback**: il legacy `profili_n47lab.json` resta
  letto (con avviso) come deprecato.
- **`Test\test_pulizia.py`**: test di pulizia delle risposte (modalità file,
  live, nonconsenso, flusso) pubblicato nel repo.
- **`AGENTS.md`**: guida per gli agenti di sviluppo, pubblicata nel repo.

### Fix
- Bordo dei widget LabGUI corretto (resize e clipping).
- Pill viola eliminata (palette uniforme).
- Etichetta "(lento)" localizzata nelle 7 lingue.
- CLI: avanzamento [1/6]…[6/6] leggibile.
- pymupdf dichiarato opzionale (requirements + estrazione PDF).
- Cap allegati 40 coerente tra codice, README e help.
- Soglia A operativa nel dibattito a tre (AN-1).
- Usage malformato delle voci senza fallback (AN-2).
- D3: zona C pulita a nuovo avvio (nessun residuo del flusso precedente).
- Layout zona A/status: allineamento ricalcolato.
- Fix A1–A12 dell'audit documentazione.

## [2.0.0] - 2026-09-06

### Migliorie eclatanti
- **Terza voce TRIVOICE**: il dibattito passa da 2 a 3 LLM — LLM3 è il verificatore
  "bimbo" che presume ogni affermazione sbagliata finché non è dimostrata, nel giro
  del dibattito (temperature 0.2). Soglie di convergenza per voce (proporzione di
  caratteri uguali nei primi 80): A=0.2, B=0.5, C=0.87. Temperature per passo:
  formulazione 0.7, dibattito 0.7, sintesi 0.4, univoca 0.4, revisione 0.3,
  verifica 0.2.
- **✏️ Correggi**: quando il verdetto è DA_CORREGGERE, l'utente può rigirare la
  risposta al canale con i punti del verificatore (azione utente, mai automatica);
  ri-esegue il cross-check, max 3 rigiri.
- **Splash "TRILogos — Pronto all'uso"**: rilevamento automatico dei clienti locali
  con stato di installazione (non installato → istruzioni installer + winget;
  installato-spento → avvialo; attivo → modelli), consiglio "Ollama — il più leggero"
  (`winget install Ollama.Ollama`, `ollama pull qwen2.5:3b`) e checklist "✓ Primi
  passi" con 4 spunte auto-aggiornanti (Installa Ollama / Scarica un modello /
  Connetti le voci / Fai la tua prima domanda).
- **BYOK**: chiavi cloud solo nel `.env` (gitignored), mai in chiaro; clienti
  personalizzati con chiave reale o `env:NOME`.
- **Clienti personalizzati end-to-end**: form "➕ Aggiungi un client personalizzato"
  (nome/base URL/chiave/modelli) e pulsante "🔄 Riprova connessioni".
- **Layout TRIVOICE al pixel**: barra SUPERVISORE 84px, 4 riquadri (colonna pulsanti
  + LLM1/LLM2/LLM3), risposta univoca 142px — misure verificate.
- **Icona ufficiale** `icona_trilogos.ico` (due volti + formula PASM).

### Migliorie rilevanti
- **Cronometro** nel pill SUPERVISORE.
- **6 clienti di default**: opencode, ollama, lmstudio, jan, openai, anthropic.
- **Etichetta "(lento)"** sui modelli pesanti nei menu.
- **Stile ambra** uniforme (dettagli #f0b429, hover #f7c948, angoli arrotondati 12).
- **Timeline potenziata**: sessioni come eventi tipizzati compatibili con lo schema
  research-timeline (metriche, evidence, ai_role).
- **Anti-iniezione allegati**: contenuti degli allegati neutralizzati come contesto.
- **Cap 60 chiamate** per sessione (configurabile in config.json → canale → max_chiamate).
- **Timeout rete** (10 s connessione / 120 s lettura) configurabili in config.json → rete.

### Fix
- Click sui pulsanti con stato hover: i pulsanti "morti" che ingoiavano il click
  ora rispondono al percorso reale (hover → click).
- Coda UI robusta: nessuna perdita di aggiornamenti sui riquadri di dialogo.
- Errori di rete in italiano, senza eccezioni grezze a schermo.
- Timeout di rete gestiti esplicitamente (10/120).
- Fallback a 3 voci quando una voce fallisce (cap onorato a ogni passo).
- Guardia anti-opencode: il nome 'opencode' è riservato alla configurazione
  dell'assistente, non ai clienti personalizzati.
- Harness di test ampliato: copre la sequenza completa degli eventi reali
  (Enter → hover → click), non solo l'evento finale simulato.

TRILogos — N47Lab, 2026.
