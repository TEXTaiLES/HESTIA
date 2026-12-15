import logging
import uuid
from contextlib import closing

from flask_restful import Resource

from middleware.security import require_api_key
from services.database import get_db_connection
from services.directus import get_artefact

logger = logging.getLogger(__name__)


def _existing_image_id(value) -> str | None:
    """Return the value as a lowercase UUID string if a multispectral image has that id."""
    try:
        image_id = str(uuid.UUID(str(value)))
    except (TypeError, ValueError):
        return None

    with closing(get_db_connection()) as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM multispectral_images WHERE image_id = %s", (image_id,))
        return image_id if cur.fetchone() else None


class ArtefactMultispectralImageResource(Resource):
    method_decorators = [require_api_key]

    def get(self, artefact_id):
        """
        Return the multispectral image linked to an artefact.

        multispectral_image_id is null when the artefact has no image, or when the
        stored id names an image that is not in multispectral_images.
        """
        artefact = get_artefact(artefact_id, 'id,multispectral_image_id')
        if artefact is None:
            return {'error': f"Failed to get artefact '{artefact_id}'"}, 502

        stored = artefact.get('multispectral_image_id')
        image_id = _existing_image_id(stored) if stored else None
        if stored and image_id is None:
            logger.warning(
                "Artefact %s links multispectral image %s, which does not exist",
                artefact_id, stored,
            )

        return {'artefact_id': artefact_id, 'multispectral_image_id': image_id}, 200
