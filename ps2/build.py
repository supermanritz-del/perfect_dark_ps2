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
    cmd = [CC, *BASE, *project_flags(entry), *EXTRA, *SDK_INC, "-c", src, "-o", obj]
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    return os.path.relpath(src), r.returncode, r.stderr

def main():
    with open(sys.argv[1]) as f:
        entries = [e for e in json.load(f) if e["file"].endswith(".c")]
    if not entries:
        sys.exit("Nenhum arquivo .c encontrado")
    os.makedirs(f"{OUT}/obj", exist_ok=True)
    patch_platform()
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

if __name__ == "__main__":
    main()
