"""Read and refresh the e2e journey's pinned default-branch heads.

The pins live in .github/workflows/check.yml. `heads` prints GitHub Actions
step outputs for the current default-branch heads and whether any pin drifted;
`apply` writes the given heads into the workflow. Only the standard library
and the `gh` CLI are used.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / "workflows" / "check.yml"
# name -> (environment variable, repository, default branch)
PINS = {
    "proyeccion": ("PROYECCION_REF", "AlterMundi/proyeccion", "main"),
    "holodeck": ("HOLODECK_REF", "AlterMundi/holodeck", "main"),
    "gateway": ("GATEWAY_REF", "AlterMundi/DaimonApp", "master"),
}
SHA = re.compile(r"[0-9a-f]{40}")


def pattern(name):
    variable = PINS[name][0]
    return re.compile(
        r"^(\s*" + variable + r": \$\{\{ inputs\." + name + r"_ref \|\| ')([0-9a-f]{40})(' \}\})$",
        re.MULTILINE,
    )


def read_pins(text):
    pins = {}
    for name in PINS:
        found = pattern(name).findall(text)
        if len(found) != 1:
            raise ValueError("expected exactly one pin for " + name)
        pins[name] = found[0][1]
    return pins


def write_pins(text, heads):
    for name, sha in heads.items():
        if name not in PINS or not SHA.fullmatch(sha):
            raise ValueError("invalid head for " + name)
        text, count = pattern(name).subn(lambda m: m[1] + sha + m[3], text)
        if count != 1:
            raise ValueError("expected exactly one pin for " + name)
    return text


def default_head(repository, branch):
    sha = subprocess.run(
        ["gh", "api", "repos/%s/commits/%s" % (repository, branch), "--jq", ".sha"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    if not SHA.fullmatch(sha):
        raise ValueError("unexpected head for " + repository)
    return sha


def main(argv):
    if argv[:1] == ["heads"] and len(argv) == 1:
        pins = read_pins(WORKFLOW.read_text())
        heads = {name: default_head(repo, branch) for name, (_, repo, branch) in PINS.items()}
        for name, sha in heads.items():
            print("%s=%s" % (name, sha))
        print("drift=" + ("true" if heads != pins else "false"))
        print("changes=" + json.dumps({n: [pins[n], heads[n]] for n in PINS if pins[n] != heads[n]}))
        return 0
    if argv[:1] == ["apply"] and len(argv) == 2:
        heads = json.loads(argv[1])
        WORKFLOW.write_text(write_pins(WORKFLOW.read_text(), heads))
        return 0
    print("usage: e2e_pins.py heads | apply JSON", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
