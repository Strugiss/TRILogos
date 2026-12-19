"""Test aggiornamenti TRILogos 3.2.0: modulo, server HTTP locale, estrazione,
script .cmd in sandbox, esito/pulizia, gate di release, i18n, GUI con mock.

Nessuna rete reale: il server di prova ascolta solo su 127.0.0.1:0 e una
guardia sostituisce requests.get rifiutando qualunque host diverso da
127.0.0.1. I test GUI girano in ambiente isolato (TRILOGOS_HOME e APPDATA
temporanei, config.json e stato.json di collaudo preparati PRIMA di importare
gui). Tutti i file stanno in cartelle temporanee.

Uso: python Test\\test_aggiornamenti.py
"""
import hashlib
import json
import os
import queue
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
import warnings
import zipfile
from contextlib import contextmanager
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

warnings.filterwarnings("ignore", category=ResourceWarning)

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

import core  # noqa: E402
from core import aggiornamenti, percorsi  # noqa: E402
from core.aggiornamenti import (  # noqa: E402
    FILE_ATTESI,
    STATO_AGGIORNATO,
    STATO_DISPONIBILE,
    STATO_ERRORE_RETE,
    STATO_FILE_NON_VALIDO,
    STATO_LOCALE_PIU_RECENTE,
    AggiornamentoAnnullato,
    ErroreAggiornamento,
)

# Import espliciti delle altre API usate dai test.
from core.aggiornamenti import (  # noqa: E402
    ErroreDimensione,
    ErroreDownload,
    ErroreHash,
    ErrorePacchetto,
    ErroreRete,
    ErroreSpazio,
    ErroreVersioneNonValida,
    EsitoControllo,
    EsitoDownload,
    InfoVersione,
    ambiente_rilancio,
    analizza_versione,
    avvia_script_aggiornamento,
    confronta_versioni,
    controlla_aggiornamenti,
    entry_zip_valida,
    estrai_pacchetto,
    formatta_dimensione,
    leggi_esito_aggiornamento,
    leggi_versione,
    nome_archivio,
    nome_backup,
    prepara_script_aggiornamento,
    pulisci_residui,
    scarica_aggiornamento,
    testo_esito_script,
    url_consentito,
    valuta_aggiornamento,
    verifica_release,
)

_ORIG_GET = None
_TMP_AMBIENTE = None
_ENV_SALVATE = {}
_GUARD_ATTIVA = False


def _get_guard(url, *args, **kwargs):
    host = urlsplit(url).hostname
    if host != "127.0.0.1":
        raise AssertionError("rete reale vietata nei test: %s" % url)
    return _ORIG_GET(url, *args, **kwargs)


def _config_collaudo():
    """Config di collaudo (modelli mock: nessuna rete) per l'app GUI."""
    profilo = {
        "A": "Sei l'agente A: analista rigoroso e sintetico.",
        "B": "Sei l'agente B: revisore critico e propositivo.",
    }
    return {
        "profili": {
            "Generico": dict(profilo),
            "Ricerca": dict(profilo, C="Sei l'agente C: verificatore."),
        },
        "modelli": {
            "A": {"tipo": "mock", "modello": None},
            "B": {"tipo": "mock", "modello": None},
            "C": {"tipo": "mock", "modello": None},
        },
        "canale": {
            "max_turni_dibattito": 3, "soglia_convergenza": 0.9,
            "max_chiamate": 60, "soglie": {"A": 0.2, "B": 0.5, "C": 0.87},
        },
        "rete": {"timeout_connect": 10, "timeout_read": 120},
    }


def setUpModule():
    global _ORIG_GET, _TMP_AMBIENTE, _GUARD_ATTIVA
    _ORIG_GET = aggiornamenti.requests.get
    aggiornamenti.requests.get = _get_guard
    _GUARD_ATTIVA = True
    # Ambiente isolato per i test GUI: preparato PRIMA dell'import di gui.
    _TMP_AMBIENTE = tempfile.TemporaryDirectory(prefix="trilogos_test_agg_")
    radice = Path(_TMP_AMBIENTE.name)
    home = radice / "home"
    home.mkdir()
    (radice / "appdata" / "TRILogos" / "modelli").mkdir(parents=True)
    (radice / "xdg" / "TRILogos" / "modelli").mkdir(parents=True)
    (home / "config.json").write_text(
        json.dumps(_config_collaudo()), encoding="utf-8")
    (home / "stato.json").write_text(
        json.dumps({"byok_splash": True, "primo_flusso_ok": True}),
        encoding="utf-8")
    for chiave in ("TRILOGOS_HOME", "APPDATA", "XDG_DATA_HOME"):
        _ENV_SALVATE[chiave] = os.environ.get(chiave)
    os.environ["TRILOGOS_HOME"] = str(home)
    os.environ["APPDATA"] = str(radice / "appdata")
    os.environ["XDG_DATA_HOME"] = str(radice / "xdg")


def tearDownModule():
    aggiornamenti.requests.get = _ORIG_GET
    for chiave, valore in _ENV_SALVATE.items():
        if valore is None:
            os.environ.pop(chiave, None)
        else:
            os.environ[chiave] = valore
    if _TMP_AMBIENTE is not None:
        try:
            _TMP_AMBIENTE.cleanup()
        except Exception:
            pass


# ---- server HTTP locale (solo 127.0.0.1) ----

class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        percorso = urlsplit(self.path).path
        config = self.server.routes.get(percorso)
        self.server.richieste.append(percorso)
        if config is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        ritardo = config.get("delay", 0)
        if ritardo:
            time.sleep(ritardo)
        corpo = config.get("body", b"")
        self.send_response(config.get("status", 200))
        intestazioni = dict(config.get("headers", {}))
        if config.get("no_length"):
            intestazioni["Connection"] = "close"
            self.close_connection = True
        elif "Content-Length" not in intestazioni:
            intestazioni["Content-Length"] = str(len(corpo))
        for chiave, valore in intestazioni.items():
            self.send_header(chiave, str(valore))
        self.end_headers()
        try:
            blocco = config.get("chunk")
            if blocco:
                pausa = config.get("chunk_delay", 0)
                for inizio in range(0, len(corpo), blocco):
                    self.wfile.write(corpo[inizio:inizio + blocco])
                    self.wfile.flush()
                    if pausa:
                        time.sleep(pausa)
            else:
                self.wfile.write(corpo)
        except Exception:
            pass


class _ServerLocale(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


@contextmanager
def server_prova():
    server = _ServerLocale(("127.0.0.1", 0), _Handler)
    server.routes = {}
    server.richieste = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _json_versione(porta, versione="3.3.0", **sovrascritture):
    dati = {
        "versione": versione,
        "data": "2026-12-19",
        "pacchetto": "http://127.0.0.1:%d/TRILogos_%s_portable_win64.zip"
                     % (porta, versione),
        "pacchetto_riserva": (
            "http://127.0.0.1:%d/riserva/TRILogos_%s_portable_win64.zip"
            % (porta, versione)),
        "sha256": "a" * 64,
        "dimensione": 1000,
        "note": "Note di prova",
    }
    dati.update(sovrascritture)
    return json.dumps(dati).encode("utf-8")


def _info(porta=1, versione="3.3.0", body=b"", **sovrascritture):
    dati = {
        "versione": versione,
        "data": "2026-12-19",
        "pacchetto": "http://127.0.0.1:%d/TRILogos_%s_portable_win64.zip"
                     % (porta, versione),
        "pacchetto_riserva": (
            "http://127.0.0.1:%d/riserva/TRILogos_%s_portable_win64.zip"
            % (porta, versione)),
        "sha256": hashlib.sha256(body).hexdigest() if body else "a" * 64,
        "dimensione": len(body) if body else 1000,
        "note": "Note",
    }
    dati.update(sovrascritture)
    return InfoVersione(**dati)


def _zip_valido(percorso, contenuti=None):
    contenuti = contenuti or {}
    with zipfile.ZipFile(percorso, "w", zipfile.ZIP_DEFLATED) as archivio:
        for nome in FILE_ATTESI:
            archivio.writestr(
                nome, contenuti.get(nome, ("nuovo " + nome).encode("utf-8")))
    return percorso


def _zip_voci(percorso, voci):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with zipfile.ZipFile(percorso, "w", zipfile.ZIP_DEFLATED) as archivio:
            for voce in voci:
                if isinstance(voce, zipfile.ZipInfo):
                    archivio.writestr(voce, b"contenuto")
                else:
                    nome, dati = voce
                    archivio.writestr(nome, dati)
    return percorso


# ---- funzioni pure ----

class TestFunzioniPuri(unittest.TestCase):
    def test_versione_e_confronto(self):
        self.assertEqual(confronta_versioni("3.2.0", "3.2.0"), 0)
        self.assertEqual(confronta_versioni("3.2.0", "3.3.0"), -1)
        self.assertEqual(confronta_versioni("3.3.0", "3.2.0"), 1)
        self.assertEqual(confronta_versioni("3.10.0", "3.9.0"), 1)
        for invalida in ("3.2", "v3.2.0", "03.2.0", "3.2.0-rc1", "", None):
            with self.assertRaises(ValueError):
                confronta_versioni(invalida, "3.2.0")
        self.assertEqual(
            valuta_aggiornamento("3.2.0", "3.2.0"), STATO_AGGIORNATO)
        self.assertEqual(
            valuta_aggiornamento("3.2.0", "3.3.0"), STATO_DISPONIBILE)
        self.assertEqual(
            valuta_aggiornamento("3.2.0", "3.1.0"),
            STATO_LOCALE_PIU_RECENTE)

    def test_url_consentito(self):
        self.assertTrue(url_consentito(aggiornamenti.URL_VERSIONE_PRIMARIO))
        self.assertTrue(url_consentito(aggiornamenti.URL_VERSIONE_RISERVA))
        self.assertTrue(url_consentito(
            aggiornamenti.url_pacchetto_primario("3.2.0")))
        self.assertTrue(url_consentito(
            aggiornamenti.url_pacchetto_riserva("3.2.0")))
        self.assertTrue(url_consentito("http://127.0.0.1:8099/version.json"))
        self.assertTrue(url_consentito("http://127.0.0.1/version.json"))
        self.assertFalse(url_consentito(
            "http://github.com/Strugiss/TRILogos/x.zip"))
        self.assertFalse(url_consentito(
            "http://n47lab.altervista.org/trilogos/version.json"))
        self.assertFalse(url_consentito(
            "https://github.com.evil.example/x.zip"))
        self.assertFalse(url_consentito("https://evil.example/x.zip"))
        self.assertFalse(url_consentito(
            "https://utente:pass@github.com/x.zip"))
        self.assertFalse(url_consentito("https://github.com:8443/x.zip"))
        self.assertFalse(url_consentito(
            "https://github.com/Strugiss/TRILogos/x.zip#fram"))
        self.assertFalse(url_consentito(" https://github.com/x.zip"))
        self.assertFalse(url_consentito("https://github.com/x\\y.zip"))
        self.assertFalse(url_consentito("https://github.com/x\n.zip"))
        self.assertFalse(url_consentito("ftp://github.com/x.zip"))
        self.assertFalse(url_consentito(""))
        self.assertFalse(url_consentito(None))

    def test_analizza_versione(self):
        base = {
            "versione": "3.2.0", "data": "2026-12-19",
            "pacchetto": aggiornamenti.url_pacchetto_primario("3.2.0"),
            "pacchetto_riserva": aggiornamenti.url_pacchetto_riserva("3.2.0"),
            "sha256": "A" * 64, "dimensione": 12345, "note": "ciao",
            "extra": "ignorato",
        }
        info = analizza_versione(json.dumps(base))
        self.assertEqual(info.versione, "3.2.0")
        self.assertEqual(info.data, "2026-12-19")
        self.assertEqual(info.sha256, "a" * 64)
        self.assertEqual(info.dimensione, 12345)
        self.assertEqual(info.note, "ciao")
        base["note"] = "x" * 3000
        self.assertEqual(
            len(analizza_versione(json.dumps(base)).note),
            aggiornamenti.MAX_NOTE_CHAR)
        # bytes UTF-8 accettati; extra ignorati
        self.assertEqual(
            analizza_versione(json.dumps(base).encode("utf-8")).versione,
            "3.2.0")
        for modifica in (
            {"versione": "3.2"},
            {"data": "2026-02-30"},
            {"data": "19/12/2026"},
            {"sha256": "abc"},
            {"sha256": "g" * 64},
            {"pacchetto": "http://evil.example/x.zip"},
            {"pacchetto": "http://github.com/x.zip"},
            {"pacchetto_riserva": "https://evil.example/x.zip"},
            {"dimensione": 0},
            {"dimensione": -1},
            {"dimensione": True},
            {"dimensione": "1000"},
            {"dimensione": aggiornamenti.MAX_DIMENSIONE_PACCHETTO + 1},
            {"note": None},
        ):
            dati = dict(base)
            dati.update(modifica)
            with self.assertRaises(ErroreVersioneNonValida) as ctx:
                analizza_versione(json.dumps(dati))
            self.assertEqual(ctx.exception.codice, "agg_err_versione_campo")
            self.assertTrue(ctx.exception.campo)
        for mancante in ("versione", "data", "pacchetto", "pacchetto_riserva",
                         "sha256", "dimensione", "note"):
            dati = dict(base)
            del dati[mancante]
            with self.assertRaises(ErroreVersioneNonValida) as ctx:
                analizza_versione(json.dumps(dati))
            self.assertEqual(ctx.exception.campo, mancante)
            self.assertEqual(ctx.exception.motivo, "mancante")
        with self.assertRaises(ErroreVersioneNonValida) as ctx:
            analizza_versione("{rotto")
        self.assertEqual(ctx.exception.codice, "agg_err_versione_json")
        with self.assertRaises(ErroreVersioneNonValida):
            analizza_versione("[]")
        with self.assertRaises(ErroreVersioneNonValida):
            analizza_versione(b"\xff\xfe")
        with self.assertRaises(ErroreVersioneNonValida):
            analizza_versione(None)

    def test_entry_zip_e_backup_esito(self):
        for nome in FILE_ATTESI:
            self.assertIsNone(entry_zip_valida(zipfile.ZipInfo(nome)))
        self.assertEqual(
            entry_zip_valida(zipfile.ZipInfo("evil.exe")),
            "nome_non_ammesso")
        self.assertEqual(
            entry_zip_valida(zipfile.ZipInfo("../x")), "nome_non_ammesso")
        self.assertEqual(
            entry_zip_valida(zipfile.ZipInfo("sub/x")), "nome_non_ammesso")
        self.assertEqual(
            entry_zip_valida(zipfile.ZipInfo("a\\b")), "nome_non_ammesso")
        self.assertEqual(
            entry_zip_valida(zipfile.ZipInfo("sub/")), "directory")
        collegamento = zipfile.ZipInfo("README.md")
        collegamento.external_attr = (stat.S_IFLNK | 0o777) << 16
        self.assertEqual(entry_zip_valida(collegamento), "link")
        cifrata = zipfile.ZipInfo("README.md")
        cifrata.flag_bits |= 0x1
        self.assertEqual(entry_zip_valida(cifrata), "cifrata")
        visti = {"README.md"}
        self.assertEqual(
            entry_zip_valida(zipfile.ZipInfo("README.md"), visti=visti),
            "duplicato")
        grande = zipfile.ZipInfo("README.md")
        grande.file_size = aggiornamenti.MAX_FILE_BYTE + 1
        self.assertEqual(entry_zip_valida(grande), "dimensione")
        self.assertIsNone(entry_zip_valida(
            zipfile.ZipInfo("README.md"), max_file=aggiornamenti.MAX_FILE_BYTE))
        self.assertEqual(
            nome_backup("3.2.0", datetime(2026, 12, 19, 10, 20, 30)),
            "backup_3.2.0_20261219_102030")
        with self.assertRaises(ValueError):
            nome_backup("3.2", datetime(2026, 12, 19, 10, 20, 30))
        self.assertEqual(
            json.loads(testo_esito_script("ok", "3.3.0", "3.2.0")),
            {"esito": "ok", "versione": "3.3.0", "da": "3.2.0",
             "errore": ""})
        self.assertEqual(
            json.loads(testo_esito_script("rollback", "3.3.0", "3.2.0",
                                          "attesa_timeout")),
            {"esito": "rollback", "versione": "3.3.0", "da": "3.2.0",
             "errore": "attesa_timeout"})
        with self.assertRaises(ValueError):
            testo_esito_script("altro", "3.3.0", "3.2.0")
        self.assertEqual(nome_archivio("3.2.0"),
                         "TRILogos_3.2.0_portable_win64.zip")

    def test_formatta_dimensione(self):
        # D2 (collaudo 3.2.0): separatore decimale della lingua; default IT
        # con la virgola, punto per en/zh.
        casi = {
            0: "0 B", 1: "1 B", 1023: "1023 B", 1024: "1,0 KB",
            929 * 1024: "929,0 KB", 1024 ** 2: "1,0 MB",
            1234567: "1,2 MB", 1024 ** 3: "1,00 GB",
            int(2.71 * 1024 ** 3): "2,71 GB", 1024 ** 4: "1,00 TB",
        }
        for valore, atteso in casi.items():
            self.assertEqual(formatta_dimensione(valore), atteso, valore)
            self.assertEqual(formatta_dimensione(valore, "it"), atteso, valore)
        for lingua in ("fr", "es", "de", "pt"):
            self.assertEqual(formatta_dimensione(1234567, lingua),
                             "1,2 MB", lingua)
            self.assertEqual(formatta_dimensione(1024 ** 3, lingua),
                             "1,00 GB", lingua)
        for lingua in ("en", "zh"):
            self.assertEqual(formatta_dimensione(1234567, lingua),
                             "1.2 MB", lingua)
            self.assertEqual(formatta_dimensione(1024 ** 3, lingua),
                             "1.00 GB", lingua)
        for invalido in (None, "abc", float("nan"), float("inf")):
            self.assertEqual(formatta_dimensione(invalido), "—")
        self.assertEqual(formatta_dimensione(-5), "0 B")

    def test_coerenza_versione_core_gui_pyproject(self):
        """PA-8: core.__version__, gui.VERSIONE e pyproject devono coincidere
        (gui.py letto come testo: nessun import di tkinter)."""
        import re
        testo_gui = (BASE_DIR / "gui.py").read_text(encoding="utf-8")
        match = re.search(r'^VERSIONE = "([^"]+)"', testo_gui, re.M)
        self.assertIsNotNone(match)
        versione_gui = match.group(1)
        testo_pyproject = (BASE_DIR / "pyproject.toml").read_text(
            encoding="utf-8")
        match = re.search(r'^version = "([^"]+)"', testo_pyproject, re.M)
        self.assertIsNotNone(match)
        versione_pyproject = match.group(1)
        self.assertEqual(core.__version__, "3.2.0")
        self.assertEqual(versione_gui, core.__version__)
        self.assertEqual(versione_pyproject, core.__version__)
        self.assertEqual(aggiornamenti.VERSIONE, core.__version__)
        # PA-4/PA-19: gui.py deve leggere il config via percorso_dati, cosi'
        # nel portable scatta la semina del template in dati\ accanto all'exe.
        self.assertIn('CONFIG = _carica_json(percorsi.percorso_dati("config.json"))',
                      testo_gui)
        self.assertIn("if sys.stdout is not None:", testo_gui)
        self.assertIn("if sys.stderr is not None:", testo_gui)


# ---- controllo aggiornamenti ----

class TestControllo(unittest.TestCase):
    def test_versione_uguale_nuova_vecchia(self):
        with server_prova() as server:
            porta = server.server_address[1]
            primario = "http://127.0.0.1:%d/version.json" % porta
            server.routes["/version.json"] = {
                "body": _json_versione(porta, "3.2.0")}
            esito = controlla_aggiornamenti(
                "3.2.0", primario, "", timeout=(1, 1))
            self.assertEqual(esito.stato, STATO_AGGIORNATO)
            self.assertEqual(esito.sorgente, primario)
            self.assertEqual(esito.versione_locale, "3.2.0")
            esito2 = controlla_aggiornamenti(
                "3.2.0", primario, "", timeout=(1, 1))
            self.assertEqual(esito2.stato, STATO_AGGIORNATO)
            server.routes["/version.json"] = {
                "body": _json_versione(porta, "3.3.0")}
            esito3 = controlla_aggiornamenti(
                "3.2.0", primario, "", timeout=(1, 1))
            self.assertEqual(esito3.stato, STATO_DISPONIBILE)
            self.assertEqual(esito3.info.versione, "3.3.0")
            server.routes["/version.json"] = {
                "body": _json_versione(porta, "3.1.0")}
            esito4 = controlla_aggiornamenti(
                "3.2.0", primario, "", timeout=(1, 1))
            self.assertEqual(esito4.stato, STATO_LOCALE_PIU_RECENTE)
            self.assertEqual(esito4.info.versione, "3.1.0")

    def test_json_rotto_404_e_timeout_fallback_riserva(self):
        with server_prova() as server:
            porta = server.server_address[1]
            primario = "http://127.0.0.1:%d/version.json" % porta
            riserva = "http://127.0.0.1:%d/riserva/version.json" % porta
            server.routes["/riserva/version.json"] = {
                "body": _json_versione(porta, "3.3.0")}
            # primario: JSON rotto -> riserva valida
            server.routes["/version.json"] = {"body": b"{rotto"}
            esito = controlla_aggiornamenti(
                "3.2.0", primario, riserva, timeout=(1, 1))
            self.assertEqual(esito.stato, STATO_DISPONIBILE)
            self.assertEqual(esito.sorgente, riserva)
            # primario: 404 -> riserva valida
            server.routes["/version.json"] = {"status": 404, "body": b""}
            esito = controlla_aggiornamenti(
                "3.2.0", primario, riserva, timeout=(1, 1))
            self.assertEqual(esito.stato, STATO_DISPONIBILE)
            self.assertEqual(esito.sorgente, riserva)
            # primario: timeout -> riserva valida
            server.routes["/version.json"] = {"body": b"{}", "delay": 0.8}
            esito = controlla_aggiornamenti(
                "3.2.0", primario, riserva, timeout=(0.5, 0.2))
            self.assertEqual(esito.stato, STATO_DISPONIBILE)
            self.assertEqual(esito.sorgente, riserva)
            # entrambi falliti per rete/404 -> errore_rete
            server.routes["/version.json"] = {"status": 404, "body": b""}
            server.routes["/riserva/version.json"] = {
                "status": 404, "body": b""}
            esito = controlla_aggiornamenti(
                "3.2.0", primario, riserva, timeout=(1, 1))
            self.assertEqual(esito.stato, STATO_ERRORE_RETE)
            self.assertTrue(esito.messaggio)
            # primario rotto + riserva 404 -> file_non_valido
            server.routes["/version.json"] = {"body": b"{rotto"}
            esito = controlla_aggiornamenti(
                "3.2.0", primario, riserva, timeout=(1, 1))
            self.assertEqual(esito.stato, STATO_FILE_NON_VALIDO)
            # entrambi contenuto non valido -> file_non_valido
            server.routes["/riserva/version.json"] = {"body": b"[]"}
            esito = controlla_aggiornamenti(
                "3.2.0", primario, riserva, timeout=(1, 1))
            self.assertEqual(esito.stato, STATO_FILE_NON_VALIDO)

    def test_json_troppo_grande_header_e_byte(self):
        with server_prova() as server:
            porta = server.server_address[1]
            primario = "http://127.0.0.1:%d/version.json" % porta
            riserva = "http://127.0.0.1:%d/riserva/version.json" % porta
            grande = _json_versione(porta) + b" " * (
                aggiornamenti.MAX_JSON_BYTE + 10)
            # header Content-Length oltre il limite
            server.routes["/version.json"] = {"body": grande}
            esito = controlla_aggiornamenti(
                "3.2.0", primario, "", timeout=(1, 1))
            self.assertEqual(esito.stato, STATO_FILE_NON_VALIDO)
            # byte letti oltre il limite (senza Content-Length)
            server.routes["/version.json"] = {
                "body": grande, "no_length": True}
            esito = controlla_aggiornamenti(
                "3.2.0", primario, "", timeout=(1, 1))
            self.assertEqual(esito.stato, STATO_FILE_NON_VALIDO)
            # primario troppo grande, riserva valida -> successo dalla riserva
            server.routes["/riserva/version.json"] = {
                "body": _json_versione(porta, "3.3.0")}
            esito = controlla_aggiornamenti(
                "3.2.0", primario, riserva, timeout=(1, 1))
            self.assertEqual(esito.stato, STATO_DISPONIBILE)
            self.assertEqual(esito.sorgente, riserva)

    def test_url_non_consentito(self):
        with server_prova() as server:
            porta = server.server_address[1]
            riserva = "http://127.0.0.1:%d/riserva/version.json" % porta
            esito = controlla_aggiornamenti(
                "3.2.0", "https://evil.example/version.json", "",
                timeout=(1, 1))
            self.assertEqual(esito.stato, STATO_FILE_NON_VALIDO)
            server.routes["/riserva/version.json"] = {
                "body": _json_versione(porta, "3.3.0")}
            esito = controlla_aggiornamenti(
                "3.2.0", "https://evil.example/version.json", riserva,
                timeout=(1, 1))
            self.assertEqual(esito.stato, STATO_DISPONIBILE)
            self.assertEqual(esito.sorgente, riserva)
            with self.assertRaises(ErroreVersioneNonValida):
                leggi_versione("https://evil.example/version.json", "",
                               timeout=(1, 1))
            with self.assertRaises(ErroreRete):
                leggi_versione("", "", timeout=(1, 1))

    def test_analizza_errore_campo_in_controllo(self):
        with server_prova() as server:
            porta = server.server_address[1]
            primario = "http://127.0.0.1:%d/version.json" % porta
            server.routes["/version.json"] = {
                "body": _json_versione(porta, "3.3.0",
                                       pacchetto="http://evil.example/x.zip")}
            esito = controlla_aggiornamenti(
                "3.2.0", primario, "", timeout=(1, 1))
            self.assertEqual(esito.stato, STATO_FILE_NON_VALIDO)
            self.assertIn("pacchetto", esito.messaggio)

    def test_messaggio_dettaglio_un_solo_prefisso(self):
        """D1 (collaudo 3.2.0): `dettaglio` tecnico separato da `messaggio`;
        il messaggio italiano ha il prefisso una sola volta."""
        with server_prova() as server:
            porta = server.server_address[1]
            primario = "http://127.0.0.1:%d/version.json" % porta
            riserva = "http://127.0.0.1:%d/riserva/version.json" % porta
            server.routes["/version.json"] = {"status": 404, "body": b""}
            server.routes["/riserva/version.json"] = {
                "status": 404, "body": b""}
            esito = controlla_aggiornamenti(
                "3.2.0", primario, riserva, timeout=(1, 1))
            dettaglio = "%s — HTTP 404; %s — HTTP 404" % (primario, riserva)
            self.assertEqual(esito.stato, STATO_ERRORE_RETE)
            self.assertEqual(esito.dettaglio, dettaglio)
            self.assertEqual(
                esito.messaggio,
                "Controllo non riuscito: server non raggiungibili. "
                + dettaglio)
            self.assertEqual(
                esito.messaggio.count("Controllo non riuscito"), 1)
            # contenuto non valido su entrambe le sorgenti (campo pacchetto)
            corpo = _json_versione(porta, "3.3.0",
                                   pacchetto="http://evil.example/x.zip")
            server.routes["/version.json"] = {"body": corpo}
            server.routes["/riserva/version.json"] = {"body": corpo}
            esito = controlla_aggiornamenti(
                "3.2.0", primario, riserva, timeout=(1, 1))
            motivo = "campo 'pacchetto' non consentito (URL)"
            dettaglio = "%s — %s; %s — %s" % (
                primario, motivo, riserva, motivo)
            self.assertEqual(esito.stato, STATO_FILE_NON_VALIDO)
            self.assertEqual(esito.dettaglio, dettaglio)
            self.assertEqual(
                esito.messaggio,
                "File di versione non valido. " + dettaglio)
            self.assertEqual(
                esito.messaggio.count("File di versione non valido"), 1)


# ---- download ----

class TestDownload(unittest.TestCase):
    def test_download_ok_e_fallback_riserva(self):
        corpo = b"x" * 300000
        with server_prova() as server, tempfile.TemporaryDirectory() as tmp:
            porta = server.server_address[1]
            zip_name = "/" + nome_archivio("3.3.0")
            server.routes[zip_name] = {"body": corpo}
            info = _info(porta, body=corpo)
            progressi = []
            sorgenti = []
            esito = scarica_aggiornamento(
                info, Path(tmp),
                progress=lambda f, t: progressi.append((f, t)),
                on_sorgente=lambda i, u: sorgenti.append(i))
            self.assertFalse(esito.da_riserva)
            self.assertEqual(sorgenti, [0])
            self.assertEqual(progressi[-1], (len(corpo), len(corpo)))
            self.assertTrue(all(
                progressi[i][0] <= progressi[i + 1][0]
                for i in range(len(progressi) - 1)))
            self.assertEqual(esito.percorso,
                             Path(tmp) / nome_archivio("3.3.0"))
            self.assertTrue(esito.percorso.exists())
            self.assertFalse(Path(str(esito.percorso) + ".part").exists())
            self.assertEqual(esito.percorso.read_bytes(), corpo)
            # primario 404 -> riserva
            server.routes[zip_name] = {"status": 404, "body": b""}
            server.routes["/riserva" + zip_name] = {"body": corpo}
            esito2 = scarica_aggiornamento(_info(porta, body=corpo), Path(tmp))
            self.assertTrue(esito2.da_riserva)
            self.assertEqual(esito2.url, info.pacchetto_riserva)
            self.assertEqual(esito2.percorso.read_bytes(), corpo)

    def test_download_sha_e_dimensione(self):
        corpo = b"y" * 10000
        with server_prova() as server, tempfile.TemporaryDirectory() as tmp:
            porta = server.server_address[1]
            zip_name = "/" + nome_archivio("3.3.0")
            server.routes[zip_name] = {"body": corpo}
            server.routes["/riserva" + zip_name] = {"body": corpo}
            cattivo = _info(porta, body=corpo, sha256="0" * 64)
            with self.assertRaises(ErroreHash) as ctx:
                scarica_aggiornamento(cattivo, Path(tmp))
            self.assertEqual(ctx.exception.codice, "agg_err_hash")
            self.assertEqual(list(Path(tmp).glob("*")), [])
            corto = _info(porta, body=corpo, dimensione=len(corpo) + 5)
            with self.assertRaises(ErroreDimensione):
                scarica_aggiornamento(corto, Path(tmp))
            self.assertEqual(list(Path(tmp).glob("*")), [])
            along = _info(porta, body=corpo, dimensione=len(corpo) - 5)
            with self.assertRaises(ErroreDimensione):
                scarica_aggiornamento(along, Path(tmp))
            self.assertEqual(list(Path(tmp).glob("*")), [])
            for rotta in (zip_name, "/riserva" + zip_name):
                server.routes[rotta] = {
                    "body": corpo, "headers": {"Content-Length": "999999"}}
            with self.assertRaises(ErroreDimensione):
                scarica_aggiornamento(_info(porta, body=corpo), Path(tmp))
            self.assertEqual(list(Path(tmp).glob("*")), [])

    def test_download_spazio_insufficiente(self):
        corpo = b"f" * 1000
        with server_prova() as server, tempfile.TemporaryDirectory() as tmp:
            porta = server.server_address[1]
            info = _info(porta, body=corpo)
            cartella = Path(tmp) / "Aggiornamenti"
            finto = type("Uso", (), {"free": 0})()
            with unittest.mock.patch(
                    "core.aggiornamenti.shutil.disk_usage",
                    return_value=finto):
                with self.assertRaises(ErroreSpazio) as ctx:
                    scarica_aggiornamento(info, cartella)
            self.assertEqual(ctx.exception.codice, "agg_err_spazio")
            self.assertFalse(cartella.exists())
            # spazio sufficiente esatto: 3 x dimensione + 64 MiB
            corpo = b"s" * 5000
            info = _info(porta, body=corpo)
            server.routes["/" + nome_archivio("3.3.0")] = {"body": corpo}

            class Uso:
                def __init__(self, libero):
                    self.free = libero

            soglia = 3 * len(corpo) + aggiornamenti.MARGINE_SPAZIO
            with unittest.mock.patch(
                    "core.aggiornamenti.shutil.disk_usage",
                    return_value=Uso(soglia - 1)):
                with self.assertRaises(ErroreSpazio):
                    scarica_aggiornamento(info, cartella)
            self.assertFalse(cartella.exists())
            with unittest.mock.patch(
                    "core.aggiornamenti.shutil.disk_usage",
                    return_value=Uso(soglia)):
                esito = scarica_aggiornamento(info, cartella)
            self.assertTrue(esito.percorso.exists())

    def test_download_annullato_nessun_fallback_e_residui(self):
        corpo = b"z" * 400000
        with server_prova() as server, tempfile.TemporaryDirectory() as tmp:
            porta = server.server_address[1]
            zip_name = "/" + nome_archivio("3.3.0")
            server.routes[zip_name] = {
                "body": corpo, "chunk": 4096, "chunk_delay": 0.005}
            server.routes["/riserva" + zip_name] = {"body": corpo}
            info = _info(porta, body=corpo)
            cartella = Path(tmp) / "Aggiornamenti"
            cancel = threading.Event()
            sorgenti = []

            def progresso(fatto, totale):
                cancel.set()

            with self.assertRaises(AggiornamentoAnnullato):
                scarica_aggiornamento(
                    info, cartella, progress=progresso, cancel=cancel,
                    on_sorgente=lambda i, u: sorgenti.append(i))
            self.assertEqual(sorgenti, [0])  # nessun fallback
            self.assertFalse(cartella.exists())
            # cartella preesistente vuota: conservata, nessun .part
            cartella.mkdir()
            cancel = threading.Event()
            with self.assertRaises(AggiornamentoAnnullato):
                scarica_aggiornamento(
                    info, cartella, progress=progresso, cancel=cancel)
            self.assertTrue(cartella.is_dir())
            self.assertEqual(list(cartella.iterdir()), [])
            # cartella preesistente con file estraneo: resta com'era
            (cartella / "mio.txt").write_text("mio", encoding="utf-8")
            cancel = threading.Event()
            with self.assertRaises(AggiornamentoAnnullato):
                scarica_aggiornamento(
                    info, cartella, progress=progresso, cancel=cancel)
            self.assertEqual([p.name for p in cartella.iterdir()],
                             ["mio.txt"])
            # annullato prima di iniziare: nessun file, errore annullato
            cancel = threading.Event()
            cancel.set()
            with self.assertRaises(AggiornamentoAnnullato):
                scarica_aggiornamento(info, cartella, cancel=cancel)
            self.assertEqual([p.name for p in cartella.iterdir()],
                             ["mio.txt"])

    def test_download_cartella_non_creata_all_inizio(self):
        corpo = b"a" * 300000
        with server_prova() as server, tempfile.TemporaryDirectory() as tmp:
            porta = server.server_address[1]
            zip_name = "/" + nome_archivio("3.3.0")
            server.routes[zip_name] = {
                "body": corpo, "chunk": 4096, "chunk_delay": 0.002}
            info = _info(porta, body=corpo)
            cartella = Path(tmp) / "Aggiornamenti"
            viste_all_inizio = []

            def sorgente(indice, url):
                viste_all_inizio.append(cartella.exists())

            cancel = threading.Event()

            def progresso(fatto, totale):
                cancel.set()

            with self.assertRaises(AggiornamentoAnnullato):
                scarica_aggiornamento(
                    info, cartella, progress=progresso, cancel=cancel,
                    on_sorgente=sorgente)
            self.assertEqual(viste_all_inizio, [False])
            self.assertFalse(cartella.exists())
            # errore hash con cartella creata dal download: rimossa
            for rotta in (zip_name, "/riserva" + zip_name):
                server.routes[rotta] = {"body": b"b" * 10000}
            info_cattiva = _info(porta, body=b"b" * 10000, sha256="0" * 64)
            with self.assertRaises(ErroreHash):
                scarica_aggiornamento(info_cattiva, cartella)
            self.assertFalse(cartella.exists())
            # errore dimensione con cartella creata dal download: rimossa
            for rotta in (zip_name, "/riserva" + zip_name):
                server.routes[rotta] = {
                    "body": b"c" * 10000,
                    "headers": {"Content-Length": "999999"}}
            info_dim = _info(porta, body=b"c" * 10000)
            with self.assertRaises(ErroreDimensione):
                scarica_aggiornamento(info_dim, cartella)
            self.assertFalse(cartella.exists())
            # download ok: la cartella resta col solo zip
            for rotta in (zip_name, "/riserva" + zip_name):
                server.routes[rotta] = {"body": b"e" * 5000}
            info_ok = _info(porta, body=b"e" * 5000)
            esito = scarica_aggiornamento(info_ok, cartella)
            self.assertTrue(cartella.is_dir())
            self.assertEqual([p.name for p in cartella.iterdir()],
                             [esito.percorso.name])

    def test_download_url_non_consentito(self):
        with tempfile.TemporaryDirectory() as tmp:
            info = _info(1, body=b"x" * 100,
                         pacchetto="https://evil.example/x.zip",
                         pacchetto_riserva="https://evil.example/y.zip")
            with self.assertRaises(ErroreDownload):
                scarica_aggiornamento(info, Path(tmp) / "Aggiornamenti")
            self.assertFalse((Path(tmp) / "Aggiornamenti").exists())


# ---- estrazione sicura ----

class TestEstrazione(unittest.TestCase):
    def test_estrazione_ok_e_rimpiazzo(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            zip_path = _zip_valido(base / "p.zip")
            destinazione = base / "Aggiornamenti" / "3.3.0"
            uscita = estrai_pacchetto(zip_path, destinazione)
            self.assertEqual(uscita, destinazione)
            for nome in FILE_ATTESI:
                self.assertEqual(
                    (destinazione / nome).read_bytes(),
                    ("nuovo " + nome).encode("utf-8"))
            self.assertFalse(destinazione.with_name(
                destinazione.name + ".tmp").exists())
            # rimpiazzo: staging .tmp esistente rimosso e destinazione sostituita
            tmp_staging = destinazione.with_name(destinazione.name + ".tmp")
            tmp_staging.mkdir()
            (tmp_staging / "vecchio.tmp").write_text("x", encoding="utf-8")
            zip2 = _zip_valido(base / "p2.zip", {"README.md": b"seconda"})
            estrai_pacchetto(zip2, destinazione)
            self.assertEqual((destinazione / "README.md").read_bytes(),
                             b"seconda")
            self.assertFalse(tmp_staging.exists())
            self.assertEqual(
                sorted(p.name for p in destinazione.iterdir()),
                sorted(FILE_ATTESI))

    def _rifiuta(self, zip_path, codice=None, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            if str(zip_path).startswith(str(base)):
                pass
            destinazione = base / "lavoro" / "dest"
            destinazione.parent.mkdir()
            with self.assertRaises(ErrorePacchetto) as ctx:
                estrai_pacchetto(zip_path, destinazione, **kwargs)
            if codice is not None:
                self.assertEqual(ctx.exception.codice, codice)
            self.assertFalse(destinazione.exists())
            self.assertFalse(destinazione.with_name("dest.tmp").exists())
            self.assertEqual(
                [p.name for p in destinazione.parent.iterdir()], [])

    def test_rifiuti_estrazione(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            # zip valido ma file_attesi ridotto: le voci extra non sono ammesse
            self._rifiuta(_zip_valido(base / "ok.zip"),
                          codice="agg_err_nome_ammesso",
                          file_attesi=("TRILogos.exe",))
            for nome in ("../evil.txt", "/abs.txt", "C:\\evil.txt",
                         "a\\b.txt", "sub/../x", "sub\\x"):
                voci = [(n, b"ok") for n in FILE_ATTESI]
                voci.append((nome, b"male"))
                self._rifiuta(_zip_voci(base / "trav.zip", voci),
                              codice="agg_err_nome_ammesso")
                # nessun file creato fuori
                self.assertFalse((base / "evil.txt").exists())
            voci = [(n, b"ok") for n in FILE_ATTESI] + [("evil.exe", b"x")]
            self._rifiuta(_zip_voci(base / "extra.zip", voci),
                          codice="agg_err_nome_ammesso")
            voci = [(n, b"ok") for n in FILE_ATTESI if n != "TUTORIAL.md"]
            self._rifiuta(_zip_voci(base / "manca.zip", voci),
                          codice="agg_err_incompleto")
            voci = [(n, b"ok") for n in FILE_ATTESI] + [
                ("README.md", b"duplicato")]
            self._rifiuta(_zip_voci(base / "dup.zip", voci),
                          codice="agg_err_duplicato")
            directory = zipfile.ZipInfo("sub/")
            directory.external_attr = (stat.S_IFDIR) << 16
            self._rifiuta(_zip_voci(
                base / "dir.zip",
                [(n, b"ok") for n in FILE_ATTESI] + [directory]),
                codice="agg_err_directory")
            link = zipfile.ZipInfo("README.md")
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            self._rifiuta(_zip_voci(
                base / "link.zip",
                [(n, b"ok") for n in FILE_ATTESI
                 if n != "README.md"] + [link]),
                codice="agg_err_link")
            cifrato = _zip_valido(base / "cifrata.zip")
            dati_cifrati = bytearray(cifrato.read_bytes())
            for firma, offset_flag in ((b"PK\x03\x04", 6),
                                       (b"PK\x01\x02", 8)):
                posizione = dati_cifrati.find(firma)
                if posizione >= 0:
                    inizio = posizione + offset_flag
                    valore = int.from_bytes(
                        dati_cifrati[inizio:inizio + 2], "little")
                    dati_cifrati[inizio:inizio + 2] = (
                        valore | 1).to_bytes(2, "little")
            cifrato.write_bytes(bytes(dati_cifrati))
            self._rifiuta(cifrato, codice="agg_err_cifrata")
            self._rifiuta(_zip_valido(base / "piccolo.zip"),
                          codice="agg_err_file_grande", max_file=3)
            self._rifiuta(_zip_valido(base / "somma.zip"),
                          codice="agg_err_file_grande", max_estratto=10)
            rotto = base / "rotto.zip"
            dati = _zip_valido(base / "orig.zip").read_bytes()
            rotto.write_bytes(dati[:len(dati) // 2])
            self._rifiuta(rotto, codice="agg_err_estrazione")

    def test_destinazione_con_file_estranei_conservata(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            zip_path = _zip_valido(base / "p.zip")
            destinazione = base / "dest"
            destinazione.mkdir()
            (destinazione / "mio.txt").write_text("mio", encoding="utf-8")
            with self.assertRaises(ErrorePacchetto):
                estrai_pacchetto(zip_path, destinazione)
            self.assertTrue((destinazione / "mio.txt").exists())
            self.assertFalse(destinazione.with_name("dest.tmp").exists())

    def test_nessuna_esecuzione_durante_estrazione(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            zip_path = _zip_valido(base / "p.zip")
            with unittest.mock.patch(
                "core.aggiornamenti.subprocess.Popen",
                side_effect=AssertionError("Popen vietato")
            ), unittest.mock.patch(
                "os.startfile",
                side_effect=AssertionError("startfile vietato"),
                create=True,
            ):
                estrai_pacchetto(zip_path, base / "dest")


# ---- script .cmd, esito e pulizia ----

class TestScriptEResidui(unittest.TestCase):
    def _ambiente_script(self, base, staging, target, backup, zip_path,
                         script, esito, log, versione="3.3.0", vecchia="3.2.0"):
        return {
            **os.environ,
            "TL_STAGING": str(staging),
            "TL_TARGET": str(target),
            "TL_BACKUP": str(backup),
            "TL_ZIP": str(zip_path),
            "TL_TAR": str(zip_path),
            "TL_EXE": "",
            "TL_LOG": str(log),
            "TL_ESITO": str(esito),
            "TL_VERSIONE": versione,
            "TL_VECCHIA": vecchia,
            "TL_SALTA_ATTESA": "1",
        }


    def test_ambiente_rilancio_pulito_da_pyinstaller(self):
        """D-LX12: l'ambiente per lo script di aggiornamento non propaga le
        variabili del bootloader PyInstaller e ripristina LD_LIBRARY_PATH."""
        sporco = {
            "PATH": "/usr/bin:/bin",
            "HOME": "/home/prova",
            "_PYI_APPLICATION_HOME_DIR": "/tmp/_MEI00002793DJJblu",
            "_PYI_ARCHIVE_FILE": "/home/prova/app/TRILogos",
            "_PYI_LINUX_PROCESS_NAME": "TRILogos",
            "_PYI_PARENT_PROCESS_LEVEL": "0",
            "_PYI_SPLASH_IPC": "1234",
            "_MEIPASS2": "/tmp/_MEI00002793DJJblu",
        }
        # (LD_LIBRARY_PATH, LD_LIBRARY_PATH_ORIG, atteso; None = assente)
        casi = (
            ("/tmp/_MEI00002793DJJblu", "/opt/mia/lib", "/opt/mia/lib"),
            ("/tmp/_MEI00002793DJJblu:/usr/local/lib", "/opt/mia/lib",
             "/opt/mia/lib"),
            ("/tmp/_MEI00002793DJJblu:/usr/local/lib", None,
             "/usr/local/lib"),
            ("/tmp/_MEI00002793DJJblu", None, None),
            # PyInstaller puo' salvare in ORIG la _MEI del processo padre:
            # anche quel valore va filtrato
            ("/tmp/_MEI00002793DJJblu:/tmp/_MEI0000276emYgnTk",
             "/tmp/_MEI0000276emYgnTk", None),
            ("/usr/local/lib:/tmp/_MEI00002793DJJblu", "", None),
        )
        for ld, orig, atteso in casi:
            with self.subTest(ld=ld, orig=orig):
                base = dict(sporco)
                base["LD_LIBRARY_PATH"] = ld
                if orig is not None:
                    base["LD_LIBRARY_PATH_ORIG"] = orig
                env = ambiente_rilancio({"TL_STAGING": "x"}, base=base)
                for chiave in env:
                    self.assertFalse(chiave.upper().startswith("_PYI_"),
                                     chiave)
                self.assertNotIn("_MEIPASS2", env)
                self.assertNotIn("LD_LIBRARY_PATH_ORIG", env)
                if atteso is None:
                    self.assertNotIn("LD_LIBRARY_PATH", env)
                else:
                    self.assertEqual(env["LD_LIBRARY_PATH"], atteso)
                self.assertEqual(env["PATH"], "/usr/bin:/bin")
                self.assertEqual(env["TL_STAGING"], "x")
        # da sorgente, senza variabili PyInstaller, l'ambiente resta quello
        # di sempre (LD_LIBRARY_PATH compreso)
        pulito = {"PATH": "/usr/bin:/bin",
                  "LD_LIBRARY_PATH": "/usr/local/lib"}
        env = ambiente_rilancio({"TL_STAGING": "x"}, base=pulito)
        self.assertEqual(env["LD_LIBRARY_PATH"], "/usr/local/lib")
        self.assertEqual(env["PATH"], "/usr/bin:/bin")
        self.assertEqual(env["TL_STAGING"], "x")

    def test_avvio_script_popen_ambiente_pulito(self):
        """D-LX12: con os.environ sporco di variabili PyInstaller, l'env
        passato al Popen dello script e' ripulito."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            piattaforma = None if os.name == "nt" else "linux-x86_64"
            nome = ("applica_aggiornamento.cmd" if os.name == "nt"
                    else "applica_aggiornamento.sh")
            script = base / nome
            script.write_text("#!/bin/sh\nexit 0\n", encoding="ascii")
            sporco = {
                "PATH": "/usr/bin:/bin",
                "HOME": "/home/prova",
                "_PYI_APPLICATION_HOME_DIR": "/tmp/_MEI00002793DJJblu",
                "_PYI_ARCHIVE_FILE": "/home/prova/app/TRILogos",
                "_PYI_LINUX_PROCESS_NAME": "TRILogos",
                "_PYI_PARENT_PROCESS_LEVEL": "0",
                "_MEIPASS2": "/tmp/_MEI00002793DJJblu",
                "LD_LIBRARY_PATH": "/tmp/_MEI00002793DJJblu:/usr/local/lib",
                "LD_LIBRARY_PATH_ORIG": "/usr/local/lib",
            }
            with unittest.mock.patch.dict(os.environ, sporco, clear=True):
                with unittest.mock.patch(
                        "core.aggiornamenti.subprocess.Popen") as popen:
                    popen.return_value = object()
                    avvia_script_aggiornamento(
                        script, {"TL_STAGING": "x"}, base,
                        piattaforma=piattaforma)
            env = popen.call_args[1]["env"]
            for chiave in env:
                self.assertFalse(chiave.upper().startswith("_PYI_"), chiave)
            self.assertNotIn("_MEIPASS2", env)
            self.assertNotIn("LD_LIBRARY_PATH_ORIG", env)
            self.assertEqual(env["LD_LIBRARY_PATH"], "/usr/local/lib")
            self.assertEqual(env["PATH"], "/usr/bin:/bin")
            self.assertEqual(env["TL_STAGING"], "x")

    def test_prepara_script_ascii_e_avvio(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            if os.name == "nt":
                script = base / "applica_aggiornamento.cmd"
                prepara_script_aggiornamento(
                    base / "staging", base / "target", base / "backup",
                    base / "zip.zip", script, base / "esito.json",
                    base / "log.txt")
                contenuto = script.read_bytes()
                contenuto.decode("ascii")
                for nome in FILE_ATTESI:
                    self.assertIn(nome.encode("ascii"), contenuto)
                self.assertNotIn(str(base).encode("ascii"), contenuto)
                for atteso in (b"GTR 120", b"TRILogos.exe", b"attesa_timeout",
                               b"rollback_fallito", b"staging_incompleta",
                               b"backup_fallito", b"copia_fallita",
                               b"verifica_fallita", b"TL_STAGING",
                               b"fc /b", b"copiati.txt"):
                    self.assertIn(atteso, contenuto)
                self.assertNotIn(b"LD_", contenuto)
                self.assertNotIn(b"LocalDesk", contenuto)
                with unittest.mock.patch(
                        "core.aggiornamenti.subprocess.Popen") as popen:
                    popen.return_value = object()
                    uscita = avvia_script_aggiornamento(
                        script, {"TL_STAGING": "x"}, base)
                    self.assertIs(uscita, popen.return_value)
                args, kwargs = popen.call_args
                self.assertEqual(args[0], ["cmd.exe", "/d", "/c", str(script)])
                self.assertNotIn("shell", kwargs)
                self.assertEqual(kwargs["cwd"], str(base))
                self.assertEqual(kwargs["env"]["TL_STAGING"], "x")
                self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
                self.assertIs(kwargs["stdout"], subprocess.DEVNULL)
                self.assertIs(kwargs["stderr"], subprocess.DEVNULL)
                self.assertTrue(kwargs["close_fds"])
                self.assertEqual(
                    kwargs["creationflags"], subprocess.CREATE_NO_WINDOW)
                # OSError all'avvio: lo script viene eliminato e si solleva
                with unittest.mock.patch(
                        "core.aggiornamenti.subprocess.Popen",
                        side_effect=OSError("avvio negato")) as popen_err:
                    with self.assertRaises(ErroreAggiornamento) as ctx:
                        avvia_script_aggiornamento(script, {}, base)
                self.assertEqual(ctx.exception.codice, "agg_err_avvio_script")
                self.assertNotIn("shell", popen_err.call_args[1])
                self.assertFalse(script.exists())
            else:
                # POSIX: stesso test sul template /bin/sh (PL-9, PL-16)
                script = base / "applica_aggiornamento.sh"
                prepara_script_aggiornamento(
                    base / "staging", base / "target", base / "backup",
                    base / "tar.tar.gz", script, base / "esito.json",
                    base / "log.txt", piattaforma="linux-x86_64")
                contenuto = script.read_bytes()
                contenuto.decode("ascii")
                self.assertNotIn(b"\r", contenuto)
                self.assertTrue(contenuto.startswith(b"#!/bin/sh\n"))
                self.assertIn(b"set -u", contenuto)
                for nome in aggiornamenti.FILE_ATTESI_LINUX:
                    self.assertIn(nome.encode("ascii"), contenuto)
                self.assertNotIn(str(base).encode("ascii"), contenuto)
                for atteso in (b"TL_STAGING", b"cp -p", b"cmp -s", b"120",
                               b"attesa_timeout", b"rollback_fallito",
                               b"staging_incompleta", b"backup_fallito",
                               b"copia_fallita", b"verifica_fallita",
                               b"copiati.txt", b"TL_PID_GENITORE"):
                    self.assertIn(atteso, contenuto)
                self.assertNotIn(b"LD_", contenuto)
                self.assertNotIn(b"LocalDesk", contenuto)
                with unittest.mock.patch(
                        "core.aggiornamenti.subprocess.Popen") as popen:
                    popen.return_value = object()
                    uscita = avvia_script_aggiornamento(
                        script, {"TL_STAGING": "x"}, base,
                        piattaforma="linux-x86_64")
                    self.assertIs(uscita, popen.return_value)
                args, kwargs = popen.call_args
                self.assertEqual(args[0], ["/bin/sh", str(script)])
                self.assertNotIn("shell", kwargs)
                self.assertEqual(kwargs["cwd"], str(base))
                self.assertEqual(kwargs["env"]["TL_STAGING"], "x")
                self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
                self.assertIs(kwargs["stdout"], subprocess.DEVNULL)
                self.assertIs(kwargs["stderr"], subprocess.DEVNULL)
                self.assertTrue(kwargs["close_fds"])
                self.assertTrue(kwargs["start_new_session"])
                self.assertNotIn("creationflags", kwargs)
                with unittest.mock.patch(
                        "core.aggiornamenti.subprocess.Popen",
                        side_effect=OSError("avvio negato")) as popen_err:
                    with self.assertRaises(ErroreAggiornamento) as ctx:
                        avvia_script_aggiornamento(
                            script, {}, base, piattaforma="linux-x86_64")
                self.assertEqual(ctx.exception.codice, "agg_err_avvio_script")
                self.assertNotIn("shell", popen_err.call_args[1])
                self.assertFalse(script.exists())

    def test_script_sandbox_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "target"
            staging = base / "staging"
            backup = base / "backup"
            nomi = (FILE_ATTESI if os.name == "nt"
                    else aggiornamenti.FILE_ATTESI_LINUX)
            eseguibili = (() if os.name == "nt"
                          else aggiornamenti.ESEGUIBILI_LINUX)
            for cartella, prefisso in ((target, "vecchio "),
                                       (staging, "nuovo ")):
                cartella.mkdir()
                for nome in nomi:
                    (cartella / nome).write_bytes(
                        (prefisso + nome).encode())
                    if nome in eseguibili:
                        os.chmod(cartella / nome, 0o755)
            esito = base / "esito.json"
            log = base / "log.txt"
            if os.name == "nt":
                script = base / "applica_aggiornamento.cmd"
                zip_path = base / nome_archivio("3.3.0")
                zip_path.write_bytes(b"zip")
                prepara_script_aggiornamento(
                    staging, target, backup, zip_path, script, esito, log)
                comando = ["cmd.exe", "/d", "/c", str(script)]
            else:
                script = base / "applica_aggiornamento.sh"
                zip_path = base / nome_archivio("3.3.0", "linux-x86_64")
                zip_path.write_bytes(b"zip")
                prepara_script_aggiornamento(
                    staging, target, backup, zip_path, script, esito, log,
                    piattaforma="linux-x86_64")
                comando = ["/bin/sh", str(script)]
            ambiente = self._ambiente_script(
                base, staging, target, backup, zip_path, script, esito, log)
            proc = subprocess.run(
                comando, env=ambiente,
                cwd=str(target), timeout=60, capture_output=True)
            self.assertEqual(proc.returncode, 0,
                             proc.stdout + proc.stderr)
            for nome in nomi:
                self.assertEqual(
                    (target / nome).read_bytes(),
                    ("nuovo " + nome).encode(), nome)
                self.assertEqual(
                    (backup / nome).read_bytes(),
                    ("vecchio " + nome).encode(), nome)
            self.assertTrue((backup / "copiati.txt").exists())
            self.assertFalse(staging.exists())
            self.assertFalse(zip_path.exists())
            dati = json.loads(esito.read_text(encoding="utf-8"))
            self.assertEqual(dati, {"esito": "ok", "versione": "3.3.0",
                                    "da": "3.2.0", "errore": ""})
            self.assertTrue(log.exists())

    def test_script_sandbox_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "target"
            staging = base / "staging"
            backup = base / "backup"
            nomi = (FILE_ATTESI if os.name == "nt"
                    else aggiornamenti.FILE_ATTESI_LINUX)
            eseguibili = (() if os.name == "nt"
                          else aggiornamenti.ESEGUIBILI_LINUX)
            for cartella, prefisso in ((target, "vecchio "),
                                       (staging, "nuovo ")):
                cartella.mkdir()
                for nome in nomi:
                    (cartella / nome).write_bytes(
                        (prefisso + nome).encode())
                    if nome in eseguibili:
                        os.chmod(cartella / nome, 0o755)
            secondo = nomi[1]
            if os.name == "nt":
                # secondo file in staging non copiabile: directory al suo posto
                (staging / secondo).unlink()
                (staging / secondo).mkdir()
                (staging / secondo / "x").write_bytes(b"x")
            else:
                # POSIX: target in sola lettura 0444 (cp -p fallisce)
                os.chmod(target / secondo, 0o444)
            esito = base / "esito.json"
            log = base / "log.txt"
            if os.name == "nt":
                script = base / "applica_aggiornamento.cmd"
                zip_path = base / nome_archivio("3.3.0")
                zip_path.write_bytes(b"zip")
                prepara_script_aggiornamento(
                    staging, target, backup, zip_path, script, esito, log)
                comando = ["cmd.exe", "/d", "/c", str(script)]
            else:
                script = base / "applica_aggiornamento.sh"
                zip_path = base / nome_archivio("3.3.0", "linux-x86_64")
                zip_path.write_bytes(b"zip")
                prepara_script_aggiornamento(
                    staging, target, backup, zip_path, script, esito, log,
                    piattaforma="linux-x86_64")
                comando = ["/bin/sh", str(script)]
            ambiente = self._ambiente_script(
                base, staging, target, backup, zip_path, script, esito, log)
            proc = subprocess.run(
                comando, env=ambiente,
                cwd=str(target), timeout=60, capture_output=True)
            self.assertEqual(proc.returncode, 1,
                             proc.stdout + proc.stderr)
            dati = json.loads(esito.read_text(encoding="utf-8"))
            self.assertEqual(dati["esito"], "rollback")
            self.assertEqual(dati["versione"], "3.3.0")
            self.assertIn(dati["errore"],
                          ("copia_fallita", "verifica_fallita"))
            for nome in nomi:
                self.assertEqual(
                    (target / nome).read_bytes(),
                    ("vecchio " + nome).encode(), nome)
            self.assertFalse(staging.exists())
            self.assertFalse(zip_path.exists())

    def test_script_sandbox_staging_incompleta(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "target"
            staging = base / "staging"
            backup = base / "backup"
            nomi = (FILE_ATTESI if os.name == "nt"
                    else aggiornamenti.FILE_ATTESI_LINUX)
            eseguibili = (() if os.name == "nt"
                          else aggiornamenti.ESEGUIBILI_LINUX)
            target.mkdir()
            staging.mkdir()
            for nome in nomi:
                (target / nome).write_bytes(("vecchio " + nome).encode())
                if nome != "TUTORIAL.md":
                    (staging / nome).write_bytes(
                        ("nuovo " + nome).encode())
                    if nome in eseguibili:
                        os.chmod(staging / nome, 0o755)
                if nome in eseguibili:
                    os.chmod(target / nome, 0o755)
            esito = base / "esito.json"
            log = base / "log.txt"
            if os.name == "nt":
                script = base / "applica_aggiornamento.cmd"
                zip_path = base / nome_archivio("3.3.0")
                zip_path.write_bytes(b"zip")
                prepara_script_aggiornamento(
                    staging, target, backup, zip_path, script, esito, log)
                comando = ["cmd.exe", "/d", "/c", str(script)]
            else:
                script = base / "applica_aggiornamento.sh"
                zip_path = base / nome_archivio("3.3.0", "linux-x86_64")
                zip_path.write_bytes(b"zip")
                prepara_script_aggiornamento(
                    staging, target, backup, zip_path, script, esito, log,
                    piattaforma="linux-x86_64")
                comando = ["/bin/sh", str(script)]
            ambiente = self._ambiente_script(
                base, staging, target, backup, zip_path, script, esito, log)
            proc = subprocess.run(
                comando, env=ambiente,
                cwd=str(target), timeout=60, capture_output=True)
            self.assertEqual(proc.returncode, 1)
            dati = json.loads(esito.read_text(encoding="utf-8"))
            self.assertEqual(dati["esito"], "rollback")
            self.assertEqual(dati["errore"], "staging_incompleta")
            for nome in nomi:
                self.assertEqual(
                    (target / nome).read_bytes(),
                    ("vecchio " + nome).encode(), nome)
            self.assertFalse(staging.exists())
            self.assertFalse(zip_path.exists())

    def test_esito_e_pulizia_residui(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cartella = base / "Aggiornamenti"
            cartella.mkdir()
            (cartella / "aggiornamento.log").write_text("log", encoding="utf-8")
            (cartella / "estraneo.txt").write_text("resta", encoding="utf-8")
            esito = cartella / "esito_aggiornamento.json"
            esito.write_text(json.dumps({
                "esito": "ok", "versione": "3.2.0", "da": "3.1.0",
                "errore": ""}), encoding="utf-8")
            letto = leggi_esito_aggiornamento(cartella)
            self.assertEqual(letto["esito"], "ok")
            self.assertEqual(letto["versione"], "3.2.0")
            self.assertFalse(esito.exists())
            self.assertIsNone(leggi_esito_aggiornamento(cartella))
            # file malformato: eliminato e None
            (cartella / "esito_aggiornamento.json").write_text(
                "rotto", encoding="utf-8")
            self.assertIsNone(leggi_esito_aggiornamento(cartella))
            self.assertFalse((cartella / "esito_aggiornamento.json").exists())
            # esito con campi errati o troppo grande: eliminato e None
            (cartella / "esito_aggiornamento.json").write_text(
                json.dumps({"esito": "boh", "versione": "3.2.0",
                            "da": "3.1.0", "errore": ""}), encoding="utf-8")
            self.assertIsNone(leggi_esito_aggiornamento(cartella))
            (cartella / "esito_aggiornamento.json").write_text(
                "x" * 5000, encoding="utf-8")
            self.assertIsNone(leggi_esito_aggiornamento(cartella))
            self.assertFalse((cartella / "esito_aggiornamento.json").exists())
            # cartella inesistente: nessuna creazione, lista vuota
            inesistente = base / "Nuova"
            self.assertEqual(pulisci_residui(inesistente, "3.2.0"), [])
            self.assertFalse(inesistente.exists())
            # residui (Windows .cmd/.zip e Linux .sh/.tar.gz)
            (cartella / "applica_aggiornamento.cmd").write_text(
                "x", encoding="utf-8")
            (cartella / "applica_aggiornamento.sh").write_text(
                "x", encoding="utf-8")
            (cartella / "x.part").write_text("x", encoding="utf-8")
            (cartella / nome_archivio("3.2.0")).write_text(
                "z", encoding="utf-8")
            (cartella / nome_archivio("3.2.0", "linux-x86_64")).write_text(
                "z", encoding="utf-8")
            (cartella / "3.3.0").mkdir()
            (cartella / "3.2.0").mkdir()
            (cartella / "3.0.0.tmp").mkdir()
            (cartella / "backup_3.1.0_20260101_000000").mkdir()
            (cartella / "backup_3.1.0_20260202_000000").mkdir()
            rimossi = pulisci_residui(cartella, "3.2.0")
            self.assertFalse(
                (cartella / "applica_aggiornamento.cmd").exists())
            self.assertFalse(
                (cartella / "applica_aggiornamento.sh").exists())
            self.assertFalse((cartella / "x.part").exists())
            self.assertFalse((cartella / nome_archivio("3.2.0")).exists())
            self.assertFalse((cartella / nome_archivio(
                "3.2.0", "linux-x86_64")).exists())
            self.assertFalse((cartella / "3.3.0").exists())
            self.assertTrue((cartella / "3.2.0").exists())
            self.assertFalse((cartella / "3.0.0.tmp").exists())
            self.assertTrue(
                (cartella / "backup_3.1.0_20260202_000000").exists())
            self.assertFalse(
                (cartella / "backup_3.1.0_20260101_000000").exists())
            self.assertTrue((cartella / "estraneo.txt").exists())
            self.assertTrue((cartella / "aggiornamento.log").exists())
            self.assertIn("applica_aggiornamento.cmd", rimossi)
            self.assertIn("applica_aggiornamento.sh", rimossi)
            self.assertIn("x.part", rimossi)

    def test_pulisci_residui_rimuove_cartella_vuota(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            vuota = base / "Aggiornamenti"
            vuota.mkdir()
            self.assertEqual(pulisci_residui(vuota, "3.2.0"), [])
            self.assertFalse(vuota.exists())
            # con residui: pulisce e poi rimuove se resta vuota
            residui = base / "Aggiornamenti"
            residui.mkdir()
            (residui / "x.part").write_text("x", encoding="utf-8")
            rimossi = pulisci_residui(residui, "3.2.0")
            self.assertIn("x.part", rimossi)
            self.assertFalse(residui.exists())
            # con backup e log resta intatta
            piena = base / "Aggiornamenti"
            piena.mkdir()
            (piena / "aggiornamento.log").write_text("log", encoding="utf-8")
            (piena / "backup_3.1.0_20260101_000000").mkdir()
            pulisci_residui(piena, "3.2.0")
            self.assertTrue(piena.is_dir())
            self.assertTrue((piena / "aggiornamento.log").exists())
            self.assertTrue(
                (piena / "backup_3.1.0_20260101_000000").exists())


# ---- gate di release ----

class TestGateVerificaRelease(unittest.TestCase):
    def _release_finta(self, base, versione="3.2.0"):
        zip_path = _zip_valido(base / nome_archivio(versione))
        dati_zip = zip_path.read_bytes()
        dati = {
            "versione": versione, "data": "2026-12-19",
            "pacchetto": aggiornamenti.url_pacchetto_primario(versione),
            "pacchetto_riserva": aggiornamenti.url_pacchetto_riserva(versione),
            "sha256": hashlib.sha256(dati_zip).hexdigest(),
            "dimensione": len(dati_zip), "note": "ok",
        }
        (base / "version.json").write_text(
            json.dumps(dati), encoding="utf-8")
        return dati, zip_path

    def test_gate_ok_e_problemi(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.assertEqual(verifica_release(base, versione_attesa="3.2.0"),
                             ["version.json assente"])
            dati, zip_path = self._release_finta(base)
            self.assertEqual(verifica_release(base, versione_attesa="3.2.0"),
                             [])
            # versione diversa da quella attesa
            self.assertTrue(verifica_release(base, versione_attesa="3.3.0"))
            # URL diversi
            for campo, valore in (
                    ("pacchetto", "https://github.com/Strugiss/TRILogos/"
                                  "releases/latest/download/altro.zip"),
                    ("pacchetto_riserva",
                     "https://n47lab.altervista.org/trilogos/file/altro.zip")):
                dati2 = dict(dati)
                dati2[campo] = valore
                (base / "version.json").write_text(
                    json.dumps(dati2), encoding="utf-8")
                self.assertTrue(
                    verifica_release(base, "3.2.0"), campo)
            (base / "version.json").write_text(
                json.dumps(dati), encoding="utf-8")
            # sha256 diverso
            dati2 = dict(dati, sha256="0" * 64)
            (base / "version.json").write_text(
                json.dumps(dati2), encoding="utf-8")
            self.assertTrue(verifica_release(base, "3.2.0"))
            # dimensione diversa
            dati2 = dict(dati, dimensione=int(dati["dimensione"]) + 1)
            (base / "version.json").write_text(
                json.dumps(dati2), encoding="utf-8")
            self.assertTrue(verifica_release(base, "3.2.0"))
            (base / "version.json").write_text(
                json.dumps(dati), encoding="utf-8")
            # zip assente
            zip_path.unlink()
            self.assertTrue(verifica_release(base, "3.2.0"))
            # version.json non valido
            (base / "version.json").write_text("{rotto", encoding="utf-8")
            self.assertTrue(verifica_release(base, "3.2.0"))

    def test_gate_zip_extra_mancante_directory_duplicato(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            zip_path = base / nome_archivio("3.2.0")
            voci = [(n, b"ok") for n in FILE_ATTESI] + [("evil.exe", b"x")]
            _zip_voci(zip_path, voci)
            dati_zip = zip_path.read_bytes()
            dati = {
                "versione": "3.2.0", "data": "2026-12-19",
                "pacchetto": aggiornamenti.url_pacchetto_primario("3.2.0"),
                "pacchetto_riserva":
                    aggiornamenti.url_pacchetto_riserva("3.2.0"),
                "sha256": hashlib.sha256(dati_zip).hexdigest(),
                "dimensione": len(dati_zip), "note": "ok",
            }
            (base / "version.json").write_text(
                json.dumps(dati), encoding="utf-8")
            self.assertTrue(verifica_release(base, "3.2.0"))
            # mancante
            voci = [(n, b"ok") for n in FILE_ATTESI if n != "LICENSE"]
            self._riscrivi(base, zip_path, dati, voci)
            self.assertTrue(verifica_release(base, "3.2.0"))
            # directory
            directory = zipfile.ZipInfo("sub/")
            directory.external_attr = (stat.S_IFDIR) << 16
            voci = [(n, b"ok") for n in FILE_ATTESI] + [directory]
            self._riscrivi(base, zip_path, dati, voci)
            self.assertTrue(verifica_release(base, "3.2.0"))
            # duplicato
            voci = [(n, b"ok") for n in FILE_ATTESI] + [
                ("README.md", b"di nuovo")]
            self._riscrivi(base, zip_path, dati, voci)
            self.assertTrue(verifica_release(base, "3.2.0"))

    def _riscrivi(self, base, zip_path, dati, voci):
        _zip_voci(zip_path, voci)
        dati_zip = zip_path.read_bytes()
        dati["sha256"] = hashlib.sha256(dati_zip).hexdigest()
        dati["dimensione"] = len(dati_zip)
        (base / "version.json").write_text(
            json.dumps(dati), encoding="utf-8")

    def test_gate_release_reale_se_presente(self):
        release = BASE_DIR / "Release"
        if not (release / "version.json").exists():
            self.skipTest("Release locale non ancora costruita")
        try:
            dati = json.loads((release / "version.json").read_text(
                encoding="utf-8"))
        except (OSError, ValueError):
            dati = None
        versione = dati.get("versione") if isinstance(dati, dict) else None
        if isinstance(versione, str) and versione:
            zip_nome = nome_archivio(versione)
            mancanti = [n for n in (zip_nome, zip_nome + ".sha256")
                        if not (release / n).is_file()]
            if mancanti:
                # Release parziale (es. sync VM con la sola version.json):
                # il gate reale si esegue solo con la Release completa.
                self.skipTest("Release locale parziale: mancano " +
                              ", ".join(mancanti))
        self.assertEqual(verifica_release(release), [])


# ---- i18n ----

class TestI18n(unittest.TestCase):
    LINGUE = ("it", "en", "fr", "es", "de", "pt", "zh")

    def _mod(self):
        import gui
        return gui

    def test_parita_chiavi_agg_7_lingue(self):
        mod = self._mod()
        self.assertEqual(set(mod._AGG_TESTI.keys()), set(self.LINGUE))
        base = set(mod._AGG_TESTI["it"])
        self.assertTrue(base)
        for lingua in self.LINGUE:
            chiavi = set(mod._AGG_TESTI[lingua])
            self.assertEqual(chiavi, base, lingua)
        for chiave in base:
            self.assertTrue(chiave.startswith("agg_"), chiave)
        # TESTI contiene tutte le chiavi agg_* in ogni lingua
        for lingua in self.LINGUE:
            self.assertTrue(base <= set(mod.TESTI[lingua]), lingua)
        # nessuna chiave agg_* in doppione/estranea fuori da _AGG_TESTI
        for lingua in self.LINGUE:
            agg_testi = {k for k in mod.TESTI[lingua] if k.startswith("agg_")}
            self.assertEqual(agg_testi, base, lingua)
        # tutti i codici esito e i codici errore del modulo sono coperti
        for codice in ("attesa_timeout", "staging_incompleta",
                       "backup_fallito", "copia_fallita",
                       "verifica_fallita", "rollback_fallito"):
            self.assertIn("agg_esito_codice_" + codice, base)
        for codice in ("agg_err_versione_campo", "agg_err_versione_json",
                       "agg_err_versione_grande", "agg_err_rete",
                       "agg_err_rete_riga", "agg_err_download",
                       "agg_err_hash", "agg_err_dimensione",
                       "agg_err_spazio", "agg_err_estrazione",
                       "agg_err_scrittura", "agg_err_avvio_script",
                       "agg_err_nome_ammesso", "agg_err_directory",
                       "agg_err_link", "agg_err_cifrata",
                       "agg_err_file_grande", "agg_err_duplicato",
                       "agg_err_incompleto", "agg_err_url",
                       "agg_err_formato", "agg_err_mancante",
                       "agg_err_tipo", "agg_err_fuori_limite",
                       "agg_err_data"):
            self.assertIn(codice, base)


    def test_nessun_newline_letterale_agg(self):
        """D-LX11: i testi agg_* non contengono la sequenza letterale
        backslash-n (doppio escape): le andate a capo sono newline veri."""
        mod = self._mod()
        for lingua in self.LINGUE:
            for chiave, valore in mod._AGG_TESTI[lingua].items():
                self.assertNotIn("\\n", valore, (lingua, chiave))
            for chiave, valore in mod.TESTI[lingua].items():
                if chiave.startswith("agg_"):
                    self.assertNotIn("\\n", valore, (lingua, chiave))
        for lingua in self.LINGUE:
            for chiave in ("agg_pronto_testo_linux",
                           "agg_pronto_manuale_linux"):
                self.assertIn("\n", mod._AGG_TESTI[lingua][chiave],
                              (lingua, chiave))

    def test_fallback_italiano_per_chiave(self):
        mod = self._mod()
        # simula la fusione con una chiave mancante in una lingua:
        # il doppio passaggio (prima IT, poi lingua) fa cadere sull'italiano
        simulati = {l: {} for l in self.LINGUE}
        parziale = {k: v for k, v in mod._AGG_TESTI["fr"].items()
                    if k != "agg_pulsante"}
        for lingua in self.LINGUE:
            simulati[lingua].update(mod._AGG_TESTI["it"])
            sorgente = parziale if lingua == "fr" else mod._AGG_TESTI[lingua]
            simulati[lingua].update(sorgente)
        chiavi_it = set(mod._AGG_TESTI["it"])
        for lingua in self.LINGUE:
            self.assertEqual(set(simulati[lingua]), chiavi_it, lingua)
        self.assertEqual(simulati["fr"]["agg_pulsante"],
                         mod._AGG_TESTI["it"]["agg_pulsante"])
        self.assertEqual(simulati["fr"]["agg_chiudi"],
                         mod._AGG_TESTI["fr"]["agg_chiudi"])
        self.assertEqual(simulati["en"]["agg_pulsante"],
                         mod._AGG_TESTI["en"]["agg_pulsante"])

    def test_formattazione_template_agg(self):
        mod = self._mod()
        for lingua in self.LINGUE:
            t = mod.TESTI[lingua]
            # i template con segnaposto si formattano senza errori
            self.assertTrue(t["agg_versione"].format(v="3.2.0"))
            self.assertTrue(t["agg_dettaglio"].format(
                nuova="3.3.0", locale="3.2.0", data="2026-12-19",
                dimensione="1.2 MB", byte=1234567, note="n"))
            self.assertTrue(t["agg_pronto_testo"].format(
                nuova="3.3.0", versione="3.3.0",
                backup="Aggiornamenti\\backup_3.2.0_20261219_000000"))
            self.assertTrue(t["agg_pronto_manuale"].format(
                cartella="C:\\tmp\\3.3.0"))
            self.assertTrue(t["agg_esito_rollback"].format(
                vecchia="3.2.0", codice="x"))
            self.assertTrue(t["agg_errore"].format(errore="e"))
            self.assertTrue(t["agg_err_versione_campo"].format(
                campo="versione", motivo=t["agg_err_formato"]))


# ---- GUI con mock ----

def _modulo_gui():
    import gui
    return gui


def _discendenti_tipo(widget, tipo):
    trovati = []
    for figlio in widget.winfo_children():
        if isinstance(figlio, tipo):
            trovati.append(figlio)
        trovati.extend(_discendenti_tipo(figlio, tipo))
    return trovati


class ThreadSincrono:
    """Sostituto di threading.Thread che esegue subito sul thread chiamante."""

    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self.target = target
        self.args = args or ()
        self.kwargs = kwargs or {}

    def start(self):
        if self.target is not None:
            self.target(*self.args, **self.kwargs)

    def join(self, timeout=None):
        return None

    def is_alive(self):
        return False


class ThreadNonParte(ThreadSincrono):
    def start(self):
        return None


class ThreadConta(ThreadSincrono):
    """Registra quanti thread verrebbero avviati, senza eseguirli."""

    avvii = 0

    def start(self):
        type(self).avvii += 1


def _crea_app(lingua="it"):
    """TrilogoApp in ambiente isolato, con gli after pianificati annullati
    (i test chiamano esplicitamente i metodi da verificare)."""
    mod = _modulo_gui()
    app = mod.TrilogoApp()
    try:
        for aid in app.tk.call("after", "info"):
            try:
                app.after_cancel(aid)
            except Exception:
                pass
    except Exception:
        pass
    app._agg_esito_id = None
    if lingua != "it":
        app.lingua = lingua
        app._applica_lingua()
    return app


def _svuota_coda(app):
    while True:
        try:
            fn, args = app._coda_ui.get_nowait()
        except queue.Empty:
            break
        fn(*args)


def _info_gui(versione="3.3.0"):
    return InfoVersione(
        versione=versione, data="2026-12-19",
        pacchetto=aggiornamenti.url_pacchetto_primario(versione),
        pacchetto_riserva=aggiornamenti.url_pacchetto_riserva(versione),
        sha256="b" * 64, dimensione=1234567, note="Nota di prova")


def _staging_completo(cartella):
    cartella = Path(cartella)
    cartella.mkdir(parents=True, exist_ok=True)
    for nome in aggiornamenti.file_attesi_piattaforma():
        (cartella / nome).write_bytes(b"nuovo " + nome.encode())
    return cartella


class TestGUIAggiornamenti(unittest.TestCase):
    def _apri_finestra(self, app):
        app._apri_aggiornamenti()
        app.update()
        return app._finestra_agg

    def test_pulsante_opzioni_it_en_e_finestra(self):
        import tkinter as tk
        from rounded import PulsanteRotondo
        mod = _modulo_gui()
        for lingua in ("it", "en"):
            app = _crea_app()
            try:
                app.lingua = lingua
                app._applica_lingua()
                app._opzioni()
                app.update()
                finestre = [w for w in app.winfo_children()
                            if isinstance(w, tk.Toplevel)
                            and "Opzioni" in w.title()]
                self.assertEqual(len(finestre), 1, lingua)
                fin_opz = finestre[0]
                bottoni = _discendenti_tipo(fin_opz, PulsanteRotondo)
                testi = [b._testo for b in bottoni]
                self.assertIn(mod.TESTI[lingua]["agg_pulsante"], testi)
                self.assertEqual(
                    testi.count(mod.TESTI[lingua]["agg_pulsante"]), 1)
                self.assertIn("✖ Chiudi", testi)
                bottone = [b for b in bottoni
                           if b._testo == mod.TESTI[lingua]["agg_pulsante"]][0]
                # click sul pulsante (stato normal): apre FinestraAggiornamenti
                bottone._clicca(None)
                app.update()
                self.assertIsInstance(app._finestra_agg,
                                      mod.FinestraAggiornamenti)
                self.assertTrue(app._finestra_agg.winfo_exists())
                finestra = app._finestra_agg
                self.assertIn(mod.VERSIONE, finestra._lbl_versione.cget("text"))
                self.assertEqual(finestra._btn_controlla._testo,
                                 mod.TESTI[lingua]["agg_controlla"])
                self.assertEqual(finestra._lbl_privacy.cget("text"),
                                 mod.TESTI[lingua]["agg_privacy"])
                self.assertEqual(finestra._lbl_stato.cget("text"), "")
                self.assertEqual(finestra._btn_chiudi._testo,
                                 mod.TESTI[lingua]["agg_chiudi"])
                # seconda apertura: stessa finestra (lift, non duplica)
                app._apri_aggiornamenti()
                self.assertIs(app._finestra_agg, finestra)
                # Chiudi chiude la finestra
                finestra._btn_chiudi._clicca(None)
                app.update()
                self.assertIsNone(app._agg_finestra())
                fin_opz.destroy()
            finally:
                app.destroy()

    def test_nessuna_rete_all_avvio_e_apertura(self):
        mod = _modulo_gui()

        class FintoRequests:
            def __init__(self):
                self.chiamate = 0

            def get(self, *args, **kwargs):
                self.chiamate += 1
                raise AssertionError("rete vietata all'avvio/apertura")

        finto = FintoRequests()
        with unittest.mock.patch.object(aggiornamenti, "requests", finto):
            app = _crea_app()
            try:
                app.update()
                self._apri_finestra(app)
                app.update()
                self.assertEqual(finto.chiamate, 0)
                self.assertTrue(app._finestra_agg.winfo_exists())
            finally:
                app.destroy()

    def test_controllo_aggiornato_disponibile_dettagli(self):
        mod = _modulo_gui()
        app = _crea_app()
        try:
            finestra = self._apri_finestra(app)
            with unittest.mock.patch.object(
                    mod, "controlla_aggiornamenti",
                    return_value=EsitoControllo(
                        STATO_AGGIORNATO, mod.VERSIONE)), \
                    unittest.mock.patch.object(
                        mod.threading, "Thread", ThreadSincrono):
                finestra._btn_controlla._clicca(None)
            self.assertEqual(
                finestra._lbl_stato.cget("text"),
                mod.TESTI["it"]["agg_stato_aggiornato"].format(
                    v=mod.VERSIONE))
            self.assertEqual(finestra._btn_controlla._stato, "normal")
            # locale piu' recente
            info = _info_gui()
            with unittest.mock.patch.object(
                    mod, "controlla_aggiornamenti",
                    return_value=EsitoControllo(
                        STATO_LOCALE_PIU_RECENTE, mod.VERSIONE, info)), \
                    unittest.mock.patch.object(
                        mod.threading, "Thread", ThreadSincrono):
                finestra._btn_controlla._clicca(None)
            self.assertEqual(
                finestra._lbl_stato.cget("text"),
                mod.TESTI["it"]["agg_stato_locale_piu_recente"].format(
                    locale=mod.VERSIONE, remota="3.3.0"))
            # nuova versione disponibile -> dialogo dettagli
            with unittest.mock.patch.object(
                    mod, "controlla_aggiornamenti",
                    return_value=EsitoControllo(
                        STATO_DISPONIBILE, mod.VERSIONE, info,
                        "http://127.0.0.1:1/version.json")), \
                    unittest.mock.patch.object(
                        mod.threading, "Thread", ThreadSincrono):
                finestra._btn_controlla._clicca(None)
            self.assertEqual(
                finestra._lbl_stato.cget("text"),
                mod.TESTI["it"]["agg_stato_disponibile"].format(
                    v="3.3.0", locale=mod.VERSIONE))
            self.assertIsNotNone(app._win_dettaglio_agg)
            dettaglio = app._txt_dettaglio_agg.get("1.0", "end-1c")
            self.assertIn("3.3.0", dettaglio)
            self.assertIn("3.2.0", dettaglio)
            self.assertIn("2026-12-19", dettaglio)
            self.assertIn("Nota di prova", dettaglio)
            self.assertIn(formatta_dimensione(1234567), dettaglio)
            self.assertIn("1234567", dettaglio)
            self.assertEqual(app._txt_sha_agg.get("1.0", "end-1c"),
                             "b" * 64)
            self.assertIn(info.pacchetto, app._lbl_rete_agg.cget("text"))
            self.assertIn(info.pacchetto_riserva,
                          app._lbl_rete_agg.cget("text"))
            # i testi sono read-only (selezionabili/copiabili, non editabili)
            self.assertEqual(str(app._txt_dettaglio_agg.cget("state")),
                             "disabled")
            self.assertEqual(str(app._txt_sha_agg.cget("state")),
                             "disabled")
            # Annulla (default) non chiama il download e chiude il dialogo
            with unittest.mock.patch.object(
                    app, "_avvia_download_aggiornamento") as avvia:
                app._btn_annulla_agg._clicca(None)
                self.assertEqual(avvia.call_count, 0)
            self.assertIsNone(app._win_dettaglio_agg)
            # Scarica chiama _avvia_download_aggiornamento(info)
            with unittest.mock.patch.object(
                    mod, "controlla_aggiornamenti",
                    return_value=EsitoControllo(
                        STATO_DISPONIBILE, mod.VERSIONE, info,
                        "http://127.0.0.1:1/version.json")), \
                    unittest.mock.patch.object(
                        mod.threading, "Thread", ThreadSincrono):
                finestra._btn_controlla._clicca(None)
            with unittest.mock.patch.object(
                    app, "_avvia_download_aggiornamento") as avvia:
                app._btn_scarica_agg._clicca(None)
            avvia.assert_called_once_with(info)
            self.assertIsNone(app._win_dettaglio_agg)
        finally:
            app.destroy()

    def test_controllo_errori_e_click_singolo(self):
        mod = _modulo_gui()
        app = _crea_app()
        try:
            finestra = self._apri_finestra(app)
            # durante il controllo il pulsante e' disabilitato e i click
            # successivi sono ignorati (un solo worker avviato)
            ThreadConta.avvii = 0
            with unittest.mock.patch.object(
                    mod.threading, "Thread", ThreadConta):
                finestra._btn_controlla._clicca(None)
                finestra._btn_controlla._clicca(None)
            self.assertEqual(ThreadConta.avvii, 1)
            self.assertTrue(app._agg_in_corso)
            self.assertEqual(finestra._btn_controlla._stato, "disabled")
            self.assertEqual(finestra._lbl_stato.cget("text"),
                             mod.TESTI["it"]["agg_controllo_in_corso"])
            app._esito_controllo_aggiornamenti(
                EsitoControllo(STATO_AGGIORNATO, mod.VERSIONE))
            self.assertFalse(app._agg_in_corso)
            self.assertEqual(finestra._btn_controlla._stato, "normal")
            # errori: label + warning, nessun dialogo dettagli
            for stato, chiave in (
                    (STATO_ERRORE_RETE, "agg_stato_errore_rete"),
                    (STATO_FILE_NON_VALIDO, "agg_stato_file_non_valido")):
                with unittest.mock.patch.object(
                        mod, "controlla_aggiornamenti",
                        return_value=EsitoControllo(
                            stato, mod.VERSIONE, messaggio="dettaglio-x")), \
                        unittest.mock.patch.object(
                            mod.threading, "Thread", ThreadSincrono), \
                        unittest.mock.patch.object(
                            mod.messagebox, "showwarning") as warn:
                    finestra._btn_controlla._clicca(None)
                self.assertEqual(warn.call_count, 1)
                self.assertIn("dettaglio-x",
                              finestra._lbl_stato.cget("text"))
                self.assertEqual(finestra._lbl_stato.cget("text"),
                                 mod.TESTI["it"][chiave].format(
                                     dettaglio="dettaglio-x"))
                self.assertIsNone(app._win_dettaglio_agg)
        finally:
            app.destroy()

    def test_errore_controllo_testo_esatto_it_en(self):
        """D1 (collaudo 3.2.0): un solo prefisso nel messaggio d'errore del
        controllo; testo esatto in IT e EN per errore di rete e file non
        valido, dal modulo core vero al widget."""
        mod = _modulo_gui()
        with server_prova() as server:
            porta = server.server_address[1]
            primario = "http://127.0.0.1:%d/version.json" % porta
            riserva = "http://127.0.0.1:%d/riserva/version.json" % porta

            def finto_controllo(versione_locale, *args, **kwargs):
                return aggiornamenti.controlla_aggiornamenti(
                    versione_locale, primario, riserva, timeout=(1, 2))

            attese = {
                "it": (
                    "Controllo non riuscito: server non raggiungibili. ",
                    "File di versione non valido. "),
                "en": (
                    "Check failed: servers unreachable. ",
                    "Invalid version file. "),
            }
            for lingua in ("it", "en"):
                prefisso_rete, prefisso_file = attese[lingua]
                app = _crea_app(lingua)
                try:
                    finestra = self._apri_finestra(app)
                    # entrambe le sorgenti 404 -> errore di rete
                    server.routes.clear()
                    server.routes["/version.json"] = {
                        "status": 404, "body": b""}
                    server.routes["/riserva/version.json"] = {
                        "status": 404, "body": b""}
                    dettaglio_rete = "%s — HTTP 404; %s — HTTP 404" % (
                        primario, riserva)
                    atteso_rete = prefisso_rete + dettaglio_rete
                    with unittest.mock.patch.object(
                            mod, "controlla_aggiornamenti",
                            side_effect=finto_controllo), \
                            unittest.mock.patch.object(
                                mod.threading, "Thread", ThreadSincrono), \
                            unittest.mock.patch.object(
                                mod.messagebox, "showwarning") as warn:
                        finestra._btn_controlla._clicca(None)
                    self.assertEqual(finestra._lbl_stato.cget("text"),
                                     atteso_rete, lingua)
                    self.assertEqual(warn.call_count, 1, lingua)
                    self.assertEqual(warn.call_args[0][1], atteso_rete,
                                     lingua)
                    self.assertEqual(
                        atteso_rete.count(prefisso_rete.strip()), 1, lingua)
                    # entrambe le sorgenti con contenuto non valido
                    server.routes.clear()
                    corpo = _json_versione(
                        porta, "3.3.0",
                        pacchetto="http://evil.example/x.zip")
                    server.routes["/version.json"] = {"body": corpo}
                    server.routes["/riserva/version.json"] = {"body": corpo}
                    motivo = "campo 'pacchetto' non consentito (URL)"
                    dettaglio_file = "%s — %s; %s — %s" % (
                        primario, motivo, riserva, motivo)
                    atteso_file = prefisso_file + dettaglio_file
                    with unittest.mock.patch.object(
                            mod, "controlla_aggiornamenti",
                            side_effect=finto_controllo), \
                            unittest.mock.patch.object(
                                mod.threading, "Thread", ThreadSincrono), \
                            unittest.mock.patch.object(
                                mod.messagebox, "showwarning") as warn:
                        finestra._btn_controlla._clicca(None)
                    self.assertEqual(finestra._lbl_stato.cget("text"),
                                     atteso_file, lingua)
                    self.assertEqual(warn.call_count, 1, lingua)
                    self.assertEqual(warn.call_args[0][1], atteso_file,
                                     lingua)
                    self.assertEqual(
                        atteso_file.count(prefisso_file.strip()), 1, lingua)
                finally:
                    app.destroy()

    def test_dimensione_decimale_lingua_dettaglio_e_progresso(self):
        """D2 (collaudo 3.2.0): dimensione col separatore decimale della
        lingua nel dettaglio e nella barra di progresso."""
        mod = _modulo_gui()
        info = _info_gui()
        attesi = {
            "it": ("1,2 MB", "256,0 KB / 1,1 MB"),
            "en": ("1.2 MB", "256.0 KB / 1.1 MB"),
            "fr": ("1,2 MB", "256,0 KB / 1,1 MB"),
        }
        for lingua, (dimensione, progresso) in attesi.items():
            app = _crea_app(lingua)
            try:
                app._apri_dettaglio_aggiornamento(info)
                atteso_dettaglio = mod.TESTI[lingua]["agg_dettaglio"].format(
                    nuova=info.versione, locale=mod.VERSIONE,
                    data=info.data, dimensione=dimensione,
                    byte=info.dimensione, note=info.note)
                self.assertEqual(
                    app._txt_dettaglio_agg.get("1.0", "end-1c"),
                    atteso_dettaglio, lingua)
                app._agg_pulisci_finestra("_win_dettaglio_agg")
                with unittest.mock.patch.object(
                        mod.threading, "Thread", ThreadNonParte):
                    app._avvia_download_aggiornamento(info)
                app._agg_progresso(262144, 1205168)
                self.assertEqual(app._lbl_progresso_agg.cget("text"),
                                 progresso, lingua)
            finally:
                app.destroy()

    def test_download_progresso_annullamento_errore(self):
        mod = _modulo_gui()
        app = _crea_app()
        try:
            finestra = self._apri_finestra(app)
            info = _info_gui()
            with unittest.mock.patch.object(
                    mod.threading, "Thread", ThreadNonParte):
                app._avvia_download_aggiornamento(info)
            self.assertIsNotNone(app._win_progresso_agg)
            self.assertTrue(app._agg_in_corso)
            self.assertIsNotNone(app._agg_cancel)
            self.assertEqual(finestra._btn_controlla._stato, "disabled")
            self.assertEqual(app._lbl_progresso_agg.cget("text"),
                             mod.TESTI["it"]["agg_progresso_attesa"])
            # sorgente di riserva
            app._agg_sorgente(1, info.pacchetto_riserva)
            self.assertEqual(app._lbl_progresso_agg.cget("text"),
                             mod.TESTI["it"]["agg_progresso_riserva"])
            # progresso: barra e label byte/totale
            app._agg_progresso(1000, 1234567)
            self.assertIn("/", app._lbl_progresso_agg.cget("text"))
            self.assertIn(formatta_dimensione(1000),
                          app._lbl_progresso_agg.cget("text"))
            self.assertEqual(
                int(float(app._barra_progresso_agg.cget("value"))), 1000)
            # estrazione
            app._agg_estrazione()
            self.assertEqual(app._lbl_progresso_agg.cget("text"),
                             mod.TESTI["it"]["agg_progresso_estrazione"])
            # Annulla download: imposta l'evento e mostra annullamento
            app._btn_annulla_download_agg._clicca(None)
            self.assertTrue(app._agg_cancel.is_set())
            self.assertEqual(app._lbl_progresso_agg.cget("text"),
                             mod.TESTI["it"]["agg_annullamento"])
            app._agg_annullato()
            self.assertIsNone(app._win_progresso_agg)
            self.assertFalse(app._agg_in_corso)
            self.assertEqual(finestra._btn_controlla._stato, "normal")
            self.assertEqual(finestra._lbl_stato.cget("text"),
                             mod.TESTI["it"]["agg_annullato"])
            # errore localizzato
            with unittest.mock.patch.object(
                    mod.threading, "Thread", ThreadNonParte):
                app._avvia_download_aggiornamento(info)
            with unittest.mock.patch.object(
                    mod.messagebox, "showerror") as errore:
                app._agg_errore(ErroreHash(
                    "sha errata", dettaglio="diverso"))
                self.assertEqual(errore.call_count, 1)
            self.assertIsNone(app._win_progresso_agg)
            self.assertFalse(app._agg_in_corso)
            self.assertIn("SHA-256", finestra._lbl_stato.cget("text"))
            # traduzione dell'errore: chiave agg_err_* nella lingua attiva
            app.lingua = "en"
            app._applica_lingua()
            self.assertIn("SHA-256", app._testo_errore_agg(
                ErroreHash("x", dettaglio="y")))
            errore_campo = ErroreVersioneNonValida(
                "msg", dettaglio="data: data",
                codice="agg_err_versione_campo", campo="data", motivo="data")
            testo_campo = app._testo_errore_agg(errore_campo)
            self.assertIn("Invalid version file", testo_campo)
            self.assertIn("invalid date", testo_campo)
        finally:
            app.destroy()

    def test_worker_download_completo_fin_dialogo_pronto(self):
        """Worker (chiamato sul main thread) -> eventi via _ui -> pronto."""
        mod = _modulo_gui()
        app = _crea_app()
        try:
            self._apri_finestra(app)
            info = _info_gui()
            staging_atteso = Path(percorsi.cartella_dati()) / "Aggiornamenti" / "3.3.0"
            zip_atteso = Path(percorsi.cartella_dati()) / "Aggiornamenti" / nome_archivio("3.3.0")

            def finto_scarica(info_arg, cartella, progress=None, cancel=None,
                              timeout=None, on_sorgente=None, **extra):
                if on_sorgente:
                    on_sorgente(0, info_arg.pacchetto)
                if progress:
                    progress(500, 1000)
                return EsitoDownload(zip_atteso, info_arg.pacchetto, False)

            with unittest.mock.patch.object(
                    mod.threading, "Thread", ThreadNonParte):
                app._avvia_download_aggiornamento(info)
            with unittest.mock.patch.object(
                    mod, "scarica_aggiornamento",
                    side_effect=finto_scarica), \
                    unittest.mock.patch.object(
                        mod, "estrai_pacchetto",
                        return_value=staging_atteso) as estrai, \
                    unittest.mock.patch.object(
                        mod, "in_eseguibile", return_value=True):
                app._worker_download_aggiornamento(info, app._agg_cancel)
            estrai.assert_called_once_with(
                zip_atteso, staging_atteso,
                piattaforma=mod.piattaforma_pacchetto())
            self.assertIsNone(app._win_progresso_agg)
            self.assertFalse(app._agg_in_corso)
            self.assertIsNotNone(app._win_pronto_agg)
            self.assertEqual(app._agg_staging, staging_atteso)
        finally:
            app.destroy()

    def test_pronto_portable_riavvia_e_conferme(self):
        mod = _modulo_gui()
        app = _crea_app()
        try:
            self._apri_finestra(app)
            info = _info_gui()
            staging = _staging_completo(
                Path(percorsi.cartella_dati()) / "Aggiornamenti" / "3.3.0")
            zip_path = (Path(percorsi.cartella_dati()) / "Aggiornamenti"
                        / nome_archivio("3.3.0"))
            esito_download = EsitoDownload(zip_path, info.pacchetto, False)
            with unittest.mock.patch.object(
                    mod, "in_eseguibile", return_value=True):
                app._apri_pronto_aggiornamento(info, esito_download, staging)
            self.assertIsNotNone(app._win_pronto_agg)
            self.assertEqual(app._btn_riavvia_agg._testo,
                             mod.TESTI["it"]["agg_pronto_riavvia"])
            self.assertEqual(app._btn_annulla_pronto_agg._testo,
                             mod.TESTI["it"]["agg_annulla"])
            testo = app._txt_pronto_agg.get("1.0", "end-1c")
            self.assertIn("3.3.0", testo)
            if os.name == "nt":
                self.assertIn("Aggiornamenti\\3.3.0\\", testo)
            else:
                self.assertIn("Aggiornamenti/3.3.0/", testo)
            self.assertIn("backup_3.2.0_", testo)
            self.assertEqual(app._lbl_fonte_pronto_agg.cget("text"),
                             info.pacchetto)
            # Annulla: chiude il dialogo, nulla viene applicato
            app._btn_annulla_pronto_agg._clicca(None)
            self.assertIsNone(app._win_pronto_agg)
            self.assertEqual(app._finestra_agg._lbl_stato.cget("text"),
                             mod.TESTI["it"]["agg_pronto_non_applicato"])
            # riapre
            with unittest.mock.patch.object(
                    mod, "in_eseguibile", return_value=True):
                app._apri_pronto_aggiornamento(info, esito_download, staging)
            # motore attivo + conferma negativa: resta al dialogo
            with unittest.mock.patch.object(
                    mod._motore.runner_llama, "attivo",
                    return_value=True), \
                    unittest.mock.patch.object(
                        mod.messagebox, "askyesno",
                        return_value=False) as chiedi, \
                    unittest.mock.patch.object(
                        mod, "prepara_script_aggiornamento") as prep, \
                    unittest.mock.patch.object(
                        mod, "avvia_script_aggiornamento") as avvia:
                app._btn_riavvia_agg._clicca(None)
                self.assertEqual(chiedi.call_count, 1)
                testo_conferma = chiedi.call_args[0][1]
                self.assertEqual(testo_conferma,
                                 mod.TESTI["it"]["agg_conferma_ferma"])
                self.assertEqual(prep.call_count, 0)
                self.assertEqual(avvia.call_count, 0)
            self.assertIsNotNone(app._win_pronto_agg)
            # elaborazione attiva + conferma positiva: ferma, prepara, avvia
            app._busy = True
            with unittest.mock.patch.object(
                    app.canale, "annulla_tutto") as annulla, \
                    unittest.mock.patch.object(
                        mod._motore, "ferma_tutti") as ferma, \
                    unittest.mock.patch.object(
                        mod._motore.runner_llama, "attivo",
                        return_value=False), \
                    unittest.mock.patch.object(
                        mod.messagebox, "askyesno",
                        return_value=True) as chiedi, \
                    unittest.mock.patch.object(
                        mod, "prepara_script_aggiornamento") as prep, \
                    unittest.mock.patch.object(
                        mod, "avvia_script_aggiornamento") as avvia, \
                    unittest.mock.patch.object(app, "after") as after:
                app._btn_riavvia_agg._clicca(None)
                self.assertEqual(chiedi.call_count, 1)
                self.assertEqual(annulla.call_count, 1)
                self.assertEqual(ferma.call_count, 1)
                self.assertEqual(prep.call_count, 1)
                self.assertEqual(avvia.call_count, 1)
                self.assertTrue(after.called)
                self.assertEqual(after.call_args[0], (150, app._chiusura))
            self.assertFalse(app._busy)
            self.assertIsNone(app._win_pronto_agg)
            self.assertEqual(app._finestra_agg._lbl_stato.cget("text"),
                             mod.TESTI["it"]["agg_chiusura"])
            args, _kwargs = avvia.call_args
            ambiente = args[1]
            chiavi = ["TL_STAGING", "TL_TARGET", "TL_BACKUP", "TL_EXE",
                      "TL_LOG", "TL_ESITO", "TL_VERSIONE", "TL_VECCHIA"]
            if os.name == "nt":
                chiavi.append("TL_ZIP")
            else:
                chiavi.extend(["TL_TAR", "TL_PID", "TL_PID_GENITORE"])
            for chiave in chiavi:
                self.assertIn(chiave, ambiente)
            self.assertEqual(ambiente["TL_STAGING"], str(staging))
            self.assertEqual(ambiente["TL_VERSIONE"], "3.3.0")
            self.assertEqual(ambiente["TL_VECCHIA"], mod.VERSIONE)
            self.assertTrue(ambiente["TL_BACKUP"].startswith(
                str(Path(percorsi.cartella_dati()) / "Aggiornamenti"
                    / "backup_3.2.0_")))
            self.assertTrue(ambiente["TL_EXE"].endswith(
                "TRILogos.exe" if os.name == "nt" else "avvia_trilogos.sh"))
            if os.name == "nt":
                self.assertEqual(ambiente["TL_ZIP"], str(zip_path))
            else:
                self.assertEqual(ambiente["TL_TAR"], str(zip_path))
                self.assertEqual(ambiente["TL_PID"], str(os.getpid()))
                self.assertEqual(ambiente["TL_PID_GENITORE"],
                                 str(os.getppid()))
            # il target e' la cartella programma (radice da sorgente nei test)
            self.assertEqual(ambiente["TL_TARGET"], str(BASE_DIR))
        finally:
            app.destroy()

    def test_pronto_staging_incompleta_ed_errore_avvio(self):
        mod = _modulo_gui()
        app = _crea_app()
        try:
            info = _info_gui()
            staging = _staging_completo(
                Path(percorsi.cartella_dati()) / "Aggiornamenti" / "3.3.0")
            (staging / "LICENSE").unlink()
            zip_path = (Path(percorsi.cartella_dati()) / "Aggiornamenti"
                        / nome_archivio("3.3.0"))
            esito_download = EsitoDownload(zip_path, info.pacchetto, False)
            with unittest.mock.patch.object(
                    mod.messagebox, "showerror") as errore, \
                    unittest.mock.patch.object(
                        mod, "prepara_script_aggiornamento") as prep:
                app._applica_aggiornamento(info, esito_download, staging)
                self.assertEqual(errore.call_count, 1)
                self.assertIn("LICENSE", errore.call_args[0][1])
                self.assertEqual(prep.call_count, 0)
            # staging completo, ma avvio script fallisce: script eliminato,
            # errore mostrato, nessuna chiusura pianificata
            for nome in aggiornamenti.file_attesi_piattaforma():
                (staging / nome).write_bytes(b"nuovo")
            with unittest.mock.patch.object(
                    mod.messagebox, "showerror") as errore, \
                    unittest.mock.patch.object(
                        mod, "avvia_script_aggiornamento",
                        side_effect=ErroreAggiornamento(
                            "avvio negato", dettaglio="negato",
                            codice="agg_err_avvio_script")), \
                    unittest.mock.patch.object(app, "after") as after:
                app._applica_aggiornamento(info, esito_download, staging)
                self.assertEqual(errore.call_count, 1)
                self.assertFalse(after.called)
            script = (Path(percorsi.cartella_dati()) / "Aggiornamenti"
                      / aggiornamenti.nome_script(
                          aggiornamenti.piattaforma_pacchetto()))
            self.assertFalse(script.exists())
        finally:
            app.destroy()

    def test_pronto_sorgente_manuale(self):
        mod = _modulo_gui()
        app = _crea_app()
        try:
            info = _info_gui()
            staging = _staging_completo(
                Path(percorsi.cartella_dati()) / "Aggiornamenti" / "3.3.0")
            esito_download = EsitoDownload(
                Path(percorsi.cartella_dati()) / "Aggiornamenti"
                / nome_archivio("3.3.0"), info.pacchetto, False)
            with unittest.mock.patch.object(
                    mod, "in_eseguibile", return_value=False):
                app._apri_pronto_aggiornamento(info, esito_download, staging)
            self.assertIsNotNone(app._win_pronto_agg)
            testo = app._txt_pronto_agg.get("1.0", "end-1c")
            self.assertIn(str(staging), testo)
            self.assertFalse(hasattr(app, "_btn_riavvia_agg"))
            self.assertEqual(app._btn_apri_cartella_agg._testo,
                             mod.TESTI["it"]["agg_pronto_apri_cartella"])
            self.assertEqual(app._btn_chiudi_pronto_agg._testo,
                             mod.TESTI["it"]["agg_chiudi"])
            if os.name == "nt":
                with unittest.mock.patch(
                        "os.startfile", create=True) as startfile:
                    app._btn_apri_cartella_agg._clicca(None)
                    startfile.assert_called_once_with(str(staging))
            else:
                with unittest.mock.patch.object(
                        mod, "_apri_nel_file_manager") as apri:
                    app._btn_apri_cartella_agg._clicca(None)
                    apri.assert_called_once_with(staging)
            app._btn_chiudi_pronto_agg._clicca(None)
            self.assertIsNone(app._win_pronto_agg)
        finally:
            app.destroy()

    def test_avvio_consuma_esito_e_pulisce(self):
        mod = _modulo_gui()
        cartella = Path(percorsi.cartella_dati()) / "Aggiornamenti"
        esito_path = cartella / "esito_aggiornamento.json"
        app = _crea_app()
        try:
            # ok
            cartella.mkdir(parents=True, exist_ok=True)
            esito_path.write_text(json.dumps({
                "esito": "ok", "versione": "3.2.0", "da": "3.1.0",
                "errore": ""}), encoding="utf-8")
            # residui da pulire
            (cartella / "applica_aggiornamento.cmd").write_text(
                "x", encoding="utf-8")
            (cartella / "vecchio.tmp").mkdir()
            (cartella / "backup_3.1.0_20260101_000000").mkdir()
            (cartella / "backup_3.1.0_20260202_000000").mkdir()
            with unittest.mock.patch.object(
                    mod.messagebox, "showinfo") as info_box:
                app._controlla_esito_aggiornamento()
            self.assertEqual(info_box.call_count, 1)
            self.assertFalse(esito_path.exists())
            self.assertIn("3.2.0", app._stato_testo)
            self.assertIn("3.2.0", info_box.call_args[0][1])
            self.assertFalse((cartella / "applica_aggiornamento.cmd").exists())
            self.assertFalse((cartella / "vecchio.tmp").exists())
            self.assertFalse(
                (cartella / "backup_3.1.0_20260101_000000").exists())
            self.assertTrue(
                (cartella / "backup_3.1.0_20260202_000000").exists())
            # consumato una sola volta: secondo avvio nessun messaggio
            with unittest.mock.patch.object(
                    mod.messagebox, "showinfo") as info_box:
                app._controlla_esito_aggiornamento()
                self.assertEqual(info_box.call_count, 0)
            # rollback: warning con versione ripristinata e codice tradotto
            esito_path.write_text(json.dumps({
                "esito": "rollback", "versione": "3.3.0", "da": "3.1.0",
                "errore": "backup_fallito"}), encoding="utf-8")
            with unittest.mock.patch.object(
                    mod.messagebox, "showwarning") as warn:
                app._controlla_esito_aggiornamento()
            self.assertEqual(warn.call_count, 1)
            messaggio = warn.call_args[0][1]
            self.assertIn("3.1.0", messaggio)
            self.assertIn(
                mod.TESTI["it"]["agg_esito_codice_backup_fallito"], messaggio)
            self.assertFalse(esito_path.exists())
            # errore: showerror con codice tradotto e indicazione backup
            esito_path.write_text(json.dumps({
                "esito": "errore", "versione": "3.3.0", "da": "3.1.0",
                "errore": "rollback_fallito"}), encoding="utf-8")
            with unittest.mock.patch.object(
                    mod.messagebox, "showerror") as errore_box:
                app._controlla_esito_aggiornamento()
            self.assertEqual(errore_box.call_count, 1)
            messaggio = errore_box.call_args[0][1]
            self.assertIn(
                mod.TESTI["it"]["agg_esito_codice_rollback_fallito"],
                messaggio)
            self.assertIn("Aggiornamenti\\" if os.name == "nt"
                          else "Aggiornamenti/", messaggio)
            self.assertFalse(esito_path.exists())
            # esito malformato: consumato senza messaggi
            esito_path.write_text("rotto", encoding="utf-8")
            with unittest.mock.patch.object(
                    mod.messagebox, "showinfo") as info_box, \
                    unittest.mock.patch.object(
                        mod.messagebox, "showwarning") as warn, \
                    unittest.mock.patch.object(
                        mod.messagebox, "showerror") as errore_box:
                app._controlla_esito_aggiornamento()
                self.assertEqual(info_box.call_count, 0)
                self.assertEqual(warn.call_count, 0)
                self.assertEqual(errore_box.call_count, 0)
            self.assertFalse(esito_path.exists())
            # cartella senza esito ma con soli residui: rimossa se vuota
            pulisci_residui(cartella, mod.VERSIONE)
        finally:
            app.destroy()
        # pulisci la cartella Aggiornamenti del test (backup residuo)
        shutil.rmtree(cartella, ignore_errors=True)

    def test_chiusura_durante_download_annulla_e_chiude(self):
        import tkinter as tk
        app = _crea_app()
        cancel = threading.Event()
        app._agg_cancel = cancel
        app._win_progresso_agg = tk.Toplevel(app)
        app._win_dettaglio_agg = tk.Toplevel(app)
        app._win_pronto_agg = tk.Toplevel(app)
        app._finestra_agg = tk.Toplevel(app)
        finestre = (app._win_progresso_agg, app._win_dettaglio_agg,
                    app._win_pronto_agg, app._finestra_agg)
        app.destroy()
        self.assertTrue(cancel.is_set())
        self.assertIsNone(app._win_progresso_agg)
        self.assertIsNone(app._win_dettaglio_agg)
        self.assertIsNone(app._win_pronto_agg)
        self.assertIsNone(app._finestra_agg)
        for finestra in finestre:
            try:
                viva = bool(finestra.winfo_exists())
            except tk.TclError:
                viva = False
            self.assertFalse(viva)

    def test_lingua_finestra_aggiornamenti_aggiornata(self):
        mod = _modulo_gui()
        app = _crea_app()
        try:
            finestra = self._apri_finestra(app)
            app.lingua = "en"
            app._applica_lingua()
            self.assertEqual(finestra._btn_controlla._testo,
                             mod.TESTI["en"]["agg_controlla"])
            self.assertEqual(finestra.title(), mod.TESTI["en"]["agg_titolo"])
            self.assertEqual(finestra._lbl_privacy.cget("text"),
                             mod.TESTI["en"]["agg_privacy"])
        finally:
            app.destroy()


# ---- D3 (collaudo 3.2.0): barra tok/s dopo il cross-check manuale ----

class TestGUIBarraTok(unittest.TestCase):
    def test_segnaposto_non_salvato_in_tok_ultimo(self):
        """Il segnaposto '⚡ …' mostrato durante il lavoro non sostituisce
        l'ultimo tok/s numerico: a riposo resta il numero con Σ aggiornato."""
        mod = _modulo_gui()
        app = _crea_app()
        try:
            app.canale.token_totali = {"in": 1000, "out": 2515}  # Σ 3.515
            app._tok_ultimo = "⚡ 18,4 tok/s"
            # cross-check manuale in corso: lavoro attivo, metro azzerato
            app._busy = True
            app._tok_reset()
            app._tok_inizio_passo()
            self.assertEqual(app._componi_tok(), "⚡ … · Σ 3.515")
            self.assertEqual(app._tok_ultimo, "⚡ 18,4 tok/s")
            # a riposo: l'ultimo tok/s numerico, non il segnaposto, con Σ
            app._busy = False
            app._tok_reset()
            self.assertEqual(app._componi_tok(),
                             "⚡ 18,4 tok/s · Σ 3.515")
            self.assertEqual(app._tok_ultimo, "⚡ 18,4 tok/s")
            # un nuovo valore numerico (media reale) aggiorna l'ultimo noto
            app._busy = True
            app._tok_reset()
            app._metro.finalizza(458, 20.0)          # 22,9 tok/s reali
            app._tok_fine_passo = True
            self.assertEqual(app._componi_tok(),
                             "⚡ 22,9 tok/s · Σ 3.515")
            app._busy = False
            app._tok_reset()
            self.assertEqual(app._componi_tok(),
                             "⚡ 22,9 tok/s · Σ 3.515")
            self.assertEqual(app._tok_ultimo, "⚡ 22,9 tok/s")
        finally:
            app.destroy()


# ---- sonda layout Opzioni nelle 7 lingue (PA-21) ----

class TestOpzioniSetteLingue(unittest.TestCase):
    LINGUE = ("it", "en", "fr", "es", "de", "pt", "zh")

    def test_layout_opzioni_7_lingue_tutti_dentro_e_chiudi(self):
        import tkinter as tk
        from rounded import PulsanteRotondo
        mod = _modulo_gui()
        for lingua in self.LINGUE:
            app = _crea_app()
            try:
                app.lingua = lingua
                app._applica_lingua()
                app._opzioni()
                app.update()
                finestre = [w for w in app.winfo_children()
                            if isinstance(w, tk.Toplevel)
                            and "Opzioni" in w.title()]
                self.assertEqual(len(finestre), 1, lingua)
                fin = finestre[0]
                larghezza, altezza = fin.winfo_width(), fin.winfo_height()
                bottoni = _discendenti_tipo(fin, PulsanteRotondo)
                self.assertGreaterEqual(len(bottoni), 11, lingua)
                testi = [b._testo for b in bottoni]
                self.assertIn(mod.TESTI[lingua]["agg_pulsante"], testi, lingua)
                self.assertIn("✖ Chiudi", testi, lingua)
                for bottone in bottoni:
                    ax = bottone.winfo_rootx() - fin.winfo_rootx()
                    ay = bottone.winfo_rooty() - fin.winfo_rooty()
                    bw, bh = bottone.winfo_width(), bottone.winfo_height()
                    contesto = (lingua, bottone._testo, ax, ay, bw, bh)
                    self.assertTrue(bottone.winfo_ismapped(), contesto)
                    self.assertGreater(bw, 10, contesto)
                    self.assertGreater(bh, 10, contesto)
                    self.assertGreaterEqual(ax, 0, contesto)
                    self.assertGreaterEqual(ay, 0, contesto)
                    self.assertLessEqual(ax + bw, larghezza, contesto)
                    self.assertLessEqual(ay + bh, altezza, contesto)
                chiudi = [b for b in bottoni if b._testo == "✖ Chiudi"][0]
                self.assertEqual(chiudi._stato, "normal", lingua)
                chiudi._clicca(None)
                app.update()
                try:
                    viva = bool(fin.winfo_exists())
                except tk.TclError:
                    viva = False
                self.assertFalse(viva, lingua)
            finally:
                app.destroy()


if __name__ == "__main__":
    unittest.main(verbosity=2)
