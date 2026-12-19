# TRILogos 3.2.0 - test di regressione della sanitizzazione (PA-22)
"""La sanitizzazione NON deve distruggere l'indentazione del codice.

Bug trovato nel collaudo GUI: `_sanifica` collassava spazi e tab con
`re.sub(r"[ \\t]+", " ", t)`, trasformando il codice generato in
`IndentationError`. Il fix normalizza solo gli spazi INTERNI alla riga.

Autosufficiente (PA-22): la fixture di codice indentato e' INLINE nel test,
non dipende da file gitignored. Il controllo sul file reale del collaudo,
se esiste, resta opzionale e NON fallente.

Uso: python Test\\test_sanifica.py
"""
import os
import py_compile
import sys
import tempfile

if sys.stdout is not None:
    sys.stdout.reconfigure(encoding="utf-8")
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
from core.canale import _sanifica  # noqa: E402

FALLITI = []

# Fixture inline: classe con __init__, corpo annidato, if/for, stringhe con
# spazi multipli interni (devono normalizzarsi senza toccare l'indentazione).
CODICE_REALE = '''class Blocco:
    def __init__(self, testo):
        self.testo = testo
        self.righe = testo.splitlines()

    def conta(self):
        totale = 0
        for riga in self.righe:
            if riga.strip():
                totale += 1
        return totale

    def etichetta(self):
        messaggio = "blocco    pronto    all'uso"
        return messaggio
'''


def controlla(nome, condizione, dettaglio=""):
    print(f"  [{'OK' if condizione else 'FALLITO'}] {nome}"
          + (f" - {dettaglio}" if dettaglio else ""))
    if not condizione:
        FALLITI.append(nome)


def _compila(codice):
    """True se il codice compila (py_compile su file temporaneo rimosso)."""
    fd, tmp = tempfile.mkstemp(suffix=".py")
    os.close(fd)
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(codice)
        py_compile.compile(tmp, doraise=True)
        return True, ""
    except Exception as e:
        return False, str(e)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def main():
    print("Test sanitizzazione (indentazione)")
    codice = "class A:\n    def f(self):\n        return 1\n"
    controlla("indentazione del codice preservata",
              _sanifica(codice) == codice.strip(),
              repr(_sanifica(codice)))
    controlla("spazi interni normalizzati",
              _sanifica("ciao    mondo") == "ciao mondo",
              repr(_sanifica("ciao    mondo")))
    controlla("indentazione delle righe successive preservata",
              _sanifica("class A:\n    def f(self):\n        return 1")
              == "class A:\n    def f(self):\n        return 1")
    controlla("prima riga senza spazi (strip storico)",
              _sanifica("    ciao") == "ciao",
              repr(_sanifica("    ciao")))
    controlla("righe vuote conservate", "\n\n" in _sanifica("a\n\n\nb"))

    # Fixture inline (sempre presente, anche su clone pulito): il finale
    # resta indentato e compilabile.
    pulito = _sanifica(CODICE_REALE)
    controlla("fixture inline: def __init__ e corpo annidato ancora indentati",
              "    def __init__" in pulito
              and "\n        for riga in self.righe:" in pulito
              and "\n            if riga.strip():" in pulito)
    ok, dettaglio = _compila(pulito)
    controlla("fixture inline: compila dopo la sanitizzazione", ok, dettaglio)

    # Controllo OPZIONALE sul file reale del collaudo (gitignored): se esiste
    # viene verificato e riportato, ma NON entra in FALLITI (PA-22).
    raw_path = os.path.join(BASE, "Test", "collaudi", "2026-12-01_GUI_TRILogos",
                            "programmi", "notepad_raw.py")
    if os.path.isfile(raw_path):
        try:
            with open(raw_path, encoding="utf-8") as f:
                raw = f.read()
            pulito_reale = _sanifica(raw)
            ok_reale, dettaglio_reale = _compila(pulito_reale)
            print(f"  [info] file reale presente: def __init__ indentato="
                  f"{'    def __init__' in pulito_reale}, "
                  f"compila={ok_reale}"
                  + (f" ({dettaglio_reale})" if dettaglio_reale else ""))
        except Exception as e:
            print(f"  [info] file reale non leggibile: {e}")
    else:
        print("  [info] file reale del collaudo assente (controllo opzionale saltato)")

    print(f"\nEsito: {'PASS' if not FALLITI else 'FALLITI ' + ', '.join(FALLITI)}")
    return 0 if not FALLITI else 1


if __name__ == "__main__":
    sys.exit(main())
