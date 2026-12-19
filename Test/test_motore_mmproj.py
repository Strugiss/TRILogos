# TRILogos 3.2.0 - test di regressione ModelloMotore._mmproj (collaudo 19/12/2026)
"""Il metodo `ModelloMotore._mmproj` non deve essere ombreggiato da un
attributo d'istanza con lo stesso nome (D1 del collaudo 3.2.0): prima
`self._mmproj = None` in __init__ rendeva il metodo non chiamabile e
`_assicura_server` falliva con `TypeError: 'NoneType' object is not callable`.

Test offline: nessun modello reale, nessuna rete, nessun processo avviato
(runner e `trova_mmproj` sostituiti da finti e ripristinati in finally).

Uso: python Test\test_motore_mmproj.py
"""
import os
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8")
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
from core import motore  # noqa: E402

FALLITI = []


def controlla(nome, condizione, dettaglio=""):
    print(f"  [{'OK' if condizione else 'FALLITO'}] {nome}"
          + (f" - {dettaglio}" if dettaglio else ""))
    if not condizione:
        FALLITI.append(nome)


def main():
    print("Test regressione motore: _mmproj non ombreggiato")
    with tempfile.TemporaryDirectory(prefix="trilogos_test_mmproj_") as cartella:
        percorso_modello = os.path.join(cartella, "modello_finto.gguf")

        # 1. Il metodo resta un metodo: nessun attributo d'istanza lo ombreggia.
        m = motore.ModelloMotore(percorso_modello)
        controlla("metodo _mmproj chiamabile dopo __init__",
                  callable(m._mmproj), repr(m._mmproj))
        controlla("nessun attributo d'istanza '_mmproj'",
                  "_mmproj" not in m.__dict__, str(sorted(m.__dict__.keys())))
        controlla("cache in '_mmproj_percorso'",
                  m._mmproj_percorso is None, repr(m._mmproj_percorso))

        # 2. Senza mmproj nella cartella: None e cache a stringa vuota.
        controlla("_mmproj() senza proiettore restituisce None",
                  m._mmproj() is None, repr(m._mmproj()))
        controlla("_mmproj() memorizza la ricerca (stringa vuota)",
                  m._mmproj_percorso == "", repr(m._mmproj_percorso))

        # 3. Con mmproj (finto, funzione sostituita): restituisce il percorso
        #    e lo mette in cache senza ripetere la ricerca.
        originale_trova = motore.trova_mmproj
        chiamate = []
        finto_mmproj = os.path.join(cartella, "mmproj_finto.gguf")
        motore.trova_mmproj = lambda p: (chiamate.append(p) or finto_mmproj)
        try:
            m2 = motore.ModelloMotore(percorso_modello)
            controlla("_mmproj() con proiettore restituisce il percorso",
                      m2._mmproj() == finto_mmproj, repr(m2._mmproj()))
            controlla("_mmproj() usa la cache (una sola ricerca)",
                      m2._mmproj() == finto_mmproj and len(chiamate) == 1,
                      f"chiamate={len(chiamate)}")

            # 4. _assicura_server passa mmproj al runner (percorso reale del
            #    metodo, senza avviare processi: runner sostituito da finto).
            originale_runner = motore.runner_llama

            class RunnerFinto:
                @staticmethod
                def attivo():
                    return False

                @staticmethod
                def avvia(piano, percorso, **kwargs):
                    registrati["args"] = (piano, percorso)
                    registrati["kwargs"] = kwargs
                    return oggetto_handle

            registrati = {}
            oggetto_handle = type("HandleFinto", (), {})()
            motore.runner_llama = RunnerFinto
            try:
                m3 = motore.ModelloMotore(percorso_modello)
                m3._piano = lambda: {"finto": True}
                handle = m3._assicura_server()
                controlla("_assicura_server restituisce l'handle del runner",
                          handle is oggetto_handle)
                controlla("_assicura_server passa mmproj=self._mmproj()",
                          registrati.get("kwargs", {}).get("mmproj")
                          == finto_mmproj,
                          repr(registrati.get("kwargs")))
            finally:
                motore.runner_llama = originale_runner
        finally:
            motore.trova_mmproj = originale_trova

        # 5. Ripristino verificato: la funzione originale è di nuovo attiva.
        controlla("trova_mmproj originale ripristinata",
                  motore.trova_mmproj is originale_trova)
    print(f"\nEsito: {'PASS' if not FALLITI else 'FALLITI ' + ', '.join(FALLITI)}")
    return 0 if not FALLITI else 1


if __name__ == "__main__":
    sys.exit(main())
