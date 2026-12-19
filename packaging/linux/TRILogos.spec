# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onefile per TRILogos 3.2.0 portable Linux x86_64 (PL-3).

Produce un solo dist/TRILogos (GUI windowed, console=False), niente UPX.
Datas: config.json (template pulito), icona_trilogos.ico (resta nel bundle per
coerenza col pacchetto Windows) e icona_trilogos.png (256x256, estratto
dall'ICO da estrai_icona.py: usato da iconphoto e dal .desktop). Nessun dato
utente, nessun backend llama-server e nessun modello nel pacchetto.

La build avviene nella VM Linux (PyInstaller non cross-compila):
  python3 packaging/linux/estrai_icona.py
  python3 -m PyInstaller --noconfirm --clean packaging/linux/TRILogos.spec
"""
import os
from PyInstaller.utils.hooks import collect_submodules

QUI = os.path.dirname(os.path.abspath(SPEC))
ROOT = os.path.dirname(os.path.dirname(QUI))

hidden = ["rounded", "labgui", "pypdf"]
hidden += collect_submodules("core")
hidden += collect_submodules("LabGUI")

# Esclusi: opzionali non dichiarati o pesanti (come lo spec Windows, PA-20).
# pymupdf/fitz restano fuori: pypdf e' il percorso primario per i PDF.
ESCLUSI = [
    "pymupdf", "fitz", "numpy", "PIL", "psutil", "pytest", "matplotlib",
    "pandas", "scipy", "cv2", "torch", "tensorflow", "PyQt5", "PySide6",
    "IPython", "notebook", "lxml",
]

a = Analysis(
    [os.path.join(ROOT, "gui.py")],
    pathex=[ROOT, os.path.join(ROOT, "LabGUI")],
    binaries=[],
    datas=[
        (os.path.join(ROOT, "packaging", "config.json"), "."),
        (os.path.join(ROOT, "icona_trilogos.ico"), "."),
        (os.path.join(QUI, "icona_trilogos.png"), "."),
    ],
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=ESCLUSI,
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="TRILogos",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
