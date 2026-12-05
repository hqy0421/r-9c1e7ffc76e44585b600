"""Match a shared gray edge's brightness across aligned focus layers.

Repeated focus changes can make the lamp brightness drift between captures.
After registration the same physical gray-edge segment occupies the same
reference-grid rectangle in every aligned layer, but its recorded luminance
differs by layer.  This module measures the non-saturated pixels of one chosen
segment in the first (reference) frame and in an affected layer, then derives a
multiplicative gain that brings the affected layer to the reference brightness.

The gain is stored as a :class:`~lensrail.project.ToneFix` in the project and
applied while the aligned layer images are built, so the single-layer preview,
the focus-stack composite and exported pixels all use exactly the same corrected
layer pixels.  Geometry is untouched: manual override rectangles keep their
reference-grid positions.
"""

from dataclasses import dataclass
from math import isfinite

from PIL import Image, ImageChops, ImageStat

from lensrail.project import Box, MAX_TONE_GAIN, MIN_TONE_GAIN, ToneFix
from lensrail.registration import intersect

#: A channel at or above this level is treated as clipped/saturated.
SATURATED_LEVEL = 250

#: Minimum usable (non-saturated) gray pixels required in each segment.
MIN_GRAY_PIXELS = 24

#: A segment with lower mean luma cannot yield a stable brightness ratio.
MIN_MEAN_LUMA = 1.0

__all__ = (
    "SATURATED_LEVEL",
    "MIN_GRAY_PIXELS",
    "GrayMatchError",
    "GrayMatch",
    "usable_mask",
    "masked_luminance",
    "measure_gray_segment",
    "match_gray_segment",
    "gain_curve",
    "apply_gain",
    "tone_gain_for",
    "apply_tone_fixes",
    "tone_fix_for_box",
)


class GrayMatchError(ValueError):
    """The selected segment cannot supply a trustworthy gray reference."""


@dataclass(frozen=True)
class GrayMatch:
    """Measured brightness relation of one segment pair."""

    gain: float
    reference_mean: float
    target_mean: float
    pixels: int
    saturated: int

    def tone(self, layer_id: str, box: Box) -> ToneFix:
        return ToneFix(
            layer_id=layer_id,
            gain=self.gain,
            reference_mean=self.reference_mean,
            target_mean=self.target_mean,
            pixels=self.pixels,
            box=box,
        )


def usable_mask(crop: Image.Image, saturated_level: int = SATURATED_LEVEL) -> Image.Image:
    """Build an ``L`` mask (255 = usable) excluding saturated channels.

    A pixel is excluded when any RGB channel reaches the saturation ceiling,
    i.e. it is clipped highlight rather than a readable gray edge.
    """
    clipped = None
    for channel in crop.convert("RGB").split():
        hot = channel.point(lambda value, ceiling=saturated_level:
                           255 if value >= ceiling else 0)
        clipped = hot if clipped is None else ImageChops.lighter(clipped, hot)
    return ImageChops.invert(clipped)


def masked_luminance(image: Image.Image, mask: Image.Image) -> tuple[float, int]:
    """Mean Rec. 601 luma and the number of selected mask pixels."""
    count = int(mask.histogram()[255])
    if count == 0:
        return 0.0, 0
    gray = image.convert("L")
    mean = float(ImageStat.Stat(gray, mask=mask).mean[0])
    return mean, count


def measure_gray_segment(reference: Image.Image, target: Image.Image, box: Box,
                        *, min_pixels: int = MIN_GRAY_PIXELS,
                        saturated_level: int = SATURATED_LEVEL) -> GrayMatch:
    """Compare the same segment of a gray edge in two aligned crops.

    ``box`` is expressed in the pixel coordinates of the equally sized aligned
    crops (local to ``result.area``).  Saturated pixels are ignored: a pixel is
    only used when it is readable (not clipped) in *both* layers, so a highlight
    that is blown out in one exposure cannot bias the ratio.  Raises
    :class:`GrayMatchError` when too few usable gray pixels are available or the
    brightness ratio is not meaningful.
    """
    if reference.size != target.size:
        raise GrayMatchError("The reference and affected layers are not aligned to the same crop.")
    if type(min_pixels) is not int or min_pixels < 1:
        raise GrayMatchError("The minimum gray-pixel count must be a positive integer.")
    segment = intersect((0, 0, reference.width, reference.height), box)
    if segment is None:
        raise GrayMatchError("The gray-edge segment is outside the shared overlap.")

    ref_crop = reference.crop(segment)
    target_crop = target.crop(segment)
    ref_mask = usable_mask(ref_crop, saturated_level)
    target_mask = usable_mask(target_crop, saturated_level)
    reference_count = int(ref_mask.histogram()[255])
    target_count = int(target_mask.histogram()[255])
    # Common readable set: non-saturated in both exposures.
    common_mask = ImageChops.darker(ref_mask, target_mask)
    usable = int(common_mask.histogram()[255])
    segment_pixels = (segment[2] - segment[0]) * (segment[3] - segment[1])
    saturated = segment_pixels - usable

    if usable < min_pixels:
        raise GrayMatchError(
            f"Only {usable} usable gray pixel(s) in the segment "
            f"(reference readable {reference_count}, affected readable {target_count}; "
            f"need at least {min_pixels}); saturated pixels were ignored. "
            "Draw a longer stretch of the gray edge away from clipped highlights."
        )
    reference_mean, _ = masked_luminance(ref_crop, common_mask)
    target_mean, _ = masked_luminance(target_crop, common_mask)
    if not (isfinite(reference_mean) and isfinite(target_mean)) or target_mean < MIN_MEAN_LUMA:
        raise GrayMatchError(
            f"The affected segment is too dark to measure a brightness ratio "
            f"(mean luma {target_mean:.1f}). Choose the visible gray edge."
        )
    gain = reference_mean / target_mean
    if not isfinite(gain) or not MIN_TONE_GAIN <= gain <= MAX_TONE_GAIN:
        raise GrayMatchError(
            f"The measured brightness ratio ({gain:.2f}) is outside a usable compensation range. "
            "Choose the same gray-edge segment in both layers."
        )
    return GrayMatch(gain, reference_mean, target_mean, usable, saturated)


#: Descriptive alias for callers that think in terms of matching the segment.
match_gray_segment = measure_gray_segment


def gain_curve(gain: float) -> list[int]:
    """A 256-entry clamp table mapping source levels through ``gain``."""
    if not isinstance(gain, (int, float)) or isinstance(gain, bool) or not isfinite(gain) or gain <= 0:
        raise GrayMatchError("Brightness gain must be a positive number.")
    return [max(0, min(255, int(round(level * gain)))) for level in range(256)]


def apply_gain(image: Image.Image, gain: float) -> Image.Image:
    """Return ``image`` with every band multiplied by ``gain`` and clipped."""
    curve = gain_curve(gain)
    return image.point(curve * len(image.getbands()))


def tone_gain_for(tones: tuple[ToneFix, ...], layer_id: str) -> float | None:
    """Return the stored gain for a layer (last fix wins), or ``None``."""
    gain = None
    for tone in tones:
        if tone.layer_id == layer_id:
            gain = tone.gain
    return gain


def apply_tone_fixes(image: Image.Image, layer_id: str,
                     tones: tuple[ToneFix, ...]) -> Image.Image:
    """Apply every stored compensation belonging to ``layer_id`` in order."""
    for tone in tones:
        if tone.layer_id == layer_id:
            image = apply_gain(image, tone.gain)
    return image


def tone_fix_for_box(project, result, target_index: int, box: Box,
                     **options) -> ToneFix:
    """Measure a world-coordinate segment and build the persistent tone fix.

    Measurement always uses the raw aligned samples (before stored gains), so
    re-drawing a segment replaces the layer's total compensation instead of
    stacking gains.  The first layer is the coordinate/brightness reference.
    """
    if not isinstance(target_index, int) or not 0 <= target_index < len(project.layers):
        raise GrayMatchError("Select the affected layer in the focus-layer list first.")
    area = result.area
    visible = intersect(area, box)
    if visible is None:
        raise GrayMatchError("Draw the gray-edge segment inside the current output overlap.")
    local = (
        visible[0] - area[0], visible[1] - area[1],
        visible[2] - area[0], visible[3] - area[1],
    )
    # Raw samples: placements re-crop the source frames without tone gains.
    reference = result.placements[0].sample(area)
    target = result.placements[target_index].sample(area)
    match = measure_gray_segment(reference, target, local, **options)
    return match.tone(project.layers[target_index].id, visible)
