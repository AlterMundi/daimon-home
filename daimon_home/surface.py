"""One Basic Catalog projection for both Home hosts.

The Home page is a function of what the actor may see: the pair's topics (pair
only), its publications and the Home catalog. Every element is an A2UI Basic
Catalog component; the host's stylesheet maps the Home's selected appearance onto
the catalog's CSS variables.
"""
from datetime import datetime, timezone
import re

CATALOG = "https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json"
SURFACE = "publications"
TOPIC_SURFACE = "topic"
# Each projection surface of the same Home and the owner filter key it applies.
# Home's DAC decision selects what is available; a surface filter can only hide.
SURFACES = {SURFACE: "web", "house-publications": "holodeck"}
# Client-side navigation events. They change only the local view and never reach
# the DAC boundary; the host opens or closes the topic surface.
OPEN_TOPIC, CLOSE_TOPIC = "home.open-topic", "home.close-topic"
FAVORITE = "home.favorite"
PREVIEW = 3
MONTHS = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


def literal(value):
    # Basic Text supports Markdown. Keep publication content literal.
    return re.sub(r"([!#$%&()*+,./:;<=>?@\[\]\\^`_{|}~-])", r"\\\1", value)


def visible_on(entries, projection):
    """Apply one surface's owner filter to entries Home already authorized."""
    return [entry for entry in entries if projection not in entry.get("hiddenOn", ())]


def instant(value):
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00")[:32])
    except ValueError:
        match = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)", value)
        if not match:
            return None
        moment = datetime.fromisoformat(match.group(1) + "+00:00")
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def day(moment):
    return f"{moment.day} {MONTHS[moment.month - 1]}"


def relative(value, now):
    """Spanish relative time for a recorded instant ("hace 2 h")."""
    moment = instant(value)
    if moment is None:
        return None
    seconds = max(0, (now - moment).total_seconds())
    if seconds < 90:
        return "recién"
    if seconds < 3600:
        return f"hace {round(seconds / 60)} min"
    if seconds < 86400:
        return f"hace {round(seconds / 3600)} h"
    if seconds < 172800:
        return "ayer"
    if seconds < 30 * 86400:
        return f"hace {int(seconds // 86400)} días"
    return "el " + day(moment)


def plural(count, one, many):
    return f"{count} {one if count == 1 else many}"


class Builder:
    def __init__(self):
        self.components = []

    def add(self, id, component, **props):
        self.components.append({"id": id, "component": component, **props})
        return id

    def text(self, id, value, variant=None):
        if variant == "caption":
            # Captions are rendered as plain text, not Markdown: drop the literal escapes.
            value = re.sub(r"\\(.)", r"\1", value)
        props = {"text": value}
        if variant:
            props["variant"] = variant
        return self.add(id, "Text", **props)

    def heading(self, id, value, level=2):
        return self.text(id, "#" * level + " " + literal(value))

    def column(self, id, children, **props):
        return self.add(id, "Column", children=[c for c in children if c], **props)

    def row(self, id, children, **props):
        return self.add(id, "Row", children=[c for c in children if c], **props)

    def card(self, id, children):
        inner = self.column(id + "_body", children)
        return self.add(id, "Card", child=inner)

    def button(self, id, label, action, *, variant=None, name=None):
        self.text(id + "_label", label)
        props = {"child": id + "_label", "action": action}
        if variant:
            props["variant"] = variant
        if name:
            props["@accessibility"] = {"label": name}
        return self.add(id, "Button", **props)

    def link(self, id, label, url, *, variant=None, name=None):
        return self.button(id, label, {"functionCall": {"@call": "openUrl", "args": {"url": url}}},
                           variant=variant, name=name)

    def image(self, id, url, description, variant="mediumFeature"):
        return self.add(id, "Image", url=url, description=description, fit="cover", variant=variant)

    def divider(self, id):
        return self.add(id, "Divider")

    def list(self, id, children):
        return self.add(id, "List", children=[c for c in children if c], direction="vertical")


def event(name, **args):
    return {"event": {"name": name, "context": {"args": args}}}


def absolute(origin, path):
    return origin + path if origin and path.startswith("/") else path


def star(b, id, ref, title, marked):
    """The viewer's own favorite toggle for one publication: an icon-sized glyph, a 44px target."""
    name = f"Quitar {title} de mis favoritos" if marked else f"Agregar {title} a mis favoritos"
    return b.button(id, "★" if marked else "☆", event(FAVORITE, publication=ref, favorite=not marked), name=name)


def opener(b, id, title, url):
    return b.link(id, "↗", url, name="Abrir " + title)


def grid(b, id, cards, columns):
    """Cards in one column (a list) or in rows of equal cells; the client chooses the column count."""
    if columns <= 1:
        return b.list(id, cards)
    by_id = {c["id"]: c for c in b.components}
    rows = []
    for start in range(0, len(cards), columns):
        cells = cards[start:start + columns]
        for cell in cells:
            by_id[cell]["weight"] = 1
        cells += [b.add(f"{id}_pad{start}_{i}", "Column", children=[], weight=1)
                  for i in range(columns - len(cells))]
        rows.append(b.row(f"{id}_row{start}", cells, align="stretch"))
    return b.column(id, rows)


def topic_meta(item, now, *, long=False):
    parts = []
    when = relative(item.get("last_activity"), now)
    if when:
        parts.append(when)
    count = len(item.get("publications") or [])
    if count:
        parts.append(plural(count, "publicación", "publicaciones"))
    return " · ".join(parts)


def topic_card(b, id, item, now, origin, mine):
    """A compact topic card: the title row opens the topic; one line of purpose; its latest publication."""
    key, title = item["key"], item["title"]
    head = b.row(id + "_head", [b.text(id + "_title", "**" + literal(title) + "**"),
                                b.text(id + "_meta", literal(topic_meta(item, now) + " ›"), "caption")],
                 align="center")
    children = [b.add(id + "_open", "Button", child=head, action=event(OPEN_TOPIC, topic=key),
                      **{"@accessibility": {"label": f"Abrir el tema {title}"}})]
    if item.get("purpose"):
        children.append(b.text(id + "_purpose", literal(clip(item["purpose"], 90)), "caption"))
    publications = item.get("publications") or []
    if publications:
        p = publications[0]
        row = id + "_pub0"
        children.append(b.row(row, [
            b.image(row + "_thumb", absolute(origin, p["image"]), p["title"], "icon") if p.get("image") else None,
            b.add(row + "_title", "Text", text="↳ " + literal(clip(p["title"], 70)), weight=1),
            star(b, row + "_star", p["ref"], p["title"], p["ref"] in mine),
        ], align="center"))
    return b.card(id, children)


def clip(text, limit):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1].rsplit(" ", 1)[0] + "…"


def publication_card(b, id, entry, now, origin, mine, *, when_key="published_at", extra=()):
    """A compact publication card: optional image, title with open and star, one caption line."""
    children = []
    if entry.get("image"):
        children.append(b.image(id + "_image", absolute(origin, entry["image"]), entry["title"], "header"))
    url = entry.get("url") or absolute(origin, entry.get("viewer", ""))
    children.append(b.row(id + "_head", [
        b.add(id + "_title", "Text", text="**" + literal(entry["title"]) + "**", weight=1),
        opener(b, id + "_open", entry["title"], url) if url else None,
        star(b, id + "_star", entry["ref"], entry["title"], entry["ref"] in mine),
    ], align="center"))
    children.extend(extra)
    when = relative(entry.get(when_key), now)
    kind = {"artifact": "Obra", "link": "Enlace", "note": "Nota"}.get(entry.get("kind"), "")
    line = " · ".join(x for x in (kind, when or "", clip(entry["summary"], 80) if entry.get("summary") else "")
                      if x)
    if line:
        children.append(b.text(id + "_meta", literal(line), "caption"))
    return b.card(id, children)


def note_card(b, id, entry, mine):
    link = entry["content"] if entry["kind"] == "link" else None
    children = [b.row(id + "_head", [
        b.add(id + "_title", "Text", text="**" + literal(entry["title"]) + "**", weight=1),
        opener(b, id + "_open", entry["title"], link) if link else None,
        star(b, id + "_star", entry["ref"], entry["title"], entry["ref"] in mine),
    ], align="center")]
    children.append(b.text(id + "_content", literal(clip(entry["content"], 280)),
                           "caption" if link else None))
    return b.card(id, children)


def favorite_card(b, id, entry, topic, origin, mine, markers):
    """A favorite mini-card: its title, then its topic (opens the topic), open and star, and who chose it."""
    url = entry.get("url") or absolute(origin, entry.get("viewer", ""))
    children = [b.row(id + "_head", [
        b.image(id + "_image", absolute(origin, entry["image"]), entry["title"], "icon") if entry.get("image") else None,
        b.add(id + "_title", "Text", text="**" + literal(entry["title"]) + "**", weight=1),
    ], align="center")]
    foot = []
    if topic:
        foot.append(b.add(id + "_topic", "Button", child=b.text(id + "_topic_label", literal(topic["title"]),
                                                                "caption"),
                          action=event(OPEN_TOPIC, topic=topic["key"]), weight=1,
                          **{"@accessibility": {"label": f"Abrir el tema {topic['title']}"}}))
    else:
        foot.append(b.add(id + "_spacer", "Text", text="", weight=1))
    foot.append(opener(b, id + "_open", entry["title"], url) if url else None)
    foot.append(star(b, id + "_star", entry["ref"], entry["title"], entry["ref"] in mine))
    children.append(b.row(id + "_foot", foot, align="center"))
    children.append(b.text(id + "_who", "Elegido por " + " y ".join(markers), "caption"))
    return b.card(id, children)


def chooser(actor, viewer, roles):
    if actor == viewer:
        return "vos"
    return {"daimon": "el daimon", "human": "el humano"}.get(roles.get(actor), "otro")


def topic_index(topics):
    if not isinstance(topics, dict):
        return {}
    return {item["key"]: item for item in [*topics.get("items", []), *topics.get("others", [])]
            if isinstance(item, dict) and isinstance(item.get("key"), str)}


def surface(components, model=None, surface_id=SURFACE):
    return [{"version": "1.0", "createSurface": {
        "surfaceId": surface_id, "catalogId": CATALOG, "sendDataModel": True,
        "components": components, "dataModel": model or {},
    }}]


def project(snapshot, can_publish, *, legacy=(), projection="web", topics=None, generated=None,
            now=None, origin="", viewer=None, roles=None, columns=1):
    """The Home page.

    topics: the pair's topic records, "unavailable" when the pair should see them but
    they cannot be read, or None for any other actor. generated: slot -> publication
    ref of the publications generated from the pair's records (identity, topics, archive).
    viewer and roles name the acting actor and the pair's actor roles, for favorites.
    columns: the client's layout choice (1 on phones, 2-3 on wider screens).
    """
    now = now or datetime.now(timezone.utc)
    generated = generated or {}
    b = Builder()
    root = b.column("root", [])
    children = b.components[0]["children"]
    entries = visible_on(snapshot["data"]["publications"], projection)
    by_ref = {entry["ref"]: entry for entry in entries}
    identity = by_ref.get(generated.get("identity"))

    header = [b.text("eyebrow", "Home", "caption")]
    if identity:
        header = [b.text("title", "# " + literal(identity["title"])),
                  b.text("lead", "Temas activos, lo que publicaron y sus favoritos.", "caption")]
    children.append(b.column("header", header))

    index = topic_index(topics)
    favorites = snapshot["data"].get("favorites", [])
    mine = {f["publication"] for f in favorites if f["actor"] == viewer}
    # What a favorite can show, from what this viewer may see. A favorite this
    # viewer cannot see is left out, never described.
    known, origin_topic = {}, {}
    for item in index.values():
        for p in item.get("publications") or []:
            known.setdefault(p["ref"], p)
            if p["ref"] not in origin_topic or (item.get("last_activity") or "") > (
                    origin_topic[p["ref"]].get("last_activity") or ""):
                origin_topic[p["ref"]] = item
    for e in legacy:
        known[e["ref"]] = {**known.get(e["ref"], {}), **e, "summary": e.get("content")}
    for e in entries:
        known[e["ref"]] = dict(e, summary=e["content"] if e["kind"] == "note" else None,
                               url=e["content"] if e["kind"] == "link" else None)
    shown, cards = set(), []
    for favorite in favorites:
        ref = favorite["publication"]
        if ref in shown or ref not in known:
            continue
        shown.add(ref)
        cards.append(favorite_card(b, f"fav_{len(cards)}", known[ref], origin_topic.get(ref), origin, mine,
                                   sorted({chooser(f["actor"], viewer, roles or {})
                                           for f in favorites if f["publication"] == ref})))
    if cards:
        children.append(b.column("favorites", [
            b.heading("favorites_heading", "★ Favoritos"),
            # A horizontal strip on phones, a grid on wider screens.
            b.add("favorites_list", "List", children=cards, direction="horizontal") if columns == 1
            else grid(b, "favorites_list", cards, columns)]))
    if topics == "unavailable":
        children.append(b.column("topics", [
            b.heading("topics_heading", "Temas activos"),
            b.text("topics_unavailable", "Los temas no se pueden leer en este momento. "
                   "Vuelven a aparecer cuando la Gateway responda.", "caption")]))
    elif isinstance(topics, dict):
        active = topics.get("items", [])
        days = topics.get("window_days", 14)
        section = [b.row("topics_top", [b.heading("topics_heading", "Temas activos"),
                                        b.text("topics_note", literal(f"últimos {days} días, por actividad"),
                                               "caption")], align="center")]
        if active:
            section.append(grid(b, "topics_list", [topic_card(b, f"topic_{i}", item, now, origin, mine)
                                                   for i, item in enumerate(active)], columns))
        else:
            section.append(b.text("topics_empty", f"Ningún tema tuvo actividad en los últimos {days} días."))
        more = topics.get("more") or []
        if more:
            section.append(b.text("topics_more", literal(
                f"También activos: {', '.join(more[:24])}" + ("…" if len(more) > 24 else "")), "caption"))
        children.append(b.column("topics", section))

    # Publications: the pair's notes, the archive and the Home catalog, grouped.
    skip = {generated.get("identity"), generated.get("archive")}
    if isinstance(topics, dict):
        skip.add(generated.get("topics"))  # the live topic sections replace the generated list
    notes = [entry for entry in entries if entry["ref"] not in skip]
    archive = by_ref.get(generated.get("archive"))
    works = sorted((e for e in legacy if e.get("kind") == "artifact"), key=lambda e: e.get("updated_at") or "",
                   reverse=True)
    links = sorted((e for e in legacy if e.get("kind") != "artifact"), key=lambda e: e.get("updated_at") or "",
                   reverse=True)
    section = [b.divider("publications_rule"), b.heading("publications_heading", "Publicaciones")]
    group_cards = []
    if notes:
        group_cards.append(("notes", "Notas de la pareja", [note_card(b, "publication_" + e["ref"], e, mine)
                                                             for e in notes]))
    for name, label, group in (("works", "Obras", works), ("links", "Enlaces", links)):
        if group:
            group_cards.append((name, label, [publication_card(b, "legacy_" + e["ref"], dict(e, summary=e.get("content")),
                                                               now, origin, mine, when_key="updated_at")
                                              for e in group]))
    if archive:
        archive_card = b.card("archive", [b.row("archive_head", [
            b.add("archive_title", "Text", text="**" + literal(archive["title"]) + "**", weight=1),
            opener(b, "archive_open", archive["title"], archive["content"])], align="center"),
            b.text("archive_note", "Copia de solo lectura de la casa anterior, solo para la pareja.", "caption")])
        group_cards.append(("archive_group", "Archivo", [archive_card]))
    for name, label, group in group_cards:
        section += [b.heading(name + "_heading", label, 3), grid(b, name + "_list", group, columns)]
    if len(section) == 2:
        section.append(b.text("publications_empty", "Todavía no hay publicaciones visibles para vos."))
    children.append(b.column("publications", section))

    model = {}
    if can_publish:
        model = {"title": "", "content": ""}
        fields = [b.heading("compose_heading", "Nota para la pareja", 3)]
        for key, label in (("title", "Título"), ("content", "Nota")):
            fields.append(b.add("compose_" + key, "TextField", label=label, value={"@path": "/" + key}))
        fields.append(b.button("publish", "Publicar para la pareja", event(
            "home.publish", title={"@path": "/title"}, content={"@path": "/content"}, kind="note", readers=[]),
            variant="primary"))
        children.append(b.card("compose", fields))
    if identity:
        children.append(b.column("about", [b.heading("about_heading", "Sobre esta Home", 3)] + [
            b.text(f"about_{i}", literal(part), "caption")
            for i, part in enumerate(identity["content"].split("\n\n"))]))
    del root
    return surface(b.components, model)


def project_topic(snapshot, topics, key, *, now=None, origin="", viewer=None, columns=1):
    """The detail of one of the pair's topics: how to continue, what it published and where it stands."""
    now = now or datetime.now(timezone.utc)
    item = topic_index(topics).get(key)
    b = Builder()
    b.column("root", [])
    children = b.components[0]["children"]
    back = b.button("back", "← Home", event(CLOSE_TOPIC), name="Volver a la Home")
    if item is None:
        children += [back, b.text("missing", "Este tema ya no aparece entre los temas de la pareja.")]
        return surface(b.components, surface_id=TOPIC_SURFACE)
    title = item["title"]
    mine = {f["publication"] for f in snapshot["data"].get("favorites", []) if f["actor"] == viewer}
    moment = instant(item.get("last_activity"))
    meta = topic_meta(item, now)
    if moment:
        meta += f" · {day(moment)} {moment:%H:%M} UTC"
    head = [back, b.text("title", "# " + literal(title)), b.text("activity", literal("Activo " + meta), "caption")]
    if item.get("purpose"):
        head.append(b.text("purpose", literal(item["purpose"])))
    link = topics.get("continue_link") if isinstance(topics, dict) else None
    if link:
        head.append(b.row("actions", [
            b.link("continue", "Continuar en DaimonApp", link, variant="primary",
                   name=f"Continuar {title} en DaimonApp"),
            # DaimonApp's conversation view has no per-topic address yet: say where to go.
            b.add("continue_note", "Text", text=f"elegí «{title}» en la lista de sesiones", variant="caption",
                  weight=1),
        ], align="center"))
    children.append(b.column("header", head))

    publications = item.get("publications") or []
    published = [b.divider("published_rule"), b.heading("published_heading", "Lo que publicó")]
    if publications:
        published.append(grid(b, "published_list", [publication_card(b, f"pub_{i}", p, now, origin, mine)
                                                    for i, p in enumerate(publications)], columns))
        inferred = sum(1 for p in publications if p.get("provenance") != "exact")
        if not inferred:
            note = "Publicadas desde este tema."
        elif inferred == len(publications):
            note = "Atribuidas por el recibo del publicador de Home en la conversación de este tema."
        else:
            note = (f"Publicadas desde este tema; {inferred} anterior{'es' if inferred > 1 else ''} a ese registro, "
                    "atribuida" + ("s" if inferred > 1 else "") + " por el recibo del publicador en su conversación.")
        published.append(b.text("published_note", note, "caption"))
    else:
        published.append(b.text("published_empty", "No hay publicaciones atribuidas a este tema.", "caption"))
    children.append(b.column("published", published))

    sections = item.get("sections") or []
    if sections:
        status = [b.divider("status_rule"), b.heading("status_heading", "Dónde está")]
        for i, section in enumerate(sections):
            status.append(b.text(f"status_{i}_text", "**" + literal(section["title"]) + ".** "
                                 + literal(section["text"])))
        if item.get("source") == "observer":
            seen = instant(item.get("source_observed_at"))
            status.append(b.text("status_source", literal(
                "Resumen del observador de la Gateway" + (f" ({day(seen)})" if seen else "")
                + ". Interpreta la conversación retenida; no certifica que algo esté terminado."), "caption"))
        else:
            status.append(b.text("status_source", "Del checkpoint del tema.", "caption"))
        children.append(b.column("status", status))
    return surface(b.components, surface_id=TOPIC_SURFACE)
