"""Walk a resource up its chain so the detail page can show where it lives."""

from apps.rbac import services


def _typed(resource):
    for attr in ("device", "virtualmachine", "cloudinstance", "clouddatabase"):
        child = getattr(resource, attr, None)
        if child is not None:
            return child
    return resource


def _hop(type_, obj, resource=None, user=None):
    """A platform object (機房、機櫃、vCenter…) is always named; a resource only if it's in scope."""
    if resource is None:
        return {"type": type_, "id": obj.pk, "name": str(obj), "resource_id": None}
    if user is not None and services.has_on_node(user, "resource.view", resource.node):
        return {"type": type_, "id": obj.pk, "name": str(obj), "resource_id": resource.pk}
    return {"type": type_, "id": None, "name": "（不在你的範圍）", "resource_id": None}


def chain_of(resource, user) -> list[dict]:
    from apps.assets.models import Device
    from apps.cloud.models import CloudDatabase, CloudInstance
    from apps.virtualization.models import VirtualMachine

    obj = _typed(resource)
    hops: list[dict] = []
    if isinstance(obj, Device):
        if obj.rack_id:
            hops += [_hop("idc", obj.rack.idc), _hop("rack", obj.rack)]
        hops.append(_hop("device", obj, obj, user))
        hv = getattr(obj, "hypervisor", None)
        if hv is not None:
            hops += [_hop("vcenter", hv.cluster.vcenter), _hop("cluster", hv.cluster), _hop("hypervisor", hv)]
    elif isinstance(obj, VirtualMachine):
        hv = obj.hypervisor
        if hv is not None:
            if hv.device is not None and hv.device.rack_id:
                hops += [_hop("idc", hv.device.rack.idc), _hop("rack", hv.device.rack)]
            if hv.device is not None:
                hops.append(_hop("device", hv.device, hv.device, user))
            hops += [_hop("vcenter", hv.cluster.vcenter), _hop("cluster", hv.cluster), _hop("hypervisor", hv)]
        hops.append(_hop("vm", obj, obj, user))
    elif isinstance(obj, (CloudInstance, CloudDatabase)):
        hops += [_hop("cloud_account", obj.region.account), _hop("region", obj.region)]
        if obj.vpc_id:
            hops.append(_hop("vpc", obj.vpc))
        hops.append(_hop(obj.kind, obj, obj, user))
    return hops


def detail_of(resource) -> dict:
    from django.forms.models import model_to_dict

    obj = _typed(resource)
    if obj is resource:
        return {}
    parent_fields = {f.name for f in resource._meta.concrete_fields}
    data = model_to_dict(obj, exclude=list(parent_fields))
    data.pop("resource_ptr", None)
    for k, v in list(data.items()):
        if hasattr(v, "isoformat"):
            data[k] = v.isoformat()
    if hasattr(obj, "u_end"):
        data["u_end"] = obj.u_end
    return data
