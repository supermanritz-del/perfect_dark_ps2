#!/usr/bin/env python3
"""Recompila cada fonte C do port com o gcc do PS2 e gera um relatorio."""
import collections, json, os, re, shlex, subprocess, sys
from concurrent.futures import ThreadPoolExecutor

CC = os.environ.get("PS2CC", "mips64r5900el-ps2-elf-gcc")
SDK = os.environ.get("PS2SDK", "/usr/local/ps2dev/ps2sdk")
OUT = "ps2-out"

# no EE int32_t e "long" e s32 e "int" (mesmo tamanho): deixa so como aviso
BASE = ["-D_EE", "-G0", "-O2", "-fno-strict-aliasing",
        "-Wno-error=incompatible-pointer-types"]
SDK_INC = [f"-I{SDK}/{p}" for p in (
    "ee/include", "common/include", "ports/include", "ports/include/SDL2")]

PLATFORM_H = "src/include/platform.h"

def patch_platform():
    """Ensina o platform.h a aceitar o PS2 (MIPS) em vez de parar com #error."""
    with open(PLATFORM_H) as f:
        text = f.read()
    for msg, new in (
            (r'#warning\s+"Unknown OS[^\n]*', "#define PLATFORM_PS2 1"),
            (r'#error\s+"Unknown CPU arch[^\n]*', "#define PLATFORM_MIPS 1")):
        text = re.sub(msg, new, text)
    with open(PLATFORM_H, "w") as f:
        f.write(text)

def patch_cpp():
    """No EE uint32_t e "long": ajusta as linhas que exigem o mesmo tipo."""
    for path, old, new in (
            ("port/fast3d/gfx_sdl2.cpp",
             "static_cast<int*>", "reinterpret_cast<int*>"),
            ("port/fast3d/gfx_opengl.cpp",
             "max(width, 1U)", "max(width, (uint32_t)1)"),
            ("port/fast3d/gfx_opengl.cpp",
             "max(height, 1U)", "max(height, (uint32_t)1)")):
        with open(path) as f:
            text = f.read()
        with open(path, "w") as f:
            f.write(text.replace(old, new))

def generated_includes():
    """Pastas dos headers gerados pelo build do host."""
    dirs = sorted({root for root, _, files in os.walk(".")
                   if "animations.h" in files})
    print("animations.h em:", dirs or "NAO ENCONTRADO")
    return ["-I" + os.path.abspath(d) for d in dirs[:1]]

EXTRA = []

def project_flags(entry):
    args = entry.get("arguments") or shlex.split(entry["command"])
    flags, it = [], iter(args[1:])
    for a in it:
        if a in ("-I", "-isystem", "-D", "-include"):
            a, val = a, next(it)
        elif a.startswith(("-I", "-D")):
            a, val = a[:2], a[2:]
        elif a.startswith("-std="):
            flags.append(a)
            continue
        else:
            continue
        if a in ("-I", "-isystem"):
            path = os.path.join(entry["directory"], val)
            if not path.startswith("/usr/"):  # ignora headers do host
                flags.append("-I" + path)
        elif a == "-D":
            if "64BIT" not in val:  # o EE usa ponteiros de 32 bits
                flags.append("-D" + val)
        else:
            flags += [a, val]
    return flags

def compile_one(item):
    i, entry = item
    src = os.path.join(entry["directory"], entry["file"])
    obj = f"{OUT}/obj/{i:04d}.o"
    cxx = src.endswith((".cpp", ".cc"))
    extra_cxx = ["-fpermissive"] if cxx else []
    cmd = [CC[:-3] + "g++" if cxx else CC, *extra_cxx, *BASE, *project_flags(entry), *EXTRA, *SDK_INC, "-c", src, "-o", obj]
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    return os.path.relpath(src), r.returncode, r.stderr

LIBS = ["SDL2", "SDL2main", "gskit", "dmakit", "ps2_drivers", "audsrv",
        "patches", "padx", "mtap", "z", "m"]
LIB_DIRS = [f"{SDK}/ee/lib", f"{SDK}/ports/lib",
            os.environ.get("GSKIT", "/usr/local/ps2dev/gsKit") + "/lib"]

def link(indexes, has_cxx):
    """Tenta gerar o ELF e lista os simbolos que faltam."""
    objs = [f"{OUT}/obj/{i:04d}.o" for i in indexes]
    libs = [f"-l{n}" for n in LIBS
            if any(os.path.exists(f"{d}/lib{n}.a") for d in LIB_DIRS)]
    cmd = [CC[:-3] + "g++" if has_cxx else CC,
           f"-T{SDK}/ee/startup/linkfile", "-G0",
           *[f"-L{d}" for d in LIB_DIRS], "-Wl,-zmax-page-size=128",
           *objs, "-Wl,--start-group", *libs, "-Wl,--end-group",
           "-o", f"{OUT}/pd.elf"]
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    missing = sorted(set(re.findall(
        r"undefined references? to [`']([^'\n]+)'", r.stderr)))
    status = "ELF gerado" if r.returncode == 0 else "falhou"
    with open(f"{OUT}/link.txt", "w") as f:
        f.write(f"Link: {status}\nBibliotecas: {' '.join(libs)}\n"
                f"Simbolos faltando: {len(missing)}\n\n"
                + "\n".join(missing)
                + "\n\n===== saida do linker\n" + r.stderr[-200000:])
    print(f"Link: {status}, {len(missing)} simbolos faltando")

def main():
    with open(sys.argv[1]) as f:
        entries = [e for e in json.load(f) if e["file"].endswith((".c", ".cpp", ".cc"))]
    if not entries:
        sys.exit("Nenhum arquivo C/C++ encontrado")
    os.makedirs(f"{OUT}/obj", exist_ok=True)
    patch_platform()
    if os.path.isdir("port/fast3d"):
        patch_cpp()
    EXTRA.extend(generated_includes())
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        results = list(pool.map(compile_one, enumerate(entries)))

    failed = [r for r in results if r[1] != 0]
    errors = collections.Counter(
        m for _, _, log in failed
        for m in re.findall(r"(?:fatal )?error: (.*)", log))
    summary = [f"OK: {len(results) - len(failed)} / {len(results)}", "",
               "Erros mais comuns:"]
    summary += [f"{n:5d}  {msg}" for msg, n in errors.most_common(30)]
    summary += ["", "Arquivos com falha:"] + [r[0] for r in failed]

    with open(f"{OUT}/resumo.txt", "w") as f:
        f.write("\n".join(summary) + "\n")
    with open(f"{OUT}/erros.txt", "w") as f:
        for src, _, log in failed:
            f.write(f"===== {src}\n{log}\n")
    print("\n".join(summary[:35]))
    ok = [i for i, r in enumerate(results) if r[1] == 0]
    if ok:
        link(ok, any(e["file"].endswith((".cpp", ".cc")) for e in entries))

if __name__ == "__main__":
    main()
