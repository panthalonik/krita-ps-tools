"""Adds the AI Content-Aware Fill files to the portable Krita PS zip when the
packaging left them out: ONNX Runtime's DLLs (bin/), the LaMa model and the
licences (share/krita/ps_models/), and the Microsoft C++ runtime ONNX Runtime
needs (bin/, app-local deployment as Microsoft allows it).

usage: add_ai_to_package.py <package.zip> <onnxruntime lib dir> <lama.onnx> <LICENSE of the model>
"""
import os
import sys
import zipfile


def main():
    package, ort_lib, model, model_license = sys.argv[1:5]
    with zipfile.ZipFile(package) as z:
        names = set(z.namelist())
    roots = {n.split("/", 1)[0] for n in names if "/" in n}
    root = next(iter(roots)) + "/" if len(roots) == 1 else ""

    wanted = []
    for dll in ("onnxruntime.dll", "onnxruntime_providers_shared.dll", "DirectML.dll"):
        path = os.path.join(ort_lib, dll)
        if os.path.isfile(path):
            wanted.append((path, root + "bin/" + dll))
    ort_root = os.path.dirname(ort_lib.rstrip("\\/"))
    for src, dst in (("LICENSE", "LICENSE-onnxruntime.txt"), ("ThirdPartyNotices.txt", "ThirdPartyNotices-onnxruntime.txt"),
                     ("LICENSE-DirectML.txt", "LICENSE-DirectML.txt")):
        if os.path.isfile(os.path.join(ort_root, src)):
            wanted.append((os.path.join(ort_root, src), root + "share/krita/ps_models/" + dst))
    if os.path.isfile(model):
        wanted.append((model, root + "share/krita/ps_models/" + os.path.basename(model)))
    if os.path.isfile(model_license):
        wanted.append((model_license, root + "share/krita/ps_models/LICENSE-lama.txt"))
    system32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    for dll in ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll"):
        path = os.path.join(system32, dll)
        if os.path.isfile(path):
            wanted.append((path, root + "bin/" + dll))

    added = []
    with zipfile.ZipFile(package, "a", compression=zipfile.ZIP_DEFLATED) as z:
        for path, name in wanted:
            if name in names:
                continue
            z.write(path, name)
            added.append(name)
    print("added to the package:", ", ".join(added) if added else "nothing (already there)")


if __name__ == "__main__":
    main()
