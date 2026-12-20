#!/usr/bin/env python3
"""Vérifie la cohérence de la version FreeFPV (kit §15 étape 8).

Deux endroits doivent dire la même version :
  - le fichier VERSION (source de vérité)
  - la ligne « Version courante : X.Y.Z » du README.md
Règle : un seul bump par palier, pas à chaque commit.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    vfile = ROOT / "VERSION"
    if not vfile.exists():
        print("KO: VERSION absent")
        return 1
    version = vfile.read_text().strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        print(f"KO: VERSION invalide: {version!r} (attendu X.Y.Z)")
        return 1
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    m = re.search(r"Version courante[^\n]*?(\d+\.\d+\.\d+)", readme)
    if not m:
        print("KO: ligne 'Version courante' absente du README.md")
        return 1
    if m.group(1) != version:
        print(f"KO: README dit {m.group(1)}, VERSION dit {version}")
        return 1
    print(f"OK: version {version} coherente (VERSION + README)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
