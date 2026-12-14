#!/usr/bin/env python3
"""Deterministic, style-only SVG series unification with auditable asset reuse.

The input SVG remains the scientific source of truth.  This program changes only
configured presentation attributes and inserts approved SVG assets into declared,
empty slots.  It never invents scientific labels, paths, nodes, or connectors.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import shutil
import struct
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
import xml.etree.ElementTree as ET

SVG = "http://www.w3.org/2000/svg"
XLINK = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG)
ET.register_namespace("xlink", XLINK)
ALLOWED = {
    "fill", "stroke", "stroke-width", "font-family", "font-size", "class",
    "marker-start", "marker-mid", "marker-end", "opacity", "fill-opacity",
    "stroke-opacity", "stroke-linecap", "stroke-linejoin", "stroke-dasharray",
    "color", "stop-color", "stop-opacity",
}
BANNED_XML = re.compile(br"<!\s*(?:DOCTYPE|ENTITY)", re.I)


def q(name: str) -> str:
    return f"{{{SVG}}}{name}"


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def parse_svg(path: Path) -> ET.Element:
    raw = path.read_bytes()
    if BANNED_XML.search(raw):
        raise ValueError(f"DTD/entity declarations are not accepted: {path.name}")
    root = ET.fromstring(raw)
    if local(root.tag) != "svg" or "viewBox" not in root.attrib:
        raise ValueError(f"Input must be an SVG with viewBox: {path.name}")
    return root


def input_path(base: Path, value: str) -> Path:
    p = Path(value)
    return p if p.is_absolute() else base / p


def output_path(root: Path, value: str) -> Path:
    pure = PurePosixPath(value)
    if pure.is_absolute() or ".." in pure.parts or not pure.parts:
        raise ValueError(f"Unsafe output-relative path: {value}")
    path = root.joinpath(*pure.parts)
    if path.resolve() == root.resolve() or root.resolve() not in path.resolve().parents:
        raise ValueError(f"Output escapes output directory: {value}")
    return path


def orientation(view_box: str) -> str:
    parts = [float(x) for x in re.split(r"[\s,]+", view_box.strip()) if x]
    if len(parts) != 4 or parts[2] <= 0 or parts[3] <= 0:
        raise ValueError(f"Invalid viewBox: {view_box}")
    return "landscape" if parts[2] > parts[3] else "portrait" if parts[2] < parts[3] else "square"


def parse_selector(selector: str):
    """Parse a deliberately small selector language (no combinators)."""
    pos = 0
    match = re.match(r"(?:\*|[A-Za-z_][\w:.-]*)", selector)
    if match:
        tag = match.group(0)
        pos = match.end()
    else:
        tag = "*"
    tests = []
    while pos < len(selector):
        if selector[pos] in ".#":
            kind = selector[pos]
            m = re.match(r"[\w-]+", selector[pos + 1:])
            if not m:
                raise ValueError(f"Invalid selector: {selector}")
            value = m.group(0)
            tests.append((kind, value))
            pos += 1 + len(value)
        elif selector[pos] == "[":
            end = selector.find("]", pos + 1)
            if end < 0:
                raise ValueError(f"Invalid selector: {selector}")
            body = selector[pos + 1:end]
            m = re.fullmatch(r"([\w:.-]+)(?:\s*=\s*(?:'([^']*)'|\"([^\"]*)\"|([^\s]+)))?", body)
            if not m:
                raise ValueError(f"Invalid attribute selector: {selector}")
            value = next((x for x in m.groups()[1:] if x is not None), None)
            tests.append(("attr", (m.group(1), value)))
            pos = end + 1
        else:
            raise ValueError(f"Unsupported selector (no spaces/combinators): {selector}")
    return tag, tests


def matches(element: ET.Element, parsed) -> bool:
    tag, tests = parsed
    if tag != "*" and local(element.tag) != tag:
        return False
    for kind, value in tests:
        if kind == "." and value not in element.get("class", "").split():
            return False
        if kind == "#" and element.get("id") != value:
            return False
        if kind == "attr":
            name, expected = value
            if name not in element.attrib or expected is not None and element.get(name) != expected:
                return False
    return True


def select(root: ET.Element, selector: str):
    parsed = parse_selector(selector)
    return [element for element in root.iter() if matches(element, parsed)]


def style_declarations(value: str):
    result = {}
    for item in value.split(";"):
        if ":" in item:
            key, val = item.split(":", 1)
            if key.strip():
                result[key.strip()] = val.strip()
    return result


def validate_style(style: dict) -> set[str]:
    allowed = set(style.get("allowed_attributes", sorted(ALLOWED)))
    if not allowed or not allowed <= ALLOWED:
        raise ValueError("allowed_attributes must be a non-empty subset of visual presentation attributes")
    rules = style.get("rules")
    if not isinstance(rules, list) or not rules:
        raise ValueError("style.rules must be a non-empty list")
    for rule in rules:
        parse_selector(rule.get("selector", ""))
        attrs = rule.get("attributes")
        if not isinstance(attrs, dict) or not attrs or not set(attrs) <= allowed:
            raise ValueError(f"Rule attributes are absent or not allowed: {rule.get('selector')}")
        for key, value in attrs.items():
            if not isinstance(value, (str, int, float)):
                raise ValueError(f"Style value for {key} must be scalar")
    for key in ("palette", "fonts"):
        if not isinstance(style.get(key), list) or not style[key]:
            raise ValueError(f"style.{key} must be a non-empty approved list")
    return allowed


def element_key(element: ET.Element, index: int) -> str:
    return element.get("id") or f"{local(element.tag)}[{index}]"


def apply_style(root: ET.Element, style: dict, figure_id: str):
    changes = []
    if any(local(element.tag) == "style" and "!important" in (element.text or "").lower() for element in root.iter()):
        raise ValueError(f"{figure_id}: CSS !important is unsupported; inline mirroring cannot guarantee computed style")
    for rule in style["rules"]:
        attrs = rule["attributes"]
        for index, element in enumerate(select(root, rule["selector"])):
            inline = style_declarations(element.get("style", ""))
            inline_changed = False
            for name, raw_value in attrs.items():
                value = str(raw_value)
                old = element.get(name)
                if old != value:
                    element.set(name, value)
                    changes.append({
                        "figure_id": figure_id, "element": element_key(element, index),
                        "selector": rule["selector"], "attribute": name,
                        "old": old, "new": value, "kind": "presentation-attribute",
                    })
                if inline.get(name) != value:
                    previous = inline.get(name)
                    inline[name] = value
                    inline_changed = True
                    changes.append({
                        "figure_id": figure_id, "element": element_key(element, index),
                        "selector": rule["selector"], "attribute": name,
                        "old": previous, "new": value, "kind": "inline-style-property",
                    })
            if inline_changed:
                element.set("style", "; ".join(f"{key}: {value}" for key, value in inline.items()))
    return changes


def empty_slot(element: ET.Element) -> bool:
    return len(element) == 0 and not (element.text or "").strip()


def prepare_assets(spec: dict, base: Path):
    assets = spec.get("assets", {})
    if not isinstance(assets, dict):
        raise ValueError("assets must be an object keyed by approved asset ID")
    prepared = {}
    for asset_id, entry in assets.items():
        if not re.fullmatch(r"[A-Za-z][\w.-]*", asset_id):
            raise ValueError(f"Unsafe asset ID: {asset_id}")
        source = input_path(base, entry["path"])
        if not source.is_file():
            raise FileNotFoundError(f"Approved asset is missing: {asset_id}")
        digest = sha(source)
        if entry.get("sha256") and entry["sha256"].lower() != digest:
            raise ValueError(f"Approved asset hash mismatch: {asset_id}")
        root = parse_svg(source)
        if any(local(e.tag) in {"script", "foreignObject", "image"} for e in root.iter()):
            raise ValueError(f"Asset may contain only inline vector SVG elements: {asset_id}")
        for element in root.iter():
            href = element.get("href") or element.get(f"{{{XLINK}}}href")
            if href and not href.startswith("#"):
                raise ValueError(f"External asset reference is not allowed: {asset_id}")
        symbol_id = entry.get("symbol_id", f"asset-{asset_id}")
        if not re.fullmatch(r"[A-Za-z_][\w:.-]*", symbol_id):
            raise ValueError(f"Unsafe symbol ID: {symbol_id}")
        width = root.get("width")
        height = root.get("height")
        if not width or not height:
            parts = root.get("viewBox", "").replace(",", " ").split()
            if len(parts) != 4:
                raise ValueError(f"Asset needs width/height or four-part viewBox: {asset_id}")
            width, height = parts[2], parts[3]
        prepared[asset_id] = {
            "id": asset_id, "source": source, "source_name": entry["path"],
            "sha256": digest, "stages": entry.get("stages", []),
            "expected_per_figure": entry.get("expected_per_figure"),
            "expected_total": entry.get("expected_total"), "symbol_id": symbol_id,
            "root": root, "width": str(width), "height": str(height),
        }
    return prepared


def insert_assets(root: ET.Element, figure: dict, assets: dict):
    if any(e.get("data-series-assets") for e in root.iter()) or any(e.get("data-asset-id") for e in root.iter()):
        raise ValueError(f"{figure['id']}: source already has generated/asset-tagged content; use a clean original")
    used_defs = root.find(q("defs"))
    generated = ET.Element(q("defs"), {"data-series-assets": "weekly-skill"})
    placements = figure.get("placements", [])
    if not isinstance(placements, list):
        raise ValueError(f"{figure['id']}: placements must be a list")
    records = []
    counts = Counter()
    seen_slots = set()
    used_symbols = set()
    for placement in placements:
        asset_id = placement.get("asset_id")
        slot_name = placement.get("slot")
        if asset_id not in assets:
            raise ValueError(f"{figure['id']}: unapproved or undeclared asset {asset_id!r}")
        if not slot_name or slot_name in seen_slots:
            raise ValueError(f"{figure['id']}: missing or duplicate asset slot {slot_name!r}")
        seen_slots.add(slot_name)
        slots = [e for e in root.iter() if e.get("data-asset-slot") == slot_name]
        if len(slots) != 1 or not empty_slot(slots[0]):
            raise ValueError(f"{figure['id']}: slot {slot_name!r} must occur once and be empty in the original")
        asset = assets[asset_id]
        if asset["stages"] and figure.get("stage") not in asset["stages"]:
            raise ValueError(f"{figure['id']}: asset {asset_id} is not approved for stage {figure.get('stage')}")
        existing_ids = {e.get("id") for e in root.iter() if e.get("id")}
        for element in asset["root"].iter():
            if element.get("id") and element["id"] in existing_ids:
                raise ValueError(f"{figure['id']}: asset internal ID collides with figure: {element['id']}")
        if asset_id not in used_symbols:
            symbol = ET.SubElement(generated, q("symbol"), {
                "id": asset["symbol_id"], "viewBox": asset["root"].get("viewBox", ""),
                "data-asset-symbol": asset_id,
            })
            for child in list(asset["root"]):
                symbol.append(copy.deepcopy(child))
            used_symbols.add(asset_id)
        attrs = {
            "href": f"#{asset['symbol_id']}", "data-asset-id": asset_id,
            "width": str(placement.get("width", asset["width"])),
            "height": str(placement.get("height", asset["height"])),
        }
        for key in ("x", "y"):
            if key in placement:
                attrs[key] = str(placement[key])
        use = ET.Element(q("use"), attrs)
        slots[0].append(use)
        counts[asset_id] += 1
        records.append({"slot": slot_name, "asset_id": asset_id, "symbol": asset["symbol_id"], "count": 1})
    if placements:
        root.insert(0, generated)
    for asset_id, asset in assets.items():
        expected = asset["expected_per_figure"]
        if expected is not None and counts[asset_id] != int(expected):
            raise ValueError(f"{figure['id']}: asset {asset_id} count {counts[asset_id]} != expected {expected}")
    return records, dict(counts)


def png_dimensions(path: Path):
    raw = path.read_bytes()
    if len(raw) < 33 or raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
        raise ValueError("Renderer did not create a valid PNG")
    width, height = struct.unpack(">II", raw[16:24])
    if width < 1 or height < 1 or raw[-12:-8] != b"\x00\x00\x00\x00" or raw[-8:-4] != b"IEND":
        raise ValueError("PNG has invalid dimensions or lacks IEND")
    return width, height


def render_preview(svg_path: Path, png_path: Path):
    import cairosvg  # Optional dependency: absence is reported, never concealed.
    png_path.parent.mkdir(parents=True, exist_ok=True)
    cairosvg.svg2png(url=str(svg_path), write_to=str(png_path))
    return png_dimensions(png_path)


def contract_fields(contract):
    if contract is None:
        return []
    if isinstance(contract, list):
        return [x if isinstance(x, str) else x.get("name") for x in contract if isinstance(x, str) or isinstance(x, dict) and x.get("name")]
    if not isinstance(contract, dict):
        return []
    for key in ("fields", "properties", "outputs"):
        if key in contract:
            return contract_fields(contract[key])
    for key in ("required", "required_fields"):
        if isinstance(contract.get(key), list):
            return contract_fields(contract[key])
    metadata = {"title", "description", "type", "version", "$schema", "additionalProperties"}
    return [key for key in contract if key not in metadata]


def write_reproduce(output: Path):
    text = '''#!/usr/bin/env python3
"""Reproduce into a NEW directory; never overwrite the verified delivery."""
import subprocess
import sys
from pathlib import Path

source = Path(__file__).resolve().parent
target = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else source.parent / (source.name + "-reproduced")
if target == source:
    raise SystemExit("Choose a new output directory")
commands = [
    [sys.executable, str(source / "unify_series.py"), "--spec", str(source / "series_spec.json"), "--output-dir", str(target)],
    [sys.executable, str(source / "verify_series.py"), "--spec", str(source / "series_spec.json"), "--output-dir", str(target), "--report", str(target / "verification.json")],
]
for command in commands:
    completed = subprocess.run(command)
    if completed.returncode:
        raise SystemExit(completed.returncode)
print(target)
'''
    (output / "reproduce.py").write_text(text, encoding="utf-8")


def freeze_inputs(spec: dict, base: Path, assets: dict, output: Path) -> dict:
    frozen = copy.deepcopy(spec)
    frozen["base_dir"] = "."
    frozen_assets = frozen.get("assets", {})
    for asset_id, entry in frozen_assets.items():
        source = assets[asset_id]["source"]
        relative = f"input/assets/{asset_id}.svg"
        target = output_path(output, relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        entry["path"] = relative
    for figure in frozen["figures"]:
        source = input_path(base, figure["source"])
        relative = f"input/figures/{figure['id']}.svg"
        target = output_path(output, relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        figure["source"] = relative
    dump(output / "series_spec.json", frozen)
    for name in ("unify_series.py", "verify_series.py", "harbor_case.py"):
        source = Path(__file__).resolve().parent / name
        if source.is_file():
            shutil.copyfile(source, output / name)
    write_reproduce(output)
    return frozen


def execute(spec: dict, spec_path: Path, output: Path, case: dict | None):
    if not isinstance(spec.get("figures"), list) or not spec["figures"]:
        raise ValueError("figures must be a non-empty list")
    style = spec.get("style")
    if not isinstance(style, dict):
        raise ValueError("style configuration is required")
    validate_style(style)
    base = input_path(spec_path.parent, spec.get("base_dir", "."))
    assets = prepare_assets(spec, base)
    series_id = str(spec.get("series_id", spec.get("case_id", "series")))
    case_id = str((case or {}).get("case_id", (case or {}).get("id", spec.get("case_id", series_id))))
    if case and str(case.get("case_id", case.get("id", ""))) != str(spec.get("case_id", case_id)):
        raise ValueError("case_id mismatch between case.json and series spec")
    if case and not case_id:
        raise ValueError("case.json requires case_id or id")
    output.mkdir(parents=True, exist_ok=True)
    figure_ids = [str(f.get("id", "")) for f in spec["figures"]]
    if any(not re.fullmatch(r"[A-Za-z0-9][\w.-]*", x) for x in figure_ids) or len(set(figure_ids)) != len(figure_ids):
        raise ValueError("Figure IDs must be unique, non-empty, filesystem-safe strings")
    output_names = [f.get("output", f"unified/{f['id']}.svg") for f in spec["figures"]]
    if len(output_names) != len(set(output_names)):
        raise ValueError("Figure output paths must be unique")
    export = spec.get("export", {})
    preview_required = bool(export.get("preview_required", True))
    figures, preservation, all_changes, map_figures, result_figures = [], [], [], [], []
    svgs, previews, uncertainty = [], [], []
    hard_failure = False
    for figure in spec["figures"]:
        fid = figure["id"]
        source = input_path(base, figure["source"])
        svg_rel = figure.get("output", f"unified/{fid}.svg")
        png_rel = figure.get("preview", f"previews/{fid}.png")
        svg_path = output_path(output, svg_rel)
        png_path = output_path(output, png_rel)
        record = {"id": fid, "stage": figure.get("stage"), "source": figure["source"], "svg": svg_rel}
        p_record = {"id": fid, "source": figure["source"], "svg": svg_rel, "source_sha256": None}
        try:
            if not source.is_file():
                raise FileNotFoundError(f"Figure source is missing: {fid}")
            p_record["source_sha256"] = sha(source)
            root = parse_svg(source)
            original_view_box = root.get("viewBox")
            placements, counts = insert_assets(root, figure, assets)
            # Insert assets after styling the original, so generic path rules cannot mutate an approved icon.
            # Assets are temporarily detached and reinserted to keep their bytes/structure authoritative.
            generated = next((e for e in root if e.get("data-series-assets") == "weekly-skill"), None)
            uses = []
            if generated is not None:
                root.remove(generated)
            for placement in placements:
                slot = next(e for e in root.iter() if e.get("data-asset-slot") == placement["slot"])
                uses.append((slot, list(slot)[0]))
                slot.remove(list(slot)[0])
            changes = apply_style(root, style, fid)
            for slot, use in uses:
                slot.append(use)
            if generated is not None:
                root.insert(0, generated)
            svg_path.parent.mkdir(parents=True, exist_ok=True)
            ET.ElementTree(root).write(svg_path, encoding="utf-8", xml_declaration=True)
            svgs.append(svg_rel)
            preview = None
            record["status"] = "generated"
            try:
                width, height = render_preview(svg_path, png_path)
                digest = sha(png_path)
                preview = {"path": png_rel, "sha256": digest, "width": width, "height": height}
                previews.append(png_rel)
            except (ImportError, ModuleNotFoundError) as exc:
                note = f"{fid}: CairoSVG unavailable; editable SVG produced but PNG preview missing ({exc})"
                uncertainty.append(note)
                record["status"] = "partial"
                if png_path.exists():
                    png_path.unlink()
                if preview_required:
                    record["preview_error"] = note
            p_record.update({
                "svg_sha256": sha(svg_path), "viewBox": original_view_box,
                "orientation": orientation(original_view_box), "text_count": sum(local(e.tag) == "text" for e in root.iter()),
                "text_and_tspan_count": sum(local(e.tag) in {"text", "tspan"} for e in root.iter()),
                "path_count": sum(local(e.tag) == "path" for e in root.iter()),
                "source_path_count": sum(local(e.tag) == "path" for e in parse_svg(source).iter()),
                "asset_counts": counts, "preview": preview,
            })
            # path_count describes scientific source nodes, excluding symbol definitions and inserted uses.
            source_root = parse_svg(source)
            p_record["text_count"] = sum(local(e.tag) == "text" for e in source_root.iter())
            p_record["text_and_tspan_count"] = sum(local(e.tag) in {"text", "tspan"} for e in source_root.iter())
            p_record["path_count"] = sum(local(e.tag) == "path" for e in source_root.iter())
            p_record["node_count"] = sum(1 for _ in source_root.iter())
            p_record["connector_count"] = sum(e.get("data-connector") is not None for e in source_root.iter())
            all_changes.append({"figure_id": fid, "changes": changes})
            map_figures.append({"figure_id": fid, "stage": figure.get("stage"), "placements": placements, "asset_counts": counts})
            record.update({"orientation": p_record["orientation"], "asset_counts": counts, "svg_sha256": p_record["svg_sha256"]})
            if preview:
                record["png"] = png_rel
            else:
                record["png"] = None
        except Exception as exc:
            hard_failure = True
            record.update({"status": "failed", "error": str(exc), "png": None})
            p_record.update({"status": "failed", "error": str(exc)})
            uncertainty.append(f"{fid}: {exc}")
            for artifact in (svg_path, png_path):
                if artifact.exists():
                    artifact.unlink()
        figures.append(record)
        preservation.append(p_record)
        result_figures.append(record)
    asset_map = {
        "schema_version": 1, "series_id": series_id,
        "assets": [{"id": a["id"], "source": a["source_name"], "sha256": a["sha256"],
                    "symbol_id": a["symbol_id"], "stages": a["stages"],
                    "expected_per_figure": a["expected_per_figure"], "expected_total": a["expected_total"]} for a in assets.values()],
        "figures": map_figures,
    }
    totals = Counter()
    for item in map_figures:
        totals.update(item["asset_counts"])
    for asset_id, asset in assets.items():
        if asset["expected_total"] is not None and totals[asset_id] != int(asset["expected_total"]):
            hard_failure = True
            uncertainty.append(f"Series asset {asset_id} total {totals[asset_id]} != expected {asset['expected_total']}")
    dump(output / "style.json", {"schema_version": 1, "series_id": series_id, **style})
    dump(output / "asset-map.json", asset_map)
    dump(output / "preservation.json", {"schema_version": 1, "spec_sha256": sha(spec_path), "figures": preservation})
    dump(output / "changes.json", {"schema_version": 1, "allowed_attributes": style.get("allowed_attributes", sorted(ALLOWED)), "figures": all_changes})
    result = {
        "case_id": case_id, "status": "failed" if hard_failure else "partial" if uncertainty else "generated",
        "series_id": series_id, "figures": result_figures, "unified_svgs": svgs, "png_previews": previews,
        "asset_map": "asset-map.json", "style_config": "style.json", "preservation": "preservation.json",
        "changes": "changes.json", "run": "run.json", "reproduce": "reproduce.py",
        "sources": {"spec": spec_path.name, "figures": [f["source"] for f in spec["figures"]],
                    "assets": [a["source_name"] for a in assets.values()]},
        "uncertainty": uncertainty,
    }
    for key, value in spec.get("result_fields", {}).items():
        result[key] = value
    fields = contract_fields((case or {}).get("output_contract"))
    for field in fields:
        if result.get(field) is None:
            result[field] = None
    result["output_contract_fields"] = fields
    unresolved = [field for field in fields if result.get(field) is None]
    if unresolved:
        result["uncertainty"].append("Unresolved official output_contract fields: " + ", ".join(unresolved))
        if result["status"] != "failed":
            result["status"] = "partial"
    frozen = freeze_inputs(spec, base, assets, output)
    dump(output / "run.json", {
        "schema_version": 1, "status": result["status"], "series_id": series_id,
        "created_utc": datetime.now(timezone.utc).isoformat(), "python": sys.version.split()[0],
        "renderer": "CairoSVG" if len(previews) == len(spec["figures"]) else "CairoSVG unavailable/incomplete",
        "spec_sha256": sha(spec_path), "frozen_spec_sha256": sha(output / "series_spec.json"),
        "figure_count": len(spec["figures"]), "svg_count": len(svgs), "png_count": len(previews),
        "reproduce": "python reproduce.py NEW_OUTPUT_DIR", "frozen_spec": "series_spec.json",
    })
    dump(output / "result.json", result)
    return 1 if hard_failure else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--case", type=Path)
    parser.add_argument("--task", type=Path, help="Read for provenance; official task text takes precedence over examples")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    case = None
    spec = None
    try:
        spec = load(args.spec)
        case = load(args.case) if args.case else None
        if args.task:
            if not args.task.is_file():
                raise FileNotFoundError(f"Official task not found: {args.task}")
            args.task.read_text(encoding="utf-8-sig")
        code = execute(spec, args.spec, args.output_dir, case)
        print(json.dumps({"status": load(args.output_dir / "result.json")["status"], "output_dir": str(args.output_dir)}, ensure_ascii=False))
        return code
    except Exception as exc:
        case_id = str((case or {}).get("case_id", (case or {}).get("id", (spec or {}).get("case_id", "unknown"))))
        fields = contract_fields((case or {}).get("output_contract"))
        result = {"case_id": case_id, "status": "failed", "figures": [], "uncertainty": [str(exc)]}
        for field in fields:
            result[field] = None
        dump(args.output_dir / "result.json", result)
        dump(args.output_dir / "run.json", {"status": "failed", "error": str(exc), "spec": args.spec.name})
        print(json.dumps({"status": "failed", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
