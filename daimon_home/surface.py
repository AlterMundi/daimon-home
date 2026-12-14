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

    def list(self, id, children):
        return self.add(id, "List", children=[c for c in children if c], direction="vertical")


def event(name, **args):
    return {"event": {"name": name, "context": {"args": args}}}


def absolute(origin, path):
    return origin + path if origin and path.startswith("/") else path


def star(b, id, ref, title, marked, *, compact=False):
    """The viewer's own favorite toggle for one publication."""
    label = ("★" if marked else "☆") + ("" if compact else (" En favoritos" if marked else " Favorito"))
    name = f"Quitar {title} de mis favoritos" if marked else f"Agregar {title} a mis favoritos"
    return b.button(id, label, event(FAVORITE, publication=ref, favorite=not marked), variant="borderless", name=name)


def topic_meta(item, now):
    parts = []
    when = relative(item.get("last_activity"), now)
    if when:
        parts.append("Activo " + when)
    publications = item.get("publications") or []
    if publications:
        latest = relative(publications[0].get("published_at"), now)
        parts.append(plural(len(publications), "publicación", "publicaciones")
                     + (f" · la última {latest}" if latest else ""))
    return " · ".join(parts)


def topic_card(b, id, item, now, origin, mine):
    key, title = item["key"], item["title"]
    children = [b.heading(id + "_title", title, 3)]
    meta = topic_meta(item, now)
    if meta:
        children.append(b.text(id + "_meta", literal(meta), "caption"))
    if item.get("purpose"):
        children.append(b.text(id + "_purpose", literal(item["purpose"])))
    publications = (item.get("publications") or [])[:PREVIEW]
    if publications:
        rows = []
        for i, p in enumerate(publications):
            row = f"{id}_pub{i}"
            rows.append(b.row(row, [
                b.image(row + "_thumb", absolute(origin, p["image"]), p["title"], "icon") if p.get("image") else None,
                b.add(row + "_title", "Text", text=literal(p["title"]), weight=1),
                star(b, row + "_star", p["ref"], p["title"], p["ref"] in mine, compact=True),
            ], align="center"))
        children.append(b.column(id + "_published", [b.text(id + "_published_label", "**Publicó**")] + rows,
                                 ))
    children.append(b.button(id + "_open", "Abrir tema", event(OPEN_TOPIC, topic=key),
                             name=f"Abrir el tema {title}"))
    return b.card(id, children)


def publication_card(b, id, entry, now, origin, mine, *, when_key="published_at", extra=()):
    """A publication card: optional image, title, summary, date, its exact viewer link and the viewer's star."""
    children = []
    if entry.get("image"):
        children.append(b.image(id + "_image", absolute(origin, entry["image"]), entry["title"], "header"))
    children.append(b.heading(id + "_title", entry["title"], 3))
    children.extend(extra)
    summary = entry.get("summary")
    if summary:
        children.append(b.text(id + "_summary", literal(summary)))
    when = relative(entry.get(when_key), now)
    kind = {"artifact": "Obra", "link": "Enlace", "note": "Nota"}.get(entry.get("kind"), "")
    meta = " · ".join(x for x in (kind, ("publicado " + when) if when else "") if x)
    if meta:
        children.append(b.text(id + "_meta", literal(meta), "caption"))
    url = entry.get("url") or absolute(origin, entry.get("viewer", ""))
    actions = [b.link(id + "_open", "Abrir", url, name="Abrir " + entry["title"]) if url else None,
               star(b, id + "_star", entry["ref"], entry["title"], entry["ref"] in mine)]
    children.append(b.row(id + "_actions", actions, align="center"))
    return b.card(id, children)


def note_card(b, id, entry, mine):
    children = [b.heading(id + "_title", entry["title"], 3)]
    actions = []
    if entry["kind"] == "link":
        children.append(b.text(id + "_content", literal(entry["content"]), "caption"))
        actions.append(b.link(id + "_open", "Abrir enlace", entry["content"], name="Abrir " + entry["title"]))
    else:
        children.append(b.text(id + "_content", literal(entry["content"])))
    actions.append(star(b, id + "_star", entry["ref"], entry["title"], entry["ref"] in mine))
    children.append(b.row(id + "_actions", actions, align="center"))
    return b.card(id, children)


def chooser(actor, viewer, roles):
    if actor == viewer:
        return "Elegido por vos"
    return {"daimon": "Elegido por el daimon", "human": "Elegido por el humano"}.get(roles.get(actor), "Elegido")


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
            now=None, origin="", viewer=None, roles=None):
    """The Home page.

    topics: the pair's topic records, "unavailable" when the pair should see them but
    they cannot be read, or None for any other actor. generated: slot -> publication
    ref of the publications generated from the pair's records (identity, topics, archive).
    viewer and roles name the acting actor and the pair's actor roles, for favorites.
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
        header.append(b.text("title", "# " + literal(identity["title"])))
        header.append(b.text("lead", "Los temas en los que están trabajando, lo que publicó cada uno "
                             "y lo que eligieron ver primero."))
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
    for i, favorite in enumerate(favorites):
        ref = favorite["publication"]
        if ref in shown or ref not in known:
            continue
        shown.add(ref)
        id = f"fav_{len(cards)}"
        markers = sorted({chooser(f["actor"], viewer, roles or {}) for f in favorites if f["publication"] == ref})
        extra = [b.text(id + "_who", literal(" · ".join(markers)), "caption")]
        topic = origin_topic.get(ref)
        if topic:
            extra.insert(0, b.button(id + "_topic", "Tema: " + literal(topic["title"]) + " →",
                                     event(OPEN_TOPIC, topic=topic["key"]), variant="borderless",
                                     name=f"Abrir el tema {topic['title']}"))
        cards.append(publication_card(b, id, known[ref], now, origin, mine, extra=extra))
    if cards:
        children.append(b.column("favorites", [
            b.heading("favorites_heading", "★ Favoritos"),
            b.text("favorites_note", "Lo que eligieron ver primero, el último elegido arriba.", "caption"),
            b.list("favorites_list", cards)]))
    if topics == "unavailable":
        children.append(b.column("topics", [
            b.heading("topics_heading", "Temas activos"),
            b.text("topics_unavailable", "Los temas no se pueden leer en este momento. "
                   "Vuelven a aparecer cuando la Gateway responda.", "caption")]))
    elif isinstance(topics, dict):
        active = topics.get("items", [])
        days = topics.get("window_days", 14)
        section = [b.heading("topics_heading", "Temas activos"),
                   b.text("topics_note", literal(f"Por última actividad o publicación · últimos {days} días"),
                          "caption")]
        if active:
            section.append(b.list("topics_list", [topic_card(b, f"topic_{i}", item, now, origin, mine)
                                                  for i, item in enumerate(active)]))
        else:
            section.append(b.text("topics_empty", f"Ningún tema tuvo actividad en los últimos {days} días."))
        more = topics.get("more") or []
        if more:
            section.append(b.text("topics_more", literal(
                f"También con actividad: {', '.join(more[:24])}" + ("…" if len(more) > 24 else "")), "caption"))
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
    section = [b.heading("publications_heading", "Publicaciones")]
    if notes:
        section += [b.heading("notes_heading", "Notas de la pareja", 3),
                    b.list("notes_list", [note_card(b, "publication_" + e["ref"], e, mine) for e in notes])]
    for name, label, group in (("works", "Obras", works), ("links", "Enlaces", links)):
        if group:
            section += [b.heading(name + "_heading", label, 3),
                        b.list(name + "_list", [publication_card(b, "legacy_" + e["ref"], dict(e, summary=e.get("content")),
                                                                 now, origin, mine, when_key="updated_at")
                                                for e in group])]
    if archive:
        section.append(b.card("archive", [
            b.heading("archive_title", archive["title"], 3),
            b.text("archive_note", "Copia de solo lectura de la casa anterior, visible solo para la pareja.",
                   "caption"),
            b.link("archive_open", "Abrir archivo", archive["content"], name="Abrir " + archive["title"])]))
    if len(section) == 1:
        section.append(b.text("publications_empty", "Todavía no hay publicaciones visibles para vos."))
    children.append(b.column("publications", section))

    model = {}
    if can_publish:
        model = {"title": "", "content": ""}
        fields = [b.heading("compose_heading", "Publicar una nota para la pareja", 3)]
        for key, label in (("title", "Título"), ("content", "Nota")):
            fields.append(b.add("compose_" + key, "TextField", label=label, value={"@path": "/" + key}))
        fields.append(b.button("publish", "Publicar para la pareja", event(
            "home.publish", title={"@path": "/title"}, content={"@path": "/content"}, kind="note", readers=[]),
            variant="primary"))
        children.append(b.card("compose", fields))
    if identity:
        children.append(b.card("about", [b.heading("about_heading", "Sobre esta Home", 3)] + [
            b.text(f"about_{i}", literal(part)) for i, part in enumerate(identity["content"].split("\n\n"))]))
    del root
    return surface(b.components, model)


def project_topic(snapshot, topics, key, *, now=None, origin="", viewer=None):
    """The detail of one of the pair's topics: what it published, where it stands and how to continue."""
    now = now or datetime.now(timezone.utc)
    item = topic_index(topics).get(key)
    b = Builder()
    b.column("root", [])
    children = b.components[0]["children"]
    children.append(b.button("back", "← Volver a la Home", event(CLOSE_TOPIC), variant="borderless",
                             name="Volver a la Home"))
    if item is None:
        children.append(b.text("missing", "Este tema ya no aparece entre los temas de la pareja."))
        return surface(b.components, surface_id=TOPIC_SURFACE)
    title = item["title"]
    mine = {f["publication"] for f in snapshot["data"].get("favorites", []) if f["actor"] == viewer}
    head = [b.text("eyebrow", "Tema", "caption"), b.text("title", "# " + literal(title))]
    if item.get("purpose"):
        head.append(b.text("purpose", literal(item["purpose"])))
    when = relative(item.get("last_activity"), now)
    moment = instant(item.get("last_activity"))
    if when and moment:
        head.append(b.text("activity", literal(f"Última actividad {when} ({day(moment)}, "
                                               f"{moment:%H:%M} UTC)"), "caption"))
    children.append(b.column("header", head))
    actions = []
    link = topics.get("chat_link") if isinstance(topics, dict) else None
    if link:
        actions.append(b.link("continue", "Continuar en Telegram", link, variant="primary",
                              name=f"Continuar {title} en Telegram"))
    if actions:
        children.append(b.row("actions", actions, align="center"))
    if link:
        children.append(b.text("continue_note", literal(
            f"Abre el chat de la pareja en Telegram; elegí el tema «{title}». "
            "Telegram no ofrece un enlace directo a un tema de un chat privado."), "caption"))

    publications = item.get("publications") or []
    published = [b.heading("published_heading", "Lo que publicó")]
    if publications:
        published.append(b.list("published_list", [publication_card(b, f"pub_{i}", p, now, origin, mine)
                                                   for i, p in enumerate(publications)]))
        published.append(b.text("published_note", "Atribuidas por el recibo del publicador de Home registrado "
                                "en la conversación de este tema.", "caption"))
    else:
        published.append(b.text("published_empty", "No hay publicaciones atribuidas a este tema.", "caption"))
    children.append(b.column("published", published))

    sections = item.get("sections") or []
    if sections:
        status = [b.heading("status_heading", "Dónde está")]
        for i, section in enumerate(sections):
            status += [b.heading(f"status_{i}_title", section["title"], 3),
                       b.text(f"status_{i}_text", literal(section["text"]))]
        if item.get("source") == "observer":
            seen = instant(item.get("source_observed_at"))
            status.append(b.text("status_source", literal(
                "Resumen del observador de la Gateway" + (f" ({day(seen)})" if seen else "")
                + ". Interpreta la conversación retenida; no certifica que algo esté terminado."), "caption"))
        else:
            status.append(b.text("status_source", "Del checkpoint del tema.", "caption"))
        children.append(b.column("status", status))
    return surface(b.components, surface_id=TOPIC_SURFACE)
