"""Gray-edge brightness matching: measurement, render consistency and persistence."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image, ImageDraw

from lensrail.project import Stroke, ToneFix, import_frames, load_project, save_project
from lensrail.render import export_png, render_project, render_strokes
from lensrail.retouching.gray_match import (
    GrayMatchError,
    apply_gain,
    measure_gray_segment,
    tone_fix_for_box,
    usable_mask,
    masked_luminance,
)
from PIL import ImageChops


def scaled(image: Image.Image, gain: float) -> Image.Image:
    table = [max(0, min(255, round(level * gain))) for level in range(256)]
    return image.point(table * len(image.getbands()))


class GrayEdgeFixture:
    """Three frames on one grid with a shared neutral gray edge and lamp drift."""

    WIDTH = 180
    HEIGHT = 140
    EDGE_BOX = (24, 46, 150, 72)
    SEGMENT = (34, 50, 132, 68)
    DRIFT = (1.0, 0.72, 1.18)

    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.paths = []
        scene = Image.new("RGB", (self.WIDTH, self.HEIGHT), (24, 32, 38))
        draw = ImageDraw.Draw(scene)
        # The consistent gray edge: a neutral strip with a lighter rim.
        draw.rectangle(self.EDGE_BOX, fill=(128, 128, 128))
        draw.rectangle((24, 46, 150, 50), fill=(176, 176, 176))
        # A clipped highlight sitting inside the chosen segment in the reference.
        draw.rectangle((96, 54, 118, 64), fill=(255, 255, 255))
        # A colored focus target outside the gray segment.
        draw.rectangle((30, 96, 80, 120), fill=(196, 110, 84))
        for index, gain in enumerate(self.DRIFT):
            path = root / f"gray-{index}.png"
            scaled(scene, gain).save(path)
            self.paths.append(path)
        self.project = import_frames(self.paths)
        self.render = render_project(self.project)


class GrayMatchMeasurement(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.fixture = GrayEdgeFixture(Path(self.temp.name))

    def test_recovers_known_multiplicative_drift_despite_saturated_patch(self):
        result = self.fixture.render
        local = (
            self.fixture.SEGMENT[0] - result.area[0],
            self.fixture.SEGMENT[1] - result.area[1],
            self.fixture.SEGMENT[2] - result.area[0],
            self.fixture.SEGMENT[3] - result.area[1],
        )
        match = measure_gray_segment(result.aligned[0], result.aligned[1], local)
        expected = 1.0 / self.fixture.DRIFT[1]
        self.assertAlmostEqual(match.gain, expected, delta=0.03)
        self.assertGreaterEqual(match.pixels, 100)
        # Applying the measured gain brings the affected segment to reference luma.
        corrected = apply_gain(result.aligned[1], match.gain)
        seg = local
        common = ImageChops.darker(
            usable_mask(result.aligned[0].crop(seg)),
            usable_mask(corrected.crop(seg)),
        )
        ref_mean = masked_luminance(result.aligned[0].crop(seg), common)[0]
        fixed_mean = masked_luminance(corrected.crop(seg), common)[0]
        self.assertAlmostEqual(ref_mean, fixed_mean, delta=2.0)

    def test_saturated_only_and_tiny_segments_are_rejected(self):
        result = self.fixture.render
        # The white highlight block alone: saturated in the reference.
        with self.assertRaises(GrayMatchError) as caught:
            tone_fix_for_box(self.fixture.project, result, 1, (96, 54, 119, 65))
        self.assertIn("usable gray pixel", str(caught.exception))
        self.assertIsInstance(caught.exception, ValueError)
        # A one-pixel drag.
        with self.assertRaises(GrayMatchError):
            tone_fix_for_box(self.fixture.project, result, 1, (60, 60, 61, 61))
        # The threshold is configurable for larger reference patches.
        with self.assertRaises(GrayMatchError):
            measure_gray_segment(result.aligned[0], result.aligned[1],
                                 (34, 50, 40, 56), min_pixels=1000)

    def test_segment_outside_overlap_is_rejected(self):
        with self.assertRaises(GrayMatchError):
            tone_fix_for_box(self.fixture.project, self.fixture.render, 1,
                             (-40, -40, -10, -10))


class GrayMatchPipeline(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fixture = GrayEdgeFixture(self.root / "frames")
        self.fix = tone_fix_for_box(
            self.fixture.project, self.fixture.render, 1, self.fixture.SEGMENT)
        self.project = replace(self.fixture.project, tones=(self.fix,))
        self.result = render_project(self.project)

    def test_tone_is_baked_into_aligned_layer_pixels(self):
        raw = self.fixture.render.placements[1].sample(self.fixture.render.area)
        expected = apply_gain(raw, self.fix.gain)
        self.assertEqual(self.result.aligned[1].tobytes(), expected.tobytes())
        # The reference layer is untouched by a fix targeting another layer.
        self.assertEqual(self.result.aligned[0].tobytes(),
                         self.fixture.render.aligned[0].tobytes())

    def test_aligned_inspection_and_composite_use_identical_layer_pixels(self):
        owners = self.result.owners
        for y in range(self.result.area[3] - self.result.area[1]):
            for x in range(self.result.area[2] - self.result.area[0]):
                owner = owners.getpixel((x, y))
                self.assertEqual(
                    self.result.composite.getpixel((x, y)),
                    self.result.aligned[owner].getpixel((x, y)),
                    msg=f"composite/aligned mismatch at ({x}, {y}) owner {owner}",
                )

    def test_exported_png_matches_the_corrected_composite(self):
        target = self.root / "matched.png"
        export_png(self.project, self.result, target)
        with Image.open(target) as exported:
            self.assertEqual(exported.convert("RGB").tobytes(),
                             self.result.composite.tobytes())

    def test_project_round_trip_preserves_tone_and_pixels(self):
        path = self.root / "stack.json"
        save_project(self.project, path)
        restored = load_project(path)
        self.assertEqual(restored.tones, self.project.tones)
        replayed = render_project(restored)
        self.assertEqual(replayed.aligned[1].tobytes(), self.result.aligned[1].tobytes())
        self.assertEqual(replayed.composite.tobytes(), self.result.composite.tobytes())

    def test_manual_contours_keep_positions_and_use_corrected_pixels(self):
        stroke_box = (40, 52, 84, 66)
        stroke = Stroke(stroke_box, self.project.layers[1].id)
        edited = replace(self.project, strokes=(stroke,))
        # The ordered stroke geometry is stored verbatim at the same place.
        self.assertEqual(edited.strokes[0].box, stroke_box)
        result = render_project(edited)
        x0, y0, x1, y1 = stroke_box
        for y in range(y0, y1):
            for x in range(x0, x1):
                local = x - result.area[0], y - result.area[1]
                self.assertEqual(result.owners.getpixel(local), 1)
                self.assertEqual(result.composite.getpixel(local),
                                 result.aligned[1].getpixel(local))
        # The stroke-only fast path (Undo) reuses the corrected aligned pixels.
        undone_like = render_strokes(replace(edited, strokes=()), result)
        self.assertEqual(undone_like.aligned[1].tobytes(), result.aligned[1].tobytes())

    def test_a_new_segment_replaces_the_layers_gain(self):
        other_box = (120, 50, 148, 68)
        replacement = tone_fix_for_box(self.project, self.result, 1, other_box)
        merged = tuple(t for t in self.project.tones if t.layer_id != self.fix.layer_id)
        merged = merged + (replacement,)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].box, other_box)

    def test_invalid_persisted_gain_is_rejected(self):
        path = self.root / "bad.json"
        save_project(self.project, path)
        import json
        data = json.loads(path.read_text(encoding="utf-8"))
        data["tones"][0]["gain"] = 999.0
        path.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "gain"):
            load_project(path)

    def test_tonefix_dataclass_defaults_and_alias_imports(self):
        from lensrail.gray_match import measure_gray_segment as alias_measure
        self.assertIs(alias_measure, measure_gray_segment)
        tone = ToneFix(layer_id="x", gain=1.25)
        self.assertEqual((tone.reference_mean, tone.pixels, tone.box), (0.0, 0, None))

    def test_stack_inspection_reconciles_with_corrected_pixels(self):
        from lensrail.composition.inspection import inspect
        report = inspect(self.project, self.result)
        self.assertEqual(report.pixels, (self.result.area[2] - self.result.area[0])
                         * (self.result.area[3] - self.result.area[1]))
        self.assertEqual(len(report.layers), 3)
        self.assertEqual(report.layers[0].registration.mean_difference, 0.0)
        self.assertEqual(sum(row.final_pixels for row in report.layers), report.pixels)
        # The corrected layer's residual is measured against corrected aligned pixels.
        self.assertGreaterEqual(report.layers[1].registration.mean_difference, 0.0)

    def test_loading_a_project_without_tones_keeps_baseline_behavior(self):
        import json
        path = self.root / "legacy.json"
        save_project(self.project, path)
        data = json.loads(path.read_text(encoding="utf-8"))
        del data["tones"]
        path.write_text(json.dumps(data), encoding="utf-8")
        legacy = load_project(path)
        self.assertEqual(legacy.tones, ())
        replay = render_project(legacy)
        baseline = render_project(self.fixture.project)
        self.assertEqual(replay.composite.tobytes(), baseline.composite.tobytes())


if __name__ == "__main__":
    unittest.main()
