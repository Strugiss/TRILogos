# TRILogos 3.2.0 - test del port Linux (PL-16, §6.2)
"""Suite dedicata al port Linux x86_64: gira su Windows e Linux con mock
(percorsi XDG, runner llama POSIX, profiler/pulizia /proc, clienti Linux,
sezione linux-x86_64 di version.json, controllo/download, estrazione tar.gz
sicura, script /bin/sh, gate verifica_release_linux, helper GUI, font,
packaging linux, i18n). Solo i test di esecuzione reale dello script .sh
in sandbox sono saltati su Windows (POSIX sh); su Linux girano tutti.

Uso: python Test/test_linux.py  (in Linux sotto xvfb-run per i test GUI)
"""
import hashlib
import io
import json
import os
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import unittest.mock
import warnings
import zipfile
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

warnings.filterwarnings("ignore", category=ResourceWarning)

BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from core import aggiornamenti  # noqa: E402
from core.aggiornamenti import (  # noqa: E402
    ESEGUIBILI_LINUX, FILE_ATTESI, FILE_ATTESI_LINUX, PIATTAFORMA_LINUX,
    PIATTAFORMA_WINDOWS, STATO_AGGIORNATO, STATO_DISPONIBILE,
    STATO_PACCHETTO_ASSENTE, STATO_FILE_NON_VALIDO,
    AggiornamentoAnnullato, ErroreDownload, ErroreDimensione, ErroreHash,
    ErrorePacchetto, ErroreVersioneNonValida, EsitoControllo, InfoPiattaforma,
    InfoVersione,
)

_ORIG_GET = None
_TMP_AMBIENTE = None
_ENV_SALVATE = {}
_LINGUE = ("it", "en", "fr", "es", "de", "pt", "zh")


def _get_guard(url, *args, **kwargs):
    host = urlsplit(url).hostname
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise AssertionError("rete reale vietata nei test: %s" % url)
    return _ORIG_GET(url, *args, **kwargs)


def _config_collaudo():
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
    global _ORIG_GET, _TMP_AMBIENTE
    _ORIG_GET = aggiornamenti.requests.get
    aggiornamenti.requests.get = _get_guard
    _TMP_AMBIENTE = tempfile.TemporaryDirectory(prefix="trilogos_test_linux_")
    radice = Path(_TMP_AMBIENTE.name)
    home = radice / "home"
    home.mkdir()
    (home / "config.json").write_text(
        json.dumps(_config_collaudo()), encoding="utf-8")
    (home / "stato.json").write_text(json.dumps(
        {"byok_splash": True, "primo_flusso_ok": True}), encoding="utf-8")
    for sottocartella in ("appdata/TRILogos/modelli",
                          "local/TRILogos/modelli",
                          "xdg/TRILogos/modelli"):
        (radice / sottocartella).mkdir(parents=True)
    valori = {
        "TRILOGOS_HOME": str(home),
        "APPDATA": str(radice / "appdata"),
        "LOCALAPPDATA": str(radice / "local"),
        "XDG_DATA_HOME": str(radice / "xdg"),
        "TRILOGOS_LLAMA_DIR": None,
        "LD_LIBRARY_PATH": None,
    }
    for chiave, valore in valori.items():
        _ENV_SALVATE[chiave] = os.environ.get(chiave)
        if valore is None:
            os.environ.pop(chiave, None)
        else:
            os.environ[chiave] = valore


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


def _radice_tmp():
    return Path(_TMP_AMBIENTE.name)


def _gui():
    import gui
    return gui


def _labgui():
    import labgui
    return labgui


# ---- server HTTP locale (solo loopback) ----

class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        percorso = urlsplit(self.path).path
        corpo = self.server.routes.get(percorso)
        if corpo is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if isinstance(corpo, str):
            corpo = corpo.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Length", str(len(corpo)))
        self.end_headers()
        self.wfile.write(corpo)


class _ServerLocale(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


@contextmanager
def server_prova():
    server = _ServerLocale(("127.0.0.1", 0), _Handler)
    server.routes = {}
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


# ---- dati di prova ----

def _dati_versione(porta=1, versione="3.3.0", linux=None, **sovr):
    dati = {
        "versione": versione,
        "data": "2026-12-19",
        "pacchetto": ("http://127.0.0.1:%d/TRILogos_%s_portable_win64.zip"
                      % (porta, versione)),
        "pacchetto_riserva": (
            "http://127.0.0.1:%d/riserva/TRILogos_%s_portable_win64.zip"
            % (porta, versione)),
        "sha256": "a" * 64,
        "dimensione": 1000,
        "note": "Note di prova",
    }
    if linux is not None:
        dati["linux-x86_64"] = linux
    dati.update(sovr)
    return dati


def _linux_valido(porta=1, versione="3.3.0", **sovr):
    dati = {
        "pacchetto": ("http://127.0.0.1:%d/f/TRILogos_%s_linux_x86_64.tar.gz"
                      % (porta, versione)),
        "pacchetto_riserva": (
            "http://127.0.0.1:%d/r/TRILogos_%s_linux_x86_64.tar.gz"
            % (porta, versione)),
        "sha256": "b" * 64,
        "dimensione": 2000,
    }
    dati.update(sovr)
    return dati


def _info_linux(porta, versione="3.3.0", corpo=b"", sha=None, dimensione=None,
                con_linux=True):
    corpo = corpo or b""
    linux = None
    if con_linux:
        linux = InfoPiattaforma(
            pacchetto=("http://127.0.0.1:%d/f/TRILogos_%s_linux_x86_64.tar.gz"
                       % (porta, versione)),
            pacchetto_riserva=(
                "http://127.0.0.1:%d/r/TRILogos_%s_linux_x86_64.tar.gz"
                % (porta, versione)),
            sha256=sha if sha is not None else hashlib.sha256(corpo).hexdigest(),
            dimensione=(dimensione if dimensione is not None
                        else len(corpo)),
        )
    return InfoVersione(
        versione=versione, data="2026-12-19",
        pacchetto=("http://127.0.0.1:%d/TRILogos_%s_portable_win64.zip"
                   % (porta, versione)),
        pacchetto_riserva=(
            "http://127.0.0.1:%d/riserva/TRILogos_%s_portable_win64.zip"
            % (porta, versione)),
        sha256="a" * 64, dimensione=1000, note="Note", linux=linux)


def _tar_valido(percorso, contenuti=None, modo_eseguibili=0o755):
    """Crea un tar.gz piatto con i 12 FILE_ATTESI_LINUX (permessi 755/644)."""
    contenuti = contenuti or {}
    with tarfile.open(percorso, "w:gz") as tar:
        for nome in FILE_ATTESI_LINUX:
            dati = contenuti.get(
                nome, ("nuovo " + nome).encode("utf-8"))
            info = tarfile.TarInfo(nome)
            info.size = len(dati)
            info.mode = (modo_eseguibili if nome in ESEGUIBILI_LINUX
                         else 0o644)
            info.mtime = 1766102400
            tar.addfile(info, io.BytesIO(dati))
    return percorso


def _membro(nome, dati=b"", tipo=tarfile.REGTYPE, linkname="",
            mode=0o644):
    info = tarfile.TarInfo(nome)
    info.type = tipo
    info.mode = mode
    info.mtime = 1766102400
    info.linkname = linkname
    info.size = len(dati) if tipo == tarfile.REGTYPE else 0
    return info, dati


def _tar_voci(percorso, voci):
    """voci: [(TarInfo, dati)]; crea il tar.gz con esattamente quelle voci."""
    with tarfile.open(percorso, "w:gz") as tar:
        for info, dati in voci:
            tar.addfile(info, io.BytesIO(dati) if info.size else None)
    return percorso


def _voci_standard(esclusi=(), extra=(), sostituiti=None):
    sostituiti = sostituiti or {}
    voci = []
    for nome in FILE_ATTESI_LINUX:
        if nome in sostituiti:
            voci.extend(sostituiti[nome])
            continue
        if nome in esclusi:
            continue
        dati = ("nuovo " + nome).encode("utf-8")
        voci.append(_membro(
            nome, dati, mode=(0o755 if nome in ESEGUIBILI_LINUX else 0o644)))
    voci.extend(extra)
    return voci


def _scrivi(files, voci):
    with open(files, "wb") as f:
        for info, dati in voci:
            f.write(b"x")
    return files


# ---- percorsi Linux ----

class TestPercorsiLinux(unittest.TestCase):
    def test_cartella_locale_xdg_assoluto_relativo_assente(self):
        from core import percorsi
        tmp = tempfile.mkdtemp(prefix="tl_xdg_")
        try:
            base = os.path.join(tmp, "dati_xdg")
            finta_home = os.path.join(tmp, "finta_home")
            with unittest.mock.patch.object(percorsi.os, "name", "posix"), \
                    unittest.mock.patch.object(
                        percorsi.os.path, "expanduser",
                        return_value=finta_home):
                with unittest.mock.patch.dict(
                        os.environ, {"XDG_DATA_HOME": base}):
                    self.assertEqual(
                        percorsi._cartella_locale(),
                        os.path.join(base, "TRILogos"))
                with unittest.mock.patch.dict(
                        os.environ, {"XDG_DATA_HOME": "relativo"}):
                    self.assertEqual(
                        percorsi._cartella_locale(),
                        os.path.join(finta_home, ".local", "share",
                                     "TRILogos"))
                with unittest.mock.patch.dict(
                        os.environ, {"XDG_DATA_HOME": ""}):
                    self.assertEqual(
                        percorsi._cartella_locale(),
                        os.path.join(finta_home, ".local", "share",
                                     "TRILogos"))
                env = dict(os.environ)
                env.pop("XDG_DATA_HOME", None)
                with unittest.mock.patch.dict(os.environ, env, clear=True):
                    self.assertEqual(
                        percorsi._cartella_locale(),
                        os.path.join(finta_home, ".local", "share",
                                     "TRILogos"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_cartella_dati_app_nt_e_posix(self):
        from core import percorsi
        tmp = tempfile.mkdtemp(prefix="tl_app_")
        try:
            appdata = os.path.join(tmp, "roaming")
            xdg = os.path.join(tmp, "xdg")
            finta_home = os.path.join(tmp, "home_finta")
            with unittest.mock.patch.object(percorsi.os, "name", "nt"):
                with unittest.mock.patch.dict(
                        os.environ, {"APPDATA": appdata}):
                    self.assertEqual(
                        percorsi.cartella_dati_app(),
                        os.path.join(appdata, "TRILogos"))
                env = dict(os.environ)
                env.pop("APPDATA", None)
                with unittest.mock.patch.dict(os.environ, env, clear=True), \
                        unittest.mock.patch.object(
                            percorsi.os.path, "expanduser",
                            return_value=finta_home):
                    self.assertEqual(
                        percorsi.cartella_dati_app(),
                        os.path.join(finta_home, "AppData", "Roaming",
                                     "TRILogos"))
            with unittest.mock.patch.object(percorsi.os, "name", "posix"):
                with unittest.mock.patch.dict(
                        os.environ, {"XDG_DATA_HOME": xdg}):
                    self.assertEqual(
                        percorsi.cartella_dati_app(),
                        os.path.join(xdg, "TRILogos"))
                with unittest.mock.patch.dict(
                        os.environ, {"XDG_DATA_HOME": "relativo"}), \
                        unittest.mock.patch.object(
                            percorsi.os.path, "expanduser",
                            return_value=finta_home):
                    self.assertEqual(
                        percorsi.cartella_dati_app(),
                        os.path.join(finta_home, ".local", "share",
                                     "TRILogos"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_congelato_posix_fallback_xdg_se_dati_bloccato(self):
        from core import percorsi
        tmp = tempfile.mkdtemp(prefix="tl_freeze_")
        try:
            prog = os.path.join(tmp, "TRILogos-Linux")
            os.mkdir(prog)
            exe = os.path.join(prog, "TRILogos")
            with open(exe, "wb") as f:
                f.write(b"bundle")
            with open(os.path.join(prog, "dati"), "wb") as f:
                f.write(b"blocco")
            xdg = os.path.join(tmp, "xdg")
            env = dict(os.environ)
            env.pop("TRILOGOS_HOME", None)
            env["XDG_DATA_HOME"] = xdg
            env["HOME"] = os.path.join(tmp, "home")
            with unittest.mock.patch.object(percorsi.os, "name", "posix"), \
                    unittest.mock.patch.dict(os.environ, env, clear=True), \
                    unittest.mock.patch.object(sys, "frozen", True,
                                                create=True), \
                    unittest.mock.patch.object(sys, "executable", exe):
                self.assertEqual(
                    percorsi.cartella_dati(), os.path.join(xdg, "TRILogos"))
                self.assertTrue(os.path.isdir(os.path.join(xdg, "TRILogos")))
                self.assertEqual(
                    percorsi.cartella_programma(), prog)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_costanti_moduli_da_cartella_dati_app(self):
        from core import downloader, percorsi, profiler, pulizia, runner_llama
        atteso_modelli = os.path.join(
            percorsi.cartella_dati_app(), "modelli")
        self.assertEqual(downloader.CARTELLA_MODELLI_DEFAULT, atteso_modelli)
        self.assertEqual(profiler.CARTELLA_MODELLI_DEFAULT, atteso_modelli)
        self.assertEqual(
            pulizia.LOG_PULIZIA,
            os.path.join(percorsi.cartella_dati_app(), "log",
                         "pulizia.log"))
        with unittest.mock.patch.dict(
                os.environ, {"XDG_DATA_HOME": os.path.join(
                    tempfile.gettempdir(), "tl_xdg_log_prova")}):
            log = runner_llama._cartella_log()
        self.assertTrue(log.endswith(os.path.join("TRILogos", "log")))
        self.assertTrue(os.path.isdir(log))
        try:
            os.rmdir(log)
            os.rmdir(os.path.dirname(log))
        except OSError:
            pass


# ---- runner llama POSIX ----

class TestRunnerLinux(unittest.TestCase):
    def tearDown(self):
        from core import runner_llama
        runner_llama._azzera_cache_ricerca()
        runner_llama._CACHE_SUPPORTO.clear()

    def test_candidati_posix_ordine_senza_winget(self):
        from core import runner_llama
        tmp = tempfile.mkdtemp(prefix="tl_run_")
        try:
            variabile = os.path.join(tmp, "llama")
            which = os.path.join(tmp, "bin", "llama-server")
            atteso_primo = os.path.join(variabile, "llama-server")
            with unittest.mock.patch.object(
                    runner_llama.os, "name", "posix"), \
                    unittest.mock.patch.object(
                        runner_llama.shutil, "which",
                        return_value=which), \
                    unittest.mock.patch.dict(
                        os.environ, {"TRILOGOS_LLAMA_DIR": variabile}):
                candidati = list(runner_llama._candidati())
            self.assertEqual(candidati[0], atteso_primo)
            self.assertEqual(candidati[1], which)
            self.assertEqual(
                candidati[2],
                os.path.join(runner_llama.CARTELLA_LOCALE, "llama-server"))
            self.assertEqual(len(candidati), 3)
            self.assertFalse(any("winget" in c.lower()
                                 or "release" in c.lower() for c in candidati))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_candidati_posix_senza_variabile_ne_which(self):
        from core import runner_llama
        with unittest.mock.patch.object(
                runner_llama.os, "name", "posix"), \
                unittest.mock.patch.object(
                    runner_llama.shutil, "which", return_value=None):
            env = dict(os.environ)
            env.pop("TRILOGOS_LLAMA_DIR", None)
            with unittest.mock.patch.dict(os.environ, env, clear=True):
                candidati = list(runner_llama._candidati())
        self.assertEqual(
            candidati,
            [os.path.join(runner_llama.CARTELLA_LOCALE, "llama-server")])

    def test_non_eseguibile_ignorato_xok(self):
        from core import runner_llama
        tmp = tempfile.mkdtemp(prefix="tl_xok_")
        try:
            finto = os.path.join(tmp, "llama-server")
            with open(finto, "wb") as f:
                f.write(b"x")
            runner_llama._azzera_cache_ricerca()
            with unittest.mock.patch.object(
                    runner_llama.os, "name", "posix"), \
                    unittest.mock.patch.object(
                        runner_llama, "_candidati",
                        return_value=iter([finto])), \
                    unittest.mock.patch.object(
                        runner_llama.os, "access", return_value=False) as acc:
                with self.assertRaises(runner_llama.ErroreRunner):
                    runner_llama.trova_llama_server()
                acc.assert_any_call(finto, os.X_OK)
                self.assertIsNone(runner_llama._CACHE_TROVATO["percorso"])
            runner_llama._azzera_cache_ricerca()
            with unittest.mock.patch.object(
                    runner_llama.os, "name", "posix"), \
                    unittest.mock.patch.object(
                        runner_llama, "_candidati",
                        return_value=iter([finto])), \
                    unittest.mock.patch.object(
                        runner_llama.os, "access", return_value=True):
                self.assertEqual(
                    runner_llama.trova_llama_server(), finto)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_guida_llama_server_posix_e_windows(self):
        from core import runner_llama
        with unittest.mock.patch.object(runner_llama.os, "name", "posix"):
            guida = runner_llama.guida_llama_server()
        self.assertIn("Linux", guida)
        self.assertIn("TRILOGOS_LLAMA_DIR", guida)
        self.assertIn("llama.cpp/", guida)
        self.assertNotIn("winget", guida)
        with unittest.mock.patch.object(runner_llama.os, "name", "nt"):
            guida_nt = runner_llama.guida_llama_server()
        self.assertIn("winget", guida_nt)

    def test_ambiente_eseguibile_ld_library_path(self):
        from core import runner_llama
        tmp = tempfile.mkdtemp(prefix="tl_ld_")
        try:
            cartella = os.path.join(tmp, "llama-bin")
            os.mkdir(cartella)
            eseguibile = os.path.join(cartella, "llama-server")
            with open(eseguibile, "wb") as f:
                f.write(b"x")
            attesa = os.path.dirname(os.path.abspath(eseguibile))
            env = dict(os.environ)
            env.pop("LD_LIBRARY_PATH", None)
            with unittest.mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(
                    runner_llama._ambiente_eseguibile(eseguibile)[
                        "LD_LIBRARY_PATH"], attesa)
            with unittest.mock.patch.dict(
                    os.environ, {"LD_LIBRARY_PATH": "/usr/lib"}):
                self.assertEqual(
                    runner_llama._ambiente_eseguibile(eseguibile)[
                        "LD_LIBRARY_PATH"], attesa + ":/usr/lib")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_supporto_opzioni_env_solo_posix(self):
        from core import runner_llama
        esito = SimpleNamespace(stdout="--cache-reuse --mmproj ", stderr="")
        with unittest.mock.patch.object(runner_llama.os, "name", "posix"), \
                unittest.mock.patch.object(
                    runner_llama.subprocess, "run",
                    return_value=esito) as run:
            opzioni = runner_llama.supporto_opzioni("/finto/llama-server")
        self.assertTrue(opzioni["cache_reuse"])
        self.assertTrue(opzioni["mmproj"])
        args, kwargs = run.call_args
        self.assertEqual(args[0], ["/finto/llama-server", "--help"])
        self.assertIn("env", kwargs)
        self.assertTrue(kwargs["env"]["LD_LIBRARY_PATH"].startswith(
            os.path.dirname(os.path.abspath("/finto/llama-server"))))
        runner_llama._CACHE_SUPPORTO.clear()
        with unittest.mock.patch.object(runner_llama.os, "name", "nt"), \
                unittest.mock.patch.object(
                    runner_llama.subprocess, "CREATE_NO_WINDOW", 0,
                    create=True), \
                unittest.mock.patch.object(
                    runner_llama.subprocess, "run",
                    return_value=esito) as run:
            runner_llama.supporto_opzioni("/finto/llama-server.exe")
        _args, kwargs = run.call_args
        self.assertNotIn("env", kwargs)

    def _avvia_mock(self, nome_os):
        from core import runner_llama
        tmp = tempfile.mkdtemp(prefix="tl_avvia_")
        modello = os.path.join(tmp, "modello.gguf")
        with open(modello, "wb") as f:
            f.write(b"gguf")
        eseguibile = os.path.join(tmp, "llama.cpp", "llama-server")
        os.makedirs(os.path.dirname(eseguibile), exist_ok=True)
        with open(eseguibile, "wb") as f:
            f.write(b"bin")
        piano = SimpleNamespace(ngl=0, contesto=4096, thread=2, kv_tipo="f16",
                                mmap=True, grande=False)
        processo = SimpleNamespace(poll=lambda: None, returncode=0)
        opzioni = {"cache_reuse": False, "slot_save": False,
                   "parallel": False, "load_mode": False, "mmproj": False}
        extra_patch = []
        if nome_os == "nt" and not hasattr(subprocess, "CREATE_NO_WINDOW"):
            extra_patch.append(unittest.mock.patch.object(
                runner_llama.subprocess, "CREATE_NO_WINDOW", 0, create=True))
        try:
            for p in extra_patch:
                p.start()
            with unittest.mock.patch.object(
                    runner_llama.os, "name", nome_os), \
                    unittest.mock.patch.object(
                        runner_llama, "trova_llama_server",
                        return_value=eseguibile), \
                    unittest.mock.patch.object(
                        runner_llama, "supporto_opzioni",
                        return_value=opzioni), \
                    unittest.mock.patch.object(
                        runner_llama, "_pronto", return_value=True), \
                    unittest.mock.patch.object(
                        runner_llama, "_modello_id", return_value="model"), \
                    unittest.mock.patch.object(
                        runner_llama.subprocess, "Popen",
                        return_value=processo) as popen:
                handle = runner_llama.avvia(
                    piano, modello, porta=18080, cache_reuse=None,
                    timeout_avvio=2)
            _args, kwargs = popen.call_args
            return handle, kwargs, eseguibile, tmp
        finally:
            for p in extra_patch:
                p.stop()

    def test_avvia_env_posix_con_ld_library_path(self):
        from core import runner_llama
        handle, kwargs, eseguibile, tmp = self._avvia_mock("posix")
        try:
            self.assertIn("env", kwargs)
            attesa = os.path.dirname(os.path.abspath(eseguibile))
            self.assertTrue(kwargs["env"]["LD_LIBRARY_PATH"].startswith(
                attesa))
            self.assertEqual(handle.porta, 18080)
        finally:
            runner_llama._RUNNER.handles.clear()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_avvia_nt_senza_env(self):
        from core import runner_llama
        handle, kwargs, _eseguibile, tmp = self._avvia_mock("nt")
        try:
            self.assertNotIn("env", kwargs)
            self.assertEqual(handle.porta, 18080)
        finally:
            runner_llama._RUNNER.handles.clear()
            shutil.rmtree(tmp, ignore_errors=True)


# ---- profiler Linux ----

class TestProfilerLinux(unittest.TestCase):
    def test_rileva_ram_da_meminfo_finto(self):
        from core import profiler
        tmp = tempfile.mkdtemp(prefix="tl_mem_")
        try:
            finto = os.path.join(tmp, "meminfo")
            with open(finto, "w", encoding="utf-8") as f:
                f.write("MemTotal:        8388608 kB\n"
                        "MemFree:         1048576 kB\n"
                        "MemAvailable:    4194304 kB\n")
            with unittest.mock.patch.object(profiler.os, "name", "posix"):
                totale, libera = profiler._rileva_ram(finto)
            self.assertEqual((totale, libera), (8.0, 4.0))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_rileva_ram_fallback_sysconf(self):
        from core import profiler
        valori = {"SC_PHYS_PAGES": 1000000, "SC_PAGE_SIZE": 4096,
                  "SC_AVPHYS_PAGES": 500000}
        with unittest.mock.patch.object(profiler.os, "name", "posix"), \
                unittest.mock.patch.object(
                    profiler, "_ram_da_meminfo",
                    side_effect=OSError("no meminfo")), \
                unittest.mock.patch.object(
                    profiler.os, "sysconf",
                    side_effect=lambda chiave: valori[chiave],
                    create=True):
            totale, libera = profiler._rileva_ram("/non/esiste")
        self.assertEqual(totale, round(1000000 * 4096 / 1024 ** 3, 1))
        self.assertEqual(libera, round(500000 * 4096 / 1024 ** 3, 1))

    def test_rileva_ram_illeggibile_solleva(self):
        from core import profiler
        with unittest.mock.patch.object(profiler.os, "name", "posix"), \
                unittest.mock.patch.object(
                    profiler, "_ram_da_meminfo",
                    side_effect=OSError("no meminfo")), \
                unittest.mock.patch.object(
                    profiler.os, "sysconf", side_effect=OSError("no sysconf"),
                    create=True):
            with self.assertRaises(profiler.ErroreProfiler):
                profiler._rileva_ram("/non/esiste")

    def test_core_fisici_da_cpuinfo(self):
        from core import profiler
        tmp = tempfile.mkdtemp(prefix="tl_cpu_")
        try:
            blocchi = []
            for socket in (0, 1):
                for core in (0, 1):
                    blocchi.append(
                        "processor\t: %d\nphysical id\t: %d\ncore id\t\t: %d\n"
                        "cpu cores\t: 2\n" % (socket * 2 + core, socket, core))
            finto = os.path.join(tmp, "cpuinfo")
            with open(finto, "w", encoding="utf-8") as f:
                f.write("\n".join(blocchi) + "\n")
            with unittest.mock.patch.object(profiler.os, "name", "posix"), \
                    unittest.mock.patch.object(profiler, "psutil", None):
                self.assertEqual(profiler._core_fisici(finto), 4)
            # fallback: solo 'cpu cores' per physical id
            fallback = os.path.join(tmp, "cpuinfo2")
            with open(fallback, "w", encoding="utf-8") as f:
                f.write(("processor : 0\nphysical id : 0\ncpu cores : 4\n"
                         "\n") * 8)
            with unittest.mock.patch.object(profiler.os, "name", "posix"), \
                    unittest.mock.patch.object(profiler, "psutil", None):
                self.assertEqual(profiler._core_fisici(fallback), 4)
            with unittest.mock.patch.object(profiler.os, "name", "posix"), \
                    unittest.mock.patch.object(profiler, "psutil", None):
                self.assertIsNone(
                    profiler._core_fisici(os.path.join(tmp, "assente")))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_top_ram_proc_finto(self):
        from core import profiler
        tmp = tempfile.mkdtemp(prefix="tl_top_")
        try:
            base = os.path.join(tmp, "proc")
            for pid, nome, rss in (("101", "ollama", 4096),
                                   ("202", "python3", 10240),
                                   ("303", "bash", 1024)):
                cartella = os.path.join(base, pid)
                os.makedirs(cartella)
                with open(os.path.join(cartella, "status"), "w",
                          encoding="utf-8") as f:
                    f.write("Name:\t%s\nVmRSS:\t   %d kB\n" % (nome, rss))
            os.makedirs(os.path.join(base, "self"))
            voci = profiler._top_ram_proc(2, base)
            self.assertEqual([v["nome"] for v in voci],
                             ["python3", "ollama"])
            self.assertEqual(voci[0]["mib"], 10)
            self.assertEqual(voci[0]["pid"], 202)
            with unittest.mock.patch.object(profiler.os, "name", "posix"), \
                    unittest.mock.patch.object(profiler, "psutil", None):
                voci2 = profiler.top_ram(2, base)
            self.assertEqual(voci2, voci)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_rileva_mai_eccezioni_e_avviso_posix(self):
        from core import profiler
        with unittest.mock.patch.object(profiler.os, "name", "posix"), \
                unittest.mock.patch.object(
                    profiler, "_rileva_gpu",
                    side_effect=profiler.ErroreProfiler("no gpu")), \
                unittest.mock.patch.object(
                    profiler, "_rileva_ram",
                    side_effect=profiler.ErroreProfiler("no ram")), \
                unittest.mock.patch.object(
                    profiler, "_rileva_cpu", return_value=(None, None)), \
                unittest.mock.patch.object(
                    profiler, "_rileva_disco",
                    return_value=(12.5, "/tmp")):
            profilo = profiler.rileva()
        self.assertIsInstance(profilo, profiler.Profilo)
        self.assertIsNone(profilo.cpu_core)
        self.assertTrue(any("GPU/VRAM non rilevate" in a
                            for a in profilo.avvisi))
        self.assertTrue(any("RAM non rilevata" in a for a in profilo.avvisi))
        self.assertTrue(any(
            "psutil assente e /proc/cpuinfo non leggibile" in a
            for a in profilo.avvisi))
        self.assertNotIn("PowerShell", " ".join(profilo.avvisi))

    def test_vram_occupata_senza_nvidia_smi(self):
        from core import profiler
        with unittest.mock.patch.object(
                profiler, "_esegui_comando",
                side_effect=profiler.ErroreProfiler("manca nvidia-smi")):
            self.assertEqual(profiler.vram_occupata(), [])


# ---- pulizia Linux ----

class TestPuliziaLinux(unittest.TestCase):
    def test_protetto_posix_whitelist_e_processo(self):
        from core import pulizia
        with unittest.mock.patch.object(pulizia.os, "name", "posix"):
            for nome in ("TRILogos", "trilogos", "llama-server", "python3",
                         "python", "systemd", "init", "kthreadd",
                         "gnome-shell", "Xorg", "Xwayland", "gdm",
                         "dbus-daemon", "sshd", "gnome-terminal-",
                         "gsd-color", "tracker-miner-fs", "xdg-desktop-por"):
                protetto, motivo = pulizia._protetto(4242, nome)
                self.assertTrue(protetto, nome)
                self.assertTrue(motivo, nome)
            protetto, motivo = pulizia._protetto(os.getpid(), "mio")
            self.assertTrue(protetto)
            self.assertIn("processo corrente", motivo)
            for nome in ("ollama", "firefox", "mio_processo"):
                protetto, motivo = pulizia._protetto(4242, nome)
                self.assertFalse(protetto, nome)
                self.assertEqual(motivo, "")
        # ramo Windows invariato nei nomi protetti
        with unittest.mock.patch.object(pulizia.os, "name", "nt"):
            self.assertTrue(pulizia._protetto(4242, "python.exe")[0])
            self.assertTrue(pulizia._protetto(4242, "explorer.exe")[0])
            self.assertFalse(pulizia._protetto(4242, "ollama.exe")[0])

    def test_nome_processo_proc(self):
        from core import pulizia
        tmp = tempfile.mkdtemp(prefix="tl_proc_")
        try:
            base = os.path.join(tmp, "proc")
            os.makedirs(os.path.join(base, "1234"))
            with open(os.path.join(base, "1234", "comm"), "w",
                      encoding="utf-8") as f:
                f.write("ollama\n")
            os.makedirs(os.path.join(base, "5678"))
            with open(os.path.join(base, "5678", "status"), "w",
                      encoding="utf-8") as f:
                f.write("Name:\tllama-server\nState:\tS\n")
            self.assertEqual(pulizia._nome_processo_proc(1234, base),
                             "ollama")
            self.assertEqual(pulizia._nome_processo_proc(5678, base),
                             "llama-server")
            self.assertEqual(pulizia._nome_processo_proc(9999, base), "?")
            self.assertEqual(pulizia._nome_processo_proc("x", base), "?")
            with unittest.mock.patch.object(pulizia.os, "name", "posix"), \
                    unittest.mock.patch(
                        "builtins.open",
                        unittest.mock.mock_open(read_data="bash\n")):
                self.assertEqual(pulizia._nome_processo(1), "bash")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_vivo_os_kill_zero(self):
        from core import pulizia
        with unittest.mock.patch.object(pulizia.os, "name", "posix"):
            with unittest.mock.patch.object(
                    pulizia.os, "kill",
                    side_effect=ProcessLookupError) as kill:
                self.assertFalse(pulizia._vivo(4242))
                kill.assert_called_with(4242, 0)
            with unittest.mock.patch.object(
                    pulizia.os, "kill", side_effect=PermissionError):
                self.assertTrue(pulizia._vivo(4242))
            with unittest.mock.patch.object(
                    pulizia.os, "kill", side_effect=OSError("boh")):
                self.assertTrue(pulizia._vivo(4242))
            with unittest.mock.patch.object(pulizia.os, "kill") as kill:
                self.assertTrue(pulizia._vivo(4242))
                kill.assert_called_once_with(4242, 0)

    def test_termina_gentile_sigterm_mai_sigkill(self):
        from core import pulizia
        with unittest.mock.patch.object(pulizia.os, "name", "posix"), \
                unittest.mock.patch.object(pulizia, "psutil", None), \
                unittest.mock.patch.object(pulizia.os, "kill") as kill:
            pulizia._termina_gentile(4242)
        kill.assert_called_once_with(4242, signal.SIGTERM)
        sigkill = getattr(signal, "SIGKILL", 9)
        self.assertNotIn(sigkill,
                         [c.args[1] for c in kill.call_args_list])


# ---- clienti Linux ----

class TestClientiLinux(unittest.TestCase):
    def test_ollama_installato_attivo_e_varianti_linux(self):
        from core import clienti
        info_ollama = clienti.LOCALI["ollama"]
        self.assertIn("avvio_linux", info_ollama)
        self.assertIn("comando_linux", info_ollama)
        self.assertNotIn("menu Start", info_ollama["avvio_linux"])
        self.assertNotIn("winget", info_ollama["comando_linux"])
        self.assertIn("curl -fsSL https://ollama.com/install.sh | sh",
                      info_ollama["comando_linux"])
        with unittest.mock.patch.object(clienti.os, "name", "posix"), \
                unittest.mock.patch.object(
                    clienti.shutil, "which",
                    side_effect=lambda c: "/usr/bin/ollama"
                    if c == "ollama" else None), \
                unittest.mock.patch.object(
                    clienti, "_porta_aperta", return_value=False):
            st = clienti.stato_locale(
                {"nome": "ollama", "base_url": "http://localhost:11434/v1"})
        self.assertEqual(st["stato"], "installato")
        self.assertEqual(st["avvio"], st["avvio_linux"])
        self.assertIn("menu Applicazioni", st["avvio"])
        self.assertNotIn("menu Start", st["avvio"])
        self.assertIn("comando_linux", st)
        self.assertNotIn("winget", st["comando_linux"])
        with unittest.mock.patch.object(clienti.os, "name", "posix"), \
                unittest.mock.patch.object(
                    clienti, "_porta_aperta", return_value=True), \
                unittest.mock.patch.object(
                    clienti, "_ollama",
                    return_value=[{"modelli": ["qwen2.5:3b"]}]):
            st2 = clienti.stato_locale(
                {"nome": "ollama", "base_url": "http://localhost:11434/v1"})
        self.assertEqual(st2["stato"], "attivo")
        self.assertEqual(st2["modelli"], ["qwen2.5:3b"])

    def test_lmstudio_jan_varianti_neutre(self):
        from core import clienti
        for nome in ("lmstudio", "jan"):
            info = clienti.LOCALI[nome]
            self.assertNotIn("menu Start", info.get("avvio_linux",
                                                    info["avvio"]))
            with unittest.mock.patch.object(clienti.os, "name", "posix"), \
                    unittest.mock.patch.object(
                        clienti.shutil, "which", return_value=None), \
                    unittest.mock.patch.object(
                        clienti, "_porta_aperta", return_value=False):
                st = clienti.stato_locale(
                    {"nome": nome, "base_url": info["base_url"]})
            self.assertEqual(st["stato"], "non_installato", nome)
            self.assertNotIn("winget", st["avvio"], nome)
            self.assertNotIn("menu Start", st["avvio"], nome)


# ---- sezione linux-x86_64 di version.json ----

class TestSezioneLinux(unittest.TestCase):
    def test_analizza_senza_sezione_e_valida(self):
        info = aggiornamenti.analizza_versione(
            json.dumps(_dati_versione(linux=None)))
        self.assertIsNone(info.linux)
        dati = _dati_versione(linux=_linux_valido(sha256="C" * 64))
        info = aggiornamenti.analizza_versione(json.dumps(dati))
        self.assertIsNotNone(info.linux)
        self.assertEqual(info.linux.sha256, "c" * 64)
        self.assertEqual(info.linux.dimensione, 2000)
        self.assertEqual(
            info.linux.pacchetto,
            "http://127.0.0.1:1/f/TRILogos_3.3.0_linux_x86_64.tar.gz")

    def _rifiuta(self, dati, campo, motivo):
        with self.assertRaises(ErroreVersioneNonValida) as ctx:
            aggiornamenti.analizza_versione(json.dumps(dati))
        err = ctx.exception
        self.assertEqual(err.codice, "agg_err_versione_campo")
        self.assertEqual(err.campo, campo)
        self.assertEqual(err.motivo, motivo)

    def test_analizza_sezione_non_valida_rifiutata(self):
        self._rifiuta(_dati_versione(linux="stringa"),
                      "linux-x86_64", "tipo")
        for nome in ("pacchetto", "pacchetto_riserva", "sha256",
                     "dimensione"):
            linux = _linux_valido()
            linux.pop(nome)
            self._rifiuta(_dati_versione(linux=linux),
                          "linux-x86_64." + nome, "mancante")
        linux = _linux_valido()
        linux["pacchetto"] = "https://evil.example/x.tar.gz"
        self._rifiuta(_dati_versione(linux=linux),
                      "linux-x86_64.pacchetto", "url")
        linux = _linux_valido()
        linux["pacchetto_riserva"] = "http://github.com/x"
        self._rifiuta(_dati_versione(linux=linux),
                      "linux-x86_64.pacchetto_riserva", "url")
        linux = _linux_valido(sha256="abc")
        self._rifiuta(_dati_versione(linux=linux),
                      "linux-x86_64.sha256", "formato")
        linux = _linux_valido(dimensione=0)
        self._rifiuta(_dati_versione(linux=linux),
                      "linux-x86_64.dimensione", "fuori_limite")
        linux = _linux_valido(dimensione=aggiornamenti.MAX_DIMENSIONE_PACCHETTO + 1)
        self._rifiuta(_dati_versione(linux=linux),
                      "linux-x86_64.dimensione", "fuori_limite")
        linux = _linux_valido(dimensione=True)
        self._rifiuta(_dati_versione(linux=linux),
                      "linux-x86_64.dimensione", "tipo")

    def test_info_pacchetto_e_piattaforme(self):
        info = aggiornamenti.analizza_versione(
            json.dumps(_dati_versione(linux=_linux_valido())))
        win = aggiornamenti.info_pacchetto(info, "windows")
        self.assertEqual(win.dimensione, 1000)
        self.assertEqual(win.pacchetto, info.pacchetto)
        linux = aggiornamenti.info_pacchetto(info, "linux-x86_64")
        self.assertIs(linux, info.linux)
        self.assertIsNone(aggiornamenti.info_pacchetto(info, ""))
        self.assertIsNone(aggiornamenti.info_pacchetto(info, "altro"))
        # default storico: Windows
        self.assertEqual(aggiornamenti.info_pacchetto(info).dimensione, 1000)
        vecchia = aggiornamenti.analizza_versione(
            json.dumps(_dati_versione(linux=None)))
        self.assertIsNone(
            aggiornamenti.info_pacchetto(vecchia, "linux-x86_64"))
        self.assertEqual(
            aggiornamenti.file_attesi_piattaforma("windows"), FILE_ATTESI)
        self.assertEqual(
            aggiornamenti.file_attesi_piattaforma("linux-x86_64"),
            FILE_ATTESI_LINUX)
        atteso_corrente = (FILE_ATTESI_LINUX
                           if aggiornamenti.piattaforma_pacchetto()
                           == "linux-x86_64" else FILE_ATTESI)
        self.assertEqual(aggiornamenti.file_attesi_piattaforma(),
                         atteso_corrente)
        self.assertEqual(
            aggiornamenti.nome_script("linux-x86_64"),
            "applica_aggiornamento.sh")
        self.assertEqual(aggiornamenti.nome_script("windows"),
                         "applica_aggiornamento.cmd")
        self.assertEqual(
            aggiornamenti.nome_archivio("3.3.0", "linux-x86_64"),
            "TRILogos_3.3.0_linux_x86_64.tar.gz")
        self.assertEqual(aggiornamenti.nome_archivio("3.3.0"),
                         "TRILogos_3.3.0_portable_win64.zip")
        self.assertEqual(
            aggiornamenti.url_pacchetto_primario_linux("3.3.0"),
            "https://github.com/Strugiss/TRILogos/releases/latest/download/"
            "TRILogos_3.3.0_linux_x86_64.tar.gz")
        self.assertEqual(
            aggiornamenti.url_pacchetto_riserva_linux("3.3.0"),
            "https://n47lab.altervista.org/trilogos/file/"
            "TRILogos_3.3.0_linux_x86_64.tar.gz")

    def test_piattaforma_pacchetto(self):
        with unittest.mock.patch.object(
                aggiornamenti.os, "name", "nt"):
            self.assertEqual(aggiornamenti.piattaforma_pacchetto(), "windows")
        with unittest.mock.patch.object(
                aggiornamenti.os, "name", "posix"), \
                unittest.mock.patch.object(
                    aggiornamenti.sys, "platform", "linux"), \
                unittest.mock.patch.object(
                    aggiornamenti.platform, "machine",
                    return_value="x86_64"):
            self.assertEqual(aggiornamenti.piattaforma_pacchetto(),
                             "linux-x86_64")
        with unittest.mock.patch.object(
                aggiornamenti.os, "name", "posix"), \
                unittest.mock.patch.object(
                    aggiornamenti.sys, "platform", "linux"), \
                unittest.mock.patch.object(
                    aggiornamenti.platform, "machine",
                    return_value="aarch64"):
            self.assertEqual(aggiornamenti.piattaforma_pacchetto(), "")
        with unittest.mock.patch.object(
                aggiornamenti.os, "name", "posix"), \
                unittest.mock.patch.object(
                    aggiornamenti.sys, "platform", "darwin"), \
                unittest.mock.patch.object(
                    aggiornamenti.platform, "machine",
                    return_value="x86_64"):
            self.assertEqual(aggiornamenti.piattaforma_pacchetto(), "")


# ---- controllo e download Linux ----

class TestControlloDownloadLinux(unittest.TestCase):
    def test_controllo_linux_disponibile_e_pacchetto_assente(self):
        with server_prova() as server:
            porta = server.server_address[1]
            primario = "http://127.0.0.1:%d/version.json" % porta
            server.routes["/version.json"] = json.dumps(
                _dati_versione(porta, "3.3.0", linux=_linux_valido(porta)))
            esito = aggiornamenti.controlla_aggiornamenti(
                "3.2.0", primario, "", timeout=(1, 1),
                piattaforma="linux-x86_64")
            self.assertEqual(esito.stato, STATO_DISPONIBILE)
            self.assertIsNotNone(esito.info.linux)
            # senza sezione linux: pacchetto_assente
            server.routes["/version.json"] = json.dumps(
                _dati_versione(porta, "3.3.0", linux=None))
            esito2 = aggiornamenti.controlla_aggiornamenti(
                "3.2.0", primario, "", timeout=(1, 1),
                piattaforma="linux-x86_64")
            self.assertEqual(esito2.stato, STATO_PACCHETTO_ASSENTE)
            self.assertIsNotNone(esito2.info)
            self.assertIn("Linux x86_64", esito2.messaggio)
            self.assertIn("linux-x86_64", esito2.dettaglio)
            # stesso file senza piattaforma (default storico): disponibile
            esito3 = aggiornamenti.controlla_aggiornamenti(
                "3.2.0", primario, "", timeout=(1, 1))
            self.assertEqual(esito3.stato, STATO_DISPONIBILE)
            # versione uguale: aggiornato anche senza sezione
            server.routes["/version.json"] = json.dumps(
                _dati_versione(porta, "3.2.0", linux=None))
            esito4 = aggiornamenti.controlla_aggiornamenti(
                "3.2.0", primario, "", timeout=(1, 1),
                piattaforma="linux-x86_64")
            self.assertEqual(esito4.stato, STATO_AGGIORNATO)
            # sezione malformata: file non valido
            server.routes["/version.json"] = json.dumps(
                _dati_versione(porta, "3.3.0", linux="rotto"))
            esito5 = aggiornamenti.controlla_aggiornamenti(
                "3.2.0", primario, "", timeout=(1, 1),
                piattaforma="linux-x86_64")
            self.assertEqual(esito5.stato, STATO_FILE_NON_VALIDO)
            self.assertIn("linux-x86_64", esito5.messaggio)

    def test_download_linux_ok_fallback_e_verifiche(self):
        corpo = b"t" * 300000
        with server_prova() as server, tempfile.TemporaryDirectory() as tmp:
            porta = server.server_address[1]
            base = Path(tmp)
            percorso = "/f/TRILogos_3.3.0_linux_x86_64.tar.gz"
            riserva = "/r/TRILogos_3.3.0_linux_x86_64.tar.gz"
            server.routes[percorso] = corpo
            info = _info_linux(porta, corpo=corpo)
            progressi = []
            sorgenti = []
            esito = aggiornamenti.scarica_aggiornamento(
                info, base / "Agg", progress=lambda f, t: progressi.append((f, t)),
                on_sorgente=lambda i, u: sorgenti.append(i),
                piattaforma="linux-x86_64")
            self.assertEqual(
                esito.percorso.name,
                "TRILogos_3.3.0_linux_x86_64.tar.gz")
            self.assertFalse(esito.da_riserva)
            self.assertEqual(esito.url, info.linux.pacchetto)
            self.assertEqual(sorgenti, [0])
            self.assertEqual(progressi[-1], (len(corpo), len(corpo)))
            self.assertEqual(esito.percorso.read_bytes(), corpo)
            self.assertFalse(
                Path(str(esito.percorso) + ".part").exists())
            # primario 404 -> riserva
            server.routes.pop(percorso)
            server.routes[riserva] = corpo
            esito2 = aggiornamenti.scarica_aggiornamento(
                info, base / "Agg2", piattaforma="linux-x86_64")
            self.assertTrue(esito2.da_riserva)
            self.assertEqual(esito2.url, info.linux.pacchetto_riserva)
            self.assertEqual(esito2.percorso.read_bytes(), corpo)
            # ripristina il primario per i test successivi
            server.routes[percorso] = corpo
            # SHA-256 errata
            cattiva = _info_linux(porta, corpo=corpo, sha="0" * 64)
            with self.assertRaises(ErroreHash) as ctx:
                aggiornamenti.scarica_aggiornamento(
                    cattiva, base / "ErroreHash", piattaforma="linux-x86_64")
            self.assertEqual(ctx.exception.codice, "agg_err_hash")
            self.assertFalse((base / "ErroreHash").exists())
            # dimensione errata
            corta = _info_linux(porta, corpo=corpo,
                                dimensione=len(corpo) + 5)
            with self.assertRaises(ErroreDimensione) as ctx2:
                aggiornamenti.scarica_aggiornamento(
                    corta, base / "ErroreDim", piattaforma="linux-x86_64")
            self.assertEqual(ctx2.exception.codice, "agg_err_dimensione")
            self.assertFalse((base / "ErroreDim").exists())
            # annullato prima dell'avvio e durante il progresso
            cancel = threading.Event()
            cancel.set()
            with self.assertRaises(AggiornamentoAnnullato):
                aggiornamenti.scarica_aggiornamento(
                    info, base / "Annullato", cancel=cancel,
                    piattaforma="linux-x86_64")
            self.assertFalse((base / "Annullato").exists())
            cancel2 = threading.Event()
            with self.assertRaises(AggiornamentoAnnullato):
                aggiornamenti.scarica_aggiornamento(
                    info, base / "Annullato2", cancel=cancel2,
                    progress=lambda f, t: cancel2.set(),
                    piattaforma="linux-x86_64")
            self.assertFalse((base / "Annullato2").exists())
            # pacchetto assente per la piattaforma
            senza = _info_linux(porta, corpo=corpo, con_linux=False)
            with self.assertRaises(ErroreDownload) as ctx3:
                aggiornamenti.scarica_aggiornamento(
                    senza, base / "Senza", piattaforma="linux-x86_64")
            self.assertEqual(ctx3.exception.codice, "agg_err_piattaforma")
            self.assertFalse((base / "Senza").exists())
            with self.assertRaises(ErroreDownload) as ctx4:
                aggiornamenti.scarica_aggiornamento(
                    info, base / "Vuota", piattaforma="")
            self.assertEqual(ctx4.exception.codice, "agg_err_piattaforma")
            self.assertFalse((base / "Vuota").exists())


# ---- estrazione tar.gz sicura ----

class TestEstrazioneTar(unittest.TestCase):
    def _rifiuta(self, tar_path, codice=None, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            destinazione = base / "lavoro" / "dest"
            destinazione.parent.mkdir()
            with self.assertRaises(ErrorePacchetto) as ctx:
                aggiornamenti.estrai_pacchetto_tar(
                    tar_path, destinazione, **kwargs)
            if codice is not None:
                self.assertEqual(ctx.exception.codice, codice)
            self.assertFalse(destinazione.exists())
            self.assertFalse(destinazione.with_name("dest.tmp").exists())
            self.assertEqual(
                [p.name for p in destinazione.parent.iterdir()], [])

    def test_estrazione_ok_e_rimpiazzo(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            tar_path = _tar_valido(base / "p.tar.gz")
            destinazione = base / "Aggiornamenti" / "3.3.0"
            uscita = aggiornamenti.estrai_pacchetto(
                tar_path, destinazione, piattaforma="linux-x86_64")
            self.assertEqual(uscita, destinazione)
            for nome in FILE_ATTESI_LINUX:
                self.assertEqual(
                    (destinazione / nome).read_bytes(),
                    ("nuovo " + nome).encode("utf-8"))
            self.assertFalse(destinazione.with_name(
                destinazione.name + ".tmp").exists())
            if os.name != "nt":
                for nome in FILE_ATTESI_LINUX:
                    modo = stat.S_IMODE((destinazione / nome).stat().st_mode)
                    atteso = (0o755 if nome in ESEGUIBILI_LINUX else 0o644)
                    self.assertEqual(modo, atteso, nome)
            # rimpiazzo: tmp esistente rimosso e destinazione sostituita
            tmp_staging = destinazione.with_name(
                destinazione.name + ".tmp")
            tmp_staging.mkdir()
            (tmp_staging / "vecchio.tmp").write_text("x", encoding="utf-8")
            tar2 = _tar_valido(base / "p2.tar.gz",
                               {"README.md": b"seconda"})
            aggiornamenti.estrai_pacchetto(
                tar2, destinazione, piattaforma="linux-x86_64")
            self.assertEqual((destinazione / "README.md").read_bytes(),
                             b"seconda")
            self.assertFalse(tmp_staging.exists())
            # destinazione con file estranei conservata
            estranea = base / "estranea"
            estranea.mkdir()
            (estranea / "mio.txt").write_text("mio", encoding="utf-8")
            with self.assertRaises(ErrorePacchetto):
                aggiornamenti.estrai_pacchetto(
                    tar_path, estranea, piattaforma="linux-x86_64")
            self.assertTrue((estranea / "mio.txt").exists())
            self.assertFalse(estranea.with_name("estranea.tmp").exists())

    def test_chmod_chiamato_755_e_644(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            tar_path = _tar_valido(base / "p.tar.gz")
            destinazione = base / "dest"
            with unittest.mock.patch(
                    "core.aggiornamenti.os.chmod") as chmod:
                aggiornamenti.estrai_pacchetto_tar(tar_path, destinazione)
            chiamate = {Path(call.args[0]).name: call.args[1]
                        for call in chmod.call_args_list}
            self.assertEqual(set(chiamate), set(FILE_ATTESI_LINUX))
            for nome in FILE_ATTESI_LINUX:
                atteso = (0o755 if nome in ESEGUIBILI_LINUX else 0o644)
                self.assertEqual(chiamate[nome], atteso, nome)

    def test_rifiuti_traversal_extra_mancante_duplicato(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for nome in ("../evil.txt", "/abs.txt", "a/b", "a\\b",
                         "sub/../x"):
                voci = _voci_standard(extra=[_membro(nome, b"male")])
                self._rifiuta(_tar_voci(base / "trav.tar.gz", voci),
                              codice="agg_err_nome_ammesso")
                self.assertFalse((base / "evil.txt").exists())
                self.assertFalse(Path("/abs.txt").exists())
            self._rifiuta(_tar_voci(
                base / "extra.tar.gz",
                _voci_standard(extra=[_membro("evil.txt", b"x")])),
                codice="agg_err_nome_ammesso")
            self._rifiuta(_tar_voci(
                base / "manca.tar.gz",
                _voci_standard(esclusi=("TUTORIAL.md",))),
                codice="agg_err_incompleto")
            dup = _voci_standard(extra=[_membro(
                "README.md", b"dup")])
            self._rifiuta(_tar_voci(base / "dup.tar.gz", dup),
                          codice="agg_err_duplicato")

    def test_rifiuti_directory_link_hardlink_device_fifo(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            directory = _membro("sub", tipo=tarfile.DIRTYPE, mode=0o755)
            self._rifiuta(_tar_voci(
                base / "dir.tar.gz",
                _voci_standard(extra=[directory])),
                codice="agg_err_directory")
            sym = _membro("README.md", tipo=tarfile.SYMTYPE,
                          linkname="config.json", mode=0o777)
            self._rifiuta(_tar_voci(
                base / "sym.tar.gz",
                _voci_standard(esclusi=("README.md",),
                               sostituiti={"README.md": [sym]})),
                codice="agg_err_link")
            hard = _membro("README.md", tipo=tarfile.LNKTYPE,
                           linkname="config.json")
            self._rifiuta(_tar_voci(
                base / "hard.tar.gz",
                _voci_standard(esclusi=("README.md",),
                               sostituiti={"README.md": [hard]})),
                codice="agg_err_link")
            for indice, tipo in enumerate(
                    (tarfile.CHRTYPE, tarfile.BLKTYPE, tarfile.FIFOTYPE)):
                dev = _membro("README.md", tipo=tipo)
                self._rifiuta(_tar_voci(
                    base / ("dev%d.tar.gz" % indice),
                    _voci_standard(esclusi=("README.md",),
                                   sostituiti={"README.md": [dev]})),
                    codice="agg_err_nome_ammesso")

    def test_rifiuti_oversize_e_corrotto(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self._rifiuta(_tar_valido(base / "ok.tar.gz"),
                          codice="agg_err_file_grande", max_file=3)
            self._rifiuta(_tar_valido(base / "grande.tar.gz"),
                          codice="agg_err_file_grande", max_estratto=10)
            rotto = base / "rotto.tar.gz"
            rotto.write_bytes(b"non e' un tar gz")
            self._rifiuta(rotto, codice="agg_err_estrazione")
            # troncato a meta'
            dati = _tar_valido(base / "orig.tar.gz").read_bytes()
            tronco = base / "tronco.tar.gz"
            tronco.write_bytes(dati[:len(dati) // 2])
            self._rifiuta(tronco, codice="agg_err_estrazione")


# ---- script /bin/sh ----

class _ThreadNonParte:
    def __init__(self, *args, **kwargs):
        pass

    def start(self):
        pass


def _sandbox_sh(base, con_target_eseguibile=True):
    target = base / "target"
    staging = base / "staging"
    backup = base / "backup"
    for cartella, prefisso in ((target, "vecchio "),
                               (staging, "nuovo ")):
        cartella.mkdir(parents=True, exist_ok=True)
        for nome in FILE_ATTESI_LINUX:
            (cartella / nome).write_bytes((prefisso + nome).encode())
            # permessi espliciti indipendenti dall'umask dell'utente (D-LX2)
            os.chmod(cartella / nome,
                     0o755 if nome in ESEGUIBILI_LINUX else 0o644)
    return target, staging, backup


def _ambiente_sh(base, staging, target, backup, tar_path, esito, log,
                 versione="3.3.0", vecchia="3.2.0"):
    return {
        **os.environ,
        "TL_STAGING": str(staging),
        "TL_TARGET": str(target),
        "TL_BACKUP": str(backup),
        "TL_TAR": str(tar_path),
        "TL_EXE": "",
        "TL_LOG": str(log),
        "TL_ESITO": str(esito),
        "TL_VERSIONE": versione,
        "TL_VECCHIA": vecchia,
        "TL_SALTA_ATTESA": "1",
    }


class TestScriptSh(unittest.TestCase):
    def test_prepara_script_posix_ascii_lf_e_chmod(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            script = base / "applica_aggiornamento.sh"
            with unittest.mock.patch(
                    "core.aggiornamenti.os.chmod") as chmod:
                uscita = aggiornamenti.prepara_script_aggiornamento(
                    base / "staging", base / "target", base / "backup",
                    base / "tar.tar.gz", script, base / "esito.json",
                    base / "log.txt", piattaforma="linux-x86_64")
            self.assertEqual(uscita, script)
            contenuto = script.read_bytes()
            contenuto.decode("ascii")
            self.assertNotIn(b"\r", contenuto)
            self.assertTrue(contenuto.startswith(b"#!/bin/sh\n"))
            self.assertIn(b"set -u", contenuto)
            for nome in FILE_ATTESI_LINUX:
                self.assertIn(nome.encode("ascii"), contenuto)
            for atteso in (b"TL_STAGING", b"TL_TARGET", b"TL_BACKUP",
                           b"TL_TAR", b"TL_EXE", b"TL_LOG", b"TL_ESITO",
                           b"TL_VERSIONE", b"TL_VECCHIA", b"TL_PID",
                           b"TL_PID_GENITORE", b"TL_SALTA_ATTESA=1",
                           b"cp -p", b"cmp -s", b"120", b"attesa_timeout",
                           b"rollback_fallito", b"staging_incompleta",
                           b"backup_fallito", b"copia_fallita",
                           b"verifica_fallita", b"copiati.txt",
                           b"avvia_trilogos.sh"):
                self.assertIn(atteso, contenuto)
            self.assertNotIn(str(base).encode("ascii"), contenuto)
            self.assertNotIn(b"LD_", contenuto)
            self.assertNotIn(b"LocalDesk", contenuto)
            chmod.assert_called_once_with(script, 0o644)

    def test_avvia_script_posix_popen_mock(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            script = base / "applica_aggiornamento.sh"
            script.write_text("#!/bin/sh\nexit 0\n", encoding="ascii")
            with unittest.mock.patch(
                    "core.aggiornamenti.subprocess.Popen") as popen:
                popen.return_value = object()
                uscita = aggiornamenti.avvia_script_aggiornamento(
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
                    side_effect=OSError("avvio negato")):
                with self.assertRaises(
                        aggiornamenti.ErroreAggiornamento) as ctx:
                    aggiornamenti.avvia_script_aggiornamento(
                        script, {}, base, piattaforma="linux-x86_64")
            self.assertEqual(ctx.exception.codice, "agg_err_avvio_script")
            self.assertFalse(script.exists())

    @unittest.skipUnless(os.name != "nt", "sandbox /bin/sh solo POSIX")
    def test_sandbox_sh_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target, staging, backup = _sandbox_sh(base)
            esito = base / "esito.json"
            log = base / "log.txt"
            tar_path = base / "TRILogos_3.3.0_linux_x86_64.tar.gz"
            tar_path.write_bytes(b"tar")
            script = base / "applica_aggiornamento.sh"
            aggiornamenti.prepara_script_aggiornamento(
                staging, target, backup, tar_path, script, esito, log,
                piattaforma="linux-x86_64")
            ambiente = _ambiente_sh(
                base, staging, target, backup, tar_path, esito, log)
            proc = subprocess.run(
                ["/bin/sh", str(script)], env=ambiente, cwd=str(target),
                timeout=60, capture_output=True)
            self.assertEqual(proc.returncode, 0,
                             proc.stdout + proc.stderr)
            for nome in FILE_ATTESI_LINUX:
                self.assertEqual((target / nome).read_bytes(),
                                 ("nuovo " + nome).encode(), nome)
                self.assertEqual((backup / nome).read_bytes(),
                                 ("vecchio " + nome).encode(), nome)
                modo = stat.S_IMODE((target / nome).stat().st_mode)
                atteso = (0o755 if nome in ESEGUIBILI_LINUX else 0o644)
                self.assertEqual(modo, atteso, nome)
            self.assertTrue((backup / "copiati.txt").exists())
            self.assertFalse(staging.exists())
            self.assertFalse(tar_path.exists())
            dati = json.loads(esito.read_text(encoding="utf-8"))
            self.assertEqual(dati, {"esito": "ok", "versione": "3.3.0",
                                    "da": "3.2.0", "errore": ""})
            self.assertTrue(log.exists())

    @unittest.skipUnless(os.name != "nt", "sandbox /bin/sh solo POSIX")
    def test_sandbox_sh_rollback_target_0444(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target, staging, backup = _sandbox_sh(base)
            secondo = FILE_ATTESI_LINUX[1]  # avvia_trilogos.sh
            os.chmod(target / secondo, 0o444)
            esito = base / "esito.json"
            log = base / "log.txt"
            tar_path = base / "TRILogos_3.3.0_linux_x86_64.tar.gz"
            tar_path.write_bytes(b"tar")
            script = base / "applica_aggiornamento.sh"
            aggiornamenti.prepara_script_aggiornamento(
                staging, target, backup, tar_path, script, esito, log,
                piattaforma="linux-x86_64")
            ambiente = _ambiente_sh(
                base, staging, target, backup, tar_path, esito, log)
            proc = subprocess.run(
                ["/bin/sh", str(script)], env=ambiente, cwd=str(target),
                timeout=60, capture_output=True)
            self.assertEqual(proc.returncode, 1,
                             proc.stdout + proc.stderr)
            dati = json.loads(esito.read_text(encoding="utf-8"))
            self.assertEqual(dati["esito"], "rollback")
            self.assertEqual(dati["versione"], "3.3.0")
            self.assertIn(dati["errore"],
                          ("copia_fallita", "verifica_fallita"))
            for nome in FILE_ATTESI_LINUX:
                self.assertEqual((target / nome).read_bytes(),
                                 ("vecchio " + nome).encode(), nome)
            self.assertFalse(staging.exists())
            self.assertFalse(tar_path.exists())

    @unittest.skipUnless(os.name != "nt", "sandbox /bin/sh solo POSIX")
    def test_sandbox_sh_staging_incompleta(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target, staging, backup = _sandbox_sh(base)
            (staging / "TUTORIAL.md").unlink()
            esito = base / "esito.json"
            log = base / "log.txt"
            tar_path = base / "TRILogos_3.3.0_linux_x86_64.tar.gz"
            tar_path.write_bytes(b"tar")
            script = base / "applica_aggiornamento.sh"
            aggiornamenti.prepara_script_aggiornamento(
                staging, target, backup, tar_path, script, esito, log,
                piattaforma="linux-x86_64")
            ambiente = _ambiente_sh(
                base, staging, target, backup, tar_path, esito, log)
            proc = subprocess.run(
                ["/bin/sh", str(script)], env=ambiente, cwd=str(target),
                timeout=60, capture_output=True)
            self.assertEqual(proc.returncode, 1)
            dati = json.loads(esito.read_text(encoding="utf-8"))
            self.assertEqual(dati["esito"], "rollback")
            self.assertEqual(dati["errore"], "staging_incompleta")
            for nome in FILE_ATTESI_LINUX:
                self.assertEqual((target / nome).read_bytes(),
                                 ("vecchio " + nome).encode(), nome)
            self.assertFalse(staging.exists())
            self.assertFalse(tar_path.exists())

    @unittest.skipUnless(os.name != "nt", "sandbox /bin/sh solo POSIX")
    def test_sandbox_sh_prereq_e_pid_non_vivo(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            script = base / "applica_aggiornamento.sh"
            aggiornamenti.prepara_script_aggiornamento(
                base / "s", base / "t", base / "b", base / "x.tar.gz",
                script, base / "e.json", base / "l.txt",
                piattaforma="linux-x86_64")
            # prerequisiti mancanti -> exit 2
            proc = subprocess.run(
                ["/bin/sh", str(script)], env={"PATH": os.environ.get(
                    "PATH", "/usr/bin:/bin")}, timeout=30,
                capture_output=True)
            self.assertEqual(proc.returncode, 2)
            # PID gia' morto: nessuna attesa (non timeout), esito ok
            target, staging, backup = _sandbox_sh(base / "ok")
            esito = base / "ok" / "esito.json"
            log = base / "ok" / "log.txt"
            tar_path = base / "ok" / "tar.tar.gz"
            tar_path.write_bytes(b"tar")
            morto = subprocess.run(
                ["/bin/sh", "-c", "echo $$"], capture_output=True,
                timeout=15)
            pid_morto = morto.stdout.decode().strip()
            ambiente = _ambiente_sh(
                base / "ok", staging, target, backup, tar_path, esito, log)
            ambiente.pop("TL_SALTA_ATTESA", None)
            ambiente["TL_PID"] = pid_morto
            ambiente["TL_PID_GENITORE"] = pid_morto
            inizio = time.time()
            proc2 = subprocess.run(
                ["/bin/sh", str(script)], env=ambiente, cwd=str(target),
                timeout=60, capture_output=True)
            self.assertEqual(proc2.returncode, 0,
                             proc2.stdout + proc2.stderr)
            self.assertLess(time.time() - inizio, 30)
            dati = json.loads(esito.read_text(encoding="utf-8"))
            self.assertEqual(dati["esito"], "ok")

    def test_pulisci_residui_sh_e_targz(self):
        with tempfile.TemporaryDirectory() as tmp:
            cartella = Path(tmp) / "Aggiornamenti"
            cartella.mkdir()
            (cartella / "applica_aggiornamento.sh").write_text(
                "x", encoding="utf-8")
            (cartella / "TRILogos_3.2.0_linux_x86_64.tar.gz").write_text(
                "x", encoding="utf-8")
            (cartella / "x.part").write_text("x", encoding="utf-8")
            (cartella / "aggiornamento.log").write_text(
                "log", encoding="utf-8")
            (cartella / "backup_3.1.0_20260101_000000").mkdir()
            (cartella / "backup_3.1.0_20260202_000000").mkdir()
            rimossi = aggiornamenti.pulisci_residui(cartella, "3.2.0")
            self.assertIn("applica_aggiornamento.sh", rimossi)
            self.assertIn("TRILogos_3.2.0_linux_x86_64.tar.gz", rimossi)
            self.assertFalse(
                (cartella / "applica_aggiornamento.sh").exists())
            self.assertFalse(
                (cartella / "TRILogos_3.2.0_linux_x86_64.tar.gz").exists())
            self.assertTrue((cartella / "aggiornamento.log").exists())
            self.assertTrue(
                (cartella / "backup_3.1.0_20260202_000000").exists())
            self.assertFalse(
                (cartella / "backup_3.1.0_20260101_000000").exists())


# ---- gate verifica_release_linux ----

def _zip_valido(percorso, contenuti=None):
    contenuti = contenuti or {}
    with zipfile.ZipFile(percorso, "w", zipfile.ZIP_DEFLATED) as archivio:
        for nome in FILE_ATTESI:
            archivio.writestr(
                nome, contenuti.get(nome, ("nuovo " + nome).encode("utf-8")))
    return percorso


def _release_finta(base, versione="3.2.0", tar_kwargs=None,
                   sezione=True):
    base = Path(base)
    base.mkdir(parents=True, exist_ok=True)
    zip_path = _zip_valido(base / ("TRILogos_%s_portable_win64.zip"
                                   % versione))
    dati_zip = zip_path.read_bytes()
    dati = {
        "versione": versione,
        "data": "2026-12-19",
        "pacchetto": aggiornamenti.url_pacchetto_primario(versione),
        "pacchetto_riserva": aggiornamenti.url_pacchetto_riserva(versione),
        "sha256": hashlib.sha256(dati_zip).hexdigest(),
        "dimensione": len(dati_zip),
        "note": "Note di prova",
    }
    tar_path = None
    if sezione:
        tar_name = "TRILogos_%s_linux_x86_64.tar.gz" % versione
        tar_path = base / tar_name
        kwargs = dict(tar_kwargs or {})
        _tar_valido(tar_path, **kwargs)
        dati_tar = tar_path.read_bytes()
        dati["linux-x86_64"] = {
            "pacchetto": aggiornamenti.url_pacchetto_primario_linux(versione),
            "pacchetto_riserva": aggiornamenti.url_pacchetto_riserva_linux(
                versione),
            "sha256": hashlib.sha256(dati_tar).hexdigest(),
            "dimensione": len(dati_tar),
        }
    (base / "version.json").write_text(
        json.dumps(dati, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    return base, dati, zip_path, tar_path


class TestGateReleaseLinux(unittest.TestCase):
    def _problemi(self, base):
        return aggiornamenti.verifica_release_linux(base)

    def test_gate_ok_e_compatibilita_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "Release"
            _release_finta(base)
            self.assertEqual(self._problemi(base), [])
            # il gate Windows ignora la sezione linux-x86_64 in piu'
            self.assertEqual(aggiornamenti.verifica_release(base), [])

    def test_gate_problemi_versione_url_assenza_sha_dim(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "Release"
            _release_finta(base)
            dati = json.loads((base / "version.json").read_text(
                encoding="utf-8"))
            # versione diversa nella sezione
            dati2 = json.loads(json.dumps(dati))
            dati2["linux-x86_64"]["pacchetto"] = (
                "https://github.com/Strugiss/TRILogos/releases/latest/download/"
                "TRILogos_9.9.9_linux_x86_64.tar.gz")
            (base / "version.json").write_text(json.dumps(dati2),
                                               encoding="utf-8")
            problemi = self._problemi(base)
            self.assertTrue(any("URL pacchetto linux" in p for p in problemi))
            # sezione assente
            dati3 = json.loads(json.dumps(dati))
            dati3.pop("linux-x86_64")
            (base / "version.json").write_text(json.dumps(dati3),
                                               encoding="utf-8")
            self.assertTrue(self._problemi(base))
            # versione top-level diversa
            dati4 = json.loads(json.dumps(dati))
            dati4["versione"] = "3.1.0"
            (base / "version.json").write_text(json.dumps(dati4),
                                               encoding="utf-8")
            problemi = self._problemi(base)
            self.assertTrue(any("versione" in p for p in problemi))
            # sha e dimensione errati
            dati5 = json.loads(json.dumps(dati))
            dati5["linux-x86_64"]["sha256"] = "0" * 64
            dati5["linux-x86_64"]["dimensione"] = 123
            (base / "version.json").write_text(json.dumps(dati5),
                                               encoding="utf-8")
            problemi = self._problemi(base)
            self.assertTrue(any("sha256 tar" in p for p in problemi))
            self.assertTrue(any("dimensione tar" in p for p in problemi))
            # version.json assente
            (base / "version.json").unlink()
            self.assertTrue(self._problemi(base))

    def test_gate_tar_assente_e_contenuto_non_valido(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "Release"
            _release_finta(base)
            tar_path = base / "TRILogos_3.2.0_linux_x86_64.tar.gz"
            tar_path.unlink()
            problemi = self._problemi(base)
            self.assertTrue(any("assente" in p for p in problemi))
        # tar con extra / mancante / directory / symlink / permessi errati
        for etichetta, kwargs in (
                ("extra", None),
                ("permessi", {"modo_eseguibili": 0o644})):
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp) / "Release"
                base.mkdir()
                _release_finta(base)
                tar_path = base / "TRILogos_3.2.0_linux_x86_64.tar.gz"
                if etichetta == "extra":
                    voci = _voci_standard(extra=[_membro("evil.txt", b"x")])
                else:
                    voci = []
                    for nome in FILE_ATTESI_LINUX:
                        dati = ("nuovo " + nome).encode("utf-8")
                        voci.append(_membro(
                            nome, dati,
                            mode=0o644 if nome in ESEGUIBILI_LINUX else 0o644))
                _tar_voci(tar_path, voci)
                dati = json.loads((base / "version.json").read_text(
                    encoding="utf-8"))
                corpo = tar_path.read_bytes()
                dati["linux-x86_64"]["sha256"] = hashlib.sha256(
                    corpo).hexdigest()
                dati["linux-x86_64"]["dimensione"] = len(corpo)
                (base / "version.json").write_text(json.dumps(dati),
                                                   encoding="utf-8")
                problemi = self._problemi(base)
                self.assertTrue(problemi, etichetta)
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "Release"
            _release_finta(base)
            tar_path = base / "TRILogos_3.2.0_linux_x86_64.tar.gz"
            sym = _membro("README.md", tipo=tarfile.SYMTYPE,
                          linkname="config.json", mode=0o777)
            voci = _voci_standard(esclusi=("README.md",),
                                  sostituiti={"README.md": [sym]})
            directory = _membro("sub", tipo=tarfile.DIRTYPE, mode=0o755)
            voci.append(directory)
            _tar_voci(tar_path, voci)
            dati = json.loads((base / "version.json").read_text(
                encoding="utf-8"))
            corpo = tar_path.read_bytes()
            dati["linux-x86_64"]["sha256"] = hashlib.sha256(
                corpo).hexdigest()
            dati["linux-x86_64"]["dimensione"] = len(corpo)
            (base / "version.json").write_text(json.dumps(dati),
                                               encoding="utf-8")
            problemi = self._problemi(base)
            self.assertTrue(any("directory" in p for p in problemi))
            self.assertTrue(any("non valido" in p for p in problemi))


# ---- helper GUI e i18n ----

class TestHelperGUI(unittest.TestCase):
    def test_font_famiglia_e_costanti(self):
        labgui = _labgui()
        with unittest.mock.patch.object(
                labgui, "os", SimpleNamespace(name="nt")):
            self.assertEqual(labgui.font_famiglia(), "Segoe UI")
            self.assertEqual(labgui.font_famiglia(mono=True), "Consolas")
        with unittest.mock.patch.object(
                labgui, "os", SimpleNamespace(name="posix")):
            self.assertEqual(labgui.font_famiglia(), "DejaVu Sans")
            self.assertEqual(labgui.font_famiglia(mono=True),
                             "DejaVu Sans Mono")
        self.assertEqual(labgui.FONT, (labgui.font_famiglia(), 10))
        self.assertEqual(labgui.FONT_B,
                         (labgui.font_famiglia(), 10, "bold"))
        self.assertEqual(labgui.FONT_H,
                         (labgui.font_famiglia(), 11, "bold"))
        sorgente_gui = (BASE_DIR / "gui.py").read_text(encoding="utf-8")
        self.assertNotIn('"Segoe UI"', sorgente_gui)
        self.assertNotIn('"Consolas"', sorgente_gui)
        sorgente_rounded = (BASE_DIR / "rounded.py").read_text(
            encoding="utf-8")
        self.assertNotIn('family="Segoe UI"', sorgente_rounded)
        # D-LX1: rounded usa il Font di misura condiviso di labgui
        self.assertIn("font_misura", sorgente_rounded)
        self.assertNotIn("tkfont.Font", sorgente_rounded)

    def test_rotella_e_nome_file_modello(self):
        mod = _gui()
        self.assertEqual(mod._rotella(SimpleNamespace(num=4)), -1)
        self.assertEqual(mod._rotella(SimpleNamespace(num=5)), 1)
        self.assertEqual(mod._rotella(SimpleNamespace(delta=120)), -1)
        self.assertEqual(mod._rotella(SimpleNamespace(delta=-120)), 1)
        self.assertEqual(
            mod._nome_file_modello(r"C:\modelli\qwen2.5-3b.gguf"),
            "qwen2.5-3b.gguf")
        self.assertEqual(
            mod._nome_file_modello("/home/u/.local/share/TRILogos/modelli/"
                                   "qwen.gguf"),
            "qwen.gguf")
        self.assertEqual(mod._nome_file_modello(""), "")
        self.assertEqual(mod._nome_file_modello(None), "")

    def test_apri_nel_file_manager_nt_e_posix(self):
        mod = _gui()
        startfile = unittest.mock.Mock()
        with unittest.mock.patch.object(
                mod, "os", SimpleNamespace(name="nt", startfile=startfile)):
            self.assertTrue(mod._apri_nel_file_manager("/tmp/cartella"))
        startfile.assert_called_once_with("/tmp/cartella")
        popen = unittest.mock.Mock()
        finto_sub = SimpleNamespace(Popen=popen, DEVNULL=subprocess.DEVNULL)
        with unittest.mock.patch.object(
                mod, "os", SimpleNamespace(name="posix")), \
                unittest.mock.patch.object(mod, "subprocess", finto_sub):
            self.assertTrue(mod._apri_nel_file_manager("/tmp/cartella"))
        popen.assert_called_once_with(
            ["xdg-open", "/tmp/cartella"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
        # errore xdg-open -> fallback webbrowser.open
        popen2 = unittest.mock.Mock(side_effect=OSError("xdg-open assente"))
        finto_sub2 = SimpleNamespace(Popen=popen2, DEVNULL=subprocess.DEVNULL)
        browser = SimpleNamespace(open=unittest.mock.Mock(return_value=True))
        with unittest.mock.patch.object(
                mod, "os", SimpleNamespace(name="posix")), \
                unittest.mock.patch.object(mod, "subprocess", finto_sub2), \
                unittest.mock.patch.object(mod, "webbrowser", browser):
            self.assertTrue(mod._apri_nel_file_manager("/tmp/cartella"))
        browser.open.assert_called_once_with("/tmp/cartella")

    def test_imposta_icona_nt_e_posix(self):
        mod = _gui()
        finestra = SimpleNamespace(iconbitmap=unittest.mock.Mock(),
                                   iconphoto=unittest.mock.Mock())
        with unittest.mock.patch.object(
                mod, "os", SimpleNamespace(name="nt")), \
                unittest.mock.patch.object(
                    mod.percorsi, "resource_path",
                    return_value="/app/icona_trilogos.ico"):
            mod._imposta_icona(finestra)
        self.assertEqual(finestra.iconbitmap.call_count, 2)
        self.assertFalse(finestra.iconphoto.called)
        immagine = object()
        fabbrica = unittest.mock.Mock(return_value=immagine)
        finestra2 = SimpleNamespace(iconbitmap=unittest.mock.Mock(),
                                    iconphoto=unittest.mock.Mock())
        with unittest.mock.patch.object(
                mod, "os", SimpleNamespace(name="posix")), \
                unittest.mock.patch.object(
                    mod.percorsi, "resource_path",
                    return_value="/app/icona_trilogos.png") as rp, \
                unittest.mock.patch.object(
                    mod, "tk", SimpleNamespace(PhotoImage=fabbrica)):
            mod._imposta_icona(finestra2)
        rp.assert_called_once_with("icona_trilogos.png")
        fabbrica.assert_called_once_with(file="/app/icona_trilogos.png")
        finestra2.iconphoto.assert_called_once_with(True, immagine)
        self.assertFalse(finestra2.iconbitmap.called)
        self.assertIs(finestra2._icona_photo, immagine)

    def test_suggerimento_installazione_posix_e_nt(self):
        mod = _gui()
        with unittest.mock.patch.object(
                mod, "os", SimpleNamespace(name="posix")):
            testo_ollama = mod._suggerimento_installazione(
                "ollama", mod.LOCALI_INFO["ollama"])
            testo_lm = mod._suggerimento_installazione(
                "lmstudio", mod.LOCALI_INFO["lmstudio"])
            testo_jan = mod._suggerimento_installazione(
                "jan", mod.LOCALI_INFO["jan"])
        self.assertIn("Terminale: curl -fsSL https://ollama.com/install.sh | sh",
                      testo_ollama)
        self.assertNotIn("winget", testo_ollama)
        self.assertNotIn("menu Start", testo_ollama)
        self.assertEqual(testo_lm, "Scarica da https://lmstudio.ai")
        self.assertEqual(testo_jan, "Scarica da https://jan.ai")
        with unittest.mock.patch.object(
                mod, "os", SimpleNamespace(name="nt")):
            testo_nt = mod._suggerimento_installazione(
                "ollama", mod.LOCALI_INFO["ollama"])
        self.assertEqual(
            testo_nt,
            "Installa: ollama.com/download  o  "
            "winget install Ollama.Ollama")

    def test_pacchetto_agg_linux_e_fallback(self):
        mod = _gui()
        linux = InfoPiattaforma(
            pacchetto="https://github.com/x/tar.gz",
            pacchetto_riserva="https://n47lab.altervista.org/x/tar.gz",
            sha256="d" * 64, dimensione=777777)
        info = InfoVersione(
            versione="3.3.0", data="2026-12-19",
            pacchetto="https://github.com/x/zip", pacchetto_riserva=
            "https://n47lab.altervista.org/x/zip",
            sha256="e" * 64, dimensione=111111, note="n", linux=linux)
        with unittest.mock.patch.object(
                mod, "piattaforma_pacchetto", return_value="linux-x86_64"):
            self.assertIs(mod._pacchetto_agg(info), linux)
        with unittest.mock.patch.object(
                mod, "piattaforma_pacchetto", return_value="windows"):
            pacchetto = mod._pacchetto_agg(info)
            self.assertEqual(pacchetto.dimensione, 111111)
            self.assertEqual(pacchetto.sha256, "e" * 64)
        # fallback difensivo: linux senza sezione -> 7 campi
        senza = InfoVersione(
            versione="3.3.0", data="2026-12-19",
            pacchetto="https://github.com/x/zip", pacchetto_riserva=
            "https://n47lab.altervista.org/x/zip",
            sha256="e" * 64, dimensione=111111, note="n")
        with unittest.mock.patch.object(
                mod, "piattaforma_pacchetto", return_value="linux-x86_64"):
            pacchetto = mod._pacchetto_agg(senza)
        self.assertEqual(pacchetto.dimensione, 111111)

    def test_i18n_nuove_chiavi_7_lingue(self):
        mod = _gui()
        nuove = ("agg_pronto_testo_linux", "agg_pronto_manuale_linux",
                 "agg_esito_errore_linux", "agg_stato_pacchetto_assente",
                 "agg_err_piattaforma")
        for lingua in _LINGUE:
            for chiave in nuove:
                self.assertIn(chiave, mod._AGG_TESTI[lingua],
                              (lingua, chiave))
                self.assertIn(chiave, mod.TESTI[lingua], (lingua, chiave))
        # i testi Windows esistenti restano invariati (citano TRILogos.exe)
        for lingua in _LINGUE:
            self.assertIn("TRILogos.exe", mod._AGG_TESTI[lingua][
                "agg_pronto_manuale"])
        it = mod.TESTI["it"]
        self.assertIn("Aggiornamenti/3.3.0/", it[
            "agg_pronto_testo_linux"].format(
                nuova="3.3.0", versione="3.3.0", backup="Aggiornamenti/x"))
        self.assertIn("avvia_trilogos.sh", it["agg_pronto_testo_linux"])
        self.assertIn("dati/", it["agg_pronto_manuale_linux"].format(
            cartella="/tmp/x"))
        self.assertIn("Aggiornamenti/", it[
            "agg_esito_errore_linux"].format(codice="x"))
        self.assertIn("Linux x86_64", it[
            "agg_stato_pacchetto_assente"].format(versione="3.3.0"))
        self.assertIn("piattaforma", it["agg_err_piattaforma"])

    def test_gui_dettaglio_progresso_e_stato_linux(self):
        mod = _gui()
        linux = InfoPiattaforma(
            pacchetto="https://github.com/Strugiss/TRILogos/releases/latest/"
                      "download/TRILogos_3.3.0_linux_x86_64.tar.gz",
            pacchetto_riserva="https://n47lab.altervista.org/trilogos/file/"
                             "TRILogos_3.3.0_linux_x86_64.tar.gz",
            sha256="c" * 64, dimensione=987654)
        info = InfoVersione(
            versione="3.3.0", data="2026-12-19",
            pacchetto=aggiornamenti.url_pacchetto_primario("3.3.0"),
            pacchetto_riserva=aggiornamenti.url_pacchetto_riserva("3.3.0"),
            sha256="b" * 64, dimensione=1234567,
            note="Nota Linux", linux=linux)
        app = _crea_app()
        try:
            with unittest.mock.patch.object(
                    mod, "piattaforma_pacchetto",
                    return_value="linux-x86_64"):
                app._apri_dettaglio_aggiornamento(info)
                testo = app._txt_dettaglio_agg.get("1.0", "end-1c")
                self.assertIn(formatta_dimensione_compat(987654), testo)
                self.assertIn("987654", testo)
                self.assertNotIn("1234567", testo)
                self.assertEqual(app._txt_sha_agg.get("1.0", "end-1c"),
                                 "c" * 64)
                self.assertIn(linux.pacchetto,
                              app._lbl_rete_agg.cget("text"))
                self.assertIn(linux.pacchetto_riserva,
                              app._lbl_rete_agg.cget("text"))
                app._agg_pulisci_finestra("_win_dettaglio_agg")
                with unittest.mock.patch.object(
                        mod.threading, "Thread", _ThreadNonParte):
                    app._avvia_download_aggiornamento(info)
                self.assertEqual(
                    int(float(app._barra_progresso_agg.cget("maximum"))),
                    987654)
                app._agg_pulisci_finestra("_win_progresso_agg")
                app._agg_in_corso = False
                app._agg_cancel = None
                # stato pacchetto_assente senza dialogo dettagli
                app._apri_aggiornamenti()
                senza = InfoVersione(
                    versione="3.3.0", data="2026-12-19",
                    pacchetto=info.pacchetto,
                    pacchetto_riserva=info.pacchetto_riserva,
                    sha256="b" * 64, dimensione=1234567, note="n")
                app._esito_controllo_aggiornamenti(EsitoControllo(
                    STATO_PACCHETTO_ASSENTE, mod.VERSIONE, senza))
                self.assertEqual(
                    app._finestra_agg._lbl_stato.cget("text"),
                    mod.TESTI["it"]["agg_stato_pacchetto_assente"].format(
                        versione="3.3.0"))
                self.assertIsNone(app._win_dettaglio_agg)
                app._agg_pulisci_finestra("_finestra_agg")
        finally:
            app.destroy()

    def test_gui_pronto_linux_e_esito_errore_linux(self):
        mod = _gui()
        info = InfoVersione(
            versione="3.3.0", data="2026-12-19",
            pacchetto=aggiornamenti.url_pacchetto_primario("3.3.0"),
            pacchetto_riserva=aggiornamenti.url_pacchetto_riserva("3.3.0"),
            sha256="b" * 64, dimensione=1234567, note="n")
        staging = Path(_radice_tmp()) / "staging_gui_linux"
        staging.mkdir(parents=True, exist_ok=True)
        esito_download = aggiornamenti.EsitoDownload(
            staging / "TRILogos_3.3.0_linux_x86_64.tar.gz",
            info.pacchetto, False)
        app = _crea_app()
        try:
            with unittest.mock.patch.object(
                    mod, "piattaforma_pacchetto",
                    return_value="linux-x86_64"), \
                    unittest.mock.patch.object(
                        mod, "in_eseguibile", return_value=True):
                app._apri_pronto_aggiornamento(info, esito_download, staging)
            testo = app._txt_pronto_agg.get("1.0", "end-1c")
            self.assertIn("Aggiornamenti/3.3.0/", testo)
            self.assertIn("avvia_trilogos.sh", testo)
            self.assertIn("backup_3.2.0_", testo)
            self.assertIsNotNone(app._btn_riavvia_agg)
            app._agg_pulisci_finestra("_win_pronto_agg")
            with unittest.mock.patch.object(
                    mod, "piattaforma_pacchetto",
                    return_value="linux-x86_64"), \
                    unittest.mock.patch.object(
                        mod, "in_eseguibile", return_value=False):
                app._apri_pronto_aggiornamento(info, esito_download, staging)
            testo2 = app._txt_pronto_agg.get("1.0", "end-1c")
            self.assertIn(str(staging), testo2)
            self.assertIn("./avvia_trilogos.sh", testo2)
            self.assertIsNotNone(app._btn_apri_cartella_agg)
            app._agg_pulisci_finestra("_win_pronto_agg")
            # esito errore su Linux usa agg_esito_errore_linux
            with unittest.mock.patch.object(
                    mod, "piattaforma_pacchetto",
                    return_value="linux-x86_64"), \
                    unittest.mock.patch.object(
                        mod.messagebox, "showerror") as errore:
                app._mostra_esito_aggiornamento({
                    "esito": "errore", "versione": "3.3.0",
                    "da": "3.2.0", "errore": "rollback_fallito"})
            self.assertEqual(errore.call_count, 1)
            self.assertEqual(
                errore.call_args[0][1],
                mod.TESTI["it"]["agg_esito_errore_linux"].format(
                    codice=mod.TESTI["it"][
                        "agg_esito_codice_rollback_fallito"]))
        finally:
            app.destroy()
            shutil.rmtree(staging, ignore_errors=True)

    def test_gui_applica_linux_ambiente_e_script(self):
        mod = _gui()
        from core import percorsi
        info = InfoVersione(
            versione="3.3.0", data="2026-12-19",
            pacchetto=aggiornamenti.url_pacchetto_primario("3.3.0"),
            pacchetto_riserva=aggiornamenti.url_pacchetto_riserva("3.3.0"),
            sha256="b" * 64, dimensione=1234567, note="n")
        cartella = Path(percorsi.cartella_dati()) / "Aggiornamenti"
        staging = cartella / "3.3.0"
        shutil.rmtree(cartella, ignore_errors=True)
        staging.mkdir(parents=True)
        for nome in FILE_ATTESI_LINUX:
            (staging / nome).write_bytes(b"nuovo")
        esito_download = aggiornamenti.EsitoDownload(
            cartella / "TRILogos_3.3.0_linux_x86_64.tar.gz",
            info.pacchetto, False)
        app = _crea_app()
        try:
            with unittest.mock.patch.object(
                    mod, "piattaforma_pacchetto",
                    return_value="linux-x86_64"), \
                    unittest.mock.patch.object(
                        mod._motore.runner_llama, "attivo",
                        return_value=False), \
                    unittest.mock.patch.object(
                        mod, "prepara_script_aggiornamento") as prep, \
                    unittest.mock.patch.object(
                        mod, "avvia_script_aggiornamento") as avvia, \
                    unittest.mock.patch.object(app, "after") as after:
                app._applica_aggiornamento(info, esito_download, staging)
                self.assertEqual(prep.call_count, 1)
                self.assertEqual(avvia.call_count, 1)
                self.assertTrue(after.called)
            kwargs_prep = prep.call_args.kwargs
            self.assertEqual(kwargs_prep.get("piattaforma"), "linux-x86_64")
            self.assertEqual(Path(prep.call_args.args[4]).name,
                             "applica_aggiornamento.sh")
            ambiente = avvia.call_args.args[1]
            self.assertEqual(ambiente["TL_TAR"], str(esito_download.percorso))
            self.assertNotIn("TL_ZIP", ambiente)
            self.assertTrue(ambiente["TL_EXE"].endswith(
                "avvia_trilogos.sh"))
            self.assertEqual(ambiente["TL_PID"], str(os.getpid()))
            self.assertEqual(ambiente["TL_PID_GENITORE"], str(os.getppid()))
            self.assertEqual(avvia.call_args.kwargs.get("piattaforma"),
                             "linux-x86_64")
        finally:
            app.destroy()
            shutil.rmtree(cartella, ignore_errors=True)


def formatta_dimensione_compat(byte):
    return aggiornamenti.formatta_dimensione(byte, "it")


def _crea_app(lingua="it"):
    mod = _gui()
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


# ---- packaging linux ----

class TestPackagingLinux(unittest.TestCase):
    def _testo(self, nome):
        return (BASE_DIR / "packaging" / "linux" / nome).read_text(
            encoding="utf-8")

    def test_spec_onefile_gui_datas_esclusi(self):
        spec = self._testo("TRILogos.spec")
        self.assertIn('name="TRILogos"', spec)
        self.assertIn("console=False", spec)
        self.assertIn("upx=False", spec)
        self.assertNotIn("icon=", spec)
        self.assertIn("config.json", spec)
        self.assertIn("icona_trilogos.ico", spec)
        self.assertIn("icona_trilogos.png", spec)
        self.assertIn('collect_submodules("core")', spec)
        self.assertIn('collect_submodules("LabGUI")', spec)
        for hidden in ('"rounded"', '"labgui"', '"pypdf"'):
            self.assertIn(hidden, spec)
        for escluso in ("psutil", "PIL", "numpy", "torch"):
            self.assertIn(escluso, spec)
        self.assertIn("Analysis(", spec)

    def test_script_launcher_desktop_e_installer(self):
        avvia = self._testo("avvia_trilogos.sh")
        avvia.encode("ascii")
        self.assertNotIn("\r", avvia)
        self.assertTrue(avvia.startswith("#!/bin/sh\n"))
        for atteso in ("exec ./TRILogos \"$@\"", "chmod +x",
                       "llama.cpp/llama-server", "python3",
                       "import tkinter, requests", "exec python3 ./gui.py",
                       "sudo apt install python3-tk python3-requests"):
            self.assertIn(atteso, avvia)
        desktop = self._testo("trilogos.desktop")
        for atteso in ("[Desktop Entry]", "Type=Application",
                       "Name=TRILogos", "Exec=@EXEC@", "Path=@CARTELLA@",
                       "Icon=@ICONA@", "Terminal=false",
                       "Categories=Utility;Chat;", "StartupNotify=true"):
            self.assertIn(atteso, desktop)
        installa = self._testo("installa_trilogos_desktop.sh")
        installa.encode("ascii")
        self.assertNotIn("\r", installa)
        self.assertTrue(installa.startswith("#!/bin/sh\n"))
        for atteso in ("--rimuovi", "$HOME/.local/share/applications",
                       "trilogos.desktop", "@EXEC@", "@CARTELLA@",
                       "@ICONA@", "update-desktop-database", "chmod 644",
                       "avvia_trilogos.sh", "icona_trilogos.png"):
            self.assertIn(atteso, installa)

    def test_leggimi_linux_sezioni_obbligatorie(self):
        testo = (BASE_DIR / "packaging" / "linux" / "LEGGIMI_Linux.txt"
                 ).read_bytes()
        self.assertFalse(testo.startswith(b"\xef\xbb\xbf"))
        testo = testo.decode("utf-8")
        for atteso in ("1. AVVIO", "2. REQUISITI", "3. MOTORE INTERNO",
                       "4. DATI", "5. AGGIORNAMENTO", "6. PRIVACY",
                       "7. RISOLUZIONE PROBLEMI", "8. DIFFERENZE DA WINDOWS",
                       "avvia_trilogos.sh", "installa_trilogos_desktop.sh",
                       "TRILOGOS_LLAMA_DIR", "~/.local/share/TRILogos",
                       "dati/", "llama.cpp/", "xdg-open", "SHA-256"):
            self.assertIn(atteso, testo)

    def test_estrai_icona_png_256(self):
        with tempfile.TemporaryDirectory() as tmp:
            uscita = Path(tmp) / "icona.png"
            proc = subprocess.run(
                [sys.executable,
                 str(BASE_DIR / "packaging" / "linux" / "estrai_icona.py"),
                 str(uscita)],
                capture_output=True, timeout=30)
            self.assertEqual(proc.returncode, 0,
                             proc.stdout + proc.stderr)
            dati = uscita.read_bytes()
            self.assertEqual(dati[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(dati[12:16], b"IHDR")
            larghezza, altezza = struct.unpack_from(">II", dati, 16)
            self.assertEqual((larghezza, altezza), (256, 256))
            self.assertGreater(len(dati), 1000)
            # ICO non valido -> exit != 0
            cattivo = Path(tmp) / "cattivo.ico"
            cattivo.write_bytes(b"non un ico")
            sys.path.insert(0, str(BASE_DIR / "packaging" / "linux"))
            try:
                import estrai_icona
                with self.assertRaises(ValueError):
                    estrai_icona.estrai_png(str(cattivo),
                                            str(Path(tmp) / "x.png"))
            finally:
                sys.path.pop(0)

    def test_assemble_portable_riferimenti(self):
        script = self._testo("assemble_portable.sh")
        script.encode("ascii")
        self.assertNotIn("\r", script)
        self.assertTrue(script.startswith("#!/bin/sh\n"))
        self.assertIn("verifica_release_linux", script)
        self.assertIn("linux-x86_64", script)
        self.assertIn("dist_linux", script)
        self.assertIn("Release/version.json", script)
        self.assertIn("sha256", script)
        for nome in FILE_ATTESI_LINUX:
            self.assertIn(nome, script)
        self.assertIn("0o755", script)
        self.assertIn("0o644", script)
        self.assertIn("gzip.GzipFile", script)
        self.assertIn("mtime=0", script)

    def test_documentazione_menziona_linux(self):
        for nome in ("README.md", "CHANGELOG.md", "AGENTS.md"):
            testo = (BASE_DIR / nome).read_text(encoding="utf-8")
            self.assertIn("Linux", testo, nome)


if __name__ == "__main__":
    unittest.main(verbosity=2)
