# TRILogos — estrazione icona PNG dall'ICO per il pacchetto Linux (PL-6)
"""Ricava icona_trilogos.png (256x256) dall'icona Windows esistente
`icona_trilogos.ico` leggendo direttamente le immagini PNG incorporate nel
file ICO (nessun asset nuovo, sola libreria standard).

Uso: python3 packaging/linux/estrai_icona.py [percorso_uscita]
Default uscita: packaging/linux/icona_trilogos.png accanto a questo script.
Esce con codice != 0 se l'ICO non contiene un PNG 256x256 valido.
"""
import os
import struct
import sys

FIRMA_PNG = b"\x89PNG\r\n\x1a\n"
QUI = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(QUI))


def _png_da_ico(dati):
    """[(larghezza, altezza, bytes_png)] per le immagini PNG dell'ICO."""
    if len(dati) < 6:
        raise ValueError("file ICO troppo corto")
    riservato, tipo, conteggio = struct.unpack_from("<HHH", dati, 0)
    if riservato != 0 or tipo != 1:
        raise ValueError("intestazione ICO non valida")
    if len(dati) < 6 + 16 * conteggio:
        raise ValueError("tabella voci ICO incompleta")
    immagini = []
    for indice in range(conteggio):
        offset = 6 + 16 * indice
        _lar, _alt, _color, _ris, _piani, _bit, dimensione, inizio = (
            struct.unpack_from("<BBBBHHII", dati, offset))
        if dimensione < 24 or inizio + dimensione > len(dati):
            continue
        corpo = dati[inizio:inizio + dimensione]
        if not corpo.startswith(FIRMA_PNG):
            continue
        if corpo[12:16] != b"IHDR":
            continue
        larghezza, altezza = struct.unpack_from(">II", corpo, 16)
        immagini.append((larghezza, altezza, corpo))
    return immagini


def estrai_png(ico_path, png_path):
    """Scrive il PNG piu' grande dell'ICO in png_path e ritorna (l, a)."""
    with open(ico_path, "rb") as f:
        dati = f.read()
    immagini = _png_da_ico(dati)
    if not immagini:
        raise ValueError("nessuna immagine PNG nell'ICO")
    larghezza, altezza, corpo = max(
        immagini, key=lambda voce: (voce[0] * voce[1], voce[0]))
    if (larghezza, altezza) != (256, 256):
        raise ValueError(
            "PNG piu' grande %dx%d, atteso 256x256" % (larghezza, altezza))
    with open(png_path, "wb") as f:
        f.write(corpo)
    return larghezza, altezza


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    ico_path = os.path.join(ROOT, "icona_trilogos.ico")
    png_path = argv[0] if argv else os.path.join(QUI, "icona_trilogos.png")
    try:
        larghezza, altezza = estrai_png(ico_path, png_path)
    except (OSError, ValueError) as errore:
        print("estrai_icona: %s" % errore, file=sys.stderr)
        return 1
    print("icona PNG %dx%d: %s" % (larghezza, altezza, png_path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
