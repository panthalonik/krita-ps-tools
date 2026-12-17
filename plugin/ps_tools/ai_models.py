"""
Krita PS: the AI models tried for Content-Aware Fill / Remove (RORem) and
Generative Fill (SDXL) were taken out again - LaMa (in the package) fills.
What earlier versions downloaded (5-7 GB) is removed when Krita starts.
"""

import os
import shutil

from PyQt5.QtCore import QCoreApplication, QStandardPaths

OLD_SUBDIRS = ("rorem", "sdxl")


def remove_old():
    """the folders of the downloaded models, not used any more"""
    app = QCoreApplication.applicationDirPath()
    data = QStandardPaths.writableLocation(QStandardPaths.AppDataLocation)
    for base in (os.path.join(app, "..", "share", "krita", "ps_models"), os.path.join(data, "ps_models")):
        for old in OLD_SUBDIRS:
            p = os.path.normpath(os.path.join(base, old))
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
        try:
            if os.path.isdir(base) and not os.listdir(base):
                os.rmdir(base)
        except OSError:
            pass
