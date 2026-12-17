# -*- coding: utf-8 -*-
"""
Krita PS: the AI model of Generative Fill (SDXL inpainting - RealVisXL V4.0,
~7 GB) is not in the package (GitHub: files under 2 GB); Krita downloads it
the first time it starts - a window with the progress, Krita goes on when it
is done. (Content-Aware Fill and Remove use LaMa, in the package.)

Where it goes: the installation's share/krita/ps_models/sdxl when that can
be written to, else the user's data folder (…/krita/ps_models/sdxl) - the
places KisPsContentAwareFillJob looks in. Interrupted downloads go on where
they stopped; every file is checked (SHA-256) before it is used.

KRITA_PS_NO_MODEL_DOWNLOAD=1: never asks (tests); KRITA_PS_MODEL_URL: another
place to download from (a folder with sdxl.json and the files).
"""

import hashlib
import json
import os
import shutil
import ssl
import time
import urllib.request

from PyQt5.QtCore import QCoreApplication, QStandardPaths, Qt, QTimer
from PyQt5.QtWidgets import (QApplication, QDialog, QHBoxLayout, QLabel, QProgressBar,
                             QPushButton, QVBoxLayout)

RELEASE = "https://github.com/panthalonik/krita-ps-tools/releases/download/sdxl-inpaint-onnx-1"
SUBDIR = "sdxl"
MANIFEST = "sdxl.json"
OLD_SUBDIRS = ("rorem",)        # earlier models (RORem): removed
CHUNK = 256 << 10


def base_url():
    return os.environ.get("KRITA_PS_MODEL_URL", RELEASE).rstrip("/")


def candidate_dirs():
    app = QCoreApplication.applicationDirPath()
    data = QStandardPaths.writableLocation(QStandardPaths.AppDataLocation)
    return [os.path.normpath(os.path.join(app, "..", "share", "krita", "ps_models", SUBDIR)),
            os.path.normpath(os.path.join(data, "ps_models", SUBDIR))]


def installed_dir():
    """the folder with a complete model (its manifest and the files of the sizes in it)"""
    for d in candidate_dirs():
        try:
            with open(os.path.join(d, MANIFEST), "r") as f:
                m = json.load(f)
            if all(os.path.getsize(os.path.join(d, e["name"])) == e["size"] for e in m["files"]):
                return d
        except Exception:
            continue
    return None


def writable_dir(need):
    for d in candidate_dirs():
        try:
            os.makedirs(d, exist_ok=True)
            probe = os.path.join(d, ".write_test")
            with open(probe, "w") as f:
                f.write("x")
            os.remove(probe)
            if shutil.disk_usage(d).free < need:
                continue
            return d
        except Exception:
            continue
    return None


def _open(url, start=0, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "Krita-PS"})
    if start:
        req.add_header("Range", "bytes=%d-" % start)
    ctx = ssl.create_default_context()
    return urllib.request.urlopen(req, timeout=timeout, context=ctx)


def fetch_manifest(timeout=8):
    with _open(base_url() + "/" + MANIFEST, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


class Downloader(object):
    """downloads the files of the manifest into \\p folder (resuming) - in
    steps (a generator): Krita's Python holds its lock while a window is
    open, a thread would barely run; the window's timer drives the steps"""

    def __init__(self, manifest, folder):
        self.manifest = manifest
        self.folder = folder
        self.total = sum(e["size"] for e in manifest["files"])
        self.done = 0
        self.stage = ""
        self.error = None
        self.finished_ok = False
        self.cancel = False
        self.steps = self._run()

    def run(self):
        """all at once (tests)"""
        for _ in self.steps:
            pass

    def step(self, seconds):
        """works for about \\p seconds; False when it is over"""
        t = time.time()
        try:
            while time.time() - t < seconds:
                next(self.steps)
        except StopIteration:
            return False
        except Exception as ex:
            self.error = str(ex)
            return False
        return True

    def _run(self):
        for e in self.manifest["files"]:
            for _ in self._file(e):
                yield
            if self.cancel:
                return
        with open(os.path.join(self.folder, MANIFEST), "w") as f:
            json.dump(self.manifest, f, indent=1)
        self.finished_ok = True

    def _file(self, e):
        final = os.path.join(self.folder, e["name"])
        if os.path.exists(final) and os.path.getsize(final) == e["size"]:
            self.done += e["size"]
            return
        tmp = final + ".download"
        pieces = e["parts"] or [dict(name=e["name"], size=e["size"])]
        have = os.path.getsize(tmp) if os.path.exists(tmp) else 0
        if have > e["size"]:
            os.remove(tmp)
            have = 0
        self.done += have
        with open(tmp, "ab") as f:
            offset = 0
            for p in pieces:
                if self.cancel:
                    return
                end = offset + p["size"]
                if have >= end:
                    offset = end
                    continue
                start = have - offset
                self.stage = u"Pobieranie: %s" % p["name"]
                yield
                with _open(base_url() + "/" + p["name"], start) as r:
                    if start and getattr(r, "status", 200) != 206:
                        # the server ignored the range: this piece from its start
                        f.truncate(offset)
                        f.seek(offset)
                        self.done -= start
                        start = 0
                    while True:
                        if self.cancel:
                            return
                        chunk = r.read1(CHUNK) if hasattr(r, "read1") else r.read(CHUNK)
                        if not chunk:
                            break
                        f.write(chunk)
                        self.done += len(chunk)
                        yield
                f.flush()
                have = f.tell()
                if have != end:
                    raise IOError(u"%s: %d bajtów zamiast %d" % (p["name"], have - offset, p["size"]))
                offset = end
        self.stage = u"Sprawdzanie: %s" % e["name"]
        h = hashlib.sha256()
        with open(tmp, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 22), b""):
                if self.cancel:
                    return
                h.update(chunk)
                yield
        if h.hexdigest() != e["sha256"]:
            os.remove(tmp)
            raise IOError(u"%s: uszkodzony plik (suma kontrolna), spróbuj jeszcze raz" % e["name"])
        os.replace(tmp, final)


def _gb(n):
    return u"%.2f GB" % (n / 1e9)


class DownloadDialog(QDialog):
    def __init__(self, manifest, folder, parent=None):
        super(DownloadDialog, self).__init__(parent)
        self.setWindowTitle(u"Krita PS – model AI")
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self.manifest = manifest
        self.folder = folder
        lay = QVBoxLayout(self)
        intro = QLabel(u"Krita pobiera model AI do Generative Fill "
                       u"(SDXL, %s, jednorazowo). Gdy skończy, Krita się uruchomi."
                       % _gb(sum(e["size"] for e in manifest["files"])))
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        lay.addWidget(self.bar)
        self.info = QLabel(u"")
        lay.addWidget(self.info)
        where = QLabel(u"Folder: %s" % folder)
        where.setWordWrap(True)
        where.setStyleSheet("color: gray;")
        lay.addWidget(where)
        row = QHBoxLayout()
        row.addStretch(1)
        self.retry = QPushButton(u"Spróbuj ponownie")
        self.retry.clicked.connect(self.start)
        self.retry.hide()
        row.addWidget(self.retry)
        self.later = QPushButton(u"Później")
        self.later.setToolTip(u"Uruchom Kritę bez modelu (zapyta przy następnym starcie; "
                              u"pobieranie będzie kontynuowane od miejsca przerwania)")
        self.later.clicked.connect(self.stop_later)
        row.addWidget(self.later)
        lay.addLayout(row)
        self.resize(520, 170)
        self.worker = None
        self.running = False
        self.timer = QTimer(self)
        self.timer.setInterval(10)
        self.timer.timeout.connect(self.tick)
        self.t0 = 0.0
        self.d0 = 0
        self.start()

    def start(self):
        self.retry.hide()
        self.worker = Downloader(self.manifest, self.folder)
        self.running = True
        self.t0 = time.time()
        self.d0 = None
        self.timer.start()

    def tick(self):
        w = self.worker
        if self.running:
            self.running = w.step(0.2)
        if self.d0 is None:
            self.d0 = w.done
        frac = w.done / float(max(1, w.total))
        self.bar.setValue(int(frac * 1000))
        dt = time.time() - self.t0
        speed = (w.done - self.d0) / dt if dt > 1 else 0
        eta = (w.total - w.done) / speed if speed > 0 else 0
        text = u"%s / %s" % (_gb(w.done), _gb(w.total))
        if speed > 0:
            text += u" – %.1f MB/s, zostało ok. %d min %02d s" % (speed / 1e6, eta // 60, eta % 60)
        self.info.setText(w.stage + u"\n" + text)
        if not self.running:
            self.timer.stop()
            if w.finished_ok:
                self.accept()
            elif w.error:
                self.info.setText(u"Błąd: %s" % w.error)
                self.retry.show()

    def stop_later(self):
        if self.worker:
            self.worker.cancel = True
        self.timer.stop()
        self.reject()

    def closeEvent(self, event):
        if self.worker:
            self.worker.cancel = True
        super(DownloadDialog, self).closeEvent(event)


def remove_old():
    """the folders of earlier models (RORem, 5 GB) - not used any more"""
    for d in candidate_dirs():
        base = os.path.dirname(d)
        for old in OLD_SUBDIRS:
            p = os.path.join(base, old)
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)


def ensure(parent=None):
    """at Krita's start: download the model if it is not there yet"""
    if os.environ.get("KRITA_PS_NO_MODEL_DOWNLOAD") or os.environ.get("PROBE_OUT"):
        return
    try:
        remove_old()
    except Exception:
        pass
    try:
        from krita import Krita
        if Krita.instance().readSetting("KritaPS", "aiModelDownload", "ask") == "never":
            return
    except Exception:
        pass
    if installed_dir():
        return
    try:
        manifest = fetch_manifest()
    except Exception:
        return              # offline, or not published: next time
    total = sum(e["size"] for e in manifest.get("files", []))
    folder = writable_dir(total + (512 << 20))
    if not folder:
        return
    # the splash screen would cover the window
    hidden = []
    for w in QApplication.topLevelWidgets():
        if w.isVisible() and "Splash" in w.metaObject().className():
            w.hide()
            hidden.append(w)
    try:
        DownloadDialog(manifest, folder, parent).exec_()
    finally:
        for w in hidden:
            w.show()
