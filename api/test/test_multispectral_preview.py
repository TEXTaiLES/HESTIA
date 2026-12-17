import io

import numpy as np
import pytest
import rasterio
from minio.error import S3Error
from PIL import Image

from services import multispectral_preview as preview


IMAGE_ID = '4376718f-2df0-5ac2-b574-fc5c2bca03a9'
URL = f'/multispectral-images/{IMAGE_ID}/preview'
SOURCE_KEY = f'{IMAGE_ID}/source.tif'
PREVIEW_KEY = f'{IMAGE_ID}/previews/v1-512.webp'
ETAG = f'"{IMAGE_ID}-v1-512"'


def _write_tiff(path, bands, names=None, nodata=None):
    """Write a (count, height, width) array as a GTiff with the given band descriptions."""
    count, height, width = bands.shape
    with rasterio.open(
        path, 'w', driver='GTiff', width=width, height=height, count=count,
        dtype=str(bands.dtype), nodata=nodata,
    ) as ds:
        ds.write(bands)
        for index, name in enumerate(names or [], start=1):
            ds.set_band_description(index, name)


def _decode(data):
    image = Image.open(io.BytesIO(data))
    assert image.format == 'WEBP'
    return image


def _s3_error(code):
    return S3Error(None, code, 'message', 'resource', 'request_id', 'host_id')


class TestPickBand:
    # Checks that the band closest to 550 nm is chosen, whatever the name's spacing or case.
    @pytest.mark.parametrize('names, expected', [
        (['450nm', '550nm', '650nm', '750nm', '850nm'], 2),
        (['450 NM', '540 nm', '700 nm'], 2),
        (['400', '600', '900'], 2),
        (['850nm', '750nm', '450nm'], 3),
    ])
    def test_closest_to_550nm(self, names, expected):
        assert preview.pick_band(names, len(names)) == expected

    # Checks the middle-band fallback when no name carries a wavelength.
    @pytest.mark.parametrize('names, count, expected', [
        ([None, None, None, None, None], 5, 3),
        (['red', 'green', 'blue', 'nir'], 4, 3),
        ([], 1, 1),
        (None, 2, 2),
    ])
    def test_middle_band_without_wavelengths(self, names, count, expected):
        assert preview.pick_band(names, count) == expected

    # Checks that unnamed bands are skipped while named ones still decide.
    def test_mixed_names(self):
        assert preview.pick_band([None, 'nir', '560nm', None], 4) == 3


class TestRenderPreview:
    # Checks that a large image is shrunk to 512 px on its longest side, keeping its aspect ratio.
    def test_downscales_to_max_size(self, tmp_path):
        path = tmp_path / 'big.tif'
        _write_tiff(path, np.random.default_rng(0).integers(0, 4000, (3, 600, 1200), dtype=np.uint16))

        image = _decode(preview.render_preview(str(path)))

        assert image.size == (512, 256)
        # WebP has no grayscale mode: a gray preview decodes as RGB with (nearly, it is lossy) equal channels.
        r, g, b = (np.asarray(channel, dtype=np.int16) for channel in image.convert('RGB').split())
        assert np.abs(r - g).max() <= 3 and np.abs(g - b).max() <= 3

    # Checks that a small image is not enlarged.
    def test_keeps_small_images(self, tmp_path):
        path = tmp_path / 'small.tif'
        _write_tiff(path, np.ones((2, 40, 30), dtype=np.uint8))

        assert _decode(preview.render_preview(str(path))).size == (30, 40)

    # Checks that the 550 nm band is rendered and that 16-bit data is stretched to the full range.
    def test_renders_green_band_stretched(self, tmp_path):
        path = tmp_path / 'bands.tif'
        gradient = np.tile(np.linspace(1000, 2000, 100, dtype=np.uint16), (50, 1))
        flat = np.full((50, 100), 60000, dtype=np.uint16)
        _write_tiff(path, np.stack([flat, gradient, flat]), names=['450nm', '550nm', '650nm'])

        pixels = np.asarray(_decode(preview.render_preview(str(path))).convert('L'))

        assert pixels[:, :3].mean() < 20
        assert pixels[:, -3:].mean() > 235

    # Checks that a constant band and nodata pixels produce a valid (black) preview instead of an error.
    def test_constant_band_and_nodata(self, tmp_path):
        path = tmp_path / 'flat.tif'
        _write_tiff(path, np.full((1, 20, 20), 7, dtype=np.int16), nodata=7)

        pixels = np.asarray(_decode(preview.render_preview(str(path))).convert('L'))

        assert pixels.max() == 0


class TestEndpoint:
    @pytest.fixture()
    def source_key(self, mocker):
        return mocker.patch('resources.multispectral_preview._source_object_key', return_value=SOURCE_KEY)

    @pytest.fixture()
    def minio(self, mocker):
        return mocker.patch('resources.multispectral_preview.minio_client')

    @pytest.fixture()
    def no_stored_preview(self, mocker):
        return mocker.patch(
            'resources.multispectral_preview.stream_object', side_effect=_s3_error('NoSuchKey'),
        )

    # Checks that the preview needs the API key, like the rest of THOTH's HESTIA routes.
    def test_missing_key_returns_401(self, client):
        assert client.get(URL).status_code == 401

    # Checks that a non-UUID id is rejected before any lookup.
    def test_invalid_id_returns_400(self, client, auth_headers, source_key):
        assert client.get('/multispectral-images/abc/preview', headers=auth_headers).status_code == 400
        source_key.assert_not_called()

    # Checks that an unknown image is a 404.
    def test_unknown_image_returns_404(self, client, auth_headers, source_key):
        source_key.return_value = None

        assert client.get(URL, headers=auth_headers).status_code == 404

    # Checks that a database failure is a 500.
    def test_database_error_returns_500(self, client, auth_headers, source_key):
        source_key.side_effect = RuntimeError('db down')

        assert client.get(URL, headers=auth_headers).status_code == 500

    # Checks that a browser holding the current preview gets a 304 without touching MinIO.
    def test_matching_etag_returns_304(self, client, auth_headers, source_key, minio, mocker):
        stream = mocker.patch('resources.multispectral_preview.stream_object')

        r = client.get(URL, headers={**auth_headers, 'If-None-Match': ETAG})

        assert r.status_code == 304
        assert r.headers['ETag'] == ETAG
        stream.assert_not_called()

    # Checks that a stored preview is streamed with cache headers and nothing is rendered.
    def test_streams_stored_preview(self, client, auth_headers, source_key, minio, mocker):
        from flask import Response
        stream = mocker.patch(
            'resources.multispectral_preview.stream_object',
            return_value=Response(b'stored', mimetype='image/webp'),
        )
        render = mocker.patch('resources.multispectral_preview.render_preview')

        r = client.get(URL, headers=auth_headers)

        assert r.status_code == 200
        assert r.data == b'stored'
        assert r.headers['ETag'] == ETAG
        assert r.headers['Cache-Control'] == 'private, max-age=86400'
        stream.assert_called_once_with('multispectral', PREVIEW_KEY, mimetype='image/webp')
        render.assert_not_called()

    # Checks that a missing preview is rendered from the source TIFF, stored, and returned.
    def test_renders_and_stores_missing_preview(
        self, client, auth_headers, source_key, minio, no_stored_preview, tmp_path,
    ):
        def download(bucket, key, path):
            assert (bucket, key) == ('multispectral', SOURCE_KEY)
            _write_tiff(path, np.arange(5 * 8 * 10, dtype=np.uint16).reshape(5, 8, 10))
        minio.fget_object.side_effect = download

        r = client.get(URL, headers=auth_headers)

        assert r.status_code == 200
        assert r.mimetype == 'image/webp'
        assert r.headers['ETag'] == ETAG
        assert _decode(r.data).size == (10, 8)
        bucket, key, body, length = minio.put_object.call_args.args
        assert (bucket, key, length) == ('multispectral', PREVIEW_KEY, len(r.data))
        assert body.read() == r.data

    # Checks that failing to store the preview still returns it; the next request just renders again.
    def test_store_failure_still_returns_preview(
        self, client, auth_headers, source_key, minio, no_stored_preview, mocker,
    ):
        mocker.patch('resources.multispectral_preview.render_preview', return_value=b'webp')
        minio.put_object.side_effect = RuntimeError('minio down')

        r = client.get(URL, headers=auth_headers)

        assert r.status_code == 200
        assert r.data == b'webp'

    # Checks that an unreadable source is a 500, not a crash.
    def test_render_failure_returns_500(
        self, client, auth_headers, source_key, minio, no_stored_preview, mocker,
    ):
        mocker.patch('resources.multispectral_preview.render_preview', side_effect=ValueError('bad tiff'))

        assert client.get(URL, headers=auth_headers).status_code == 500
        minio.put_object.assert_not_called()

    # Checks that a MinIO error other than "missing" is a 500 and does not trigger a render.
    def test_other_storage_error_returns_500(self, client, auth_headers, source_key, minio, mocker):
        mocker.patch('resources.multispectral_preview.stream_object', side_effect=_s3_error('AccessDenied'))
        render = mocker.patch('resources.multispectral_preview.render_preview')

        assert client.get(URL, headers=auth_headers).status_code == 500
        render.assert_not_called()
