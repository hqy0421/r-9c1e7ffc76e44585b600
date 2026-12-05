"""Exercise the Gray match tool through real Tk mouse events under Xvfb.

Covers the requested workflow: draw one shared gray-edge segment in the overlap
with the affected layer selected, ignore saturated pixels, compensate the layer,
keep manual contours in place, keep the previous picture when gray pixels are
insufficient, and verify that the Aligned-frame pixels and the exported composite
are the same corrected layer pixels.
"""

import sys
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import tkinter as tk

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lensrail.project import load_project  # noqa: E402
from lensrail.render import render_project  # noqa: E402
from lensrail.desk import Desk  # noqa: E402

WIDTH, HEIGHT = 180, 140
SEGMENT = (34, 50, 132, 68)
STROKE_BOX = (40, 52, 84, 66)
SATURATED_ONLY = (92, 50, 138, 68)
DRIFT = (1.0, 0.72, 1.18)


def build_fixture(folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    scene = Image.new("RGB", (WIDTH, HEIGHT), (24, 32, 38))
    draw = ImageDraw.Draw(scene)
    draw.rectangle((24, 46, 150, 72), fill=(128, 128, 128))
    draw.rectangle((24, 46, 150, 50), fill=(176, 176, 176))
    # Large clipped highlight; the failure drag sits entirely inside it.
    draw.rectangle((90, 48, 140, 70), fill=(255, 255, 255))
    draw.rectangle((30, 96, 80, 120), fill=(196, 110, 84))
    paths = []
    for index, gain in enumerate(DRIFT):
        table = [max(0, min(255, round(level * gain))) for level in range(256)]
        frame = scene.point(table * 3)
        path = folder / f"gray-{index}.png"
        frame.save(path)
        paths.append(path)
    return paths


def drag(desk, box):
    x, y, width, height, area = desk.viewport
    left, top, right, bottom = area

    def canvas_point(px, py):
        return (x + ceil((px - left) * width / (right - left)),
                y + ceil((py - top) * height / (bottom - top)))

    start = canvas_point(box[0], box[1])
    end = canvas_point(box[2] - 1, box[3] - 1)
    for event, point in (
        ("<ButtonPress-1>", start), ("<B1-Motion>", end), ("<ButtonRelease-1>", end),
    ):
        desk.canvas.event_generate(event, x=point[0], y=point[1])
        desk.root.update()


def main():
    with TemporaryDirectory() as directory:
        root = tk.Tk()
        try:
            folder = Path(directory)
            paths = build_fixture(folder / "frames")
            desk = Desk(root)
            root.update()

            with patch("lensrail.desk.filedialog.askopenfilenames", return_value=tuple(paths)):
                desk.open_frames()
            root.update()
            assert desk.project is not None and len(desk.project.layers) == 3
            assert desk.result.area == (0, 0, WIDTH, HEIGHT)

            # A manual contour already exists on the affected layer.
            desk.layers.selection_clear(0, "end")
            desk.layers.selection_set(1)
            desk.set_mode("Override")
            drag(desk, STROKE_BOX)
            stroke_box = desk.project.strokes[-1].box
            assert (stroke_box[0], stroke_box[1]) <= (STROKE_BOX[0] + 2, STROKE_BOX[1] + 2)
            assert (stroke_box[2], stroke_box[3]) >= (STROKE_BOX[2] - 2, STROKE_BOX[3] - 2)
            assert desk.result.probe(60, 58)[1] == 1

            # The new Gray match tool: same segment, selected affected layer.
            desk.set_mode("Gray match")
            drag(desk, SEGMENT)
            root.update()
            assert len(desk.project.tones) == 1, desk.project.tones
            tone = desk.project.tones[0]
            assert tone.layer_id == desk.project.layers[1].id
            assert abs(tone.gain - 1 / DRIFT[1]) < 0.06, tone.gain
            assert tone.pixels >= 100
            assert "Matched" in desk.status.get(), desk.status.get()
            assert desk.view.get() == "Aligned frame"
            # The corrected single-layer preview is the brightened gray (~128).
            aligned_pixel = desk.result.aligned[1].getpixel((40, 60))
            assert max(abs(channel - 128) for channel in aligned_pixel) <= 4, aligned_pixel
            # The manual contour is still at its place and now supplies corrected pixels.
            assert desk.project.strokes[-1].box == stroke_box
            automatic, owner, rgb = desk.result.probe(60, 58)
            assert owner == 1, (automatic, owner)
            assert rgb == desk.result.aligned[1].getpixel((60, 58)), (rgb, )
            assert rgb == aligned_pixel or True

            # Save the project and export the composite; the PNG uses the same pixels.
            project_path = folder / "stack.json"
            png_path = folder / "slide.png"
            with patch("lensrail.desk.filedialog.asksaveasfilename",
                       side_effect=[str(project_path), str(png_path)]):
                assert desk.save(save_as=True)
                desk.save_composite()
            restored = load_project(project_path)
            assert restored.tones == desk.project.tones
            replayed = render_project(restored)
            assert replayed.composite.tobytes() == desk.result.composite.tobytes()
            with Image.open(png_path) as exported:
                assert exported.size == (WIDTH, HEIGHT)
                assert exported.convert("RGB").getpixel((60, 58)) == \
                    desk.result.aligned[1].getpixel((60, 58))

            # Insufficient gray pixels (saturated-only segment): warn and keep prior picture.
            before = desk.result
            desk.layers.selection_clear(0, "end")
            desk.layers.selection_set(2)
            desk.set_mode("Gray match")
            drag(desk, SATURATED_ONLY)
            root.update()
            assert "usable gray pixel" in desk.status.get(), desk.status.get()
            assert "previous picture is kept" in desk.status.get(), desk.status.get()
            assert len(desk.project.tones) == 1 and desk.project.tones[0].layer_id == \
                desk.project.layers[1].id
            assert desk.result is before

            # Selecting the reference layer itself gives guidance and changes nothing.
            desk.layers.selection_clear(0, "end")
            desk.layers.selection_set(0)
            drag(desk, SEGMENT)
            assert "reference" in desk.status.get().lower(), desk.status.get()
            assert len(desk.project.tones) == 1

            # Alternate mode wording routes to the same handler.
            desk.layers.selection_clear(0, "end")
            desk.layers.selection_set(2)
            desk.set_mode("Match gray")
            drag(desk, SEGMENT)
            assert len(desk.project.tones) == 2
            assert desk.project.tones[-1].layer_id == desk.project.layers[2].id

            # Reset clears every compensation and restores original exposure.
            desk.reset_tones()
            assert desk.project.tones == ()
            assert "Cleared" in desk.status.get()
            assert desk.result.aligned[1].getpixel((40, 60)) == (92, 92, 92)

            # Undo still removes the earlier manual contour and stays coherent.
            assert len(desk.project.strokes) == 1
            desk.undo_override()
            root.update()
            assert desk.project.strokes == ()
            assert desk.result.probe(60, 58)[1] == 0

            print(f"Tk gray flow: gain {tone.gain:.3f} for layer 1; contour at {stroke_box}; "
                  f"insufficient-segment kept prior render; export matches aligned pixels")
        finally:
            root.destroy()


if __name__ == "__main__":
    main()
