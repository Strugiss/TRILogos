# TRILogos — aggiornamenti: controllo, download, estrazione e applicazione
"""Controllo e applicazione degli aggiornamenti di TRILogos 3.2.0 (PA-9).

Nessuna rete all'avvio: le funzioni di rete sono chiamate solo dal pulsante
«Aggiorna» della GUI. Host consentiti: github.com e n47lab.altervista.org
(https); http://127.0.0.1 solo per i test locali.

Modulo puro: solo standard library + requests, nessun import da gui.py o
tkinter. Le eccezioni portano `codice` (chiave i18n agg_err_*), `dettaglio`
tecnico e `messaggio_it` (testo italiano di riserva); la GUI traduce con i
propri dizionari e ripiega sul messaggio italiano.

Regole (decisione PA-9 e §4 del documento di architettura):
- Windows: il pacchetto e' uno zip piatto con esattamente i 9 file di
  FILE_ATTESI; Linux x86_64: un tar.gz piatto con i 12 file di
  FILE_ATTESI_LINUX (PL-4, PL-8);
- niente fiducia cieca: URL validati, limiti su JSON/pacchetto/estrazione,
  SHA-256 e dimensione obbligatori, nessuna esecuzione durante download ed
  estrazione;
- i dati dell'utente (dati/, %APPDATA%\\TRILogos, ~/.local/share/TRILogos)
  non sono mai toccati: lo script .cmd/.sh sostituisce solo i file del
  programma e il template config.json accanto all'eseguibile;
- i parametri `piattaforma` nuovi hanno default che riproducono il ramo
  Windows storico (PL-7..PL-9, §3.4): la GUI passa piattaforma_pacchetto().
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import threading
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlsplit

import requests

from . import __version__ as VERSIONE
from .percorsi import cartella_dati, cartella_programma, congelata

URL_VERSIONE_PRIMARIO = "https://n47lab.altervista.org/trilogos/version.json"
URL_VERSIONE_RISERVA = (
    "https://github.com/Strugiss/TRILogos/releases/latest/download/version.json")
HOST_CONSENTITI = ("github.com", "n47lab.altervista.org")
FILE_ATTESI = (
    "TRILogos.exe",
    "README.md",
    "TUTORIAL.md",
    "TUTORIAL_EN.md",
    "CHANGELOG.md",
    "LICENSE",
    "icona_trilogos.ico",
    "LEGGIMI_Portable.txt",
    "config.json",
)
# Linux x86_64 (PL-4, PL-5): 12 file piatti; niente ICO nel pacchetto.
FILE_ATTESI_LINUX = (
    "TRILogos",
    "avvia_trilogos.sh",
    "trilogos.desktop",
    "installa_trilogos_desktop.sh",
    "LEGGIMI_Linux.txt",
    "README.md",
    "TUTORIAL.md",
    "TUTORIAL_EN.md",
    "CHANGELOG.md",
    "LICENSE",
    "icona_trilogos.png",
    "config.json",
)
ESEGUIBILI_LINUX = (
    "TRILogos", "avvia_trilogos.sh", "installa_trilogos_desktop.sh")
PIATTAFORMA_WINDOWS = "windows"
PIATTAFORMA_LINUX = "linux-x86_64"
MAX_JSON_BYTE = 64 * 1024
MAX_DIMENSIONE_PACCHETTO = 256 * 1024 * 1024
MAX_ESTRATTO_BYTE = 512 * 1024 * 1024
MAX_FILE_BYTE = 128 * 1024 * 1024
MAX_NOTE_CHAR = 2000
TIMEOUT_VERSIONE = (5, 10)
TIMEOUT_PACCHETTO = (10, 30)
MARGINE_SPAZIO = 64 * 1024 * 1024
CARTELLA_AGGIORNAMENTI = "Aggiornamenti"
NOME_SCRIPT = "applica_aggiornamento.cmd"
NOME_SCRIPT_LINUX = "applica_aggiornamento.sh"
NOME_ESITO = "esito_aggiornamento.json"
NOME_LOG = "aggiornamento.log"
MAX_ATTESA_PROCESSO = 120

VERSIONE_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
DATA_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
NOME_ENTRY_RE = re.compile(r"^[A-Za-z0-9._-]+$")

STATO_AGGIORNATO = "aggiornato"
STATO_DISPONIBILE = "disponibile"
STATO_LOCALE_PIU_RECENTE = "locale_piu_recente"
STATO_ERRORE_RETE = "errore_rete"
STATO_FILE_NON_VALIDO = "file_non_valido"
STATO_PACCHETTO_ASSENTE = "pacchetto_assente"

# Motivi di rifiuto del version.json (chiave breve -> italiano di riserva).
_MOTIVI_IT = {
    "url": "non consentito (URL)",
    "formato": "in formato non valido",
    "mancante": "mancante",
    "tipo": "di tipo non valido",
    "fuori_limite": "fuori dai limiti",
    "data": "data non valida",
}
# Motivi di rifiuto delle voci dello zip -> codice i18n e testo italiano.
_MOTIVI_ZIP = {
    "nome_non_ammesso": ("agg_err_nome_ammesso", "nome non ammesso"),
    "directory": ("agg_err_directory", "directory non ammessa"),
    "link": ("agg_err_link", "collegamento simbolico"),
    "cifrata": ("agg_err_cifrata", "voce cifrata"),
    "dimensione": ("agg_err_file_grande", "file troppo grande"),
    "duplicato": ("agg_err_duplicato", "voce duplicata"),
}


def url_pacchetto_primario(versione: str) -> str:
    """URL GitHub (primario) del pacchetto di una versione."""
    return ("https://github.com/Strugiss/TRILogos/releases/latest/download/"
            "TRILogos_%s_portable_win64.zip" % versione)


def url_pacchetto_riserva(versione: str) -> str:
    """URL AlterVista (riserva) del pacchetto di una versione."""
    return ("https://n47lab.altervista.org/trilogos/file/"
            "TRILogos_%s_portable_win64.zip" % versione)


def url_pacchetto_primario_linux(versione: str) -> str:
    """URL GitHub (primario) del pacchetto Linux x86_64 di una versione."""
    return ("https://github.com/Strugiss/TRILogos/releases/latest/download/"
            "TRILogos_%s_linux_x86_64.tar.gz" % versione)


def url_pacchetto_riserva_linux(versione: str) -> str:
    """URL AlterVista (riserva) del pacchetto Linux x86_64 di una versione."""
    return ("https://n47lab.altervista.org/trilogos/file/"
            "TRILogos_%s_linux_x86_64.tar.gz" % versione)


def nome_archivio(versione: str, piattaforma: Optional[str] = None) -> str:
    """Nome del pacchetto di una versione: zip piatto su Windows (default
    storico), tar.gz su Linux x86_64."""
    if piattaforma == PIATTAFORMA_LINUX:
        return "TRILogos_%s_linux_x86_64.tar.gz" % versione
    return "TRILogos_%s_portable_win64.zip" % versione


def nome_script(piattaforma: Optional[str] = None) -> str:
    """Nome dello script di applicazione: .cmd su Windows (default),
    .sh su Linux x86_64."""
    if piattaforma == PIATTAFORMA_LINUX:
        return NOME_SCRIPT_LINUX
    return NOME_SCRIPT


def piattaforma_pacchetto() -> str:
    """Piattaforma corrente del pacchetto: 'windows' su nt; 'linux-x86_64'
    su Linux x86_64; '' altrove."""
    if os.name == "nt":
        return PIATTAFORMA_WINDOWS
    try:
        if sys.platform.startswith("linux") and platform.machine().lower() in (
                "x86_64", "amd64"):
            return PIATTAFORMA_LINUX
    except Exception:
        pass
    return ""


def file_attesi_piattaforma(piattaforma: Optional[str] = None) -> tuple:
    """File attesi del pacchetto: FILE_ATTESI (Windows) o FILE_ATTESI_LINUX
    (Linux x86_64); senza argomento usa la piattaforma corrente."""
    if piattaforma is None:
        piattaforma = piattaforma_pacchetto()
    if piattaforma == PIATTAFORMA_LINUX:
        return FILE_ATTESI_LINUX
    return FILE_ATTESI


@dataclass
class InfoPiattaforma:
    """Sezione pacchetto di una piattaforma: URL, impronta e dimensione."""
    pacchetto: str
    pacchetto_riserva: str
    sha256: str
    dimensione: int


@dataclass
class InfoVersione:
    versione: str
    data: str
    pacchetto: str
    pacchetto_riserva: str
    sha256: str
    dimensione: int
    note: str
    linux: Optional[InfoPiattaforma] = None


def info_pacchetto(info: InfoVersione,
                   piattaforma: Optional[str] = None
                   ) -> Optional[InfoPiattaforma]:
    """Pacchetto della piattaforma richiesta: Windows dai 7 campi storici,
    Linux da info.linux; None se la piattaforma non ha pacchetto."""
    if piattaforma is None:
        piattaforma = PIATTAFORMA_WINDOWS
    if piattaforma == PIATTAFORMA_LINUX:
        return info.linux
    if piattaforma == PIATTAFORMA_WINDOWS:
        return InfoPiattaforma(
            pacchetto=info.pacchetto, pacchetto_riserva=info.pacchetto_riserva,
            sha256=info.sha256, dimensione=info.dimensione)
    return None


@dataclass
class EsitoControllo:
    stato: str
    versione_locale: str
    info: Optional[InfoVersione] = None
    sorgente: str = ""
    messaggio: str = ""
    dettaglio: str = ""


@dataclass
class EsitoDownload:
    percorso: Path
    url: str
    da_riserva: bool


class ErroreAggiornamento(Exception):
    """Base degli errori di aggiornamento.

    Attributi: `codice` (chiave i18n agg_err_*), `dettaglio` (testo tecnico),
    `messaggio_it` (messaggio italiano di riserva per la GUI)."""
    codice = "agg_err_rete"

    def __init__(self, messaggio_it: str = "", dettaglio: str = "",
                 codice: Optional[str] = None, campo: Optional[str] = None,
                 motivo: Optional[str] = None) -> None:
        if codice:
            self.codice = codice
        self.messaggio_it = str(messaggio_it)
        self.dettaglio = str(dettaglio) if dettaglio != "" else self.messaggio_it
        self.campo = campo
        self.motivo = motivo
        super().__init__(self.messaggio_it)


class ErroreRete(ErroreAggiornamento):
    codice = "agg_err_rete"


class ErroreVersioneNonValida(ErroreAggiornamento):
    codice = "agg_err_versione_json"


class ErroreDownload(ErroreAggiornamento):
    codice = "agg_err_download"


class ErroreHash(ErroreDownload):
    codice = "agg_err_hash"


class ErroreDimensione(ErroreDownload):
    codice = "agg_err_dimensione"


class ErroreSpazio(ErroreAggiornamento):
    codice = "agg_err_spazio"


class AggiornamentoAnnullato(ErroreAggiornamento):
    codice = "agg_err_download"


class ErrorePacchetto(ErroreAggiornamento):
    codice = "agg_err_estrazione"


# ---- funzioni pure ----

# Lingue con la virgola come separatore decimale (le altre usano il punto).
LINGUE_VIRGOLA = ("it", "fr", "es", "de", "pt")


def formatta_dimensione(byte, lingua: str = "it") -> str:
    """Dimensione leggibile con unità binarie e separatore decimale della
    lingua (virgola: it, fr, es, de, pt; punto: en, zh e altre); valore non
    valido -> em dash."""
    try:
        n = float(byte)
    except (TypeError, ValueError, OverflowError):
        return "—"
    if not math.isfinite(n):
        return "—"
    if n <= 0:
        return "0 B"
    separatore = "," if str(lingua or "").lower() in LINGUE_VIRGOLA else "."
    if n < 1024:
        return "%.0f B" % n
    if n < 1024 ** 2:
        return ("%.1f KB" % (n / 1024)).replace(".", separatore)
    if n < 1024 ** 3:
        return ("%.1f MB" % (n / 1024 ** 2)).replace(".", separatore)
    if n < 1024 ** 4:
        return ("%.2f GB" % (n / 1024 ** 3)).replace(".", separatore)
    return ("%.2f TB" % (n / 1024 ** 4)).replace(".", separatore)


def confronta_versioni(a: str, b: str) -> int:
    """-1 se a < b, 0 se uguali, 1 se a > b; ValueError se non X.Y.Z."""
    if not isinstance(a, str) or not VERSIONE_RE.match(a):
        raise ValueError("Versione non valida: %r" % (a,))
    if not isinstance(b, str) or not VERSIONE_RE.match(b):
        raise ValueError("Versione non valida: %r" % (b,))
    ta = tuple(int(x) for x in a.split("."))
    tb = tuple(int(x) for x in b.split("."))
    if ta < tb:
        return -1
    if ta > tb:
        return 1
    return 0


def valuta_aggiornamento(locale: str, remota: str) -> str:
    """Stato stabile del confronto fra versione installata e pubblicata."""
    confronto = confronta_versioni(locale, remota)
    if confronto == 0:
        return STATO_AGGIORNATO
    if confronto < 0:
        return STATO_DISPONIBILE
    return STATO_LOCALE_PIU_RECENTE


def url_consentito(url: str) -> bool:
    """True solo per https sugli host consentiti (porta 443 o assente, senza
    userinfo né frammento) oppure http://127.0.0.1 (solo test locali)."""
    if not isinstance(url, str) or not url:
        return False
    if any(carattere.isspace() or ord(carattere) < 32 for carattere in url):
        return False
    if "\\" in url:
        return False
    try:
        parti = urlsplit(url)
        porta = parti.port
    except ValueError:
        return False
    if parti.username is not None or parti.password is not None:
        return False
    if parti.fragment:
        return False
    host = (parti.hostname or "").lower()
    if parti.scheme == "https":
        if host not in HOST_CONSENTITI:
            return False
        return porta in (None, 443)
    if parti.scheme == "http":
        return host == "127.0.0.1"
    return False


def _campo_non_valido(campo: str, motivo: str) -> ErroreVersioneNonValida:
    motivo_it = _MOTIVI_IT.get(motivo, motivo)
    return ErroreVersioneNonValida(
        "File di versione non valido: campo '%s' %s" % (campo, motivo_it),
        dettaglio="%s: %s" % (campo, motivo),
        codice="agg_err_versione_campo", campo=campo, motivo=motivo)


def analizza_versione(testo,
                      max_dimensione: int = MAX_DIMENSIONE_PACCHETTO
                      ) -> InfoVersione:
    """Valida il testo di version.json (schema a 7 campi) e ritorna InfoVersione.
    Ogni violazione -> ErroreVersioneNonValida con codice agg_err_*."""
    if isinstance(testo, bytes):
        try:
            testo = testo.decode("utf-8")
        except UnicodeDecodeError as errore:
            raise ErroreVersioneNonValida(
                "File di versione non valido: UTF-8 non valido (%s)" % errore,
                dettaglio=str(errore), codice="agg_err_versione_json") from errore
    if not isinstance(testo, str):
        raise _campo_non_valido("radice", "tipo")
    try:
        dati = json.loads(testo)
    except (json.JSONDecodeError, TypeError) as errore:
        raise ErroreVersioneNonValida(
            "File di versione non valido: JSON non leggibile (%s)" % errore,
            dettaglio=str(errore), codice="agg_err_versione_json") from errore
    if not isinstance(dati, dict):
        raise _campo_non_valido("radice", "tipo")

    def campo(nome: str, tipo, motivo: str):
        if nome not in dati:
            raise _campo_non_valido(nome, "mancante")
        valore = dati.get(nome)
        if not isinstance(valore, tipo) or (
                tipo is int and type(valore) is not int):
            raise _campo_non_valido(nome, "tipo")
        return valore

    versione = campo("versione", str, "formato")
    if not VERSIONE_RE.match(versione):
        raise _campo_non_valido("versione", "formato")
    data_val = campo("data", str, "data")
    if not DATA_RE.match(data_val):
        raise _campo_non_valido("data", "data")
    try:
        date.fromisoformat(data_val)
    except ValueError as errore:
        raise _campo_non_valido("data", "data") from errore
    pacchetto = campo("pacchetto", str, "url")
    if not url_consentito(pacchetto):
        raise _campo_non_valido("pacchetto", "url")
    pacchetto_riserva = campo("pacchetto_riserva", str, "url")
    if not url_consentito(pacchetto_riserva):
        raise _campo_non_valido("pacchetto_riserva", "url")
    sha256 = campo("sha256", str, "formato").lower()
    if not SHA256_RE.match(sha256):
        raise _campo_non_valido("sha256", "formato")
    dimensione = campo("dimensione", int, "formato")
    if dimensione <= 0 or dimensione > max_dimensione:
        raise _campo_non_valido("dimensione", "fuori_limite")
    note = campo("note", str, "tipo")
    if len(note) > MAX_NOTE_CHAR:
        note = note[:MAX_NOTE_CHAR]
    linux = None
    if "linux-x86_64" in dati:
        sezione = dati.get("linux-x86_64")
        if not isinstance(sezione, dict):
            raise _campo_non_valido("linux-x86_64", "tipo")

        def campo_linux(nome: str, tipo, motivo: str):
            campo_pieno = "linux-x86_64." + nome
            if nome not in sezione:
                raise _campo_non_valido(campo_pieno, "mancante")
            valore = sezione.get(nome)
            if not isinstance(valore, tipo) or (
                    tipo is int and type(valore) is not int):
                raise _campo_non_valido(campo_pieno, "tipo")
            return valore

        p_linux = campo_linux("pacchetto", str, "url")
        if not url_consentito(p_linux):
            raise _campo_non_valido("linux-x86_64.pacchetto", "url")
        pr_linux = campo_linux("pacchetto_riserva", str, "url")
        if not url_consentito(pr_linux):
            raise _campo_non_valido("linux-x86_64.pacchetto_riserva", "url")
        sha_linux = campo_linux("sha256", str, "formato").lower()
        if not SHA256_RE.match(sha_linux):
            raise _campo_non_valido("linux-x86_64.sha256", "formato")
        dim_linux = campo_linux("dimensione", int, "formato")
        if dim_linux <= 0 or dim_linux > max_dimensione:
            raise _campo_non_valido("linux-x86_64.dimensione", "fuori_limite")
        linux = InfoPiattaforma(
            pacchetto=p_linux, pacchetto_riserva=pr_linux,
            sha256=sha_linux, dimensione=dim_linux)
    return InfoVersione(
        versione=versione, data=data_val, pacchetto=pacchetto,
        pacchetto_riserva=pacchetto_riserva, sha256=sha256,
        dimensione=dimensione, note=note, linux=linux)


def entry_zip_valida(info: zipfile.ZipInfo,
                     file_attesi: tuple = FILE_ATTESI,
                     max_file: int = MAX_FILE_BYTE,
                     visti: Optional[set] = None) -> Optional[str]:
    """None se la voce dello zip è ammessa, altrimenti il motivo del rifiuto."""
    nome = info.filename
    if info.is_dir() or nome.endswith("/"):
        return "directory"
    if "\\" in nome or "/" in nome:
        return "nome_non_ammesso"
    if nome not in file_attesi:
        return "nome_non_ammesso"
    if not NOME_ENTRY_RE.match(nome):
        return "nome_non_ammesso"
    if visti is not None and nome in visti:
        return "duplicato"
    modo = info.external_attr >> 16
    if modo and stat.S_ISLNK(modo):
        return "link"
    if info.flag_bits & 0x1:
        return "cifrata"
    if info.file_size > max_file:
        return "dimensione"
    if visti is not None:
        visti.add(nome)
    return None


def nome_backup(versione_vecchia: str, quando: datetime) -> str:
    """Nome della cartella di backup: backup_<vecchia>_<YYYYMMDD_HHMMSS>."""
    if not isinstance(versione_vecchia, str) or not VERSIONE_RE.match(
            versione_vecchia):
        raise ValueError("Versione non valida: %r" % (versione_vecchia,))
    return "backup_%s_%s" % (
        versione_vecchia, quando.strftime("%Y%m%d_%H%M%S"))


def testo_esito_script(esito: str, versione: str, vecchia: str,
                       errore: str = "") -> str:
    """JSON compatto ASCII dell'esito scritto dallo script di aggiornamento."""
    if esito not in ("ok", "rollback", "errore"):
        raise ValueError("Esito non valido: %r" % (esito,))
    return json.dumps({
        "esito": esito, "versione": versione, "da": vecchia,
        "errore": errore}, ensure_ascii=True, separators=(",", ":"))


# ---- lettura versione e controllo ----

def _chiudi_risposta(risposta) -> None:
    chiudi = getattr(risposta, "close", None)
    if callable(chiudi):
        try:
            chiudi()
        except Exception:
            pass


_PREFISSO_FILE_NON_VALIDO = "File di versione non valido: "


def _motivo_breve_versione(errore: ErroreVersioneNonValida) -> str:
    """Motivo di un tentativo senza il prefisso «File di versione non
    valido:»: il messaggio finale del controllo lo aggiunge una sola volta
    (D1, collaudo portable 3.2.0)."""
    testo = errore.messaggio_it
    if testo.startswith(_PREFISSO_FILE_NON_VALIDO):
        return testo[len(_PREFISSO_FILE_NON_VALIDO):] or errore.dettaglio
    return errore.dettaglio or testo


def leggi_versione(url_primario: str = URL_VERSIONE_PRIMARIO,
                   url_riserva: str = URL_VERSIONE_RISERVA,
                   timeout=TIMEOUT_VERSIONE,
                   max_byte: int = MAX_JSON_BYTE
                   ) -> tuple:
    """Legge version.json dal primario o, se fallisce, dalla riserva.
    Ritorna (InfoVersione, url). Solleva ErroreVersioneNonValida se almeno
    una sorgente ha risposto contenuto non valido, altrimenti ErroreRete."""
    urls = []
    for url in (url_primario, url_riserva):
        if isinstance(url, str) and url and url not in urls:
            urls.append(url)
    tentativi = []
    contenuto_non_valido = False
    codice_invalido = "agg_err_versione_json"
    for url in urls:
        if not url_consentito(url):
            contenuto_non_valido = True
            codice_invalido = "agg_err_url"
            tentativi.append("%s — URL non consentito" % url)
            continue
        try:
            risposta = requests.get(
                url, stream=True, timeout=timeout, allow_redirects=True)
        except requests.RequestException as errore:
            tentativi.append("%s — %s" % (url, errore))
            continue
        try:
            stato = getattr(risposta, "status_code", 0)
            if stato != 200:
                tentativi.append("%s — HTTP %s" % (url, stato))
                continue
            intestazioni = getattr(risposta, "headers", None) or {}
            lunghezza = intestazioni.get("Content-Length") if hasattr(
                intestazioni, "get") else None
            if lunghezza is not None:
                try:
                    if int(lunghezza) > max_byte:
                        contenuto_non_valido = True
                        codice_invalido = "agg_err_versione_grande"
                        tentativi.append(
                            "%s — file di versione troppo grande (oltre %d byte)"
                            % (url, max_byte))
                        continue
                except (TypeError, ValueError):
                    pass
            dati = bytearray()
            try:
                for blocco in risposta.iter_content(chunk_size=4096):
                    if blocco:
                        dati.extend(blocco)
                        if len(dati) > max_byte:
                            break
            except requests.RequestException as errore:
                tentativi.append("%s — %s" % (url, errore))
                continue
            if len(dati) > max_byte:
                contenuto_non_valido = True
                codice_invalido = "agg_err_versione_grande"
                tentativi.append(
                    "%s — file di versione troppo grande (oltre %d byte)"
                    % (url, max_byte))
                continue
            try:
                testo = bytes(dati).decode("utf-8")
            except UnicodeDecodeError as errore:
                contenuto_non_valido = True
                codice_invalido = "agg_err_versione_json"
                tentativi.append("%s — %s" % (url, errore))
                continue
            try:
                info = analizza_versione(testo)
            except ErroreVersioneNonValida as errore:
                contenuto_non_valido = True
                codice_invalido = errore.codice
                tentativi.append("%s — %s" % (
                    url, _motivo_breve_versione(errore)))
                continue
            return info, url
        finally:
            _chiudi_risposta(risposta)
    dettagli = "; ".join(tentativi)
    if contenuto_non_valido:
        raise ErroreVersioneNonValida(
            "File di versione non valido. %s" % dettagli,
            dettaglio=dettagli, codice=codice_invalido)
    raise ErroreRete(
        "Controllo non riuscito: server non raggiungibili. %s" % dettagli,
        dettaglio=dettagli)


def controlla_aggiornamenti(versione_locale: str = VERSIONE,
                            url_primario: str = URL_VERSIONE_PRIMARIO,
                            url_riserva: str = URL_VERSIONE_RISERVA,
                            timeout=TIMEOUT_VERSIONE,
                            piattaforma: Optional[str] = None) -> EsitoControllo:
    """Controllo su richiesta: non solleva per errori previsti.
    `piattaforma`: None riproduce il ramo Windows storico; su Linux x86_64
    con versione nuova ma senza sezione linux-x86_64 -> pacchetto_assente."""
    confronta_versioni(versione_locale, versione_locale)
    try:
        info, sorgente = leggi_versione(
            url_primario, url_riserva, timeout=timeout)
    except ErroreRete as errore:
        return EsitoControllo(
            STATO_ERRORE_RETE, versione_locale, messaggio=str(errore),
            dettaglio=errore.dettaglio)
    except ErroreVersioneNonValida as errore:
        return EsitoControllo(
            STATO_FILE_NON_VALIDO, versione_locale, messaggio=str(errore),
            dettaglio=errore.dettaglio)
    stato = valuta_aggiornamento(versione_locale, info.versione)
    if (piattaforma == PIATTAFORMA_LINUX
            and stato == STATO_DISPONIBILE and info.linux is None):
        return EsitoControllo(
            stato=STATO_PACCHETTO_ASSENTE, versione_locale=versione_locale,
            info=info, sorgente=sorgente,
            messaggio=("Nuova versione %s pubblicata, ma senza pacchetto "
                       "per Linux x86_64." % info.versione),
            dettaglio="linux-x86_64: sezione assente")
    return EsitoControllo(
        stato=stato, versione_locale=versione_locale, info=info,
        sorgente=sorgente)


# ---- download ----

def _antenato_esistente(percorso: Path) -> Path:
    """Prima cartella esistente risalendo i genitori (per disk_usage)."""
    p = Path(percorso)
    while not p.is_dir() and p != p.parent:
        p = p.parent
    return p


def _rimuovi_se_vuota(percorso: Path) -> bool:
    """Rimuove la cartella solo se esiste, non è un link ed è vuota."""
    p = Path(percorso)
    try:
        if p.is_symlink() or not p.is_dir():
            return False
        p.rmdir()
        return True
    except OSError:
        return False


def cartella_aggiornamenti() -> Path:
    """Cartella di lavoro degli aggiornamenti (cartella_dati()/Aggiornamenti):
    NON viene creata qui, nasce al primo bisogno."""
    return Path(cartella_dati()) / CARTELLA_AGGIORNAMENTI


def destinazione_aggiornamento() -> Path:
    """Cartella del programma da aggiornare (accanto a TRILogos.exe)."""
    return Path(cartella_programma())


def scarica_aggiornamento(info: InfoVersione, cartella: Path,
                          progress: Optional[Callable[[int, int], None]] = None,
                          cancel: Optional[threading.Event] = None,
                          timeout=TIMEOUT_PACCHETTO,
                          on_sorgente: Optional[Callable[[int, str], None]] = None,
                          piattaforma: Optional[str] = None
                          ) -> EsitoDownload:
    """Scarica il pacchetto in cartella/<nome_archivio> (zip su Windows,
    tar.gz su Linux x86_64; default storico: Windows) con file .part,
    SHA-256 incrementale, verifica dimensione e fallback alla riserva.
    Annullamento utente: nessun fallback, .part rimosso."""
    cartella = Path(cartella)
    piattaforma_eff = (PIATTAFORMA_WINDOWS if piattaforma is None
                       else piattaforma)
    pacchetto = info_pacchetto(info, piattaforma_eff)
    if pacchetto is None:
        raise ErroreDownload(
            "Nessun pacchetto per questa piattaforma.",
            dettaglio="piattaforma: %s" % (piattaforma_eff or "sconosciuta"),
            codice="agg_err_piattaforma")
    dimensione = int(pacchetto.dimensione)
    try:
        libero = shutil.disk_usage(_antenato_esistente(cartella)).free
    except OSError as errore:
        raise ErroreAggiornamento(
            "Impossibile leggere lo spazio libero su disco (%s)" % cartella,
            dettaglio=str(cartella), codice="agg_err_scrittura") from errore
    necessario = 3 * dimensione + MARGINE_SPAZIO
    if libero < necessario:
        raise ErroreSpazio(
            "Spazio su disco insufficiente: servono %s, disponibili %s (%s)"
            % (formatta_dimensione(necessario),
               formatta_dimensione(libero), cartella),
            dettaglio="servono %s, disponibili %s (%s)" % (
                formatta_dimensione(necessario),
                formatta_dimensione(libero), cartella),
            codice="agg_err_spazio")
    if cancel is not None and cancel.is_set():
        raise AggiornamentoAnnullato("Download annullato.",
                                     dettaglio="annullato prima dell'avvio")
    finale = cartella / nome_archivio(info.versione, piattaforma_eff)
    parziale = Path(str(finale) + ".part")
    creata_da_noi = False

    def prepara_cartella() -> None:
        nonlocal creata_da_noi
        if cartella.exists():
            return
        try:
            cartella.mkdir(parents=True, exist_ok=True)
        except OSError as errore:
            raise ErroreAggiornamento(
                "Impossibile creare la cartella %s" % cartella,
                dettaglio=str(cartella),
                codice="agg_err_scrittura") from errore
        creata_da_noi = True

    def pulisci_parziale() -> None:
        try:
            parziale.unlink(missing_ok=True)
        except OSError:
            pass
        if creata_da_noi:
            _rimuovi_se_vuota(cartella)

    if cartella.is_dir() and not cartella.is_symlink():
        try:
            parziale.unlink(missing_ok=True)
        except OSError:
            pass
    sorgenti = []
    for url, da_riserva in ((pacchetto.pacchetto, False),
                            (pacchetto.pacchetto_riserva, True)):
        if not any(esistente == url for esistente, _ in sorgenti):
            sorgenti.append((url, da_riserva))
    errori = []
    for indice, (url, da_riserva) in enumerate(sorgenti):
        if on_sorgente is not None:
            try:
                on_sorgente(indice, url)
            except Exception:
                pass
        if cancel is not None and cancel.is_set():
            raise AggiornamentoAnnullato("Download annullato.",
                                         dettaglio="annullato prima del download")
        if not url_consentito(url):
            errori.append(ErroreDownload(
                "URL del pacchetto non consentito: %s" % url,
                dettaglio="URL non consentito", codice="agg_err_url"))
            continue
        try:
            risposta = requests.get(
                url, stream=True, timeout=timeout, allow_redirects=True)
        except requests.RequestException as errore:
            errori.append(ErroreDownload(
                "Errore di rete su %s: %s" % (url, errore),
                dettaglio=str(errore)))
            continue
        riuscito = False
        try:
            stato = getattr(risposta, "status_code", 0)
            if stato != 200:
                errori.append(ErroreDownload(
                    "Risposta HTTP %s da %s" % (stato, url),
                    dettaglio="HTTP %s" % stato))
                continue
            intestazioni = getattr(risposta, "headers", None) or {}
            lunghezza = intestazioni.get("Content-Length") if hasattr(
                intestazioni, "get") else None
            if lunghezza is not None:
                try:
                    dichiarata = int(lunghezza)
                except (TypeError, ValueError):
                    dichiarata = -1
                if dichiarata != dimensione:
                    errori.append(ErroreDimensione(
                        "Dimensione del pacchetto non corrispondente: attesa "
                        "%d, dichiarata %d" % (dimensione, dichiarata),
                        dettaglio="attesa %d, dichiarata %d" % (
                            dimensione, dichiarata)))
                    continue
            hasher = hashlib.sha256()
            fatto = 0
            try:
                prepara_cartella()
                file_out = open(parziale, "wb")
            except OSError as errore:
                pulisci_parziale()
                raise ErroreAggiornamento(
                    "Impossibile scrivere nella cartella %s" % cartella,
                    dettaglio=str(cartella),
                    codice="agg_err_scrittura") from errore
            try:
                for blocco in risposta.iter_content(chunk_size=256 * 1024):
                    if cancel is not None and cancel.is_set():
                        raise AggiornamentoAnnullato(
                            "Download annullato.",
                            dettaglio="annullato durante il download")
                    if not blocco:
                        continue
                    fatto += len(blocco)
                    if fatto > dimensione:
                        raise ErroreDimensione(
                            "Dimensione del pacchetto non corrispondente: attesa "
                            "%d, ricevuta almeno %d" % (dimensione, fatto),
                            dettaglio="attesa %d, ricevuta almeno %d" % (
                                dimensione, fatto))
                    file_out.write(blocco)
                    hasher.update(blocco)
                    if progress is not None:
                        progress(fatto, dimensione)
            except AggiornamentoAnnullato:
                file_out.close()
                pulisci_parziale()
                raise
            except ErroreDimensione as errore:
                file_out.close()
                pulisci_parziale()
                errori.append(errore)
                continue
            except requests.RequestException as errore:
                file_out.close()
                pulisci_parziale()
                errori.append(ErroreDownload(
                    "Errore di rete durante il download: %s" % errore,
                    dettaglio=str(errore)))
                continue
            except OSError as errore:
                file_out.close()
                pulisci_parziale()
                raise ErroreAggiornamento(
                    "Impossibile scrivere nella cartella %s" % cartella,
                    dettaglio=str(cartella),
                    codice="agg_err_scrittura") from errore
            finally:
                try:
                    file_out.close()
                except Exception:
                    pass
            if cancel is not None and cancel.is_set():
                pulisci_parziale()
                raise AggiornamentoAnnullato("Download annullato.",
                                             dettaglio="annullato a fine stream")
            if fatto != dimensione:
                pulisci_parziale()
                errori.append(ErroreDimensione(
                    "Dimensione del pacchetto non corrispondente: attesa %d, "
                    "ricevuta %d" % (dimensione, fatto),
                    dettaglio="attesa %d, ricevuta %d" % (dimensione, fatto)))
                continue
            if hasher.hexdigest() != pacchetto.sha256.lower():
                pulisci_parziale()
                errori.append(ErroreHash(
                    "SHA-256 del pacchetto non valido: il file scaricato non "
                    "corrisponde a quello dichiarato.",
                    dettaglio="impronta calcolata diversa da quella dichiarata"))
                continue
            try:
                parziale.replace(finale)
            except OSError as errore:
                pulisci_parziale()
                errori.append(ErroreAggiornamento(
                    "Impossibile salvare il pacchetto in %s" % cartella,
                    dettaglio=str(cartella), codice="agg_err_scrittura"))
                continue
            riuscito = True
            return EsitoDownload(finale, url, da_riserva)
        finally:
            _chiudi_risposta(risposta)
            if not riuscito:
                pulisci_parziale()
    pulisci_parziale()
    if errori:
        if all(isinstance(e, ErroreHash) for e in errori):
            raise errori[-1]
        if all(isinstance(e, ErroreDimensione) for e in errori):
            raise errori[-1]
        dettagli = "; ".join(str(e) for e in errori)
        raise ErroreDownload("Download non riuscito. %s" % dettagli,
                             dettaglio=dettagli, codice="agg_err_download")
    raise ErroreDownload("Download non riuscito.",
                         dettaglio="nessuna sorgente disponibile",
                         codice="agg_err_download")


# ---- estrazione sicura (allowlist piatta) ----

def _rimuovi_percorso(percorso: Path) -> None:
    try:
        if percorso.is_symlink() or percorso.is_file():
            percorso.unlink(missing_ok=True)
        elif percorso.is_dir():
            shutil.rmtree(percorso)
    except OSError:
        pass


def _errore_voce(motivo: str, dettaglio: str) -> ErrorePacchetto:
    codice, testo = _MOTIVI_ZIP.get(
        motivo, ("agg_err_nome_ammesso", "nome non ammesso"))
    return ErrorePacchetto(
        "Pacchetto di aggiornamento non valido: %s (%s)" % (testo, dettaglio),
        dettaglio=dettaglio, codice=codice)


def estrai_pacchetto(archivio: Path, cartella_destinazione: Path,
                     file_attesi: Optional[tuple] = None,
                     max_estratto: int = MAX_ESTRATTO_BYTE,
                     max_file: int = MAX_FILE_BYTE,
                     piattaforma: Optional[str] = None) -> Path:
    """Estrazione sicura in due fasi, con dispatch per piattaforma (PL-8):
    Windows (default storico) -> ZIP con FILE_ATTESI; Linux x86_64 -> tar.gz
    con FILE_ATTESI_LINUX (estrai_pacchetto_tar). `file_attesi` esplicito
    ha precedenza. Valida TUTTE le voci prima di scrivere; staging
    <nome>.tmp poi rename in destinazione."""
    piattaforma_eff = (PIATTAFORMA_WINDOWS if piattaforma is None
                       else piattaforma)
    if piattaforma_eff != PIATTAFORMA_WINDOWS:
        attesi_tar = (FILE_ATTESI_LINUX if file_attesi is None
                      else tuple(file_attesi))
        return estrai_pacchetto_tar(
            archivio, cartella_destinazione, file_attesi=attesi_tar,
            max_estratto=max_estratto, max_file=max_file)
    zip_path = Path(archivio)
    cartella_destinazione = Path(cartella_destinazione)
    attesi = FILE_ATTESI if file_attesi is None else tuple(file_attesi)
    tmp = cartella_destinazione.with_name(
        cartella_destinazione.name + ".tmp")
    try:
        archivio_zip = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError) as errore:
        raise ErrorePacchetto(
            "Pacchetto di aggiornamento non valido: %s" % errore,
            dettaglio=str(errore), codice="agg_err_estrazione") from errore
    try:
        visti = set()
        per_nome = {}
        totale_dichiarato = 0
        with archivio_zip as archivio:
            for info_entry in archivio.infolist():
                motivo = entry_zip_valida(
                    info_entry, attesi, max_file, visti)
                if motivo is not None:
                    raise _errore_voce(motivo, info_entry.filename)
                per_nome[info_entry.filename] = info_entry
                totale_dichiarato += info_entry.file_size
            mancanti = [nome for nome in attesi if nome not in per_nome]
            if mancanti:
                elenco = ", ".join(mancanti)
                raise ErrorePacchetto(
                    "Pacchetto incompleto: mancano %s" % elenco,
                    dettaglio=elenco, codice="agg_err_incompleto")
            if totale_dichiarato > max_estratto:
                raise ErrorePacchetto(
                    "Pacchetto di aggiornamento non valido: dimensione totale "
                    "oltre il limite (%d byte)" % max_estratto,
                    dettaglio="dimensione totale oltre %d byte" % max_estratto,
                    codice="agg_err_file_grande")
            _rimuovi_percorso(tmp)
            try:
                tmp.mkdir(parents=True, exist_ok=False)
            except OSError as errore:
                raise ErrorePacchetto(
                    "Pacchetto di aggiornamento non valido: %s" % errore,
                    dettaglio=str(errore), codice="agg_err_estrazione") from errore
            try:
                scritti = 0
                base_risolta = tmp.resolve()
                for nome in attesi:
                    info_entry = per_nome[nome]
                    destinazione = tmp / nome
                    if destinazione.resolve().parent != base_risolta:
                        raise _errore_voce("nome_non_ammesso", nome)
                    if destinazione.exists():
                        raise _errore_voce("duplicato", nome)
                    try:
                        with archivio.open(info_entry, "r") as sorgente:
                            with open(destinazione, "xb") as uscita:
                                contati = 0
                                while True:
                                    blocco = sorgente.read(256 * 1024)
                                    if not blocco:
                                        break
                                    contati += len(blocco)
                                    scritti += len(blocco)
                                    if (contati > info_entry.file_size
                                            or scritti > max_estratto):
                                        raise _errore_voce(
                                            "dimensione", nome)
                                    uscita.write(blocco)
                    except ErrorePacchetto:
                        raise
                    except (OSError, zipfile.BadZipFile, RuntimeError,
                            EOFError) as errore:
                        raise ErrorePacchetto(
                            "Pacchetto di aggiornamento non valido: %s" % errore,
                            dettaglio=str(errore),
                            codice="agg_err_estrazione") from errore
                    if contati != info_entry.file_size:
                        raise _errore_voce("dimensione", nome)
            except Exception:
                _rimuovi_percorso(tmp)
                raise
        if cartella_destinazione.exists():
            if not cartella_destinazione.is_dir():
                raise ErrorePacchetto(
                    "Pacchetto di aggiornamento non valido: destinazione non valida",
                    dettaglio="destinazione non valida",
                    codice="agg_err_estrazione")
            contenuti = list(cartella_destinazione.iterdir())
            if any(voce.name not in attesi for voce in contenuti):
                raise ErrorePacchetto(
                    "Pacchetto di aggiornamento non valido: destinazione non valida",
                    dettaglio="destinazione non valida",
                    codice="agg_err_estrazione")
            _rimuovi_percorso(cartella_destinazione)
        try:
            tmp.replace(cartella_destinazione)
        except OSError as errore:
            _rimuovi_percorso(tmp)
            raise ErrorePacchetto(
                "Pacchetto di aggiornamento non valido: %s" % errore,
                dettaglio=str(errore), codice="agg_err_estrazione") from errore
        return cartella_destinazione
    except Exception:
        _rimuovi_percorso(tmp)
        raise


def entry_tar_valida(membro: tarfile.TarInfo,
                     file_attesi: tuple = FILE_ATTESI_LINUX,
                     max_file: int = MAX_FILE_BYTE,
                     visti: Optional[set] = None) -> Optional[str]:
    """None se il membro del tar e' ammesso, altrimenti il motivo: solo file
    regolari piatti in allowlist esatta, senza traversal/duplicati/oversize;
    directory e link rifiutati esplicitamente."""
    nome = membro.name
    if membro.isdir():
        return "directory"
    if membro.issym() or membro.islnk():
        return "link"
    if not membro.isfile():
        return "nome_non_ammesso"  # chr/blk/fifo/altro non regolare
    if ("/" in nome or "\\" in nome or nome.startswith("/")
            or ".." in nome or not nome):
        return "nome_non_ammesso"
    if nome not in file_attesi:
        return "nome_non_ammesso"
    if not NOME_ENTRY_RE.match(nome):
        return "nome_non_ammesso"
    if visti is not None and nome in visti:
        return "duplicato"
    if membro.size < 0 or membro.size > max_file:
        return "dimensione"
    if visti is not None:
        visti.add(nome)
    return None


def estrai_pacchetto_tar(tar_path: Path, cartella_destinazione: Path,
                         file_attesi: tuple = FILE_ATTESI_LINUX,
                         eseguibili: tuple = ESEGUIBILI_LINUX,
                         max_estratto: int = MAX_ESTRATTO_BYTE,
                         max_file: int = MAX_FILE_BYTE) -> Path:
    """Estrazione sicura di un tar.gz piatto (PL-8): valida tutti i membri
    prima di scrivere (allowlist esatta, niente traversal/extra/mancanti/
    duplicati/directory/symlink/hardlink/device/FIFO/oversize); staging
    <nome>.tmp; byte contati == size; permessi normalizzati 755 per gli
    eseguibili e 644 per gli altri."""
    tar_path = Path(tar_path)
    cartella_destinazione = Path(cartella_destinazione)
    attesi = tuple(file_attesi)
    tmp = cartella_destinazione.with_name(
        cartella_destinazione.name + ".tmp")
    try:
        archivio = tarfile.open(tar_path, "r:gz")
    except (tarfile.TarError, OSError, EOFError) as errore:
        raise ErrorePacchetto(
            "Pacchetto di aggiornamento non valido: %s" % errore,
            dettaglio=str(errore), codice="agg_err_estrazione") from errore
    try:
        visti = set()
        per_nome = {}
        totale_dichiarato = 0
        with archivio:
            try:
                membri = archivio.getmembers()
            except (tarfile.TarError, OSError, EOFError) as errore:
                raise ErrorePacchetto(
                    "Pacchetto di aggiornamento non valido: %s" % errore,
                    dettaglio=str(errore),
                    codice="agg_err_estrazione") from errore
            for membro in membri:
                motivo = entry_tar_valida(membro, attesi, max_file, visti)
                if motivo is not None:
                    raise _errore_voce(motivo, membro.name)
                per_nome[membro.name] = membro
                totale_dichiarato += membro.size
            mancanti = [nome for nome in attesi if nome not in per_nome]
            if mancanti:
                elenco = ", ".join(mancanti)
                raise ErrorePacchetto(
                    "Pacchetto incompleto: mancano %s" % elenco,
                    dettaglio=elenco, codice="agg_err_incompleto")
            if totale_dichiarato > max_estratto:
                raise ErrorePacchetto(
                    "Pacchetto di aggiornamento non valido: dimensione totale "
                    "oltre il limite (%d byte)" % max_estratto,
                    dettaglio="dimensione totale oltre %d byte" % max_estratto,
                    codice="agg_err_file_grande")
            _rimuovi_percorso(tmp)
            try:
                tmp.mkdir(parents=True, exist_ok=False)
            except OSError as errore:
                raise ErrorePacchetto(
                    "Pacchetto di aggiornamento non valido: %s" % errore,
                    dettaglio=str(errore),
                    codice="agg_err_estrazione") from errore
            try:
                scritti = 0
                base_risolta = tmp.resolve()
                for nome in attesi:
                    membro = per_nome[nome]
                    destinazione = tmp / nome
                    if destinazione.resolve().parent != base_risolta:
                        raise _errore_voce("nome_non_ammesso", nome)
                    if destinazione.exists():
                        raise _errore_voce("duplicato", nome)
                    try:
                        sorgente = archivio.extractfile(membro)
                    except (tarfile.TarError, KeyError, OSError,
                            EOFError) as errore:
                        raise ErrorePacchetto(
                            "Pacchetto di aggiornamento non valido: %s" % errore,
                            dettaglio=str(errore),
                            codice="agg_err_estrazione") from errore
                    if sorgente is None:
                        raise _errore_voce("nome_non_ammesso", nome)
                    try:
                        with sorgente:
                            with open(destinazione, "xb") as uscita:
                                contati = 0
                                while True:
                                    blocco = sorgente.read(256 * 1024)
                                    if not blocco:
                                        break
                                    contati += len(blocco)
                                    scritti += len(blocco)
                                    if (contati > membro.size
                                            or scritti > max_estratto):
                                        raise _errore_voce("dimensione", nome)
                                    uscita.write(blocco)
                    except ErrorePacchetto:
                        raise
                    except (OSError, tarfile.TarError, EOFError) as errore:
                        raise ErrorePacchetto(
                            "Pacchetto di aggiornamento non valido: %s" % errore,
                            dettaglio=str(errore),
                            codice="agg_err_estrazione") from errore
                    if contati != membro.size:
                        raise _errore_voce("dimensione", nome)
                    try:
                        os.chmod(destinazione,
                                 0o755 if nome in eseguibili else 0o644)
                    except OSError:
                        pass
            except Exception:
                _rimuovi_percorso(tmp)
                raise
        if cartella_destinazione.exists():
            if not cartella_destinazione.is_dir():
                raise ErrorePacchetto(
                    "Pacchetto di aggiornamento non valido: destinazione non valida",
                    dettaglio="destinazione non valida",
                    codice="agg_err_estrazione")
            contenuti = list(cartella_destinazione.iterdir())
            if any(voce.name not in attesi for voce in contenuti):
                raise ErrorePacchetto(
                    "Pacchetto di aggiornamento non valido: destinazione non valida",
                    dettaglio="destinazione non valida",
                    codice="agg_err_estrazione")
            _rimuovi_percorso(cartella_destinazione)
        try:
            tmp.replace(cartella_destinazione)
        except OSError as errore:
            _rimuovi_percorso(tmp)
            raise ErrorePacchetto(
                "Pacchetto di aggiornamento non valido: %s" % errore,
                dettaglio=str(errore), codice="agg_err_estrazione") from errore
        return cartella_destinazione
    except Exception:
        _rimuovi_percorso(tmp)
        raise


# ---- script di applicazione (Windows .cmd) ----

def _template_script() -> str:
    for nome in FILE_ATTESI:
        try:
            nome.encode("ascii")
        except UnicodeEncodeError as errore:
            raise ErrorePacchetto(
                "Pacchetto di aggiornamento non valido: %s" % errore,
                dettaglio=str(errore), codice="agg_err_estrazione") from errore
    elenco = " ".join(FILE_ATTESI)
    script = r"""@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem TRILogos update script - generated ASCII template, paths from environment
if not defined TL_STAGING goto :prereq
if not defined TL_TARGET goto :prereq
if not defined TL_BACKUP goto :prereq
if not defined TL_LOG goto :prereq
if not defined TL_ESITO goto :prereq
if not defined TL_VERSIONE goto :prereq
if not defined TL_VECCHIA goto :prereq
if "%TL_STAGING%"=="" goto :prereq
if "%TL_TARGET%"=="" goto :prereq
if "%TL_BACKUP%"=="" goto :prereq
if "%TL_LOG%"=="" goto :prereq
if "%TL_ESITO%"=="" goto :prereq
cd /d "%TL_TARGET%" 2>nul
>>"%TL_LOG%" echo [%DATE% %TIME%] avvio %TL_VECCHIA% -^> %TL_VERSIONE% 2>nul
if "%TL_SALTA_ATTESA%"=="1" goto :attesa_fatta
set /a ATTESA=0
:giro_attesa
set /a ATTESA+=1
if %ATTESA% GTR 120 goto :timeout
tasklist /NH /FI "IMAGENAME eq TRILogos.exe" /FO CSV 2>nul | findstr /I /C:"TRILogos.exe" >nul
if errorlevel 1 goto :attesa_fatta
ping -n 2 127.0.0.1 >nul
goto :giro_attesa
:timeout
>>"%TL_LOG%" echo [%DATE% %TIME%] attesa_timeout 2>nul
> "%TL_ESITO%" echo {"esito":"rollback","versione":"%TL_VERSIONE%","da":"%TL_VECCHIA%","errore":"attesa_timeout"}
exit /b 3
:attesa_fatta
for %%F in (@@FILE@@) do if not exist "%TL_STAGING%\%%F" goto :staging_incompleta
mkdir "%TL_BACKUP%" 2>nul
if errorlevel 1 goto :backup_fallito
for %%F in (@@FILE@@) do (
  if exist "%TL_TARGET%\%%F" (
    copy /Y /B "%TL_TARGET%\%%F" "%TL_BACKUP%\%%F" >nul 2>nul
    if errorlevel 1 goto :backup_fallito
  )
)
if exist "%TL_BACKUP%\copiati.txt" del /Q "%TL_BACKUP%\copiati.txt" >nul 2>nul
set "CODICE="
for %%F in (@@FILE@@) do (
  call :copia_file %%F
  if errorlevel 1 goto :rollback
)
> "%TL_ESITO%" echo {"esito":"ok","versione":"%TL_VERSIONE%","da":"%TL_VECCHIA%","errore":""}
>>"%TL_LOG%" echo [%DATE% %TIME%] ok 2>nul
if exist "%TL_STAGING%" rmdir /S /Q "%TL_STAGING%" 2>nul
if defined TL_ZIP if exist "%TL_ZIP%" del /Q "%TL_ZIP%" 2>nul
if defined TL_EXE if exist "%TL_EXE%" start "" "%TL_EXE%"
exit /b 0
:copia_file
setlocal EnableDelayedExpansion
set "CF=%~1"
set /a TENT=0
:copia_retry
set /a TENT+=1
copy /Y /B "%TL_STAGING%\!CF!" "%TL_TARGET%\!CF!" >nul 2>nul
if not errorlevel 1 goto :copia_ok
if !TENT! GEQ 5 (
  endlocal
  set "CODICE=copia_fallita"
  exit /b 1
)
ping -n 2 127.0.0.1 >nul
goto :copia_retry
:copia_ok
>>"%TL_BACKUP%\copiati.txt" echo !CF!
fc /b "%TL_STAGING%\!CF!" "%TL_TARGET%\!CF!" >nul 2>nul
if errorlevel 1 (
  endlocal
  set "CODICE=verifica_fallita"
  exit /b 1
)
endlocal
exit /b 0
:rollback
>>"%TL_LOG%" echo [%DATE% %TIME%] rollback %CODICE% 2>nul
set "ROLLBACK_FALLITO="
if not exist "%TL_BACKUP%\copiati.txt" goto :rollback_fine
for /F "usebackq delims=" %%F in ("%TL_BACKUP%\copiati.txt") do call :ripristina_file %%F
:rollback_fine
if defined ROLLBACK_FALLITO goto :rollback_fallito
> "%TL_ESITO%" echo {"esito":"rollback","versione":"%TL_VERSIONE%","da":"%TL_VECCHIA%","errore":"%CODICE%"}
if exist "%TL_STAGING%" rmdir /S /Q "%TL_STAGING%" 2>nul
if defined TL_ZIP if exist "%TL_ZIP%" del /Q "%TL_ZIP%" 2>nul
if defined TL_EXE if exist "%TL_EXE%" start "" "%TL_EXE%"
exit /b 1
:ripristina_file
setlocal EnableDelayedExpansion
set "RF=%~1"
if exist "%TL_BACKUP%\!RF!" goto :ripristina_backup
del /Q "%TL_TARGET%\!RF!" >nul 2>nul
if exist "%TL_TARGET%\!RF!" (
  endlocal
  set "ROLLBACK_FALLITO=1"
  exit /b 0
)
endlocal
exit /b 0
:ripristina_backup
set /a RT=0
:ripristina_retry
set /a RT+=1
copy /Y /B "%TL_BACKUP%\!RF!" "%TL_TARGET%\!RF!" >nul 2>nul
if not errorlevel 1 goto :ripristina_verifica
if !RT! GEQ 5 (
  endlocal
  set "ROLLBACK_FALLITO=1"
  exit /b 0
)
ping -n 2 127.0.0.1 >nul
goto :ripristina_retry
:ripristina_verifica
fc /b "%TL_BACKUP%\!RF!" "%TL_TARGET%\!RF!" >nul 2>nul
if errorlevel 1 (
  endlocal
  set "ROLLBACK_FALLITO=1"
  exit /b 0
)
endlocal
exit /b 0
:rollback_fallito
> "%TL_ESITO%" echo {"esito":"errore","versione":"%TL_VERSIONE%","da":"%TL_VECCHIA%","errore":"rollback_fallito"}
>>"%TL_LOG%" echo [%DATE% %TIME%] rollback_fallito 2>nul
if defined TL_EXE if exist "%TL_EXE%" start "" "%TL_EXE%"
exit /b 4
:staging_incompleta
set "CODICE=staging_incompleta"
goto :nessuna_modifica
:backup_fallito
set "CODICE=backup_fallito"
goto :nessuna_modifica
:nessuna_modifica
>>"%TL_LOG%" echo [%DATE% %TIME%] %CODICE% 2>nul
> "%TL_ESITO%" echo {"esito":"rollback","versione":"%TL_VERSIONE%","da":"%TL_VECCHIA%","errore":"%CODICE%"}
if exist "%TL_STAGING%" rmdir /S /Q "%TL_STAGING%" 2>nul
if defined TL_ZIP if exist "%TL_ZIP%" del /Q "%TL_ZIP%" 2>nul
if defined TL_EXE if exist "%TL_EXE%" start "" "%TL_EXE%"
exit /b 1
:prereq
exit /b 2
"""
    return script.replace("@@FILE@@", elenco)


def _template_script_posix() -> str:
    """Template /bin/sh (PL-9) ASCII puro con LF: nessun percorso interpolato,
    tutto dalle variabili d'ambiente TL_*; usato solo su Linux x86_64."""
    script = r"""#!/bin/sh
# TRILogos update script - generated ASCII template, paths from environment
# Linux x86_64: attende TL_PID e TL_PID_GENITORE (max 120 s), backup in
# TL_BACKUP, copia con 5 tentativi e cmp -s, rollback, esito JSON, riavvio.
set -u

if [ -z "${TL_STAGING:-}" ] || [ -z "${TL_TARGET:-}" ] || [ -z "${TL_BACKUP:-}" ] || [ -z "${TL_LOG:-}" ] || [ -z "${TL_ESITO:-}" ] || [ -z "${TL_VERSIONE:-}" ] || [ -z "${TL_VECCHIA:-}" ]; then
  exit 2
fi

FILE_ATTESI="TRILogos avvia_trilogos.sh trilogos.desktop installa_trilogos_desktop.sh LEGGIMI_Linux.txt README.md TUTORIAL.md TUTORIAL_EN.md CHANGELOG.md LICENSE icona_trilogos.png config.json"
ESEGUIBILI="TRILogos avvia_trilogos.sh installa_trilogos_desktop.sh"
CODICE=""

log() {
  printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$TL_LOG" 2>/dev/null || true
}

scrivi_esito() {
  printf '{"esito":"%s","versione":"%s","da":"%s","errore":"%s"}\n' "$1" "$TL_VERSIONE" "$TL_VECCHIA" "$2" > "$TL_ESITO"
}

pulizia() {
  if [ -n "${TL_STAGING:-}" ]; then rm -rf "$TL_STAGING" 2>/dev/null || true; fi
  if [ -n "${TL_TAR:-}" ]; then rm -f "$TL_TAR" 2>/dev/null || true; fi
}

riavvia() {
  if [ -n "${TL_EXE:-}" ] && [ -x "$TL_EXE" ]; then
    (cd "$TL_TARGET" 2>/dev/null && nohup "$TL_EXE" >/dev/null 2>&1 &) || true
  fi
}

nessuna_modifica() {
  log "$CODICE"
  scrivi_esito "rollback" "$CODICE"
  pulizia
  riavvia
  exit 1
}

log "avvio $TL_VECCHIA -> $TL_VERSIONE"

# TL_SALTA_ATTESA=1 solo test: salta l'attesa dei PID
if [ "${TL_SALTA_ATTESA:-0}" != "1" ]; then
  attesa=0
  while :; do
    vivo=0
    if [ -n "${TL_PID:-}" ] && kill -0 "$TL_PID" 2>/dev/null; then vivo=1; fi
    if [ -n "${TL_PID_GENITORE:-}" ] && [ "$TL_PID_GENITORE" != "${TL_PID:-}" ] && kill -0 "$TL_PID_GENITORE" 2>/dev/null; then vivo=1; fi
    if [ "$vivo" -eq 0 ]; then break; fi
    if [ "$attesa" -ge 120 ]; then
      log "attesa_timeout"
      scrivi_esito "rollback" "attesa_timeout"
      exit 3
    fi
    sleep 1
    attesa=$((attesa + 1))
  done
fi

for F in $FILE_ATTESI; do
  if [ ! -f "$TL_STAGING/$F" ]; then
    CODICE="staging_incompleta"
    nessuna_modifica
  fi
done
for F in $ESEGUIBILI; do
  if [ ! -x "$TL_STAGING/$F" ]; then
    CODICE="staging_incompleta"
    nessuna_modifica
  fi
done

if ! mkdir -p "$TL_BACKUP" 2>/dev/null; then
  CODICE="backup_fallito"
  nessuna_modifica
fi
for F in $FILE_ATTESI; do
  if [ -e "$TL_TARGET/$F" ]; then
    if ! cp -p "$TL_TARGET/$F" "$TL_BACKUP/$F" 2>/dev/null; then
      CODICE="backup_fallito"
      nessuna_modifica
    fi
  fi
done
if ! : > "$TL_BACKUP/copiati.txt" 2>/dev/null; then
  CODICE="backup_fallito"
  nessuna_modifica
fi

copia_file() {
  CF="$1"
  tent=0
  esito_copia=1
  while [ "$tent" -lt 5 ]; do
    tent=$((tent + 1))
    if cp -p "$TL_STAGING/$CF" "$TL_TARGET/$CF" 2>/dev/null; then
      esito_copia=0
      break
    fi
    sleep 1
  done
  if [ "$esito_copia" -ne 0 ]; then
    CODICE="copia_fallita"
    return 1
  fi
  printf '%s\n' "$CF" >> "$TL_BACKUP/copiati.txt" 2>/dev/null || true
  if ! cmp -s "$TL_STAGING/$CF" "$TL_TARGET/$CF"; then
    CODICE="verifica_fallita"
    return 1
  fi
  case "$CF" in
    TRILogos|avvia_trilogos.sh|installa_trilogos_desktop.sh)
      chmod 755 "$TL_TARGET/$CF" 2>/dev/null || true ;;
  esac
  return 0
}

rollback() {
  log "rollback $CODICE"
  fallito=0
  if [ -f "$TL_BACKUP/copiati.txt" ]; then
    while IFS= read -r RF; do
      if [ -z "$RF" ]; then continue; fi
      if [ -f "$TL_BACKUP/$RF" ]; then
        rt=0
        ok=1
        while [ "$rt" -lt 5 ]; do
          rt=$((rt + 1))
          if cp -p "$TL_BACKUP/$RF" "$TL_TARGET/$RF" 2>/dev/null; then
            ok=0
            break
          fi
          sleep 1
        done
        if [ "$ok" -ne 0 ] || ! cmp -s "$TL_BACKUP/$RF" "$TL_TARGET/$RF"; then
          fallito=1
        fi
      else
        rm -f "$TL_TARGET/$RF" 2>/dev/null || true
        if [ -e "$TL_TARGET/$RF" ] || [ -L "$TL_TARGET/$RF" ]; then
          fallito=1
        fi
      fi
    done < "$TL_BACKUP/copiati.txt"
  fi
  if [ "$fallito" -ne 0 ]; then
    scrivi_esito "errore" "rollback_fallito"
    log "rollback_fallito"
    riavvia
    exit 4
  fi
  scrivi_esito "rollback" "$CODICE"
  pulizia
  riavvia
  exit 1
}

for F in $FILE_ATTESI; do
  if ! copia_file "$F"; then
    rollback
  fi
done

scrivi_esito "ok" ""
log "ok"
pulizia
riavvia
exit 0
"""
    script.encode("ascii")
    return script.replace("\r\n", "\n")


def prepara_script_aggiornamento(cartella_staging: Path, destinazione: Path,
                                 cartella_backup: Path, zip_path: Path,
                                 script_path: Path, esito_path: Path,
                                 log_path: Path,
                                 piattaforma: Optional[str] = None) -> Path:
    """Scrive il template .cmd ASCII puro (Windows/default storico) o .sh
    (Linux x86_64): i percorsi arrivano SOLO dalle variabili d'ambiente TL_*.
    Ritorna il percorso dello script."""
    script_path = Path(script_path)
    piattaforma_eff = (PIATTAFORMA_WINDOWS if piattaforma is None
                       else piattaforma)
    if piattaforma_eff == PIATTAFORMA_LINUX:
        contenuto = _template_script_posix()
    else:
        contenuto = _template_script()
    try:
        contenuto.encode("ascii")
    except UnicodeEncodeError as errore:
        raise ErrorePacchetto(
            "Pacchetto di aggiornamento non valido: %s" % errore,
            dettaglio=str(errore), codice="agg_err_estrazione") from errore
    try:
        script_path.parent.mkdir(parents=True, exist_ok=True)
        script_path.write_bytes(contenuto.encode("ascii"))
        if piattaforma_eff == PIATTAFORMA_LINUX:
            try:
                os.chmod(script_path, 0o644)
            except OSError:
                pass
    except OSError as errore:
        raise ErroreAggiornamento(
            "Impossibile scrivere lo script in %s" % script_path.parent,
            dettaglio=str(script_path.parent),
            codice="agg_err_scrittura") from errore
    return script_path


# D-LX12: il bootloader onefile di PyInstaller lascia nel proprio ambiente
# variabili che puntano alla _MEI del processo corrente (_PYI_*, _MEIPASS2,
# LD_LIBRARY_PATH). Lo script di aggiornamento e il bundle rilanciato devono
# ricevere un ambiente ripulito: dopo la sostituzione la vecchia _MEI non
# esiste più e il nuovo processo non ripartirebbe.
_PYI_PREFISSO = "_PYI_"
_PYI_ESATTE = ("_MEIPASS2",)
_VAR_LD = "LD_LIBRARY_PATH"
_VAR_LD_ORIG = "LD_LIBRARY_PATH_ORIG"


def _voce_mei(voce: str) -> bool:
    """Vero se la voce di LD_LIBRARY_PATH punta a una cartella _MEI* creata
    da PyInstaller (es. /tmp/_MEI00002793DJJblu) o a un suo sottopercorso."""
    parti = voce.replace("\\", "/").split("/")
    return any(parte.startswith("_MEI") for parte in parti)


def ambiente_rilancio(ambiente: Optional[dict] = None,
                      base: Optional[dict] = None) -> dict:
    """Ambiente pulito per lo script di aggiornamento e il riavvio (D-LX12).

    Copia di `base` (default os.environ) più `ambiente`, senza le variabili
    del bootloader PyInstaller (_PYI_*, _MEIPASS2): il bundle rilanciato dopo
    la sostituzione non deve ereditare la _MEI del processo corrente ormai
    cancellata. LD_LIBRARY_PATH torna al valore originale salvato da
    PyInstaller in LD_LIBRARY_PATH_ORIG (se presente) e comunque ogni voce
    _MEI* residua viene scartata; se non resta nulla la variabile si omette.
    Da sorgente e su Windows senza variabili PyInstaller l'ambiente resta
    quello di sempre."""
    env = dict(os.environ if base is None else base)
    if ambiente:
        env.update(ambiente)
    for chiave in list(env):
        nome = chiave.upper()
        if nome.startswith(_PYI_PREFISSO) or nome in _PYI_ESATTE:
            env.pop(chiave, None)
    orig = env.pop(_VAR_LD_ORIG, None)
    if orig is not None:
        env[_VAR_LD] = orig
    if _VAR_LD in env:
        voci = [voce for voce in env[_VAR_LD].split(":")
                if voce and not _voce_mei(voce)]
        if voci:
            env[_VAR_LD] = ":".join(voci)
        else:
            env.pop(_VAR_LD, None)
    return env


def avvia_script_aggiornamento(script_path: Path, ambiente: dict,
                               destinazione: Path,
                               piattaforma: Optional[str] = None
                               ) -> subprocess.Popen:
    """Avvia lo script: cmd.exe /d /c + CREATE_NO_WINDOW su Windows (default
    storico); /bin/sh + start_new_session su Linux x86_64; mai shell=True.
    L'ambiente passa da ambiente_rilancio() (D-LX12: niente variabili del
    bootloader PyInstaller, LD_LIBRARY_PATH originale). Su errore elimina lo
    script e solleva ErroreAggiornamento."""
    script_path = Path(script_path)
    piattaforma_eff = (PIATTAFORMA_WINDOWS if piattaforma is None
                       else piattaforma)
    env_script = ambiente_rilancio(ambiente)
    if piattaforma_eff == PIATTAFORMA_LINUX:
        try:
            return subprocess.Popen(
                ["/bin/sh", str(script_path)],
                cwd=str(destinazione),
                env=env_script,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                start_new_session=True,
            )
        except OSError as errore:
            try:
                script_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise ErroreAggiornamento(
                "Impossibile avviare lo script di aggiornamento: %s" % errore,
                dettaglio=str(errore), codice="agg_err_avvio_script") from errore
    if os.name != "nt":
        try:
            script_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise ErroreAggiornamento(
            "Script di aggiornamento disponibile solo su Windows",
            dettaglio="Windows", codice="agg_err_avvio_script")
    try:
        return subprocess.Popen(
            ["cmd.exe", "/d", "/c", str(script_path)],
            cwd=str(destinazione),
            env=env_script,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except OSError as errore:
        try:
            script_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise ErroreAggiornamento(
            "Impossibile avviare lo script di aggiornamento: %s" % errore,
            dettaglio=str(errore), codice="agg_err_avvio_script") from errore


# ---- esito e pulizia ----

def leggi_esito_aggiornamento(cartella_aggiornamenti: Path) -> Optional[dict]:
    """Legge e ELIMINA esito_aggiornamento.json (consumo una volta sola).
    File assente, illeggibile o malformato -> eliminato e None. Mai eccezioni."""
    percorso = Path(cartella_aggiornamenti) / NOME_ESITO
    try:
        if not percorso.exists() or not percorso.is_file():
            return None
        if percorso.stat().st_size > 4 * 1024:
            percorso.unlink(missing_ok=True)
            return None
        dati = json.loads(percorso.read_text(encoding="utf-8"))
        if not isinstance(dati, dict):
            raise ValueError("non oggetto")
        if dati.get("esito") not in ("ok", "rollback", "errore"):
            raise ValueError("esito")
        for campo in ("versione", "da", "errore"):
            valore = dati.get(campo)
            if not isinstance(valore, str) or len(valore) > 200:
                raise ValueError(campo)
        percorso.unlink(missing_ok=True)
        return {
            "esito": dati["esito"],
            "versione": dati["versione"],
            "da": dati["da"],
            "errore": dati["errore"],
        }
    except Exception:
        try:
            percorso.unlink(missing_ok=True)
        except OSError:
            pass
        return None


def pulisci_residui(cartella_aggiornamenti: Path,
                    versione_corrente: str) -> list:
    """Rimuove i residui in Aggiornamenti: esito non consumato, script (.cmd
    e .sh), *.part, archivi TRILogos_*.zip e TRILogos_*.tar.gz; cartelle
    X.Y.Z diverse dalla versione corrente, *.tmp, backup oltre il più recente.
    Conserva log e ultimo backup. Non segue link; se la cartella non esiste
    non crea nulla; la rimuove se resta vuota. Ritorna i nomi rimossi."""
    cartella = Path(cartella_aggiornamenti)
    rimossi = []
    if not cartella.exists() or not cartella.is_dir():
        return rimossi
    try:
        voci = list(cartella.iterdir())
    except OSError:
        return rimossi

    def elimina(voce: Path) -> None:
        try:
            if voce.is_symlink():
                return
            if voce.is_file():
                voce.unlink(missing_ok=True)
            elif voce.is_dir():
                shutil.rmtree(voce)
            rimossi.append(voce.name)
        except OSError:
            pass

    for voce in voci:
        try:
            nome = voce.name
            if voce.is_symlink():
                continue
            if voce.is_file() and (
                    nome in (NOME_ESITO, NOME_SCRIPT, NOME_SCRIPT_LINUX)
                    or nome.endswith(".part")
                    or (nome.startswith("TRILogos_") and (
                        nome.endswith(".zip")
                        or nome.endswith(".tar.gz")))):
                elimina(voce)
        except OSError:
            continue
    backup = []
    for voce in voci:
        try:
            if voce.is_symlink() or not voce.is_dir():
                continue
            nome = voce.name
            if VERSIONE_RE.match(nome):
                if nome != versione_corrente:
                    elimina(voce)
            elif nome.endswith(".tmp"):
                elimina(voce)
            elif nome.startswith("backup_"):
                backup.append(voce)
        except OSError:
            continue
    backup.sort(key=lambda p: p.name)
    if len(backup) > 1:
        for vecchio in backup[:-1]:
            elimina(vecchio)
    _rimuovi_se_vuota(cartella)
    return rimossi


def in_eseguibile() -> bool:
    """True quando TRILogos gira dal pacchetto (PyInstaller), non da sorgente."""
    return bool(getattr(sys, "frozen", False)) or congelata()


# ---- gate di release (solo disco, nessuna rete) ----

def _sha256_file(percorso: Path, blocchi: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(percorso, "rb") as f:
        for blocco in iter(lambda: f.read(blocchi), b""):
            h.update(blocco)
    return h.hexdigest()


def verifica_release(cartella_release: Path,
                     versione_attesa: str = VERSIONE,
                     file_attesi: tuple = FILE_ATTESI) -> list:
    """Gate di release: version.json valido e coerente con la versione attesa
    (URL pubblici, zip presente con dimensione e SHA-256 uguali e contenuto
    esattamente i file attesi, senza directory/duplicati/voci non valide).
    Lista vuota = release coerente."""
    cartella = Path(cartella_release)
    problemi = []
    json_versione = cartella / "version.json"
    nome_zip = nome_archivio(versione_attesa)
    archivio_zip = cartella / nome_zip
    if not json_versione.exists():
        problemi.append("version.json assente")
        return problemi
    try:
        info = analizza_versione(json_versione.read_text(encoding="utf-8"))
    except (OSError, ErroreVersioneNonValida) as errore:
        problemi.append("version.json non valido: %s" % errore)
        return problemi
    if info.versione != versione_attesa:
        problemi.append("versione %s diversa da %s" % (
            info.versione, versione_attesa))
    if info.pacchetto != url_pacchetto_primario(versione_attesa):
        problemi.append("URL pacchetto diverso da quello pubblico atteso")
    if info.pacchetto_riserva != url_pacchetto_riserva(versione_attesa):
        problemi.append("URL pacchetto_riserva diverso da quello atteso")
    if not archivio_zip.exists():
        problemi.append("%s assente" % nome_zip)
        return problemi
    try:
        dimensione = archivio_zip.stat().st_size
        sha = _sha256_file(archivio_zip)
    except OSError as errore:
        problemi.append("%s non leggibile: %s" % (nome_zip, errore))
        return problemi
    if dimensione != info.dimensione:
        problemi.append("dimensione zip %d diversa da %d" % (
            dimensione, info.dimensione))
    if sha != info.sha256:
        problemi.append("sha256 zip diverso da version.json")
    try:
        with zipfile.ZipFile(archivio_zip) as archivio:
            infos = archivio.infolist()
            nomi = [entry.filename for entry in infos]
            if len(nomi) != len(set(nomi)):
                problemi.append("zip con voci duplicate")
            if any(entry.is_dir() for entry in infos):
                problemi.append("zip contiene directory")
            if set(nomi) != set(file_attesi):
                problemi.append("contenuto zip diverso dai file attesi")
            visti = set()
            for entry in infos:
                motivo = entry_zip_valida(entry, file_attesi, visti=visti)
                if motivo:
                    problemi.append("voce zip non valida: %s (%s)" % (
                        entry.filename, motivo))
    except (zipfile.BadZipFile, OSError) as errore:
        problemi.append("zip non valido: %s" % errore)
    return problemi


def verifica_release_linux(cartella_release: Path,
                           versione_attesa: str = VERSIONE) -> list:
    """Gate di release Linux x86_64: version.json valido con sezione
    linux-x86_64 coerente con la versione attesa (URL pubblici del tar.gz),
    tar presente con dimensione e SHA-256 uguali, contenuto esattamente i 12
    FILE_ATTESI_LINUX regolari, senza duplicati/directory, permessi 755 per
    ESEGUIBILI_LINUX e 644 per gli altri. Lista vuota = release coerente."""
    cartella = Path(cartella_release)
    problemi = []
    json_versione = cartella / "version.json"
    nome_tar = "TRILogos_%s_linux_x86_64.tar.gz" % versione_attesa
    archivio_tar = cartella / nome_tar
    if not json_versione.exists():
        problemi.append("version.json assente")
        return problemi
    try:
        info = analizza_versione(json_versione.read_text(encoding="utf-8"))
    except (OSError, ErroreVersioneNonValida) as errore:
        problemi.append("version.json non valido: %s" % errore)
        return problemi
    if info.versione != versione_attesa:
        problemi.append("versione %s diversa da %s" % (
            info.versione, versione_attesa))
    linux = info.linux
    if linux is None:
        problemi.append("sezione linux-x86_64 assente")
        return problemi
    if linux.pacchetto != url_pacchetto_primario_linux(versione_attesa):
        problemi.append("URL pacchetto linux diverso da quello pubblico atteso")
    if linux.pacchetto_riserva != url_pacchetto_riserva_linux(versione_attesa):
        problemi.append(
            "URL pacchetto_riserva linux diverso da quello atteso")
    if not archivio_tar.exists():
        problemi.append("%s assente" % nome_tar)
        return problemi
    try:
        dimensione = archivio_tar.stat().st_size
        sha = _sha256_file(archivio_tar)
    except OSError as errore:
        problemi.append("%s non leggibile: %s" % (nome_tar, errore))
        return problemi
    if dimensione != linux.dimensione:
        problemi.append("dimensione tar %d diversa da %d" % (
            dimensione, linux.dimensione))
    if sha != linux.sha256:
        problemi.append("sha256 tar diverso da version.json")
    try:
        with tarfile.open(archivio_tar, "r:gz") as archivio:
            membri = archivio.getmembers()
            nomi = [membro.name for membro in membri]
            if len(nomi) != len(set(nomi)):
                problemi.append("tar con membri duplicati")
            if any(membro.isdir() for membro in membri):
                problemi.append("tar contiene directory")
            if set(nomi) != set(FILE_ATTESI_LINUX):
                problemi.append("contenuto tar diverso dai file attesi")
            visti = set()
            for membro in membri:
                motivo = entry_tar_valida(membro, FILE_ATTESI_LINUX, visti=visti)
                if motivo:
                    problemi.append("membro tar non valido: %s (%s)" % (
                        membro.name, motivo))
                    continue
                atteso = (0o755 if membro.name in ESEGUIBILI_LINUX else 0o644)
                modo = stat.S_IMODE(membro.mode)
                if modo != atteso:
                    problemi.append(
                        "permessi tar non validi per %s: %o invece di %o" % (
                            membro.name, modo, atteso))
    except (tarfile.TarError, OSError, EOFError) as errore:
        problemi.append("tar non valido: %s" % errore)
    return problemi
