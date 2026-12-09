#!/usr/bin/env python3
"""Gera os pacotes .mrpack do CPVP Client a partir do Modrinth.

Roda no GitHub Actions (que tem internet). Para cada mod da lista:
  1. pergunta ao Modrinth qual a versao mais nova compativel com
     Minecraft GAME_VERSION + Fabric;
  2. resolve dependencias obrigatorias (ex.: Fabric API);
  3. grava tudo (URL oficial, tamanho e hashes) no modrinth.index.json.
Nenhum .jar e baixado ou redistribuido aqui: o launcher baixa direto do Modrinth.
"""
import hashlib
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile

GAME_VERSION = os.environ.get("CPVP_GAME_VERSION", "1.21.11")
LOADER = "fabric"
API = "https://api.modrinth.com/v2"
FABRIC_META = "https://meta.fabricmc.net/v2/versions/loader"
BUILD = os.environ.get("CPVP_BUILD", "1")
OUT_DIR = os.environ.get("CPVP_OUT", "out")
UA = "cpvp-launcher/pack-builder (github actions)"

# Mods obrigatorios: se algum desses faltar para a versao do jogo, o build falha.
REQUIRED = {"fabric-api"}

# Pacote seguro: desempenho puro, nao mexe no renderizador do jogo.
CORE = [
    "fabric-api",
    "lithium",
    "ferrite-core",
    "modernfix",
    "entityculling",
    "memoryleakfix",
]

# Pacote experimental: acrescenta Sodium (pode nao abrir com alguns renderizadores de celular).
SODIUM_EXTRA = ["sodium", "immediatelyfast"]

PACKS = [
    {
        "file": "CPVP-Client.mrpack",
        "name": "CPVP Client",
        "summary": "Pacote de desempenho do CPVP Launcher (Fabric): Lithium, FerriteCore, ModernFix e mais.",
        "mods": CORE,
    },
    {
        "file": "CPVP-Client-Sodium.mrpack",
        "name": "CPVP Client Sodium",
        "summary": "CPVP Client + Sodium e ImmediatelyFast (experimental no celular).",
        "mods": CORE + SODIUM_EXTRA,
    },
]

# Opcoes leves do jogo aplicadas na primeira instalacao (o jogador pode mudar depois).
OPTIONS_TXT = "\n".join([
    "renderDistance:6",
    "simulationDistance:5",
    "maxFps:40",
    "particles:2",
    "graphicsMode:0",
    "ao:false",
    "entityShadows:false",
    "biomeBlendRadius:0",
    'clouds:"off"',
    "",
])


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def compatible_versions(project):
    query = urllib.parse.urlencode({
        "game_versions": json.dumps([GAME_VERSION]),
        "loaders": json.dumps([LOADER]),
    })
    url = "%s/project/%s/version?%s" % (API, urllib.parse.quote(project, safe=""), query)
    return get_json(url)


def pick_version(versions):
    """Modrinth devolve da mais nova para a mais antiga. Prefere 'release'."""
    for wanted in ("release", "beta", "alpha"):
        for v in versions:
            if v.get("version_type") == wanted:
                return v
    return None


def pick_file(version):
    files = version.get("files") or []
    for f in files:
        if f.get("primary"):
            return f
    return files[0] if files else None


def resolve(slugs, report):
    """Devolve {project_id: (slug_ou_id, version)} incluindo dependencias obrigatorias."""
    chosen = {}
    queue = list(slugs)
    seen = set()
    while queue:
        project = queue.pop(0)
        if project in seen:
            continue
        seen.add(project)
        try:
            version = pick_version(compatible_versions(project))
        except urllib.error.HTTPError as err:
            version = None
            report.append("PULADO  %-18s (Modrinth respondeu HTTP %s)" % (project, err.code))
        if version is None:
            if project in REQUIRED:
                raise SystemExit("ERRO: '%s' e obrigatorio mas nao tem versao para %s/%s" % (project, GAME_VERSION, LOADER))
            if not any(line.startswith("PULADO  %-18s" % project) for line in report):
                report.append("PULADO  %-18s (sem versao para %s + %s)" % (project, GAME_VERSION, LOADER))
            continue
        pid = version["project_id"]
        if pid in chosen:
            continue
        chosen[pid] = (project, version)
        for dep in version.get("dependencies") or []:
            if dep.get("dependency_type") == "required" and dep.get("project_id"):
                queue.append(dep["project_id"])
    return chosen


def build_pack(pack, loader_version):
    report = []
    chosen = resolve(pack["mods"], report)
    if len(chosen) < 3:
        raise SystemExit("ERRO: so %d mods compativeis em '%s'. Algo esta errado." % (len(chosen), pack["name"]))

    files = []
    for project, version in chosen.values():
        f = pick_file(version)
        if not f:
            report.append("PULADO  %-18s (versao sem arquivo)" % project)
            continue
        hashes = f.get("hashes") or {}
        if not hashes.get("sha1") or not hashes.get("sha512"):
            report.append("PULADO  %-18s (sem hash no Modrinth)" % project)
            continue
        files.append({
            "path": "mods/" + f["filename"],
            "hashes": {"sha1": hashes["sha1"], "sha512": hashes["sha512"]},
            "env": {"client": "required", "server": "unsupported"},
            "downloads": [f["url"]],
            "fileSize": int(f["size"]),
        })
        report.append("OK      %-18s %s" % (project, version.get("version_number", "?")))

    index = {
        "formatVersion": 1,
        "game": "minecraft",
        "versionId": "1.0." + BUILD,
        "name": pack["name"],
        "summary": pack["summary"],
        "files": sorted(files, key=lambda x: x["path"]),
        "dependencies": {"minecraft": GAME_VERSION, "fabric-loader": loader_version},
    }

    os.makedirs(OUT_DIR, exist_ok=True)
    out_path = os.path.join(OUT_DIR, pack["file"])
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("modrinth.index.json", json.dumps(index, indent=2))
        z.writestr("overrides/options.txt", OPTIONS_TXT)
        z.writestr("overrides/mods/COLOQUE-SEUS-MODS-AQUI.txt",
                   "Coloque aqui os arquivos .jar dos seus mods (Fabric, Minecraft %s).\n" % GAME_VERSION)
    return out_path, report, len(files)


def main():
    loaders = get_json(FABRIC_META)
    stable = [x for x in loaders if x.get("stable")]
    loader_version = (stable or loaders)[0]["version"]
    print("Minecraft %s | Fabric Loader %s" % (GAME_VERSION, loader_version))

    summary = []
    for pack in PACKS:
        path, report, count = build_pack(pack, loader_version)
        size_kb = os.path.getsize(path) / 1024.0
        print("\n== %s -> %s (%d mods, %.1f KB)" % (pack["name"], path, count, size_kb))
        for line in report:
            print("   " + line)
        summary.append("### %s (%d mods)\n```\n%s\n```" % (pack["name"], count, "\n".join(report)))

    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        with open(step_summary, "a", encoding="utf-8") as fh:
            fh.write("## Mods incluidos (Minecraft %s, Fabric %s)\n\n%s\n" % (GAME_VERSION, loader_version, "\n\n".join(summary)))


if __name__ == "__main__":
    sys.exit(main())
