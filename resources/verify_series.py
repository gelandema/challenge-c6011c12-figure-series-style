#!/usr/bin/env python3
"""Independent SVG/PNG preservation, asset, style and contract verification.

This verifier deliberately does not import the renderer.  It rereads the original
SVGs, approved assets and generated files, removes only explicitly authorized
asset insertion envelopes, and compares the remaining XML structures.
"""
from __future__ import annotations

import argparse
import binascii
import copy
import hashlib
import json
import re
import struct
import sys
from collections import Counter
from pathlib import Path, PurePosixPath
import xml.etree.ElementTree as ET

SVG = "http://www.w3.org/2000/svg"
XLINK = "http://www.w3.org/1999/xlink"
ALLOWED = {
    "fill", "stroke", "stroke-width", "font-family", "font-size", "class",
    "marker-start", "marker-mid", "marker-end", "opacity", "fill-opacity",
    "stroke-opacity", "stroke-linecap", "stroke-linejoin", "stroke-dasharray",
    "color", "stop-color", "stop-opacity",
}
BANNED_XML = re.compile(br"<!\s*(?:DOCTYPE|ENTITY)", re.I)


def local(tag):
    return tag.rsplit("}", 1)[-1]


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_svg(path):
    raw = path.read_bytes()
    if BANNED_XML.search(raw):
        raise ValueError("DTD/entity declarations are not accepted")
    root = ET.fromstring(raw)
    if local(root.tag) != "svg" or "viewBox" not in root.attrib:
        raise ValueError("Expected an SVG with viewBox")
    return root


def input_path(base, value):
    path = Path(value)
    return path if path.is_absolute() else base / path


def output_path(root, value):
    pure = PurePosixPath(value)
    if pure.is_absolute() or ".." in pure.parts or not pure.parts:
        raise ValueError(f"Unsafe output path: {value}")
    path = root.joinpath(*pure.parts)
    if path.resolve() == root.resolve() or root.resolve() not in path.resolve().parents:
        raise ValueError(f"Output escapes output directory: {value}")
    return path


def orientation(view_box):
    values = [float(x) for x in re.split(r"[\s,]+", view_box.strip()) if x]
    if len(values) != 4 or values[2] <= 0 or values[3] <= 0:
        raise ValueError("Invalid viewBox")
    return "landscape" if values[2] > values[3] else "portrait" if values[2] < values[3] else "square"


def parse_selector(selector):
    pos = 0
    match = re.match(r"(?:\*|[A-Za-z_][\w:.-]*)", selector)
    if match:
        tag, pos = match.group(0), match.end()
    else:
        tag = "*"
    tests = []
    while pos < len(selector):
        if selector[pos] in ".#":
            kind = selector[pos]
            match = re.match(r"[\w-]+", selector[pos + 1:])
            if not match:
                raise ValueError(f"Invalid selector: {selector}")
            value = match.group(0)
            tests.append((kind, value))
            pos += len(value) + 1
        elif selector[pos] == "[":
            end = selector.find("]", pos + 1)
            if end < 0:
                raise ValueError(f"Invalid selector: {selector}")
            body = selector[pos + 1:end]
            match = re.fullmatch(r"([\w:.-]+)(?:\s*=\s*(?:'([^']*)'|\"([^\"]*)\"|([^\s]+)))?", body)
            if not match:
                raise ValueError(f"Invalid selector: {selector}")
            value = next((x for x in match.groups()[1:] if x is not None), None)
            tests.append(("attr", (match.group(1), value)))
            pos = end + 1
        else:
            raise ValueError("Only simple selectors without combinators are supported")
    return tag, tests


def matches(element, parsed):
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


def select(root, selector):
    parsed = parse_selector(selector)
    return [element for element in root.iter() if matches(element, parsed)]


def declarations(value):
    result = {}
    for item in value.split(";"):
        if ":" in item:
            key, val = item.split(":", 1)
            if key.strip():
                result[key.strip()] = val.strip()
    return result


def empty_slot(element):
    return len(element) == 0 and not (element.text or "").strip()


def asset_canonical(element):
    text = element.text if element.text and element.text.strip() else None
    tail = element.tail if element.tail and element.tail.strip() else None
    return (element.tag, tuple(sorted(element.attrib.items())), text,
            tuple(asset_canonical(child) for child in element), tail)


def structural_canonical(element, allowed, in_text=False):
    tag = local(element.tag)
    text_mode = in_text or tag in {"text", "tspan"}
    attrs = {}
    for key, value in element.attrib.items():
        if key in allowed or key == "style":
            continue
        attrs[key] = value
    if element.get("style"):
        remaining = {k: v for k, v in declarations(element.get("style", "")).items() if k not in allowed}
        if remaining:
            attrs["style"] = tuple(sorted(remaining.items()))
    text = element.text if text_mode else (element.text if element.text and element.text.strip() else None)
    children = []
    for child in element:
        children.append((structural_canonical(child, allowed, text_mode),
                         child.tail if text_mode else (child.tail if child.tail and child.tail.strip() else None)))
    return element.tag, tuple(sorted(attrs.items())), text, tuple(children)


def text_events(root):
    return [(local(e.tag), e.text or "", e.tail or "") for e in root.iter() if local(e.tag) in {"text", "tspan"}]


def scrub(root, placements):
    cleaned = copy.deepcopy(root)
    parents = {child: parent for parent in cleaned.iter() for child in parent}
    for element in list(cleaned.iter()):
        if element.get("data-series-assets") == "weekly-skill" and element in parents:
            parents[element].remove(element)
    for placement in placements:
        for slot in [e for e in cleaned.iter() if e.get("data-asset-slot") == placement.get("slot")]:
            for child in list(slot):
                slot.remove(child)
    return cleaned


def validate_png(path):
    raw = path.read_bytes()
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("Bad PNG signature")
    offset, ihdr, idat, iend = 8, None, False, False
    while offset < len(raw):
        if offset + 12 > len(raw):
            raise ValueError("Truncated PNG chunk")
        size = struct.unpack(">I", raw[offset:offset + 4])[0]
        kind = raw[offset + 4:offset + 8]
        end = offset + 12 + size
        if end > len(raw):
            raise ValueError("Truncated PNG payload")
        data = raw[offset + 8:offset + 8 + size]
        expected = struct.unpack(">I", raw[offset + 8 + size:end])[0]
        if binascii.crc32(kind + data) & 0xFFFFFFFF != expected:
            raise ValueError(f"PNG CRC mismatch in {kind!r}")
        if kind == b"IHDR":
            if size != 13 or ihdr is not None:
                raise ValueError("Invalid PNG IHDR")
            ihdr = struct.unpack(">II", data[:8])
            if min(ihdr) < 1:
                raise ValueError("Zero-sized PNG")
        if kind == b"IDAT":
            idat = True
        if kind == b"IEND":
            if size != 0 or end != len(raw):
                raise ValueError("Invalid PNG IEND/trailing bytes")
            iend = True
        offset = end
    if ihdr is None or not idat or not iend:
        raise ValueError("PNG lacks IHDR, IDAT or IEND")
    return ihdr


class Verification:
    def __init__(self):
        self.errors = []
        self.checks = 0
        self.figure_checks = Counter()

    def check(self, condition, code, message, figure=None):
        self.checks += 1
        if figure:
            self.figure_checks[figure] += 1
        if not condition:
            self.errors.append({"code": code, "figure_id": figure, "message": message})
        return bool(condition)


def verify_assets(v, figure, source, new, spec, base, asset_map):
    fid = figure["id"]
    configured = spec.get("assets", {})
    placements = figure.get("placements", [])
    expected_counts = Counter(p.get("asset_id") for p in placements)
    for asset_id, count in expected_counts.items():
        v.check(asset_id in configured, "UNAPPROVED_ASSET", f"Placement references {asset_id!r}", fid)
    actual_uses = [e for e in new.iter() if e.get("data-asset-id") is not None]
    actual_counts = Counter(e.get("data-asset-id") for e in actual_uses)
    for asset_id in actual_counts:
        v.check(asset_id in configured, "UNAPPROVED_ASSET", f"Output contains undeclared asset {asset_id!r}", fid)
    v.check(actual_counts == expected_counts, "ASSET_COUNT_MISMATCH",
            f"Actual {dict(actual_counts)} != expected {dict(expected_counts)}", fid)
    generated = [e for e in new.iter() if e.get("data-series-assets") == "weekly-skill"]
    v.check(len(generated) == (1 if placements else 0), "ASSET_DEFS_MISMATCH",
            f"Expected {'one' if placements else 'no'} generated asset defs", fid)
    expected_symbols = {}
    for placement in placements:
        asset_id = placement.get("asset_id")
        if asset_id not in configured:
            continue
        entry = configured[asset_id]
        v.check(not entry.get("stages") or figure.get("stage") in entry["stages"],
                "ASSET_STAGE_MISMATCH", f"{asset_id} is not approved for stage {figure.get('stage')}", fid)
        symbol_id = entry.get("symbol_id", f"asset-{asset_id}")
        expected_symbols[symbol_id] = asset_id
        source_path = input_path(base, entry["path"])
        if not v.check(source_path.is_file(), "MISSING_ASSET", str(source_path), fid):
            continue
        digest = sha(source_path)
        v.check(not entry.get("sha256") or entry["sha256"].lower() == digest,
                "ASSET_HASH_MISMATCH", asset_id, fid)
        try:
            asset_root = parse_svg(source_path)
        except Exception as exc:
            v.check(False, "ASSET_XML_ERROR", str(exc), fid)
            continue
        matches_found = [s for defs in generated for s in defs if s.get("id") == symbol_id and local(s.tag) == "symbol"]
        if not v.check(len(matches_found) == 1,
                       "ASSET_SYMBOL_MISMATCH", symbol_id, fid):
            continue
        if len(matches_found) != 1:
            continue
        symbol = matches_found[0]
        v.check(symbol.get("viewBox", "") == asset_root.get("viewBox", ""),
                "ASSET_VIEWBOX_MISMATCH", asset_id, fid)
        v.check(symbol.get("data-asset-symbol") == asset_id, "ASSET_ID_MISMATCH", asset_id, fid)
        v.check(len(symbol) == len(asset_root) and all(asset_canonical(a) == asset_canonical(b) for a, b in zip(symbol, asset_root)),
                "ASSET_CONTENT_MISMATCH", f"Inlined content differs from approved {asset_id}", fid)
        v.check(any(a["id"] == asset_id and a["sha256"] == digest for a in asset_map.get("assets", [])),
                "ASSET_MAP_HASH_MISMATCH", asset_id, fid)
    if generated:
        actual_symbols = {e.get("id") for e in generated[0]}
        v.check(actual_symbols == set(expected_symbols), "ASSET_SYMBOL_SET_MISMATCH",
                f"Actual {sorted(x for x in actual_symbols if x)} != expected {sorted(expected_symbols)}", fid)
        v.check(all(local(e.tag) == "symbol" for e in generated[0]), "UNAPPROVED_ASSET_DEF",
                "Generated defs may contain only approved symbols", fid)
    for placement in placements:
        asset_id, slot_name = placement.get("asset_id"), placement.get("slot")
        original_slots = [e for e in source.iter() if e.get("data-asset-slot") == slot_name]
        new_slots = [e for e in new.iter() if e.get("data-asset-slot") == slot_name]
        v.check(len(original_slots) == 1 and empty_slot(original_slots[0]), "INVALID_ORIGINAL_SLOT", str(slot_name), fid)
        if not v.check(len(new_slots) == 1, "ASSET_SLOT_MISMATCH", str(slot_name), fid):
            continue
        slot = new_slots[0]
        v.check(len(slot) == 1 and local(slot[0].tag) == "use", "ASSET_USE_MISMATCH",
                f"Slot {slot_name} must contain exactly one use", fid)
        if len(slot) != 1 or local(slot[0].tag) != "use" or asset_id not in configured:
            continue
        entry = configured[asset_id]
        asset_path = input_path(base, entry["path"])
        if not asset_path.is_file():
            continue
        asset_root = parse_svg(asset_path)
        width, height = asset_root.get("width"), asset_root.get("height")
        if not width or not height:
            parts = asset_root.get("viewBox", "").replace(",", " ").split()
            if len(parts) == 4:
                width, height = parts[2], parts[3]
        expected = {"href": "#" + entry.get("symbol_id", f"asset-{asset_id}"),
                    "data-asset-id": asset_id,
                    "width": str(placement.get("width", width)),
                    "height": str(placement.get("height", height))}
        for key in ("x", "y"):
            if key in placement:
                expected[key] = str(placement[key])
        v.check(slot[0].attrib == expected, "ASSET_USE_ATTRIBUTES_MISMATCH",
                f"Expected only approved placement attributes {expected}", fid)
        v.check(not (slot.text or "").strip(), "ASSET_SLOT_TEXT", "Unexpected text in asset slot", fid)
    for asset_id, entry in configured.items():
        expected = entry.get("expected_per_figure")
        if expected is not None:
            v.check(actual_counts[asset_id] == int(expected), "ASSET_REQUIREMENT_MISMATCH",
                    f"{asset_id}: {actual_counts[asset_id]} != {expected}", fid)
    return placements


def verify_style(v, root, style, fid):
    # Resolve the same ordered, last-rule-wins cascade used by the renderer.
    expected_by_element = {}
    for rule in style.get("rules", []):
        try:
            elements = select(root, rule.get("selector", ""))
        except Exception as exc:
            v.check(False, "STYLE_SELECTOR_ERROR", str(exc), fid)
            continue
        for element in elements:
            current = expected_by_element.setdefault(element, {})
            current.update({name: str(value) for name, value in rule.get("attributes", {}).items()})
    for element, expected_values in expected_by_element.items():
        inline = declarations(element.get("style", ""))
        for name, expected in expected_values.items():
            if expected is None:
                continue
            v.check(element.get(name) == expected, "STYLE_MISMATCH",
                    f"{local(element.tag)} {name}: {element.get(name)!r} != {expected!r}", fid)
            if name in inline:
                v.check(inline[name] == expected, "INLINE_STYLE_MISMATCH",
                        f"{local(element.tag)} inline {name}: {inline[name]!r} != {expected!r}", fid)
    palette = {str(x).lower() for x in style.get("palette", [])}
    fonts = {str(x) for x in style.get("fonts", [])}
    font_sizes = {str(x) for x in style.get("font_sizes", [])}
    stroke_widths = {str(x) for x in style.get("stroke_widths", [])}
    for element in root.iter():
        values = dict(element.attrib)
        values.update(declarations(element.get("style", "")))
        for name in ("fill", "stroke", "stop-color", "color"):
            value = values.get(name)
            if value is None or value.lower() in {"none", "currentcolor", "transparent", "inherit"} or value.startswith("url("):
                continue
            v.check(value.lower() in palette, "UNAPPROVED_COLOR", f"{name}={value!r}", fid)
        if values.get("font-family") is not None:
            v.check(values["font-family"] in fonts, "UNAPPROVED_FONT", values["font-family"], fid)
        if font_sizes and values.get("font-size") is not None:
            v.check(values["font-size"] in font_sizes, "UNAPPROVED_FONT_SIZE", values["font-size"], fid)
        if stroke_widths and values.get("stroke-width") is not None and values["stroke-width"] != "0":
            v.check(values["stroke-width"] in stroke_widths, "UNAPPROVED_STROKE_WIDTH", values["stroke-width"], fid)


def execute(spec_path, output, report_path):
    v = Verification()
    spec = load(spec_path)
    base = input_path(spec_path.parent, spec.get("base_dir", "."))
    style = spec.get("style", {})
    allowed = set(style.get("allowed_attributes", sorted(ALLOWED)))
    v.check(bool(allowed) and allowed <= ALLOWED, "STYLE_ALLOWLIST_INVALID", "Only presentation attributes may vary")
    for rule in style.get("rules", []):
        v.check(bool(rule.get("attributes")) and set(rule.get("attributes", {})) <= allowed,
                "STYLE_RULE_NOT_ALLOWED", str(rule.get("selector")))
    for name in ("style.json", "asset-map.json", "preservation.json", "changes.json", "run.json", "reproduce.py", "result.json"):
        v.check((output / name).is_file(), "MISSING_DELIVERABLE", name)
    try:
        asset_map = load(output / "asset-map.json")
        preservation = load(output / "preservation.json")
        changes = load(output / "changes.json")
        style_export = load(output / "style.json")
    except Exception as exc:
        v.check(False, "DELIVERABLE_JSON_ERROR", str(exc))
        asset_map, preservation, changes, style_export = {}, {"figures": []}, {"figures": []}, {}
    v.check(all(style_export.get(key) == value for key, value in style.items()), "STYLE_EXPORT_MISMATCH", "Exported style configuration differs from spec")
    map_ids = {item.get("figure_id") for item in asset_map.get("figures", [])}
    v.check(map_ids == {f.get("id") for f in spec.get("figures", [])}, "ASSET_MAP_FIGURE_SET", "Asset-map figure IDs differ from spec")
    v.check(preservation.get("spec_sha256") == sha(spec_path), "SPEC_HASH_MISMATCH", "preservation.json does not bind this spec")
    p_by_id = {item.get("id"): item for item in preservation.get("figures", [])}
    figure_ids = {f.get("id") for f in spec.get("figures", [])}
    v.check(set(p_by_id) == figure_ids, "PRESERVATION_FIGURE_SET", "Preservation figure IDs differ from spec")
    for figure in spec.get("figures", []):
        fid = figure["id"]
        source_path = input_path(base, figure["source"])
        svg_rel = figure.get("output", f"unified/{fid}.svg")
        png_rel = figure.get("preview", f"previews/{fid}.png")
        svg_path, png_path = output_path(output, svg_rel), output_path(output, png_rel)
        p = p_by_id.get(fid, {})
        if not v.check(source_path.is_file(), "MISSING_SOURCE", str(source_path), fid):
            continue
        if not v.check(svg_path.is_file(), "MISSING_SVG", svg_rel, fid):
            continue
        try:
            source, new = parse_svg(source_path), parse_svg(svg_path)
        except Exception as exc:
            v.check(False, "SVG_XML_ERROR", str(exc), fid)
            continue
        v.check(p.get("status") != "failed", "UPSTREAM_FIGURE_FAILED", str(p.get("error", "")), fid)
        v.check(p.get("source_sha256") == sha(source_path), "SOURCE_HASH_MISMATCH", fid, fid)
        v.check(p.get("svg_sha256") == sha(svg_path), "SVG_HASH_MISMATCH", "Output differs from preservation record", fid)
        v.check(source.get("viewBox") == new.get("viewBox"), "VIEWBOX_MISMATCH",
                f"{source.get('viewBox')!r} != {new.get('viewBox')!r}", fid)
        try:
            v.check(orientation(source.get("viewBox", "")) == orientation(new.get("viewBox", "")),
                    "ORIENTATION_MISMATCH", fid, fid)
            v.check(p.get("viewBox") == source.get("viewBox") and p.get("orientation") == orientation(source.get("viewBox", "")),
                    "PRESERVATION_ORIENTATION", "Recorded viewBox/orientation is inaccurate", fid)
        except Exception as exc:
            v.check(False, "VIEWBOX_ERROR", str(exc), fid)
        placements = verify_assets(v, figure, source, new, spec, base, asset_map)
        old_clean, new_clean = scrub(source, placements), scrub(new, placements)
        old_text, new_text = text_events(old_clean), text_events(new_clean)
        v.check(old_text == new_text, "TEXT_MISMATCH", "Scientific text/tspan sequence changed", fid)
        old_paths = [(e.get("id"), e.get("d")) for e in old_clean.iter() if local(e.tag) == "path"]
        new_paths = [(e.get("id"), e.get("d")) for e in new_clean.iter() if local(e.tag) == "path"]
        v.check(old_paths == new_paths, "PATH_MISMATCH", "Path IDs or d geometry changed", fid)
        old_connectors = [(e.get("id"), e.get("data-connector")) for e in old_clean.iter() if e.get("data-connector") is not None]
        new_connectors = [(e.get("id"), e.get("data-connector")) for e in new_clean.iter() if e.get("data-connector") is not None]
        v.check(old_connectors == new_connectors, "CONNECTOR_MISMATCH", "Connector count or identity changed", fid)
        old_nodes, new_nodes = Counter(local(e.tag) for e in old_clean.iter()), Counter(local(e.tag) for e in new_clean.iter())
        v.check(old_nodes == new_nodes, "NODE_COUNT_MISMATCH", f"{old_nodes} != {new_nodes}", fid)
        v.check(structural_canonical(old_clean, allowed) == structural_canonical(new_clean, allowed),
                "STRUCTURE_MISMATCH", "Non-style XML attributes/content/g structure changed", fid)
        v.check(p.get("text_and_tspan_count") == len(new_text) and p.get("path_count") == len(new_paths)
                and p.get("node_count") == sum(old_nodes.values()) and p.get("connector_count") == len(new_connectors),
                "PRESERVATION_COUNT_MISMATCH", "Recorded scientific counts are inaccurate", fid)
        verify_style(v, new, style, fid)
        preview = p.get("preview")
        required = bool(spec.get("export", {}).get("preview_required", True))
        if required or preview is not None:
            if v.check(isinstance(preview, dict) and preview.get("path") == png_rel and png_path.is_file(),
                       "MISSING_OR_WRONG_PREVIEW", png_rel, fid):
                v.check(preview.get("sha256") == sha(png_path), "PNG_HASH_MISMATCH", "Preview was modified or record is stale", fid)
                try:
                    dimensions = validate_png(png_path)
                    v.check(dimensions == (preview.get("width"), preview.get("height")),
                            "PNG_SIZE_MISMATCH", f"{dimensions} != {(preview.get('width'), preview.get('height'))}", fid)
                except Exception as exc:
                    v.check(False, "PNG_INVALID", str(exc), fid)
        for entry in asset_map.get("figures", []):
            if entry.get("figure_id") == fid:
                expected_map_counts = dict(Counter(p.get("asset_id") for p in placements))
                v.check(entry.get("asset_counts") == expected_map_counts, "ASSET_MAP_COUNT_MISMATCH", fid, fid)
    for entry in changes.get("figures", []):
        v.check(entry.get("figure_id") in figure_ids, "CHANGE_FIGURE_UNKNOWN", str(entry.get("figure_id")))
        for change in entry.get("changes", []):
            v.check(change.get("attribute") in allowed and change.get("kind") in {"presentation-attribute", "inline-style-property"},
                    "DISALLOWED_CHANGE_LOG", str(change))
    totals = Counter()
    for entry in asset_map.get("figures", []):
        totals.update(entry.get("asset_counts", {}))
    for asset_id, entry in spec.get("assets", {}).items():
        if entry.get("expected_total") is not None:
            v.check(totals[asset_id] == int(entry["expected_total"]), "ASSET_TOTAL_MISMATCH",
                    f"{asset_id}: {totals[asset_id]} != {entry['expected_total']}")
    result_path = output / "result.json"
    result = load(result_path) if result_path.is_file() else {}
    def bind_contract_paths(value):
        if isinstance(value, dict):
            for item in value.values():
                yield from bind_contract_paths(item)
        elif isinstance(value, list):
            for item in value:
                yield from bind_contract_paths(item)
        elif isinstance(value, str) and Path(value).suffix.lower() in {".svg", ".png", ".json", ".py", ".md", ".txt", ".csv", ".pdf"}:
            yield value
    for field in result.get("output_contract_fields", []):
        value = result.get(field)
        if isinstance(value, list):
            v.check(len(value) > 0, "EMPTY_CONTRACT_OUTPUT", field)
        for relative in bind_contract_paths(value):
            try:
                v.check(output_path(output, relative).is_file(), "MISSING_CONTRACT_ARTIFACT", f"{field}: {relative}")
            except Exception as exc:
                v.check(False, "INVALID_CONTRACT_PATH", f"{field}: {exc}")
    unresolved = [key for key, value in result.items() if key not in {"uncertainty", "status"} and value is None]
    report = {"status": "passed" if not v.errors else "failed", "check_count": v.checks,
              "figure_count": len(spec.get("figures", [])), "figure_checks": dict(v.figure_checks),
              "error_count": len(v.errors), "errors": v.errors, "unresolved_null_fields": unresolved}
    dump(report_path, report)
    if result:
        result["verification"] = report_path.relative_to(output).as_posix() if output in report_path.resolve().parents else report_path.name
        result["verification_status"] = report["status"]
        if v.errors:
            result["status"] = "failed"
            result["uncertainty"] = list(result.get("uncertainty", [])) + [f"Verification failed: {len(v.errors)} error(s); see verification.json"]
        else:
            result["status"] = "partial" if unresolved else "passed"
        dump(result_path, result)
        run_path = output / "run.json"
        if run_path.is_file():
            run = load(run_path)
            run["verification_status"] = report["status"]
            run["verification_report"] = report_path.name
            dump(run_path, run)
    return 0 if not v.errors else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    try:
        code = execute(args.spec, args.output_dir, args.report)
        report = load(args.report)
        print(json.dumps({"status": report["status"], "check_count": report["check_count"], "error_count": report["error_count"]}, ensure_ascii=False))
        return code
    except Exception as exc:
        dump(args.report, {"status": "failed", "check_count": 0, "error_count": 1,
                           "errors": [{"code": "VERIFIER_ERROR", "figure_id": None, "message": str(exc)}]})
        result_path = args.output_dir / "result.json"
        if result_path.is_file():
            result = load(result_path)
            result["status"] = "failed"
            result["verification_status"] = "failed"
            dump(result_path, result)
        print(json.dumps({"status": "failed", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
