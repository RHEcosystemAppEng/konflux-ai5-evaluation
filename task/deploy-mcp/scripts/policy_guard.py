#!/usr/bin/env python3
import os
import sys
import yaml

STRING_TAG = "tag:yaml.org,2002:str"
MAPPING_TAG = "tag:yaml.org,2002:map"
MERGE_TAG = "tag:yaml.org,2002:merge"
BINARY_TAG = "tag:yaml.org,2002:binary"
NULL_TAG = "tag:yaml.org,2002:null"

RBAC_API_GROUP = "rbac.authorization.k8s.io"
READ_VERBS = {"get", "list", "watch"}
forbidden = {"NetworkPolicy", "ClusterRole", "ClusterRoleBinding"}
workloads = {"DaemonSet", "Deployment", "DeploymentConfig", "Job",
             "ReplicaSet", "ReplicationController", "Rollout", "StatefulSet"}

def validate_yaml_nodes(nodes):
    pending = list(nodes)
    seen = set()
    while pending:
        node = pending.pop()
        if node in seen:
            continue
        seen.add(node)
        if node.tag == BINARY_TAG:
            raise ValueError("chart must not use YAML binary tags")
        if isinstance(node, yaml.MappingNode):
            for key, value in node.value:
                if key.tag == MERGE_TAG:
                    raise ValueError("chart must not use YAML merge keys (<<)")
                pending.extend((key, value))
        elif isinstance(node, yaml.SequenceNode):
            pending.extend(node.value)

def validate(value):
    if isinstance(value, dict):
        if value.get("kind") in forbidden:
            raise ValueError("chart must not manage NetworkPolicies, ClusterRoles or ClusterRoleBindings")
        metadata = value.get("metadata") or {}
        labels = (metadata.get("labels") or {}) if isinstance(metadata, dict) else {}
        if any(str(key).startswith("abevalflow/") for key in labels):
            raise ValueError("chart must not set reserved abevalflow/ labels")
        for child in value.values():
            validate(child)
    elif isinstance(value, list):
        for child in value:
            validate(child)

def list_items(resource):
    items = resource.get("items")
    if not isinstance(items, list):
        return None
    kind = resource.get("kind")
    if not isinstance(kind, str) or not kind.endswith("List"):
        raise ValueError("a resource with a top-level items array must use a List kind")
    # Kubernetes can infer a typed list item's kind and apiVersion.
    # Require both explicitly so the guard checks the same resource Helm sees.
    for item in items:
        if not isinstance(item, dict) or not all(
            isinstance(item.get(field), str) and item[field] for field in ("kind", "apiVersion")
        ):
            raise ValueError("List items must declare kind and apiVersion")
    return items


def chart_resources(documents):
    for resource in documents:
        if isinstance(resource, dict):
            items = list_items(resource)
            if items is not None:
                yield from chart_resources(items)
            else:
                yield resource

def validate_role(role, approved_secrets):
    for rule in role.get("rules") or []:
        resources = set(rule.get("resources") or [])
        verbs = set(rule.get("verbs") or [])
        if (rule.get("apiGroups") != [""] or rule.get("nonResourceURLs")
                or not resources or not resources <= {"configmaps", "secrets"}
                or not verbs or not verbs <= READ_VERBS):
            raise ValueError("chart Roles may only grant read access to ConfigMaps and approved MCP Secrets")
        if "secrets" in resources:
            names = set(rule.get("resourceNames") or [])
            if verbs != {"get"} or not names or not names <= approved_secrets:
                raise ValueError("chart Roles may only get specific Secrets listed in credentials-secrets")

def validate_namespaces_and_rbac(documents, namespace, approved_secrets):
    roles = set()
    service_accounts = set()
    bindings = []
    for resource in chart_resources(documents):
        metadata = resource.get("metadata") or {}
        if not isinstance(metadata, dict):
            raise ValueError("chart resource metadata must be a mapping")
        if metadata.get("namespace") not in (None, "", namespace):
            raise ValueError("chart resources must use the evaluation namespace")
        kind = resource.get("kind")
        if kind not in ("Role", "RoleBinding", "ServiceAccount"):
            continue
        name = metadata.get("name")
        if kind == "ServiceAccount":
            if namespace and resource.get("apiVersion") == "v1" and name and name != "default":
                service_accounts.add(name)
            continue
        if not namespace or resource.get("apiVersion") != f"{RBAC_API_GROUP}/v1" or not name:
            raise ValueError("chart Roles and RoleBindings must be named resources in the evaluation namespace")
        if kind == "Role":
            validate_role(resource, approved_secrets)
            roles.add(name)
        else:
            bindings.append(resource)

    for binding in bindings:
        role = binding.get("roleRef") or {}
        if role.get("apiGroup") != RBAC_API_GROUP or role.get("kind") != "Role" or role.get("name") not in roles:
            raise ValueError("chart RoleBindings must refer to a Role defined by the chart")
        for subject in binding.get("subjects") or []:
            if (subject.get("kind") != "ServiceAccount" or subject.get("name") not in service_accounts
                    or (subject.get("namespace") or namespace) != namespace):
                raise ValueError("chart RoleBindings may only grant access to chart ServiceAccounts in the evaluation namespace")

def get_field(node, name):
    if not isinstance(node, yaml.MappingNode):
        return None
    return next((value for key, value in reversed(node.value)
                 if key.tag == STRING_TAG and key.value == name), None)

def with_field(node, name, value):
    if node is None or node.tag == NULL_TAG:
        fields = []
    elif isinstance(node, yaml.MappingNode):
        fields = [(key, child) for key, child in node.value
                  if key.tag != STRING_TAG or key.value != name]
    else:
        raise ValueError(f"expected a mapping when setting {name}")
    fields.append((yaml.ScalarNode(STRING_TAG, name), value))
    return yaml.MappingNode(MAPPING_TAG, fields, flow_style=getattr(node, "flow_style", None))

# Labels that identify chart pods as the MCP server for the run's NetworkPolicies.
MCP_LABELS = {"abevalflow/mcp-server": "true"}

def with_label(node, path, text):
    name, *remainder = path
    value = (with_label(get_field(node, name), remainder, text) if remainder
             else yaml.ScalarNode(STRING_TAG, text))
    return with_field(node, name, value)

def label_mcp_pods(resource, node):
    if not isinstance(resource, dict):
        return node
    kind = resource.get("kind", "")
    members = list_items(resource)
    if members is not None:
        items = get_field(node, "items")
        if isinstance(items, yaml.SequenceNode):
            labeled = [label_mcp_pods(item, child)
                       for item, child in zip(members, items.value)]
            return with_field(node, "items", yaml.SequenceNode(items.tag, labeled, flow_style=items.flow_style))
        return node
    if kind == "Pod":
        template, path = resource, ()
    elif kind == "CronJob":
        template = resource["spec"]["jobTemplate"]["spec"]["template"]
        path = ("spec", "jobTemplate", "spec", "template")
    elif kind in workloads:
        template = resource["spec"].get("template")
        path = ("spec", "template")
    else:
        return node
    if template is None:
        return node
    host_network = (template.get("spec") or {}).get("hostNetwork")
    if host_network is not None and host_network is not False:
        raise ValueError("chart Pods must not use hostNetwork")
    for key, text in MCP_LABELS.items():
        node = with_label(node, path + ("metadata", "labels", key), text)
    return node

# Validate loaded objects and add labels to nodes to preserve YAML scalar values.
manifest = sys.stdin.read()
try:
    nodes = list(yaml.compose_all(manifest, Loader=yaml.SafeLoader))
    validate_yaml_nodes(nodes)
    resources = list(yaml.safe_load_all(manifest))
    approved_secrets = {name.strip() for name in os.environ.get("CREDENTIALS_SECRETS", "").split(",") if name.strip()}
    validate_namespaces_and_rbac(resources, os.environ.get("NAMESPACE"), approved_secrets)
    documents = []
    for resource, node in zip(resources, nodes):
        if resource is not None:
            validate(resource)
            documents.append(label_mcp_pods(resource, node))
except (ValueError, yaml.YAMLError) as error:
    sys.exit(f"Unsafe MCP chart: {error}")
yaml.serialize_all(documents, sys.stdout, Dumper=yaml.SafeDumper, explicit_start=True)
