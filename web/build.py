"""Bundle the small browser shell against the selected Proyección checkout."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("proyeccion", type=Path)
parser.add_argument("output", type=Path)
args = parser.parse_args()
source = Path(__file__).resolve().parent
projection = args.proyeccion.resolve()
output = args.output.resolve()
output.mkdir()
subprocess.run([
    str(projection / "node_modules/.bin/esbuild"), str(source / "mount.js"),
    "--bundle", "--minify", "--format=esm",
    # The flow host reuses Proyección's protocol session and browser catalog.
    *(f"--alias:proyeccion/{name}={projection / 'src' / name}"
      for name in ("protocol.js", "browser-catalog.js", "surface-validation.js")),
    f"--outfile={output / 'mount.js'}",
], check=True, env={**os.environ, "NODE_PATH": str(projection / "node_modules")})
shutil.copyfile(source / "index.html", output / "index.html")
