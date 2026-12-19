# TRILogos 3.2.0 - test di regressione usage del motore interno (collaudo 19/12/2026)
"""D5: `ModelloOpenAICompat.rispondi_stream` deve chiedere l'usage al server
compatibile OpenAI (llama-server) con `stream_options: {"include_usage": true}`
e leggere il chunk finale con `usage` (`prompt_tokens`/`completion_tokens`
oppure `input_tokens`/`output_tokens`). Il contatore di sessione del Canale
(`token_totali` in+out -> S nella status bar) deve aggiornarsi.

Test offline: nessun modello reale, nessuna rete, nessun processo avviato
(trasporto `_post_stream` sostituito da un finto SSE in memoria che, come
llama-server, include l'usage solo se la richiesta lo chiede).

Uso: python Test\test_motore_usage.py
"""
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
from core.modelli import ModelloOpenAICompat, ModelloMock  # noqa: E402
from core.canale import Canale  # noqa: E402
from core import motore  # noqa: E402

FALLITI = []


def controlla(nome, condizione, dettaglio=""):
    print(f"  [{'OK' if condizione else 'FALLITO'}] {nome}"
          + (f" - {dettaglio}" if dettaglio else ""))
    if not condizione:
        FALLITI.append(nome)


class RispostaFinta:
    """Risposta HTTP finta: contesto + iter_lines di righe SSE (bytes)."""
    def __init__(self, righe):
        self._righe = righe

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        return None

    def iter_lines(self):
        for riga in self._righe:
            yield riga

    def close(self):
        return None


def _righe_sse(pezzi, usage, chiavi=("prompt_tokens", "completion_tokens"),
               supporta_usage=True, include_usage=False):
    """Righe SSE come llama-server: chunk di testo, finish_reason, chunk finale
    con usage (solo se il server lo supporta e la richiesta lo chiede) e [DONE]."""
    righe = []
    for pezzo in pezzi:
        d = {"choices": [{"delta": {"content": pezzo}, "finish_reason": None}]}
        righe.append(b"data: " + json.dumps(d).encode("utf-8"))
    righe.append(b"data: " + json.dumps(
        {"choices": [{"delta": {}, "finish_reason": "stop"}]}).encode("utf-8"))
    if usage and supporta_usage and include_usage:
        u = {chiavi[0]: usage[0], chiavi[1]: usage[1],
             "total_tokens": usage[0] + usage[1]}
        righe.append(b"data: " + json.dumps({"choices": [], "usage": u}).encode("utf-8"))
    righe.append(b"data: [DONE]")
    return righe


def _installa_finto(modello, pezzi, usage=None,
                    chiavi=("prompt_tokens", "completion_tokens"),
                    supporta_usage=True, registra=None):
    """Sostituisce `_post_stream` del modello con un server SSE in memoria che
    si comporta come llama-server: include l'usage solo se il payload chiede
    `stream_options.include_usage == True`."""
    def finto_post_stream(url, **kwargs):
        corpo = kwargs.get("json") or {}
        include = bool((corpo.get("stream_options") or {}).get("include_usage"))
        if registra is not None:
            registra.append({"url": url, "json": corpo,
                             "headers": kwargs.get("headers")})
        return RispostaFinta(_righe_sse(pezzi, usage, chiavi,
                                        supporta_usage, include))
    modello._post_stream = finto_post_stream


def main():
    print("Test motore interno: usage in streaming (D5)")
    messaggi = [{"ruolo": "user", "contenuto": "Rispondi solo con OK."}]
    pezzi = ["Ciao ", "mondo"]

    # 1. Payload streaming: stream_options.include_usage + parsing dell'usage.
    modello = ModelloOpenAICompat(modello="finto-compat",
                                  base_url="http://127.0.0.1:9/v1")
    registra = []
    _installa_finto(modello, pezzi, usage=(12, 5), registra=registra)
    visti = []
    testo = modello.rispondi_stream(messaggi, visti.append)
    corpo = registra[0]["json"] if registra else {}
    controlla("payload streaming con stream=True",
              corpo.get("stream") is True, repr(corpo.get("stream")))
    controlla("payload streaming con stream_options.include_usage=True",
              corpo.get("stream_options") == {"include_usage": True},
              repr(corpo.get("stream_options")))
    controlla("endpoint /chat/completions con base_url /v1",
              bool(registra) and registra[0]["url"].endswith("/v1/chat/completions"),
              registra[0]["url"] if registra else "nessuna chiamata")
    controlla("testo ricomposto dai chunk",
              testo == "Ciao mondo" and "".join(visti) == "Ciao mondo",
              repr(testo))
    controlla("usage finale letto (prompt/completion)",
              modello.ultimo_usage == {"in": 12, "out": 5},
              repr(modello.ultimo_usage))
    controlla("finish_reason registrato",
              modello.ultimo_done_reason == "stop",
              repr(modello.ultimo_done_reason))

    # 2. Forma alternativa dell'usage: input_tokens/output_tokens.
    modello2 = ModelloOpenAICompat(modello="finto-compat2",
                                   base_url="http://127.0.0.1:9/v1")
    _installa_finto(modello2, ["ok"], usage=(7, 3),
                    chiavi=("input_tokens", "output_tokens"))
    testo2 = modello2.rispondi_stream(messaggi, lambda x: None)
    controlla("usage con chiavi input_tokens/output_tokens",
              testo2 == "ok" and modello2.ultimo_usage == {"in": 7, "out": 3},
              repr(modello2.ultimo_usage))

    # 3. Server che ignora stream_options: testo ok, usage None (nessun crash).
    modello3 = ModelloOpenAICompat(modello="finto-compat3",
                                   base_url="http://127.0.0.1:9/v1")
    _installa_finto(modello3, ["ok"], usage=(9, 9), supporta_usage=False)
    testo3 = modello3.rispondi_stream(messaggi, lambda x: None)
    controlla("server senza usage: testo ok e usage None",
              testo3 == "ok" and modello3.ultimo_usage is None,
              f"testo={testo3!r} usage={modello3.ultimo_usage!r}")

    # 4. Canale: il contatore di sessione (S) si aggiorna dall'usage reale.
    a = ModelloOpenAICompat(modello="finto-compat",
                            base_url="http://127.0.0.1:9/v1")
    _installa_finto(a, pezzi, usage=(12, 5))
    canale = Canale(a, ModelloMock())
    testo_c = canale.chiama(a, messaggi, "dibattito", on_chunk=lambda x: None)
    controlla("Canale: token_totali aggiornati (in/out)",
              canale.token_totali == {"in": 12, "out": 5},
              repr(canale.token_totali))
    controlla("Canale: S = in+out > 0",
              canale.token_totali["in"] + canale.token_totali["out"] == 17,
              str(canale.token_totali))
    _installa_finto(a, ["Ancora"], usage=(7, 3),
                    chiavi=("input_tokens", "output_tokens"))
    canale.chiama(a, messaggi, "dibattito", on_chunk=lambda x: None)
    controlla("Canale: accumulo tra due chiamate",
              testo_c == "Ciao mondo"
              and canale.token_totali == {"in": 19, "out": 8},
              repr(canale.token_totali))

    # 5. ModelloMotore (percorso del motore interno): inoltra l'usage del compat.
    class HandleFinto:
        base_url = "http://127.0.0.1:9"
        modello_id = "finto"

    m = motore.ModelloMotore(os.path.join(BASE, "finto.gguf"))
    m._assicura_server = lambda: HandleFinto()
    originale_post = ModelloOpenAICompat._post_stream
    chiamate = []

    def post_classe(self, url, **kwargs):
        corpo = kwargs.get("json") or {}
        include = bool((corpo.get("stream_options") or {}).get("include_usage"))
        chiamate.append(corpo)
        return RispostaFinta(_righe_sse(["ok"], (4, 2),
                                        supporta_usage=True,
                                        include_usage=include))

    ModelloOpenAICompat._post_stream = post_classe
    try:
        testo_m = m.rispondi_stream(messaggi, lambda x: None)
        controlla("ModelloMotore inoltra ultimo_usage del compat",
                  m.ultimo_usage == {"in": 4, "out": 2},
                  repr(m.ultimo_usage))
        controlla("ModelloMotore chiede stream_options.include_usage",
                  bool(chiamate) and (chiamate[0].get("stream_options") or {})
                  .get("include_usage") is True,
                  repr(chiamate[0].get("stream_options")) if chiamate else "nessuna")
        controlla("ModelloMotore restituisce il testo",
                  testo_m == "ok", repr(testo_m))
    finally:
        ModelloOpenAICompat._post_stream = originale_post

    print(f"\nEsito: {'PASS' if not FALLITI else 'FALLITI ' + ', '.join(FALLITI)}")
    return 0 if not FALLITI else 1


if __name__ == "__main__":
    sys.exit(main())
