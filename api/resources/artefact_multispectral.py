"""
Links between Directus artefacts and MulAn's multispectral images.

An artefact can have several multispectral images (e.g. a top and a bottom
view). The link lives on the image row: multispectral_images.artefact_id
(the Directus artefacts.id, an integer) plus an optional free-text view_label.
"""
import logging
import uuid
from contextlib import closing

from flask import request
from flask_restful import Resource
from psycopg2.extras import RealDictCursor

from middleware.security import require_api_key
from services.database import get_db_connection
from services.directus import get_artefact

logger = logging.getLogger(__name__)

VIEW_LABEL_MAX_LENGTH = 100

IMAGE_COLUMNS = 'image_id, view_label, filename, width, height, channel_count'


def _artefact_id(value) -> int | None:
    """Return the Directus artefact id as an int, or None when it is not a positive integer."""
    try:
        artefact_id = int(str(value))
    except (TypeError, ValueError):
        return None
    return artefact_id if artefact_id > 0 and str(artefact_id) == str(value) else None


def _image_id(value) -> str | None:
    """Return the value as a lowercase UUID string, or None when it is not a UUID."""
    try:
        return str(uuid.UUID(str(value)))
    except (TypeError, ValueError):
        return None


def _image_to_json(row) -> dict:
    return {
        'image_id': str(row['image_id']),
        'view_label': row['view_label'],
        'filename': row['filename'],
        'width': row['width'],
        'height': row['height'],
        'channel_count': row['channel_count'],
    }


def list_artefact_images(artefact_id: int) -> list[dict]:
    """Return the artefact's images, ordered by view label (unlabelled last), then upload time."""
    with closing(get_db_connection()) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            f"""
            SELECT {IMAGE_COLUMNS} FROM multispectral_images
            WHERE artefact_id = %s
            ORDER BY view_label NULLS LAST, created_at, image_id
            """,
            (artefact_id,),
        )
        return [_image_to_json(row) for row in cur.fetchall()]


def link_image(artefact_id: int, image_id: str, view_label: str | None) -> dict | None:
    """Link the image to the artefact (moving it if it was linked elsewhere). None if the image is missing."""
    with closing(get_db_connection()) as conn:
        with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                f"""
                UPDATE multispectral_images SET artefact_id = %s, view_label = %s
                WHERE image_id = %s
                RETURNING {IMAGE_COLUMNS}
                """,
                (artefact_id, view_label, image_id),
            )
            row = cur.fetchone()
    return _image_to_json(row) if row else None


def unlink_image(artefact_id: int, image_id: str) -> bool:
    """Remove the image's link to this artefact. False if the image was not linked to it."""
    with closing(get_db_connection()) as conn:
        with conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE multispectral_images SET artefact_id = NULL, view_label = NULL
                WHERE image_id = %s AND artefact_id = %s
                """,
                (image_id, artefact_id),
            )
            return cur.rowcount > 0


def _parse_view_label(body) -> tuple[str | None, str | None]:
    """Return (view_label, error). An empty or missing label is stored as NULL."""
    if body is None:
        return None, None
    if not isinstance(body, dict):
        return None, 'Request body must be a JSON object'

    label = body.get('view_label')
    if label is None:
        return None, None
    if not isinstance(label, str):
        return None, 'view_label must be a string or null'

    label = label.strip()
    if len(label) > VIEW_LABEL_MAX_LENGTH:
        return None, f'view_label must be at most {VIEW_LABEL_MAX_LENGTH} characters'
    return label or None, None


class ArtefactMultispectralImageListResource(Resource):
    method_decorators = [require_api_key]

    def get(self, artefact_id):
        """
        Return every multispectral image linked to an artefact.

        Response: {"artefact_id": "1", "images": [{image_id, view_label, filename,
        width, height, channel_count}, ...]}. images is empty when nothing is linked.
        """
        parsed_id = _artefact_id(artefact_id)
        if parsed_id is None:
            return {'error': 'artefact_id must be a positive integer'}, 400

        try:
            images = list_artefact_images(parsed_id)
        except Exception:
            logger.exception('Failed to list multispectral images of artefact %s', artefact_id)
            return {'error': 'Failed to list multispectral images'}, 500

        return {'artefact_id': artefact_id, 'images': images}, 200


class ArtefactMultispectralImageResource(Resource):
    method_decorators = [require_api_key]

    def put(self, artefact_id, image_id):
        """
        Link a multispectral image to an artefact. Optional JSON body: {"view_label": "top"}.

        An image belongs to at most one artefact, so linking it again moves it and
        replaces its view label.
        """
        parsed_id = _artefact_id(artefact_id)
        if parsed_id is None:
            return {'error': 'artefact_id must be a positive integer'}, 400
        parsed_image_id = _image_id(image_id)
        if parsed_image_id is None:
            return {'error': 'image_id must be a UUID'}, 400

        body = None
        if request.get_data():
            body = request.get_json(silent=True, force=True)
            if body is None:
                return {'error': 'Request body must be valid JSON'}, 400
        view_label, error = _parse_view_label(body)
        if error:
            return {'error': error}, 400

        if get_artefact(str(parsed_id), 'id') is None:
            return {'error': f"Artefact '{artefact_id}' not found (or Directus is unreachable)"}, 404

        try:
            image = link_image(parsed_id, parsed_image_id, view_label)
        except Exception:
            logger.exception('Failed to link image %s to artefact %s', image_id, artefact_id)
            return {'error': 'Failed to link the multispectral image'}, 500

        if image is None:
            return {'error': f"Multispectral image '{parsed_image_id}' not found"}, 404
        return {'artefact_id': artefact_id, 'image': image}, 200

    def delete(self, artefact_id, image_id):
        """Unlink a multispectral image from an artefact. The image itself is kept."""
        parsed_id = _artefact_id(artefact_id)
        if parsed_id is None:
            return {'error': 'artefact_id must be a positive integer'}, 400
        parsed_image_id = _image_id(image_id)
        if parsed_image_id is None:
            return {'error': 'image_id must be a UUID'}, 400

        try:
            unlinked = unlink_image(parsed_id, parsed_image_id)
        except Exception:
            logger.exception('Failed to unlink image %s from artefact %s', image_id, artefact_id)
            return {'error': 'Failed to unlink the multispectral image'}, 500

        if not unlinked:
            return {'error': f"Image '{parsed_image_id}' is not linked to artefact '{artefact_id}'"}, 404
        return '', 204
