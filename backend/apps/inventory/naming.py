from apps.org.models import BusinessNode


def node_label_map() -> dict[int, str]:
    """{node_id: "支付 / 支付 API / prod"} without the company root. One query per request."""
    rows = list(BusinessNode.objects.values_list("pk", "name", "path", "parent_id"))
    names = {pk: name for pk, name, _, _ in rows}
    roots = {pk for pk, _, _, parent in rows if parent is None}
    out = {}
    for pk, _, path, _ in rows:
        ids = [int(x) for x in path.strip("/").split("/") if x]
        parts = [names[i] for i in ids if i in names and i not in roots]
        out[pk] = " / ".join(parts) if parts else names[pk]
    return out
