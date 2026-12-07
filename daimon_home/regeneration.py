"""Generate a pair's Home from its records and index the archive of its previous house.

The generated Home is a function of one records document: the same records always
produce the same publications. Nothing is hand-placed. Publications are applied as
the pair's bound daimon through the ordinary DAC actions, so authorship, editions,
grants and idempotency receipts stay with the Home writer.

    daimon-home-regenerate plan RECORDS
    daimon-home-regenerate apply RECORDS --binding BINDING --ledger LEDGER
    daimon-home-regenerate archive-index RECORDS --archive DIRECTORY

The archive index is static HTML without scripts plus a Markdown README. It lists
what the previous house held and how to resume work from it under the current
topic and project contracts. It copies no bytes and grants no access: serve the
archive only behind the pair-only publication named by the records.
"""
import argparse
from hashlib import sha256
import html
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import quote

from .onboarding import Refusal, check, http, read_private
from .publisher import load_binding
from .registry import encoded

SCHEMA = "dm.home-regeneration-records/v1"
CONTENT_LIMIT = 4096
AUDIENCES = {
    "public": "público",
    "vpn": "VPN de Daimon Matrix",
    "human": "solo la pareja",
    "individual": "personas seleccionadas",
    "tribe": "tribu seleccionada",
}


def load_records(path):
    records = json.loads(Path(path).read_text(encoding="utf-8"))
    check(isinstance(records, dict) and records.get("schema") == SCHEMA, "invalid_records")
    for key in ("home", "origin", "date", "being", "human", "archive"):
        check(key in records, "invalid_records")
    check(records["origin"].startswith("https://") and records["archive"]["url"].startswith("https://"),
          "invalid_records")
    return records


def bounded(lines, limit=CONTENT_LIMIT):
    """Join lines without exceeding the DAC note bound; say how many were left out."""
    kept = []
    for index, line in enumerate(lines):
        rest = len(lines) - index
        tail = f"\n… y {rest - 1} más en el archivo." if rest > 1 else ""
        if len("\n".join(kept + [line])) + len(tail) > limit:
            kept.append(f"… y {rest} más en el archivo.")
            break
        kept.append(line)
    return "\n".join(kept)


def publications(records):
    """The exact generated publications, in a stable order, keyed by slot."""
    being, human = records["being"]["name"], records["human"]["name"]
    legacy, house = records.get("legacy") or {}, records.get("house") or {}
    identity = [
        f"Home de {being} y {human}, generada el {records['date']} a partir de los registros de la pareja "
        "según el contrato compartido de Home (DAC v0) y los contratos de temas y proyectos.",
        "",
        "Lo que se ve acá sale de registros: la identidad de la pareja, sus temas, las publicaciones vigentes "
        "que cada visitante tiene permitido ver y el archivo de la casa anterior.",
        "",
        "Para seguir un trabajo de la casa anterior: abrí el archivo, elegí lo que quieran retomar, creen o "
        "elijan un tema (o un proyecto) para ese trabajo y vuelvan a publicarlo desde ese tema con el publicador "
        "de Home, en una revisión exacta. Los enlaces estables de las publicaciones anteriores siguen funcionando.",
    ]
    if legacy:
        identity += ["", f"Casa anterior: {legacy.get('entries', 0)} publicaciones vigentes "
                         f"({legacy.get('artifacts', 0)} obras, {legacy.get('links', 0)} enlaces, "
                         f"{legacy.get('files', 0)} archivos)."]
    if house:
        identity += [f"Casa en Holodeck: {house.get('summary', 'sin datos legibles')}."]
    topics = records.get("topics") or {}
    if topics.get("readable"):
        items = topics.get("items") or []
        lines = [f"{len(items)} temas registrados en la Gateway de la pareja:"] + [
            "• " + item["title"] + (" (con espacio de trabajo)" if item.get("workspace") else "")
            for item in items
        ]
        topic_text = bounded(lines)
    else:
        topic_text = ("Los registros de temas de esta pareja no son legibles desde el host que genera esta Home "
                      f"({topics.get('reason', 'sin fuente registrada')}). Aparecerán cuando su Gateway "
                      "los publique por el contrato de temas.")
    return [
        ("identity", {"title": f"{being} y {human}", "kind": "note", "content": bounded(identity)}),
        ("topics", {"title": "Temas", "kind": "note", "content": topic_text}),
        ("archive", {"title": f"Archivo de la casa anterior ({records['date']})", "kind": "link",
                     "content": records["archive"]["url"]}),
    ]


def digest(value):
    return sha256(encoded(value).encode()).hexdigest()


def atomic_json(path, value):
    path = Path(path)
    with NamedTemporaryFile("w", dir=path.parent, prefix=".regen-", delete=False) as stream:
        stream.write(encoded(value))
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(stream.name, 0o600)
    os.replace(stream.name, path)


def apply(records, binding, ledger_path, attempts=3):
    """Converge the Home to the generated publications as the bound daimon."""
    check(binding["home"] == records["home"], "home_mismatch")
    ledger = read_private(ledger_path) if os.path.lexists(ledger_path) else {}
    home = quote(binding["home"], safe="")
    results = {}
    for slot, desired in publications(records):
        for _ in range(attempts):
            snapshot = http(binding["base"], "/resources/" + home, binding["token"])
            current = {entry["ref"]: entry for entry in snapshot["data"]["publications"]}
            known = ledger.get(slot, {}).get("publication")
            if known is None:
                # Adopt an identical earlier write whose result was lost.
                known = next((ref for ref, entry in current.items() if entry["author"] == binding["actor"]
                              and all(entry[k] == desired[k] for k in desired)), None)
            if known is not None and known in current and all(current[known][k] == desired[k] for k in desired):
                ledger[slot] = {"publication": known, "content_sha256": digest(desired)}
                atomic_json(ledger_path, ledger)
                results[slot] = {"publication": known, "changed": False}
                break
            args = dict(desired, **({"publication": known} if known else {"readers": [], "hiddenOn": []}))
            key = "regen-" + digest({"slot": slot, "args": args, "revision": snapshot["revision"]})[:48]
            try:
                response = http(binding["base"], "/actions/home.publish", binding["token"], {
                    "target": binding["home"], "expectedRevision": snapshot["revision"],
                    "idempotencyKey": key, "args": args})
            except Refusal as error:
                if str(error) == "home_http_status_mismatch":
                    continue  # stale revision: read again and recompute
                raise
            ref = response["result"]["ref"]
            ledger[slot] = {"publication": ref, "content_sha256": digest(desired)}
            atomic_json(ledger_path, ledger)
            results[slot] = {"publication": ref, "edition": response["result"]["edition"], "changed": True}
            break
        else:
            raise Refusal("home_revision_contended")
    return results


def esc(value):
    return html.escape(str(value), quote=True)


RESUME = [
    "Elegí qué querés retomar (una publicación, una obra o un objeto de la casa).",
    "Creá un tema nuevo para ese trabajo (o usá uno existente) desde cualquier superficie: Telegram, la web "
    "o Holodeck. El tema tiene su espacio de trabajo permanente y su CONTINUITY.md.",
    "Si el trabajo va a continuar, convertilo en proyecto: un repositorio Git, un checkpoint de proyecto "
    "con la revisión exacta y los issues del proyecto.",
    "Copiá desde este archivo al espacio de trabajo del tema solo lo que vas a usar; el archivo no se modifica.",
    "Para mostrarlo de nuevo, publicalo desde el tema con el publicador de Home en una revisión exacta, "
    "eligiendo su audiencia. Así entra a la Home nueva y a la casa de Holodeck por los registros.",
    "Los enlaces estables de la casa anterior siguen abriendo cada publicación con su audiencia original.",
]


PARTS = {
    "casa-web/snapshot": "copia verificada de las ediciones vigentes (ledger, índice y bytes por SHA-256)",
    "casa-web/publicaciones": "las mismas publicaciones en la estructura original del almacén",
    "casa-web/almacen-completo": "el almacén completo, con historial de ediciones",
    "casa-web/copias-migracion-20261201": "copias anteriores de la migración del 2026-12-01",
    "holodeck": "exportación de la casa en Holodeck con su revisión y hashes de recursos",
}


def archive_index(records, archive):
    """Write index.html and LEEME.md for an archive directory from its own ledgers."""
    archive = Path(archive)
    being, human, date = records["being"]["name"], records["human"]["name"], records["date"]
    state_path = archive / "casa-web" / "snapshot" / "legacy-state.json"
    entries = json.loads(state_path.read_text())["entries"] if state_path.exists() else []
    house = records.get("house") or {}
    legacy = records.get("legacy") or {}
    origin = records["origin"]
    rows, md_rows, counts = [], [], {}
    for entry in sorted(entries, key=lambda e: (e.get("updated_at") or "", e.get("id") or ""), reverse=True):
        counts[entry.get("kind")] = counts.get(entry.get("kind"), 0) + 1
        audience = AUDIENCES.get(entry.get("visibility"), entry.get("visibility") or "desconocida")
        title = str(entry.get("title") or entry.get("id"))
        if entry.get("kind") == "link":
            where = [(entry.get("url") or "", entry.get("url") or "")]
        else:
            base = "casa-web/publicaciones/objects/" + quote(entry["object"])
            files = entry.get("files") or []
            first = entry.get("entrypoint") or (files[0] if files else "")
            where = [(base + "/" + quote(first), "abrir copia"), (base + "/", f"{len(files)} archivos")]
        stable = origin + "/view/" + entry["artifact_ref"] if entry.get("artifact_ref") else ""
        cells = " · ".join(f'<a href="{esc(href)}">{esc(label)}</a>' for href, label in where if href)
        if stable:
            cells += f' · <a href="{esc(stable)}">enlace estable</a>'
        day = (entry.get("updated_at") or "")[:10]
        rows.append(f"<tr><td>{esc(title)}</td><td>{esc(entry.get('kind'))}</td><td>{esc(audience)}</td>"
                    f"<td>{esc(day)}</td><td>{cells}</td></tr>")
        md_rows.append(f"| {title.replace('|', '/')} | {entry.get('kind')} | {audience} | {day} | "
                       f"{stable or entry.get('url') or ''} |")
    house_items = house.get("items") or []
    house_html = (f"<p>{esc(house.get('summary', 'Sin datos de casa en Holodeck.'))}</p>"
                  + ("<ul>" + "".join(f"<li>{esc(i)}</li>" for i in house_items) + "</ul>" if house_items else ""))
    steps = "".join(f"<li>{esc(s)}</li>" for s in RESUME)
    present = [name for name in PARTS if (archive / name).is_dir()]
    technical = "".join(f'<li><a href="{esc(name)}/">{esc(name)}/</a>: {esc(PARTS[name])}</li>' for name in present)
    page = f"""<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Archivo de la casa anterior · {esc(being)}</title>
<style>body{{font:16px/1.5 system-ui,sans-serif;max-width:72rem;margin:2rem auto;padding:0 1rem}}
table{{border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid #ccc;padding:.3rem;text-align:left;vertical-align:top}}</style>
</head><body><main>
<h1>Archivo de la casa anterior de {esc(being)} y {esc(human)}</h1>
<p>Copia de solo lectura tomada el {esc(date)}. Nada se borró: la casa anterior sigue en su lugar y sus
enlaces estables siguen funcionando. Este archivo solo lo pueden abrir {esc(being)} y {esc(human)}.</p>
<h2>Qué había</h2>
<ul><li>Home web: {len(entries)} publicaciones vigentes ({counts.get('artifact', 0)} obras,
{counts.get('link', 0)} enlaces), {esc(legacy.get('files', 0))} archivos.</li>
<li>Holodeck: {esc(house.get('summary', 'sin datos'))}</li></ul>
<h2>Cómo retomar el trabajo con el contrato actual</h2><ol>{steps}</ol>
<h2>Publicaciones de la Home web</h2>
<p>Las copias se abren como archivos estáticos (sin ejecutar programas). Para usar una obra interactiva, abrí su
enlace estable o volvé a publicarla desde un tema.</p>
<table><thead><tr><th>Título</th><th>Tipo</th><th>Audiencia</th><th>Fecha</th><th>Abrir</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table>
<h2>Casa en Holodeck</h2>{house_html}
<h2>Contenido técnico</h2><ul>{technical}
<li><a href="inventario.json">inventario.json</a>: inventario con conteos y huellas.</li></ul>
</main></body></html>
"""
    readme = "\n".join([
        f"# Archivo de la casa anterior de {being} y {human}", "",
        f"Copia de solo lectura tomada el {date}. Nada se borró: la casa anterior sigue en su lugar y sus "
        "enlaces estables siguen funcionando.", "",
        "## Qué había", "",
        f"- Home web: {len(entries)} publicaciones vigentes ({counts.get('artifact', 0)} obras, "
        f"{counts.get('link', 0)} enlaces), {legacy.get('files', 0)} archivos.",
        f"- Holodeck: {house.get('summary', 'sin datos')}", "",
        "## Cómo abrir cada cosa", "",
        "- index.html: esta misma guía con enlaces.",
        *[f"- {name}/: {PARTS[name]}." for name in present], "",
        "## Cómo retomar el trabajo con el contrato actual", "",
        *[f"{i}. {s}" for i, s in enumerate(RESUME, 1)], "",
        "## Publicaciones", "",
        "| Título | Tipo | Audiencia | Fecha | Enlace |", "| --- | --- | --- | --- | --- |",
        *md_rows, "",
    ])
    (archive / "index.html").write_text(page, encoding="utf-8")
    (archive / "LEEME.md").write_text(readme, encoding="utf-8")
    return {"index_sha256": sha256(page.encode()).hexdigest(), "entries": len(entries)}


def main():
    parser = argparse.ArgumentParser(prog="daimon-home-regenerate", description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("plan").add_argument("records", type=Path)
    run = commands.add_parser("apply")
    run.add_argument("records", type=Path)
    run.add_argument("--binding", type=Path, required=True)
    run.add_argument("--ledger", type=Path, required=True)
    index = commands.add_parser("archive-index")
    index.add_argument("records", type=Path)
    index.add_argument("--archive", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        records = load_records(args.records)
        if args.action == "plan":
            result = [{"slot": slot, **value} for slot, value in publications(records)]
        elif args.action == "apply":
            result = apply(records, load_binding(args.binding), args.ledger)
        else:
            result = archive_index(records, args.archive)
    except Refusal as error:
        print(encoded({"state": "refused", "reason": str(error)}))
        raise SystemExit(2) from None
    print(encoded(result))


if __name__ == "__main__":
    main()
