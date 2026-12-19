# TRILogos 3.2.0 - test di core/percorsi.py (portable-first, PA-4/PA-5)
"""Verifica deterministica di `core.percorsi`: da sorgente i percorsi restano
quelli storici (radice progetto); da congelato i dati stanno in `dati` accanto
all'exe (fallback %LOCALAPPDATA%\\TRILogos); override TRILOGOS_HOME; semina del
solo config.json (atomica, validata come dict JSON, mai sovrascritta);
resource_path (bundle prima, poi accanto all'exe, poi radice sorgente).

Tutti i casi girano in cartelle temporanee (tempfile); nessun file utente
reale viene modificato e nessuna rete viene usata.

Uso: python Test\test_percorsi.py
"""
import json
import os
import sys
import tempfile
import unittest
import unittest.mock
from contextlib import contextmanager
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
RADICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RADICE))

from core import percorsi  # noqa: E402


@contextmanager
def ambiente(**valori):
    """Imposta (o rimuove, con None) variabili d'ambiente e le ripristina.
    Se e' indicato LOCALAPPDATA e manca XDG_DATA_HOME, isola anche
    XDG_DATA_HOME accanto (POSIX: mai la home reale nei test)."""
    if "LOCALAPPDATA" in valori and "XDG_DATA_HOME" not in valori:
        locale = valori.get("LOCALAPPDATA")
        if locale:
            valori["XDG_DATA_HOME"] = os.path.join(
                os.path.dirname(str(locale)), "xdg")
        else:
            valori["XDG_DATA_HOME"] = None
    vecchie = {chiave: os.environ.get(chiave) for chiave in valori}
    for chiave, valore in valori.items():
        if valore is None:
            os.environ.pop(chiave, None)
        else:
            os.environ[chiave] = str(valore)
    try:
        yield
    finally:
        for chiave, valore in vecchie.items():
            if valore is None:
                os.environ.pop(chiave, None)
            else:
                os.environ[chiave] = valore


@contextmanager
def congelato(eseguibile, meipass=None):
    """Simula la build PyInstaller: sys.frozen True, sys.executable all'exe
    (e sys._MEIPASS se indicato). Ripristina tutto all'uscita."""
    with unittest.mock.patch.object(sys, "frozen", True, create=True), \
            unittest.mock.patch.object(sys, "executable", str(eseguibile)):
        if meipass is None:
            yield
        else:
            with unittest.mock.patch.object(
                    sys, "_MEIPASS", str(meipass), create=True):
                yield


def _stesso(a, b):
    return os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(
        os.path.abspath(str(b)))


class TestDaSorgente(unittest.TestCase):
    def test_percorsi_storici_invariati(self):
        with tempfile.TemporaryDirectory() as tmp, ambiente(
                TRILOGOS_HOME=None, LOCALAPPDATA=str(Path(tmp) / "local")):
            self.assertFalse(percorsi.congelata())
            self.assertTrue(_stesso(percorsi.cartella_programma(), RADICE))
            self.assertTrue(_stesso(percorsi.cartella_dati(), RADICE))
            for nome in ("config.json", "stato.json", "timeline.json",
                         "clienti.json", "sessioni"):
                self.assertTrue(_stesso(
                    percorsi.percorso_dati(nome), RADICE / nome), nome)
            # cartella_utente da sorgente punta alla radice storica; il test
            # isola makedirs per non creare 'sessioni/' nel progetto (D-LX5)
            with unittest.mock.patch(
                    "core.percorsi.os.makedirs") as makedirs:
                self.assertTrue(_stesso(
                    percorsi.cartella_utente("sessioni"),
                    RADICE / "sessioni"))
                makedirs.assert_any_call(
                    os.path.join(str(RADICE), "sessioni"), exist_ok=True)
            # da sorgente NON si semina nulla (il config.json e' quello vero)
            self.assertEqual(
                percorsi.percorso_dati("config.json"),
                os.path.join(str(RADICE), "config.json"))

    def test_override_trilogos_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            home = tmp / "home_personalizzata"
            with ambiente(TRILOGOS_HOME=str(home),
                          LOCALAPPDATA=str(tmp / "local")):
                self.assertFalse(home.exists())
                self.assertTrue(_stesso(percorsi.cartella_dati(), home))
                self.assertTrue(home.is_dir())
                self.assertTrue(_stesso(
                    percorsi.percorso_dati("config.json"),
                    home / "config.json"))
                # da sorgente l'override NON semina il config.json
                self.assertFalse((home / "config.json").exists())
                self.assertTrue(_stesso(
                    percorsi.cartella_utente("sessioni"), home / "sessioni"))
                self.assertTrue((home / "sessioni").is_dir())
            # override non scrivibile (e' un file): si torna alla radice
            blocco = tmp / "non_una_cartella"
            blocco.write_text("x", encoding="utf-8")
            with ambiente(TRILOGOS_HOME=str(blocco),
                          LOCALAPPDATA=str(tmp / "local")):
                self.assertTrue(_stesso(percorsi.cartella_dati(), RADICE))

    def test_scrivibile_mai_eccezioni(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            self.assertTrue(percorsi._scrivibile(str(tmp / "nuova")))
            self.assertTrue((tmp / "nuova").is_dir())
            file_blocco = tmp / "file"
            file_blocco.write_text("x", encoding="utf-8")
            self.assertFalse(percorsi._scrivibile(str(file_blocco)))
            self.assertEqual(list(tmp.glob(".trilogos_prova_*")), [])


class TestCongelato(unittest.TestCase):
    def _exe(self, base: Path) -> Path:
        cartella = base / "programma"
        cartella.mkdir(parents=True, exist_ok=True)
        exe = cartella / "TRILogos.exe"
        exe.write_bytes(b"exe finta")
        return exe

    def test_cartella_dati_accanto_all_exe(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            exe = self._exe(tmp)
            with ambiente(TRILOGOS_HOME=None,
                          LOCALAPPDATA=str(tmp / "local")), congelato(exe):
                self.assertTrue(percorsi.congelata())
                self.assertTrue(_stesso(
                    percorsi.cartella_programma(), exe.parent))
                self.assertTrue(_stesso(
                    percorsi.cartella_dati(), exe.parent / "dati"))
                self.assertTrue((exe.parent / "dati").is_dir())
                self.assertTrue(_stesso(
                    percorsi.cartella_utente("sessioni"),
                    exe.parent / "dati" / "sessioni"))
                self.assertTrue((exe.parent / "dati" / "sessioni").is_dir())
                # override TRILOGOS_HOME vince anche da congelato
                home = tmp / "home"
                with ambiente(TRILOGOS_HOME=str(home)):
                    self.assertTrue(_stesso(
                        percorsi.cartella_dati(), home))
                    self.assertTrue(home.is_dir())
                    self.assertFalse((exe.parent / "dati" / "stato.json").exists())

    def test_fallback_localappdata_se_dati_non_scrivibile(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            exe = self._exe(tmp)
            # un FILE chiamato "dati" impedisce la cartella accanto all'exe
            (exe.parent / "dati").write_bytes(b"blocco")
            locale = tmp / "local"
            with ambiente(TRILOGOS_HOME=None, LOCALAPPDATA=str(locale)), \
                    congelato(exe):
                # fallback: %LOCALAPPDATA%\TRILogos su Windows,
                # $XDG_DATA_HOME/TRILogos su POSIX (PL-2, PL-16)
                atteso = ((locale if os.name == "nt"
                           else tmp / "xdg") / "TRILogos")
                self.assertTrue(_stesso(percorsi.cartella_dati(), atteso))
                self.assertTrue(atteso.is_dir())
                self.assertTrue(_stesso(
                    percorsi.percorso_dati("stato.json"),
                    atteso / "stato.json"))
                self.assertTrue(_stesso(
                    percorsi.cartella_programma(), exe.parent))

    def test_semina_config_json_solo_se_manca(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            exe = self._exe(tmp)
            template = {"profili": {"Generico": {"A": "a", "B": "b"}},
                        "modelli": {"A": {"tipo": "ollama",
                                          "modello": "qwen2.5:3b"}}}
            (exe.parent / "config.json").write_text(
                json.dumps(template), encoding="utf-8")
            # robe private accanto all'exe: NON vanno seminate
            (exe.parent / ".env").write_text("OPENAI_API_KEY=x\n",
                                             encoding="utf-8")
            (exe.parent / "clienti.json").write_text("[]", encoding="utf-8")
            (exe.parent / "stato.json").write_text("{}", encoding="utf-8")
            (exe.parent / "timeline.json").write_text("{}", encoding="utf-8")
            (exe.parent / "sessioni").mkdir()
            (exe.parent / "sessioni" / "s.json").write_text(
                "{}", encoding="utf-8")
            with ambiente(TRILOGOS_HOME=None,
                          LOCALAPPDATA=str(tmp / "local")), congelato(exe):
                destinazione = percorsi.percorso_dati("config.json")
                self.assertTrue(_stesso(
                    destinazione, exe.parent / "dati" / "config.json"))
                with open(destinazione, encoding="utf-8") as f:
                    self.assertEqual(json.load(f), template)
                # nessun file temporaneo residuo della copia atomica
                self.assertEqual(
                    list((exe.parent / "dati").glob(".trilogos_*")), [])
                # gli altri nomi NON si seminano, anche se presenti accanto all'exe
                for nome in (".env", "clienti.json", "stato.json",
                             "timeline.json", "sessioni"):
                    percorso = percorsi.percorso_dati(nome)
                    self.assertTrue(_stesso(
                        percorso, exe.parent / "dati" / nome), nome)
                    self.assertFalse(os.path.exists(percorso), nome)
                # un config.json gia' presente NON si sovrascrive
                mio = {"scelto": "dall'utente"}
                with open(destinazione, "w", encoding="utf-8") as f:
                    json.dump(mio, f)
                (exe.parent / "config.json").write_text(
                    json.dumps({"altro": "template"}), encoding="utf-8")
                self.assertTrue(_stesso(
                    percorsi.percorso_dati("config.json"), destinazione))
                with open(destinazione, encoding="utf-8") as f:
                    self.assertEqual(json.load(f), mio)

    def test_template_non_valido_non_seminato(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            exe = self._exe(tmp)
            finta_radice = tmp / "radice_finta"
            finta_radice.mkdir()
            # 1) JSON che non e' un dict: rifiutato
            (exe.parent / "config.json").write_text(
                "[1, 2, 3]", encoding="utf-8")
            with ambiente(TRILOGOS_HOME=None,
                          LOCALAPPDATA=str(tmp / "local")), congelato(exe), \
                    unittest.mock.patch.object(
                        percorsi, "_radice_programma",
                        return_value=str(finta_radice)):
                destinazione = percorsi.percorso_dati("config.json")
                self.assertFalse(os.path.exists(destinazione))
                self.assertEqual(
                    list((exe.parent / "dati").glob(".trilogos_*")), [])
            # 2) JSON rotto accanto all'exe, template valido in _MEIPASS:
            #    la semina passa al bundle
            (exe.parent / "config.json").write_text("{rotto", encoding="utf-8")
            bundle = tmp / "bundle"
            bundle.mkdir()
            valido = {"profili": {"Generico": {"A": "x", "B": "y"}}}
            (bundle / "config.json").write_text(
                json.dumps(valido), encoding="utf-8")
            with ambiente(TRILOGOS_HOME=None,
                          LOCALAPPDATA=str(tmp / "local")), congelato(
                    exe, meipass=bundle), \
                    unittest.mock.patch.object(
                        percorsi, "_radice_programma",
                        return_value=str(finta_radice)):
                destinazione = percorsi.percorso_dati("config.json")
                with open(destinazione, encoding="utf-8") as f:
                    self.assertEqual(json.load(f), valido)
            # 3) nessun template valido in nessun candidato: niente file
            with tempfile.TemporaryDirectory() as tmp2:
                tmp2 = Path(tmp2)
                exe2 = self._exe(tmp2)
                finta2 = tmp2 / "radice_finta"
                finta2.mkdir()
                with ambiente(TRILOGOS_HOME=None,
                              LOCALAPPDATA=str(tmp2 / "local")), \
                        congelato(exe2), unittest.mock.patch.object(
                            percorsi, "_radice_programma",
                            return_value=str(finta2)):
                    destinazione = percorsi.percorso_dati("config.json")
                    self.assertFalse(os.path.exists(destinazione))

    def test_resource_path_bundle_prima_di_exe(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            exe = self._exe(tmp)
            bundle = tmp / "bundle"
            bundle.mkdir()
            (bundle / "icona_trilogos.ico").write_bytes(b"bundle")
            (exe.parent / "icona_trilogos.ico").write_bytes(b"exe")
            finta_radice = tmp / "radice"
            finta_radice.mkdir()
            (finta_radice / "icona_trilogos.ico").write_bytes(b"radice")
            with unittest.mock.patch.object(
                    percorsi, "_radice_programma",
                    return_value=str(finta_radice)):
                with congelato(exe, meipass=bundle):
                    self.assertTrue(_stesso(
                        percorsi.resource_path("icona_trilogos.ico"),
                        bundle / "icona_trilogos.ico"))
                    with open(percorsi.resource_path("icona_trilogos.ico"),
                              "rb") as f:
                        self.assertEqual(f.read(), b"bundle")
                with congelato(exe):
                    self.assertTrue(_stesso(
                        percorsi.resource_path("icona_trilogos.ico"),
                        exe.parent / "icona_trilogos.ico"))
                # senza bundle ne' accanto all'exe: radice sorgente
                vuoto = tmp / "vuoto"
                vuoto.mkdir()
                (vuoto / "TRILogos.exe").write_bytes(b"")
                with congelato(vuoto / "TRILogos.exe"):
                    self.assertTrue(_stesso(
                        percorsi.resource_path("icona_trilogos.ico"),
                        finta_radice / "icona_trilogos.ico"))
                # nome assente ovunque: percorso della radice (non solleva)
                self.assertTrue(_stesso(
                    percorsi.resource_path("non_esiste.bin"),
                    finta_radice / "non_esiste.bin"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
