"""
GET /multispectral-images/<image_id>/preview: a small grayscale WebP of a
multispectral image, for pickers such as THOTH's "Open in MulAn" dialog.

The preview is rendered on its first request and stored in MinIO next to the
source TIFF (<image_id>/previews/...). Later requests stream the stored copy.
"""
import io
import logging
import os
import shutil
import tempfile
import uuid
from contextlib import closing

from flask import Response, request
from flask_restful import Resource
from minio.error import S3Error

from middleware.security import require_api_key
from services.database import get_db_connection
from services.multispectral_preview import (
    PREVIEW_MAX_SIZE, PREVIEW_MIMETYPE, PREVIEW_VERSION, preview_object_key, render_preview,
)
from services.storage import minio_client, MINIO_MULTISPECTRAL_BUCKET
from services.utils import stream_object

logger = logging.getLogger(__name__)

# An image id always names the same TIFF and the preview key carries the rendering
# version, so the preview of an id never changes until PREVIEW_VERSION does.
CACHE_CONTROL = 'private, max-age=86400'
MISSING_OBJECT_CODES = {'NoSuchKey', 'NoSuchObject'}


def _source_object_key(image_id: str) -> str | None:
    """Return the MinIO key of the image's TIFF, or None when the image does not exist."""
    with closing(get_db_connection()) as conn, conn.cursor() as cur:
        cur.execute('SELECT object_key FROM multispectral_images WHERE image_id = %s', (image_id,))
        row = cur.fetchone()
    return row[0] if row else None


def _render_and_store(image_id: str, source_key: str) -> bytes:
    """Render the preview from the source TIFF and store it. A failed store is logged, not raised."""
    workdir = tempfile.mkdtemp(prefix='ms-preview-')
    try:
        path = os.path.join(workdir, 'source.tif')
        minio_client.fget_object(MINIO_MULTISPECTRAL_BUCKET, source_key, path)
        data = render_preview(path)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    try:
        minio_client.put_object(
            MINIO_MULTISPECTRAL_BUCKET, preview_object_key(image_id),
            io.BytesIO(data), len(data), content_type=PREVIEW_MIMETYPE,
        )
    except Exception:
        logger.warning('Could not store the preview of multispectral image %s', image_id, exc_info=True)
    return data


class MultispectralImagePreviewResource(Resource):
    method_decorators = [require_api_key]

    def get(self, image_id):
        """
        Return a grayscale WebP preview (at most 512 px on its longest side) of a
        multispectral image: the band closest to 550 nm, else the middle band.
        """
        try:
            image_id = str(uuid.UUID(str(image_id)))
        except ValueError:
            return {'error': 'image_id must be a UUID'}, 400

        try:
            source_key = _source_object_key(image_id)
        except Exception:
            logger.exception('Failed to look up multispectral image %s', image_id)
            return {'error': 'Failed to look up the multispectral image'}, 500
        if source_key is None:
            return {'error': f"Multispectral image '{image_id}' not found"}, 404

        headers = {
            'ETag': f'"{image_id}-{PREVIEW_VERSION}-{PREVIEW_MAX_SIZE}"',
            'Cache-Control': CACHE_CONTROL,
        }
        if request.if_none_match.contains(headers['ETag'].strip('"')):
            return Response(status=304, headers=headers)

        try:
            response = stream_object(MINIO_MULTISPECTRAL_BUCKET, preview_object_key(image_id), mimetype=PREVIEW_MIMETYPE)
            response.headers.update(headers)
            return response
        except S3Error as err:
            if err.code not in MISSING_OBJECT_CODES:
                logger.exception('Failed to read the stored preview of multispectral image %s', image_id)
                return {'error': 'Failed to read the preview'}, 500

        try:
            data = _render_and_store(image_id, source_key)
        except Exception:
            logger.exception('Failed to render the preview of multispectral image %s', image_id)
            return {'error': 'Failed to render the preview'}, 500

        return Response(data, mimetype=PREVIEW_MIMETYPE, headers=headers)
