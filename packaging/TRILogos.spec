# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onefile per TRILogos 3.2.0 portable Windows (PA-1, PA-20).

Produce un solo dist/TRILogos.exe (niente _internal/): GUI windowed
(console=False), icona, niente UPX. Il config template (packaging/config.json)
e l'icona sono inclusi come datas: al primo avvio core/percorsi.py semina
SOLO config.json in dati/ accanto all'exe (se manca). Nessun dato utente nel
pacchetto; psutil escluso (opzionale in try/except, come requirements.txt).
"""
import os
from PyInstaller.utils.hooks import collect_submodules

QUI = os.path.dirname(os.path.abspath(SPEC))
ROOT = os.path.dirname(QUI)

hidden = ["rounded", "labgui", "pypdf"]
hidden += collect_submodules("core")
hidden += collect_submodules("LabGUI")

# Esclusi: opzionali non dichiarati o pesanti che entrano per dipendenze
# dell'ambiente (come 2.0.1 + psutil, PA-20). pymupdf/fitz restano fuori:
# pypdf e' il percorso primario per i PDF.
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
        (os.path.join(QUI, "config.json"), "."),
        (os.path.join(ROOT, "icona_trilogos.ico"), "."),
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
    icon=os.path.join(ROOT, "icona_trilogos.ico"),
)
