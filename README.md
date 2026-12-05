# LensRail

LensRail renders a focus stack from already captured images of one subject. Create the sample slide to try the complete workflow offline with an etched mark and three geometric patterns at different focal depths.

## Run

Use Python 3.11+ with Tk 8.6 and the Pillow version in requirements.txt. On Debian 12 the system packages needed for the desktop and the virtual display are `python3`, `python3-venv`, `python3-tk`, `xvfb` and `xauth`.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m lensrail
```

On Windows, use `py -3 -m venv .venv` and `\.venv\Scripts\python.exe` (or `./.venv/Scripts/python.exe` in PowerShell). Install the Tcl/Tk option in the Python installer.

## Work with a stack

1. Choose **Sample slide** and a writable folder or **Load frames** to open 2–16 single-frame PNG, JPEG or TIFF images. The first frame is the coordinate reference and wins automatic focus ties. When importing your own images, use sortable names to see the layer order in your file chooser and confirm it in the sidebar.
2. Choose **Align** and drag over a stable calibration mark visible in every layer. The demonstration draws such a mark in the upper left. The sample starts with this mark selected. Use **Clear alignment** to compare with the original origins. The sidebar shows each layer's signed placement in reference pixels.
3. **Crop** constrains the output to the overlap of all placed frames. For any viewport use **Reference** to see the current crop outlined within the full reference. Use **Use full shared coverage** to remove your crop.
4. **Focus map** shows the layer used at each output pixel. **Aligned frame** shows the selected layer after alignment and crop. Inspect reports automatic selection, final source and final RGB values. To correct a region, choose a layer, switch to **Override**, and draw a rectangle. **Erase** restores automatic selection. Undo removes the most recent override or erasure.
5. **Gray match** fixes brightness drift from a lamp that changed while focus was switched: select the affected layer in the Focus layers list, choose the **Gray match** tool, and drag over one stretch of a gray edge inside the overlap. Because the frames are registered, the same rectangle is the same physical edge segment in every layer. The tool compares the segment against the first (reference) frame using only pixels that are not saturated in either layer, then stores a multiplicative brightness gain that brings the affected layer to the reference gray. The status line reports the gain and the number of gray pixels used; the view switches to the corrected Aligned frame. Drawing another segment replaces that layer's match, and **Reset gray matches** clears every match. When fewer than 24 usable non-saturated gray pixels are found, the tool warns and leaves the previous picture and project unchanged. The gain is baked into the aligned layer pixels before focus scoring, so the Aligned frame view, Stack inspection, composite and exported PNG all use identical corrected pixels; manual override contours keep their reference-grid positions and sample the corrected layer. Gray matches are saved with the project JSON.
6. Save a project from **File** to resume editing. Keep the source images in the same locations relative to the project JSON. **Export PNG** saves RGB pixels at source resolution. The File menu can also export the color-coded focus map.

The project stores half-open rectangles in reference pixels and manual strokes in drawing order. It rebuilds aligned and output pixels from the loaded source files. Registration searches for integer shifts within ±14 pixels per axis. The stack limit is 18 million original pixels across all frames, at most 4 million per frame, and at least 24 pixels on each axis. Input EXIF orientation is applied before calibration.

Open **Review → Stack inspection** to compare the automatic and final ownership of the active crop. The table shows the registration shift and mean pixel difference from the reference for each aligned layer. The orange overlay shows where a manual edit changed which layer supplies the output pixel. Erasing an edit clears its affected pixels from the inspection when you reopen the window.

## Review and hand off a proof

- **File → Inspect source folder** lists usable images, size limits and unreadable frames. Select frames and set their order before opening the stack. The first selected frame is the reference.
- **Review → Compare saved render** opens an earlier saved project on the same reference grid. Use the swipe or difference view on the shared crop, and export a table of actual pixel differences.
- **Review → Focus and exposure check** measures sharpness, clipping and ownership in the current crop or in a rectangle. This view also displays the accepted alignment mark and measurements.
- **Review → Review current proof** records findings by drawing regions on the composite. Resolve the findings and sign the review, or release an unsigned review for discussion. A proof ZIP contains the composite, focus map, contact sheet and review. **Review → Open proof from ZIP** reads the proof and saves a printable findings sheet.
- **File → Practice with a chart** generates a small set of images with controlled blur, shifts and intensity. Check the reconstructed image and its offsets against the known chart, then open those frames in the editor.

## Public checks

Run after the dependencies are installed.

```sh
.venv/bin/python -B -m unittest discover -s tests -p 'test_*.py' -v
PYTHONPATH=. xvfb-run -a .venv/bin/python -B tests/desktop_flow.py
xvfb-run -a .venv/bin/python -B tests/review_walkthrough.py
xvfb-run -a .venv/bin/python -B tests/gray_flow.py
```

The pipeline suite uses generated frames and temporary output. The desktop check opens Tk, uses mouse events on the actual canvas, and inspects the exported PNG. It substitutes file dialog return values so the workflow can finish unattended under Xvfb. `tests/gray_flow.py` drives the Gray match tool end to end, including the insufficient-gray-pixel warning and contour preservation.

The supplied Dockerfile installs the pinned Pillow requirement and Tk. Run the suite inside the image with `python -B -m unittest discover -s tests -v` and run the three graphical checks under `xvfb-run -a`.
