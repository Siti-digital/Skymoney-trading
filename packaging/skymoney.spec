# Build with:  python -m PyInstaller packaging/skymoney.spec --noconfirm
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

root = Path(SPECPATH).parent
datas, binaries, hidden = [(str(root / "skymoney" / "ui"), "skymoney/ui"), (str(root / "skymoney" / "data" / "past.bin.xz"), "skymoney/data")], [], ["keyring.backends.Windows"]
for package in ("curl_cffi", "yfinance"):
    d, b, h = collect_all(package)
    datas += d; binaries += b; hidden += h

# Large packages that may be installed beside the app's own and that it never uses. Keep them out.
heavy = ["torch", "torchvision", "torchaudio", "transformers", "scipy", "sklearn", "statsmodels", "matplotlib", "lightgbm", "cv2", "IPython", "jupyter",
         "notebook", "onnxruntime", "pyarrow", "datasets", "PyQt6", "qtpy", "tkinter", "pytest", "PIL", "sympy", "numba", "plotly", "faiss", "av", "pygame",
         "playwright", "anthropic", "fitz", "seaborn", "networkx", "openpyxl", "xlrd", "xlsxwriter", "fastapi", "uvicorn", "flask"]
a = Analysis([str(root / "skymoney" / "__main__.py")], pathex=[str(root)], datas=datas, binaries=binaries, hiddenimports=hidden, excludes=heavy)
exe = EXE(PYZ(a.pure), a.scripts, a.binaries, a.datas, [], name="Skymoney", icon=str(root / "packaging" / "skymoney.ico"), console=False, upx=False)
