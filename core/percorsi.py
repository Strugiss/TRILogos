# TRILogos — percorsi dei dati utente (portable-first)
"""Unico punto per i percorsi di dati e risorse (PA-4, PA-5).

Regole:
- da sorgente i dati restano nella radice del progetto (comportamento storico);
- da pacchetto PyInstaller (sys.frozen) i dati stanno in "dati" accanto
  all'eseguibile, se la cartella è scrivibile; altrimenti nella cartella
  utente: %LOCALAPPDATA%\\TRILogos su Windows,
  ${XDG_DATA_HOME:-~/.local/share}/TRILogos su Linux;
- cartella_dati_app(): modelli e log del motore, fuori dai dati utente
  (%APPDATA%\\TRILogos su Windows, ~/.local/share/TRILogos su POSIX);
- TRILOGOS_HOME forza una cartella (test e portable personalizzati);
- si semina SOLO config.json (template del pacchetto): mai .env,
  clienti.json, stato.json, timeline.json o sessioni/, che contengono dati
  privati dell'utente.

Nessuna dipendenza fuori dalla standard library: questo modulo è importato
da gui.py e dagli altri moduli core.
"""
import json
import os
import shutil
import sys
import tempfile

NOME_APP = "TRILogos"
SEMINABILI = {"config.json"}


def congelata():
    """True quando il codice gira da un pacchetto (PyInstaller)."""
    return bool(getattr(sys, "frozen", False))


def _radice_programma():
    """Radice del progetto da sorgente (cartella che contiene core/)."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def cartella_programma():
    """Cartella del programma: quella dell'exe se congelata, altrimenti la
    radice del progetto da sorgente."""
    if congelata():
        eseguibile = getattr(sys, "executable", "") or ""
        if eseguibile:
            return os.path.dirname(os.path.abspath(eseguibile))
    return _radice_programma()


def _scrivibile(cartella):
    """Prova di scrittura reale: mkstemp + rimozione. Mai eccezioni."""
    try:
        os.makedirs(cartella, exist_ok=True)
        fd, prova = tempfile.mkstemp(prefix=".trilogos_prova_", dir=cartella)
        os.close(fd)
        os.remove(prova)
        return True
    except OSError:
        return False


def _cartella_xdg_dati():
    """Base XDG dei dati utente su POSIX: $XDG_DATA_HOME se assoluto,
    altrimenti ~/.local/share."""
    base = os.environ.get("XDG_DATA_HOME") or ""
    if base and os.path.isabs(base):
        return base
    return os.path.join(os.path.expanduser("~"), ".local", "share")


def _cartella_locale():
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        if not base:
            base = os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, NOME_APP)
    return os.path.join(_cartella_xdg_dati(), NOME_APP)


def cartella_dati_app():
    """Cartella applicativa fuori dai dati utente (modelli e log del motore):
    %APPDATA%\\TRILogos su Windows; ${XDG_DATA_HOME:-~/.local/share}/TRILogos
    su POSIX (condivisa tra bundle e avvio da sorgente). Non crea nulla."""
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.join(
            os.path.expanduser("~"), "AppData", "Roaming")
        return os.path.join(base, NOME_APP)
    return os.path.join(_cartella_xdg_dati(), NOME_APP)


def _cartella_portable():
    """Sottocartella 'dati' accanto all'eseguibile, se scrivibile."""
    eseguibile = getattr(sys, "executable", "") or ""
    if not eseguibile:
        return None
    cartella = os.path.join(
        os.path.dirname(os.path.abspath(eseguibile)), "dati")
    return cartella if _scrivibile(cartella) else None


def cartella_dati():
    """Cartella radice dei dati. Non solleva mai eccezioni."""
    override = os.environ.get("TRILOGOS_HOME")
    if override and _scrivibile(override):
        return os.path.abspath(override)
    if congelata():
        cartella = _cartella_portable() or _cartella_locale()
    else:
        radice = _radice_programma()
        cartella = radice if _scrivibile(radice) else _cartella_locale()
    try:
        os.makedirs(cartella, exist_ok=True)
    except OSError:
        pass
    return cartella


def cartella_utente(nome=None):
    """Sottocartella dei dati (es. 'sessioni'), creata se manca."""
    cartella = cartella_dati() if not nome else os.path.join(
        cartella_dati(), nome)
    try:
        os.makedirs(cartella, exist_ok=True)
    except OSError:
        pass
    return cartella


def _sorgenti(nome):
    """Candidati del template, in ordine: accanto all'exe, nel bundle
    (_MEIPASS), radice del progetto (o del bundle); senza duplicati."""
    candidate = []
    viste = set()
    for cartella in (cartella_programma(), getattr(sys, "_MEIPASS", None),
                     _radice_programma()):
        if not cartella:
            continue
        normale = os.path.normcase(os.path.abspath(cartella))
        if normale in viste:
            continue
        viste.add(normale)
        candidate.append(os.path.join(cartella, nome))
    return candidate


def _json_valido(percorso):
    try:
        with open(percorso, encoding="utf-8") as f:
            return isinstance(json.load(f), dict)
    except Exception:
        return False


def _copia_atomica(sorgente, destinazione):
    """Copia su file temporaneo + os.replace. Non lascia file parziali."""
    cartella = os.path.dirname(destinazione)
    try:
        os.makedirs(cartella, exist_ok=True)
        fd, temporaneo = tempfile.mkstemp(prefix=".trilogos_copia_",
                                          dir=cartella)
        os.close(fd)
    except OSError:
        return False
    try:
        shutil.copyfile(sorgente, temporaneo)
        if destinazione.endswith(".json") and not _json_valido(temporaneo):
            return False
        os.replace(temporaneo, destinazione)
        return True
    except OSError:
        return False
    finally:
        if os.path.exists(temporaneo):
            try:
                os.remove(temporaneo)
            except OSError:
                pass


def percorso_dati(nome):
    """Percorso di un file dati. Semina solo i file in SEMINABILI, solo da
    pacchetto, solo se la destinazione non esiste. Mai sovrascrive."""
    destinazione = os.path.join(cartella_dati(), nome)
    if (congelata() and nome in SEMINABILI
            and not os.path.exists(destinazione)):
        for sorgente in _sorgenti(nome):
            if (os.path.isfile(sorgente)
                    and os.path.abspath(sorgente) != os.path.abspath(
                        destinazione)):
                if _copia_atomica(sorgente, destinazione):
                    break
    return destinazione


def resource_path(nome):
    """Risorsa in sola lettura (icona, documenti): prima il bundle
    (_MEIPASS), poi accanto all'exe, poi la radice del progetto."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        percorso = os.path.join(meipass, nome)
        if os.path.exists(percorso):
            return percorso
    eseguibile = getattr(sys, "executable", "") or ""
    if eseguibile:
        percorso = os.path.join(
            os.path.dirname(os.path.abspath(eseguibile)), nome)
        if os.path.exists(percorso):
            return percorso
    return os.path.join(_radice_programma(), nome)
