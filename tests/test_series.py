#!/usr/bin/env python3
"""End-to-end and tamper-rejection tests; all PNGs stay in temporary directories."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = ROOT / "synthetic" / "series_spec.json"
UNIFY = ROOT / "resources" / "unify_series.py"
VERIFY = ROOT / "resources" / "verify_series.py"
HARBOR = ROOT / "resources" / "harbor_case.py"
SVG = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG)


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def local(tag):
    return tag.rsplit("}", 1)[-1]


def run(command):
    return subprocess.run([sys.executable, *map(str, command)], text=True, capture_output=True, timeout=90)


def scientific_copy(root):
    root = copy.deepcopy(root)
    parents = {child: parent for parent in root.iter() for child in parent}
    for element in list(root.iter()):
        if element.get("data-series-assets") == "weekly-skill":
            parents[element].remove(element)
    for slot in [e for e in root.iter() if e.get("data-asset-slot")]:
        for child in list(slot):
            slot.remove(child)
    return root


def svg_at(output, figure):
    return ET.parse(output / figure.get("output", f"unified/{figure['id']}.svg")).getroot()


def write_svg(path, root):
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


class SeriesIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = load(SPEC_PATH)
        cls.temp = tempfile.TemporaryDirectory(prefix="series-skill-tests-")
        cls.output = Path(cls.temp.name) / "baseline"
        cls.render = run([UNIFY, "--spec", SPEC_PATH, "--output-dir", cls.output])
        if cls.render.returncode:
            raise RuntimeError(cls.render.stdout + cls.render.stderr)
        cls.check = run([VERIFY, "--spec", SPEC_PATH, "--output-dir", cls.output, "--report", cls.output / "verification.json"])

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def isolated(self, parent):
        target = Path(parent) / "output"
        shutil.copytree(self.output, target)
        return target

    def verify_copy(self, output):
        completed = run([VERIFY, "--spec", SPEC_PATH, "--output-dir", output, "--report", output / "verification.json"])
        report = load(output / "verification.json")
        return completed, report

    def spec_copy(self, parent):
        spec = copy.deepcopy(self.spec)
        spec["base_dir"] = str(ROOT)
        path = Path(parent) / "case-spec.json"
        path.write_text(json.dumps(spec), encoding="utf-8")
        return spec, path

    def assert_rejected(self, output, *codes):
        completed, report = self.verify_copy(output)
        self.assertEqual(completed.returncode, 1, completed.stdout + completed.stderr)
        self.assertEqual(report["status"], "failed")
        actual = {error["code"] for error in report["errors"]}
        self.assertTrue(set(codes) <= actual, f"Expected {codes}, got {actual}")
        self.assertEqual(load(output / "result.json")["status"], "failed")

    def test_01_successful_end_to_end_verification(self):
        self.assertEqual(self.check.returncode, 0, self.check.stdout + self.check.stderr)
        report = load(self.output / "verification.json")
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["figure_count"], 3)
        self.assertGreater(report["check_count"], 400)
        self.assertEqual(load(self.output / "result.json")["status"], "passed")

    def test_02_text_and_every_tspan_are_identical(self):
        for figure in self.spec["figures"]:
            old = ET.parse(ROOT / figure["source"]).getroot()
            new = scientific_copy(svg_at(self.output, figure))
            old_events = [(local(e.tag), e.text, e.tail) for e in old.iter() if local(e.tag) in {"text", "tspan"}]
            new_events = [(local(e.tag), e.text, e.tail) for e in new.iter() if local(e.tag) in {"text", "tspan"}]
            self.assertEqual(new_events, old_events)
        unit = svg_at(self.output, self.spec["figures"][0]).find(".//*[@id='unit-label']")
        inline = {key.strip(): value.strip() for key, value in (item.split(":", 1) for item in unit.get("style").split(";") if ":" in item)}
        self.assertEqual(inline["font-family"], "Arial, Helvetica, sans-serif")
        self.assertEqual(inline["fill"].strip(), "#111111")
        self.assertEqual(inline["font-weight"].strip(), "bold")

    def test_03_nodes_paths_connectors_and_g_structure_are_preserved(self):
        for figure in self.spec["figures"]:
            old = scientific_copy(ET.parse(ROOT / figure["source"]).getroot())
            new = scientific_copy(svg_at(self.output, figure))
            self.assertEqual([e.get("d") for e in new.iter() if local(e.tag) == "path"],
                             [e.get("d") for e in old.iter() if local(e.tag) == "path"])
            self.assertEqual([e.get("id") for e in new.iter() if e.get("data-connector")],
                             [e.get("id") for e in old.iter() if e.get("data-connector")])
            self.assertEqual(len(list(new.iter())), len(list(old.iter())))
            self.assertEqual([e.get("id") for e in new.iter() if local(e.tag) == "g"],
                             [e.get("id") for e in old.iter() if local(e.tag) == "g"])

    def test_04_landscape_portrait_and_new_figure_orientations_remain(self):
        record = {item["id"]: item for item in load(self.output / "preservation.json")["figures"]}
        self.assertEqual(record["stage-a"]["orientation"], "landscape")
        self.assertEqual(record["stage-b"]["orientation"], "portrait")
        self.assertEqual(record["stage-c-new"]["orientation"], "landscape")
        for figure in self.spec["figures"]:
            old = ET.parse(ROOT / figure["source"]).getroot().get("viewBox")
            self.assertEqual(svg_at(self.output, figure).get("viewBox"), old)

    def test_05_same_approved_asset_is_used_once_per_figure(self):
        mapping = load(self.output / "asset-map.json")
        self.assertEqual(len(mapping["assets"]), 1)
        self.assertEqual(mapping["assets"][0]["id"], "reactor")
        self.assertEqual(len(mapping["assets"][0]["sha256"]), 64)
        self.assertEqual(sum(f["asset_counts"].get("reactor", 0) for f in mapping["figures"]), 3)
        for figure in self.spec["figures"]:
            root = svg_at(self.output, figure)
            uses = [e for e in root.iter() if e.get("data-asset-id") == "reactor"]
            self.assertEqual(len(uses), 1)
            self.assertEqual(uses[0].get("href"), "#asset-reactor")

    def test_06_nodes_connectors_fonts_and_widths_share_series_style(self):
        for figure in self.spec["figures"]:
            root = svg_at(self.output, figure)
            nodes = [e for e in root.iter() if e.get("data-style-role") == "node"]
            streams = [e for e in root.iter() if e.get("data-style-role") == "connector"]
            self.assertEqual(len(nodes), 3)
            self.assertEqual(len(streams), 2)
            for node in nodes:
                self.assertEqual((node.get("fill"), node.get("stroke"), node.get("stroke-width"), node.get("class")),
                                 ("#0072B2", "#333333", "2", "unified-node"))
            for stream in streams:
                self.assertEqual((stream.get("stroke"), stream.get("stroke-width"), stream.get("class")),
                                 ("#333333", "2.5", "unified-connector"))
            for text in [e for e in root.iter() if local(e.tag) in {"text", "tspan"}]:
                self.assertEqual(text.get("font-family"), "Arial, Helvetica, sans-serif")

    def test_07_new_figure_reuses_the_confirmed_configuration(self):
        figure = self.spec["figures"][2]
        self.assertEqual(figure["operation"], "add")
        result = next(f for f in load(self.output / "result.json")["figures"] if f["id"] == "stage-c-new")
        self.assertEqual(result["status"], "generated")
        self.assertEqual(result["asset_counts"], {"reactor": 1})
        new = svg_at(self.output, figure)
        old = svg_at(self.output, self.spec["figures"][0])
        new_node = next(e for e in new.iter() if e.get("data-style-role") == "node")
        old_node = next(e for e in old.iter() if e.get("data-style-role") == "node")
        self.assertEqual({k: new_node.get(k) for k in ("fill", "stroke", "stroke-width", "class")},
                         {k: old_node.get(k) for k in ("fill", "stroke", "stroke-width", "class")})

    def test_08_previews_are_real_pngs_with_source_dimensions(self):
        expected = {"stage-a": (640, 360), "stage-b": (360, 640), "stage-c-new": (800, 450)}
        for figure in self.spec["figures"]:
            raw = (self.output / figure.get("preview", f"previews/{figure['id']}.png")).read_bytes()
            self.assertEqual(raw[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(struct.unpack(">II", raw[16:24]), expected[figure["id"]])
            self.assertGreater(len(raw), 1000)

    def test_09_editable_configs_changes_run_reproduce_and_frozen_inputs_exist(self):
        for name in ("style.json", "asset-map.json", "preservation.json", "changes.json", "run.json", "result.json", "reproduce.py", "series_spec.json"):
            self.assertTrue((self.output / name).is_file(), name)
        self.assertTrue((self.output / "input" / "figures" / "stage-a.svg").is_file())
        allowed = set(self.spec["style"]["allowed_attributes"])
        entries = [change for group in load(self.output / "changes.json")["figures"] for change in group["changes"]]
        self.assertTrue(entries)
        self.assertTrue(all(change["attribute"] in allowed for change in entries))
        for svg in self.output.glob("unified/*.svg"):
            self.assertIn(b"<svg", svg.read_bytes())
            self.assertNotIn(b"data:image/png", svg.read_bytes())

    def test_10_text_tampering_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            output = self.isolated(td)
            path = output / "unified" / "stage-a.svg"
            root = ET.parse(path).getroot()
            root.find(".//*[@id='feed-label']").text = "Feed altered"
            write_svg(path, root)
            self.assert_rejected(output, "TEXT_MISMATCH")

    def test_11_tspan_tampering_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            output = self.isolated(td)
            path = output / "unified" / "stage-b.svg"
            root = ET.parse(path).getroot()
            span = root.find(".//*[@id='product-label']/{http://www.w3.org/2000/svg}tspan")
            span.text = "WRONG"
            write_svg(path, root)
            self.assert_rejected(output, "TEXT_MISMATCH")

    def test_12_path_geometry_tampering_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            output = self.isolated(td)
            path = output / "unified" / "stage-a.svg"
            root = ET.parse(path).getroot()
            root.find(".//*[@id='s1']").set("d", "M0 0 L999 999")
            write_svg(path, root)
            self.assert_rejected(output, "PATH_MISMATCH", "STRUCTURE_MISMATCH")

    def test_13_viewbox_and_orientation_tampering_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            output = self.isolated(td)
            path = output / "unified" / "stage-a.svg"
            root = ET.parse(path).getroot()
            root.set("viewBox", "0 0 360 640")
            write_svg(path, root)
            self.assert_rejected(output, "VIEWBOX_MISMATCH", "ORIENTATION_MISMATCH", "STRUCTURE_MISMATCH")

    def test_14_nonvisual_transform_tampering_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            output = self.isolated(td)
            path = output / "unified" / "stage-a.svg"
            root = ET.parse(path).getroot()
            root.find(".//*[@id='process-nodes']").set("transform", "translate(50 50)")
            write_svg(path, root)
            self.assert_rejected(output, "STRUCTURE_MISMATCH")

    def test_15_unapproved_asset_reference_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            output = self.isolated(td)
            path = output / "unified" / "stage-a.svg"
            root = ET.parse(path).getroot()
            use = next(e for e in root.iter() if e.get("data-asset-id") == "reactor")
            use.set("data-asset-id", "unapproved")
            use.set("href", "#unapproved")
            write_svg(path, root)
            self.assert_rejected(output, "UNAPPROVED_ASSET", "ASSET_COUNT_MISMATCH")

    def test_16_asset_omission_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            output = self.isolated(td)
            path = output / "unified" / "stage-b.svg"
            root = ET.parse(path).getroot()
            slot = next(e for e in root.iter() if e.get("data-asset-slot") == "reactor-icon")
            slot.remove(slot[0])
            write_svg(path, root)
            self.assert_rejected(output, "ASSET_COUNT_MISMATCH", "ASSET_USE_MISMATCH")

    def test_17_png_payload_tampering_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            output = self.isolated(td)
            path = output / "previews" / "stage-a.png"
            raw = bytearray(path.read_bytes())
            raw[50] ^= 0xFF
            path.write_bytes(raw)
            self.assert_rejected(output, "PNG_HASH_MISMATCH")

    def test_18_png_dimension_record_tampering_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            output = self.isolated(td)
            path = output / "preservation.json"
            record = load(path)
            record["figures"][0]["preview"]["width"] += 1
            path.write_text(json.dumps(record), encoding="utf-8")
            self.assert_rejected(output, "PNG_SIZE_MISMATCH")

    def test_19_missing_approved_asset_fails_honestly(self):
        with tempfile.TemporaryDirectory() as td:
            spec, path = self.spec_copy(td)
            spec["assets"]["reactor"]["path"] = "synthetic/assets/does-not-exist.svg"
            path.write_text(json.dumps(spec), encoding="utf-8")
            output = Path(td) / "missing"
            completed = run([UNIFY, "--spec", path, "--output-dir", output])
            self.assertNotEqual(completed.returncode, 0)
            result = load(output / "result.json")
            self.assertEqual(result["status"], "failed")
            self.assertIn("missing", result["uncertainty"][0].lower())
            self.assertFalse(list(output.glob("unified/*.svg")))

    def test_20_unapproved_new_asset_fails_without_fabrication(self):
        with tempfile.TemporaryDirectory() as td:
            spec, path = self.spec_copy(td)
            for figure in spec["figures"]:
                figure["placements"][0]["asset_id"] = "not-approved"
            path.write_text(json.dumps(spec), encoding="utf-8")
            output = Path(td) / "unapproved"
            completed = run([UNIFY, "--spec", path, "--output-dir", output])
            self.assertNotEqual(completed.returncode, 0)
            self.assertEqual(load(output / "result.json")["status"], "failed")
            self.assertFalse(list(output.glob("unified/*.svg")))

    def test_21_nonvisual_style_rule_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            spec, path = self.spec_copy(td)
            spec["style"]["allowed_attributes"].append("d")
            spec["style"]["rules"].append({"selector": "path", "attributes": {"d": "M0 0"}})
            path.write_text(json.dumps(spec), encoding="utf-8")
            output = Path(td) / "bad-style"
            completed = run([UNIFY, "--spec", path, "--output-dir", output])
            self.assertNotEqual(completed.returncode, 0)
            self.assertEqual(load(output / "result.json")["status"], "failed")

    def test_22_dynamic_output_contract_binds_real_artifacts(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            case = root / "case.json"
            task = root / "task.md"
            case.write_text(json.dumps({"case_id": "synthetic-series", "output_contract": {"fields": ["asset_map", "style_config", "unified_svgs", "png_previews"]}}), encoding="utf-8")
            task.write_text("Render the actual three SVG series and preserve content.", encoding="utf-8")
            output = root / "contract"
            self.assertEqual(run([UNIFY, "--spec", SPEC_PATH, "--output-dir", output, "--case", case, "--task", task]).returncode, 0)
            self.assertEqual(run([VERIFY, "--spec", SPEC_PATH, "--output-dir", output, "--report", output / "verification.json"]).returncode, 0)
            self.assertEqual(run([HARBOR, "finalize", "--case", case, "--task", task, "--output-dir", output]).returncode, 0)
            result = load(output / "result.json")
            self.assertTrue(result["contract_complete"])
            self.assertEqual(result["status"], "passed")
            self.assertEqual(len(result["unified_svgs"]), 3)
            for relative in result["unified_svgs"] + result["png_previews"]:
                self.assertTrue((output / relative).is_file())

    def test_23_missing_contract_field_stays_null_and_partial(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            case, task = root / "case.json", root / "task.md"
            case.write_text(json.dumps({"case_id": "synthetic-series", "output_contract": ["asset_map", "required_but_absent"]}), encoding="utf-8")
            task.write_text("Contract negative test", encoding="utf-8")
            output = root / "partial"
            self.assertEqual(run([UNIFY, "--spec", SPEC_PATH, "--output-dir", output, "--case", case, "--task", task]).returncode, 0)
            completed = run([HARBOR, "finalize", "--case", case, "--task", task, "--output-dir", output])
            self.assertEqual(completed.returncode, 1)
            result = load(output / "result.json")
            self.assertEqual(result["status"], "partial")
            self.assertFalse(result["contract_complete"])
            self.assertIsNone(result["required_but_absent"])
            self.assertIn("required_but_absent", result["unresolved_contract_fields"])

    def test_24_reproduce_recreates_figures_style_and_change_bytes(self):
        with tempfile.TemporaryDirectory() as td:
            reproduced = Path(td) / "reproduced"
            completed = run([self.output / "reproduce.py", reproduced])
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            names = ["style.json", "changes.json"]
            names += ["unified/" + f["id"] + ".svg" for f in self.spec["figures"]]
            names += ["previews/" + f["id"] + ".png" for f in self.spec["figures"]]
            for name in names:
                self.assertEqual((reproduced / name).read_bytes(), (self.output / name).read_bytes(), name)
            old_map, new_map = load(self.output / "asset-map.json"), load(reproduced / "asset-map.json")
            self.assertEqual([f["asset_counts"] for f in new_map["figures"]], [f["asset_counts"] for f in old_map["figures"]])
            self.assertEqual([a["sha256"] for a in new_map["assets"]], [a["sha256"] for a in old_map["assets"]])
            self.assertEqual(load(reproduced / "verification.json")["status"], "passed")

    def test_25_reused_harbor_adapter_selftest(self):
        completed = run([HARBOR, "selftest"])
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertIn("HARBOR CASE SELFTEST PASS", completed.stdout)

    def test_26_contract_pointing_to_missing_artifact_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            output = self.isolated(td)
            path = output / "result.json"
            result = load(path)
            result["output_contract_fields"] = ["unified_svgs"]
            result["unified_svgs"][0] = "unified/not-created.svg"
            path.write_text(json.dumps(result), encoding="utf-8")
            self.assert_rejected(output, "MISSING_CONTRACT_ARTIFACT")


if __name__ == "__main__":
    unittest.main(verbosity=2)
