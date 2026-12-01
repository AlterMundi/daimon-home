"""One Basic Catalog projection for both Home hosts."""
import re

CATALOG = "https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json"
SURFACE = "publications"


def literal(value):
    # Basic Text supports Markdown. Keep publication content literal.
    return re.sub(r"([!#$%&()*+,./:;<=>?@\[\]\\^`_{|}~-])", r"\\\1", value)


def project(snapshot, can_publish, *, legacy=()):
    components = [
        {"id": "root", "component": "Column", "children": ["heading"]},
        {"id": "heading", "component": "Text", "text": "Home"},
    ]
    children = components[0]["children"]
    model = {}
    if can_publish:
        model = {"title": "", "content": ""}
        for key, label in (("title", "Title"), ("content", "Note")):
            components.append({"id": key, "component": "TextField", "label": label,
                               "value": {"@path": "/" + key}})
            children.append(key)
        components.extend([
            {"id": "publish", "component": "Button", "child": "publishLabel",
             "action": {"event": {"name": "home.publish", "context": {"args": {
                 "title": {"@path": "/title"}, "content": {"@path": "/content"},
                 "kind": "note", "readers": [],
             }}}}},
            {"id": "publishLabel", "component": "Text", "text": "Publish to the pair"},
        ])
        children.append("publish")
    for entry in snapshot["data"]["publications"]:
        for field in ("title", "content"):
            key = "publication_" + entry["ref"] + "_" + field
            components.append({"id": key, "component": "Text", "text": literal(entry[field])})
            children.append(key)
    if legacy:
        components.append({"id": "legacy_heading", "component": "Text", "text": "Publicaciones del Home"})
        children.append("legacy_heading")
    for entry in legacy:
        key = "legacy_" + entry["ref"]
        text = " · ".join(literal(entry[field]) for field in ("title", "content") if entry[field])
        components.append({"id": key, "component": "Text", "text": text})
        children.append(key)
    return [{ "version": "1.0", "createSurface": {
        "surfaceId": SURFACE, "catalogId": CATALOG, "sendDataModel": True,
        "components": components, "dataModel": model,
    }}]
