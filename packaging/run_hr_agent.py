"""PyInstaller kirish nuqtasi: HR-Agent.exe shu faylni ishga tushiradi."""
import multiprocessing
import sys

from recruiter.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
