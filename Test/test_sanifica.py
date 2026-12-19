# TRILogos 3.1.0 - test di regressione della sanitizzazione (collaudo 01/12/2026)
"""La sanitizzazione NON deve distruggere l'indentazione del codice.

Bug trovato nel collaudo GUI: `_sanifica` collassava spazi e tab con
`re.sub(r"[ \\t]+", " ", t)`, trasformando il codice generato in
`IndentationError`. Il fix normalizza solo gli spazi INTERNI alla riga.

Uso: python Test\test_sanifica.py
"""
import os
import py_compile
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8")
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
from core.canale import _sanifica  # noqa: E402

FALLITI = []


def controlla(nome, condizione, dettaglio=""):
    print(f"  [{'OK' if condizione else 'FALLITO'}] {nome}"
          + (f" - {dettaglio}" if dettaglio else ""))
    if not condizione:
        FALLITI.append(nome)


def main():
    print("Test sanitizzazione (indentazione)")
    codice = "class A:\n    def f(self):\n        return 1\n"
    controlla("indentazione del codice preservata", _sanifica(codice) == codice.strip(),
              repr(_sanifica(codice)))
    controlla("spazi interni normalizzati", _sanifica("ciao    mondo") == "ciao mondo",
              repr(_sanifica("ciao    mondo")))
    controlla("indentazione delle righe successive preservata",
              _sanifica("class A:\n    def f(self):\n        return 1")
              == "class A:\n    def f(self):\n        return 1")
    controlla("prima riga senza spazi (strip storico)", _sanifica("    ciao") == "ciao",
              repr(_sanifica("    ciao")))
    controlla("righe vuote conservate", "\n\n" in _sanifica("a\n\n\nb"))

    # Codice reale del collaudo: il finale deve restare compilabile.
    raw_path = os.path.join(BASE, "Test", "collaudi", "2026-12-01_GUI_TRILogos",
                            "programmi", "notepad_raw.py")
    if os.path.isfile(raw_path):
        with open(raw_path, encoding="utf-8") as f:
            raw = f.read()
        pulito = _sanifica(raw)
        controlla("notepad: def __init__ ancora indentato",
                  "    def __init__" in pulito)
        fd, tmp = tempfile.mkstemp(suffix=".py")
        os.close(fd)
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(pulito)
            py_compile.compile(tmp, doraise=True)
            ok, dettaglio = True, ""
        except Exception as e:
            ok, dettaglio = False, str(e)
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        controlla("notepad: compila dopo la sanitizzazione", ok, dettaglio)
    else:
        controlla("notepad_raw.py disponibile per la verifica", False, raw_path)

    print(f"\nEsito: {'PASS' if not FALLITI else 'FALLITI ' + ', '.join(FALLITI)}")
    return 0 if not FALLITI else 1


if __name__ == "__main__":
    sys.exit(main())
