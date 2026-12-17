"""
Small grayscale previews of multispectral TIFFs, for pickers such as THOTH's
"Open in MulAn" dialog.

A preview is one band, chosen as the one closest to 550 nm (green, where human
brightness perception peaks) or the middle band when no wavelength is known.
It is stretched between its 2nd and 98th percentiles and encoded as WebP.
Previews are derived data: they can always be rebuilt from the source TIFF.
"""
import io
import re

import numpy as np
import rasterio
from PIL import Image
from rasterio.enums import Resampling

# Bump PREVIEW_VERSION whenever the rendering changes: it is part of the cache key,
# so every stored preview is rebuilt on its next request.
PREVIEW_VERSION = 'v1'
PREVIEW_MAX_SIZE = 512
PREVIEW_MIMETYPE = 'image/webp'
TARGET_WAVELENGTH_NM = 550.0
WEBP_QUALITY = 80

_WAVELENGTH_PATTERN = re.compile(r'^\s*(\d+(?:\.\d+)?)\s*(?:nm)?\s*$', re.IGNORECASE)


def preview_object_key(image_id: str) -> str:
    """Return the MinIO key of an image's preview, next to its source.tif."""
    return f'{image_id}/previews/{PREVIEW_VERSION}-{PREVIEW_MAX_SIZE}.webp'


def wavelength_nm(name) -> float | None:
    """Return the wavelength in a band name such as '550nm', '550 nm' or '550', else None."""
    match = _WAVELENGTH_PATTERN.match(str(name or ''))
    return float(match.group(1)) if match else None


def pick_band(channel_names, channel_count: int) -> int:
    """Return the 1-based band closest to 550 nm, or the middle band when no name has a wavelength."""
    names = list(channel_names or [])[:channel_count]
    best = None
    for index, name in enumerate(names):
        wavelength = wavelength_nm(name)
        if wavelength is None:
            continue
        distance = abs(wavelength - TARGET_WAVELENGTH_NM)
        if best is None or distance < best[0]:
            best = (distance, index)
    return (best[1] if best else channel_count // 2) + 1


def _stretch_to_uint8(band: np.ma.MaskedArray) -> np.ndarray:
    """Map the 2nd..98th percentile of the valid pixels to 0..255. Nodata and NaN pixels become 0."""
    data = np.ma.filled(band.astype(np.float64), np.nan)
    valid = np.isfinite(data)
    out = np.zeros(data.shape, dtype=np.uint8)
    if not valid.any():
        return out

    values = data[valid]
    low, high = np.percentile(values, [2, 98])
    if high <= low:
        low, high = values.min(), values.max()
    if high <= low:
        return out

    scaled = np.clip((data[valid] - low) / (high - low), 0.0, 1.0)
    out[valid] = np.round(scaled * 255).astype(np.uint8)
    return out


def render_preview(path: str) -> bytes:
    """Render the preview of the TIFF at path and return it as WebP bytes."""
    with rasterio.open(path) as ds:
        band_index = pick_band(ds.descriptions, ds.count)
        scale = min(1.0, PREVIEW_MAX_SIZE / max(ds.width, ds.height))
        out_shape = (max(1, round(ds.height * scale)), max(1, round(ds.width * scale)))
        # A reduced out_shape lets GDAL use the TIFF's overviews when it has them.
        band = ds.read(band_index, out_shape=out_shape, resampling=Resampling.average, masked=True)

    buffer = io.BytesIO()
    Image.fromarray(_stretch_to_uint8(band)).save(buffer, format='WEBP', quality=WEBP_QUALITY)
    return buffer.getvalue()
