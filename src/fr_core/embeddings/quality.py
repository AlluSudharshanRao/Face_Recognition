"""Decide whether a face is clear enough to identify, or to use as a reference photo.

The limits were measured with buffalo_l on sample faces that were shrunk, blurred, smeared
and darkened: below them, two pictures of the *same* person often stop matching. Poor
pictures were missed rather than confused with somebody else, so a match on an unclear face
still counts, but a non-match on one is not evidence of a stranger.
"""

from __future__ import annotations

from fr_core.embeddings.embedder import Embedder, FaceEmbedding

MIN_SIZE_PX = 20
# Low confidence alone says little: sharp faces above this were all recognisable.
MIN_DETECTION = 0.55
MIN_SHARPNESS = 4.0

# A reference photo is compared with every future visitor, so it has to be better than that.
PHOTO_MIN_SIZE_PX = 60
PHOTO_MIN_DETECTION = 0.65
PHOTO_MIN_SHARPNESS = 10.0
PHOTO_MAX_TURN_DEGREES = 40.0
# Another face at least this large relative to the main one makes it unclear who is meant.
PHOTO_OTHER_FACE_RATIO = 0.4


class PhotoNotUsableError(ValueError):
    """The picture has a face, but it would make a poor or ambiguous reference photo."""


def is_clear(face: FaceEmbedding) -> bool:
    if face.sharpness is None:  # this embedder does not measure quality
        return True
    return (
        face.size >= MIN_SIZE_PX
        and face.quality >= MIN_DETECTION
        and face.sharpness >= MIN_SHARPNESS
    )


def embed_reference_photo(embedder: Embedder, image_bytes: bytes) -> list[float]:
    """Embed the one person in a registration photo, or explain why it cannot be used."""
    return reference_face(embedder, image_bytes).embedding


def reference_face(embedder: Embedder, image_bytes: bytes) -> FaceEmbedding:
    """The one person in a registration photo, or explain why it cannot be used."""
    faces = sorted(embedder.embed_all(image_bytes, max_faces=20), key=lambda f: f.size, reverse=True)
    face = faces[0]
    if len(faces) > 1 and faces[1].size >= PHOTO_OTHER_FACE_RATIO * face.size:
        raise PhotoNotUsableError("more than one face in the photo; use a photo of one person")
    check_reference_face(face)
    return face


def check_reference_face(face: FaceEmbedding) -> None:
    """Raise PhotoNotUsableError if this one face would make a poor reference."""
    if face.sharpness is None:  # this embedder does not measure quality
        return
    if face.size < PHOTO_MIN_SIZE_PX:
        raise PhotoNotUsableError("the face is too small; move closer to the camera")
    if face.quality < PHOTO_MIN_DETECTION or face.sharpness < PHOTO_MIN_SHARPNESS:
        raise PhotoNotUsableError("the face is blurry or badly lit; hold still in good light")
    if max(abs(face.yaw or 0.0), abs(face.pitch or 0.0)) > PHOTO_MAX_TURN_DEGREES:
        raise PhotoNotUsableError("the face is turned away; look at the camera")
