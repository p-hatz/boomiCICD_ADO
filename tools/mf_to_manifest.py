#!/usr/bin/env python3
"""
Turn a release definition (key=value lines, like InterfaceDefs/*.mf.Prod) into a pipeline manifest (YAML).

  python3 tools/mf_to_manifest.py InterfaceDefs/customer-mock.mf.Prod > manifest.yml

Keys (lists are comma separated; lines starting with # are comments):

  release            label for logs and notes (default: the file name)
  sourceAccount      Boomi account the components are copied from            (required)
  targetAccount      Boomi account they are promoted into                    (required)
  folder             exact path of the target folder  | folderId
  boomiEnvironment   Boomi environment to deploy to (default: the file suffix, e.g. Prod) | boomiEnvironmentId

  subProcesses       sub-processes, listed first
  processRoute       the Process Route component(s)
  webService         the listener (web service) process(es)
  apiService         the API Service component (one)
        -> deployed in that order, so dependencies come first

  mappings           connections to reuse in the target:  sourceId:targetId,sourceId:targetId
  planIds            API Management plan ID(s) in the target gateway
  keylessPlan        one of the plans, offered without a key
  authSourceId       authentication source for the API
  requiredRoles      role ID(s) the API requires
  applicationId      application ID(s) to subscribe to the API
  subscriptionPlanId plan those applications use (default: the first plan)
  exclusivePlans     true = the API ends up with exactly these plans (default false: add only)
  createApiIfMissing true = deploy the API through API Management if it is not deployed yet

  deploy             changed (default) | always | never   (for every listed component)
  listenerStatus     PAUSED = deploy listener processes paused
  createDependencies true (default) | false
  updateDependencies true | false (default)   sweep up the ordinary components the listed ones depend on (operations,
                     profiles, maps...): created if missing, OVERWRITTEN if present (when changed). Not swept: components
                     listed or mapped, and data tables (cross-references), which are created if missing and left alone.
                     A process, Process Route or API Service the release uses but does not list stops the release.
  restoreDeleted     true (default) | false   a deleted component that still holds a name is restored and updated
                     (Boomi will not reuse its name), instead of creating a numbered copy

Sections come after all the keys above (a key after a [section] line belongs to that section).
One section per item. A space followed by # starts a comment; values may be written in "double quotes".

  [components]       the deployable components of the release, one entry per id=, in dependency order
    name=<text>        optional, before its id=: the component's name in the source. The pipeline stops if the ID
                       turns out to be a different component.
    deploy=changed|always|never   optional, before its id=; default from the deploy key above
    id=<id>            the component's source ID. This line ends the entry.
    Entries are listed FIRST, in file order, then the subProcesses / processRoute / webService / apiService keys.
    Put dependencies before whatever uses them. tools/make_definition.py writes this block for you.
    (A [component] section per entry, with the same keys, is still accepted.)

  [connection]       Environment Extension: one connection field in the target environment, set after the deploy
                     (for example a database user name or password)
    component=<id>     the connection (source ID). It must be listed in mappings: a connection is never copied.
    field=<id>         the extension field, for example username or password
    value=<text>       the value (not allowed for an encrypted field such as a password)
    valueFrom=EXT_<NAME>  the NAME of a pipeline secret holding the value. Use this for passwords: the file never holds them.
    useDefault=true    revert the field to the connection's own value (then give no value)
    name=<text>        a label for readers; not checked

  Example:
    [connection]
    component=5b8d0d2a-0000-4000-8000-000000000001
    field=username
    value=svc_boomi

    [connection]
    component=5b8d0d2a-0000-4000-8000-000000000001
    field=password
    valueFrom=EXT_DB_PASSWORD
"""
import os
import re
import sys

import yaml

UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
ALIASES = {"subProcess": "subProcesses", "planId": "planIds", "applicationIds": "applicationId", "roles": "requiredRoles"}
KNOWN = {"release", "sourceAccount", "targetAccount", "folder", "folderId", "boomiEnvironment", "boomiEnvironmentId", "subProcesses",
         "processRoute", "webService", "apiService", "mappings", "planIds", "keylessPlan", "authSourceId", "requiredRoles",
         "applicationId", "subscriptionPlanId", "exclusivePlans", "createApiIfMissing", "deploy", "listenerStatus", "createDependencies",
         "updateDependencies", "restoreDeleted"}


EXT_NAME = re.compile(r"^EXT_[A-Z0-9_]+$")
SECTION = re.compile(r"^\[([A-Za-z]+)\]\s*(?:#.*)?$")
CONNECTION_KEYS = {"component", "field", "value", "valueFrom", "useDefault", "name"}
COMPONENT_KEYS = {"id", "name", "deploy"}
DEPLOY_MODES = ("changed", "always", "never")


def clean_value(v):
    """A value may be wrapped in double quotes; otherwise a space followed by # starts a comment."""
    v = v.strip()
    m = re.match(r'^"(.*)"\s*(?:\s#.*)?$', v)
    return m.group(1) if m else re.split(r"\s#", v, maxsplit=1)[0].strip()


def parse(path):
    """Returns (props, errs). props holds the top-level keys, plus '_sections': the [section] blocks in file order."""
    props, errs, sections, cur, pend = {}, [], [], None, {}

    def dangling():
        if pend:
            errs.append(f"line {pend['_line']}: {', '.join(k for k in pend if k != '_line')}= has no id= after it in [components]")
            pend.clear()

    with open(path, encoding="utf-8") as fh:
        for n, raw in enumerate(fh, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            m = SECTION.match(line)
            if m:
                dangling()
                cur = {"_line": n, "_type": m.group(1)}
                sections.append(cur)
                continue
            if "=" not in line:
                errs.append(f"line {n}: expected key=value")
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), clean_value(v)
            if cur is None:
                k = ALIASES.get(k, k)
                if k not in KNOWN:
                    errs.append(f"line {n}: unknown key '{k}'")
                props[k] = v
            elif cur["_type"] == "components":
                if k in ("name", "deploy"):
                    if k in pend:
                        errs.append(f"line {n}: '{k}' is given twice before one id= in [components]")
                    pend.setdefault("_line", n)
                    pend[k] = v
                elif k == "id":
                    entry = {"id": v, "_line": n, **{a: b for a, b in pend.items() if a != "_line"}}
                    cur.setdefault("_items", []).append(entry)
                    pend.clear()
                else:
                    errs.append(f"line {n}: unknown key '{k}' in [components] (use name=, deploy= and id=)")
            else:
                if k in cur:
                    errs.append(f"line {n}: '{k}' is given twice in the [{cur['_type']}] section at line {cur['_line']}")
                cur[k] = v
    dangling()
    props["_sections"] = sections
    return props, errs


def items(props, key):
    return [x.strip() for x in props.get(key, "").split(",") if x.strip()]


def flag(props, key, default=False):
    v = props.get(key)
    return default if v is None or v == "" else v.strip().lower() in ("true", "yes", "1")


def convert(props, path):
    errs = []

    def uuids(key, values):
        for v in values:
            if not UUID.match(v):
                errs.append(f"{key}: '{v}' is not a lowercase UUID")
        return values

    for key in ("sourceAccount", "targetAccount"):
        if not props.get(key):
            errs.append(f"{key} is required")
    comps = []
    for key in ("subProcesses", "processRoute", "webService", "apiService"):
        comps += uuids(key, items(props, key))
    api = items(props, "apiService")
    if len(api) > 1:
        errs.append("apiService: give one API Service")
    mode = props.get("deploy", "changed")
    if mode not in DEPLOY_MODES:
        errs.append(f"deploy must be one of {', '.join(DEPLOY_MODES)}")
    section_components = []

    def add_component(at, raw, kind):
        for k in sorted(set(raw) - {"_line", "_type"} - COMPONENT_KEYS):
            errs.append(f"{at}: unknown key '{k}' in [{kind}]")
        cid = raw.get("id", "")
        if not UUID.match(cid):
            errs.append(f"{at}: [{kind}] id must be a lowercase UUID")
        dep = raw.get("deploy", mode)
        if dep not in DEPLOY_MODES:
            errs.append(f"{at}: deploy must be one of {', '.join(DEPLOY_MODES)}")
        item = {"id": cid}
        if raw.get("name"):
            item["name"] = raw["name"]
        if dep != "changed":
            item["deploy"] = dep
        section_components.append(item)

    for sec in props.get("_sections", []):
        if sec["_type"] == "component":
            add_component(f"line {sec['_line']}", sec, "component")
        elif sec["_type"] == "components":
            for entry in sec.get("_items", []):
                add_component(f"line {entry['_line']}", entry, "components")
    if not comps and not section_components:
        errs.append("list at least one component (a [components] block, or subProcesses, processRoute, webService, apiService)")

    suffix = os.path.basename(path).rsplit(".", 1)[-1]
    target = {"account": props.get("targetAccount", "")}
    if props.get("folderId"):
        target["folder_id"] = props["folderId"]
    elif props.get("folder"):
        target["folder"] = props["folder"]
    if props.get("boomiEnvironmentId"):
        target["environment_id"] = props["boomiEnvironmentId"]
    else:
        target["environment"] = props.get("boomiEnvironment") or suffix

    mappings = {}
    for pair in items(props, "mappings"):
        if ":" not in pair:
            errs.append(f"mappings: '{pair}' should be sourceId:targetId")
            continue
        s, t = pair.split(":", 1)
        mappings[s.strip()] = t.strip()
        uuids("mappings", [s.strip(), t.strip()])

    manifest = {"release": props.get("release") or os.path.basename(path), "source": {"account": props.get("sourceAccount", "")},
                "target": target, "components": section_components + [({"id": c} if mode == "changed" else {"id": c, "deploy": mode})
                                                                      for c in comps]}
    if mappings:
        manifest["mappings"] = mappings

    plans, apps = uuids("planIds", items(props, "planIds")), uuids("applicationId", items(props, "applicationId"))
    keyless, auth = props.get("keylessPlan", ""), props.get("authSourceId", "")
    roles = uuids("requiredRoles", items(props, "requiredRoles"))
    sub_plan = props.get("subscriptionPlanId") or (plans[0] if plans else "")
    for key, v in (("keylessPlan", keyless), ("authSourceId", auth), ("subscriptionPlanId", sub_plan)):
        if v:
            uuids(key, [v])
    if apps and not sub_plan:
        errs.append("applicationId needs planIds or subscriptionPlanId")
    if api and (plans or auth or apps or roles or keyless):
        for p in (keyless, sub_plan):
            if p and p not in plans:
                plans.append(p)      # the plan must be attached to the API before anything subscribes to it
        entry = {"component": api[0], "plans": plans}
        if keyless:
            entry["keyless_plan"] = keyless
        if auth:
            entry["auth_source"] = auth
        if roles:
            entry["required_roles"] = roles
        if flag(props, "exclusivePlans"):
            entry["exclusive"] = True
        if flag(props, "createApiIfMissing"):
            entry["create_if_missing"] = True
        if apps:
            entry["subscriptions"] = [{"application": a, "plan": sub_plan} for a in apps]
        manifest["apim"] = [entry]
    elif not api and (plans or auth or apps):
        errs.append("plans, an authentication source or applications need an apiService")

    ext_connections, by_component, seen = [], {}, set()
    for sec in props.get("_sections", []):
        at = f"line {sec['_line']}"
        if sec["_type"] in ("component", "components"):
            continue
        if sec["_type"] != "connection":
            errs.append(f"{at}: unknown section [{sec['_type']}] (supported: components, connection)")
            continue
        for k in sorted(set(sec) - {"_line", "_type"} - CONNECTION_KEYS):
            errs.append(f"{at}: unknown key '{k}' in [connection]")
        comp, fld = sec.get("component", ""), sec.get("field", "")
        if not UUID.match(comp):
            errs.append(f"{at}: [connection] component must be a lowercase UUID (the connection's source ID)")
        elif comp not in mappings:
            errs.append(f"{at}: connection {comp} is not listed in mappings: a connection is never copied, so map it (sourceId:targetId)")
        if not fld:
            errs.append(f"{at}: [connection] needs field=")
        use_default = (sec.get("useDefault", "false").lower())
        if use_default not in ("true", "false"):
            errs.append(f"{at}: useDefault must be true or false")
        given = [k for k in ("value", "valueFrom") if k in sec] + (["useDefault"] if use_default == "true" else [])
        if len(given) != 1:
            errs.append(f"{at}: give exactly one of value, valueFrom or useDefault=true (got {', '.join(given) or 'none'})")
        if "valueFrom" in sec and not EXT_NAME.match(sec["valueFrom"]):
            errs.append(f"{at}: valueFrom must be the NAME of a secret and start with EXT_ (capital letters, digits, underscores); "
                        f"it must never be the password itself")
        if (comp, fld) in seen:
            errs.append(f"{at}: field '{fld}' of connection {comp} is set twice")
        seen.add((comp, fld))
        item = {"field": fld}
        if "value" in sec:
            item["value"] = sec["value"]
        elif "valueFrom" in sec:
            item["value_from"] = sec["valueFrom"]
        elif use_default == "true":
            item["use_default"] = True
        if comp not in by_component:
            by_component[comp] = {"component": comp, "fields": []}
            ext_connections.append(by_component[comp])
        if sec.get("name") and not by_component[comp].get("label"):
            by_component[comp]["label"] = sec["name"]
        by_component[comp]["fields"].append(item)
    if ext_connections:
        manifest["extensions"] = {"connections": ext_connections}

    options = {}
    if not flag(props, "createDependencies", True):
        options["create_dependencies"] = False
    if props.get("listenerStatus", "").upper() == "PAUSED":
        options["deploy_paused"] = True
    if flag(props, "updateDependencies", False):
        options["update_dependencies"] = True
    if not flag(props, "restoreDeleted", True):
        options["restore_deleted"] = False
    if options:
        manifest["options"] = options
    return manifest, errs


def main(argv):
    if len(argv) != 2:
        sys.exit(__doc__)
    props, errs = parse(argv[1])
    manifest, more = convert(props, argv[1])
    errs += more
    if errs:
        sys.exit(f"{argv[1]}:\n  - " + "\n  - ".join(errs))
    yaml.safe_dump(manifest, sys.stdout, sort_keys=False, default_flow_style=False)


if __name__ == "__main__":
    main(sys.argv)
