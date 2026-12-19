"""Image validation and inference errors, with stable error codes.

They subclass ``AppException`` so an error that reaches the API is rendered
safely. Messages never contain filesystem paths, stack traces or library text;
internal details go to the server log only.

An inference that *succeeds* with zero detections is a normal result, never an
error. A failed inference always raises: it is never reported as an empty list.
"""

from __future__ import annotations

from http import HTTPStatus

from configs.exceptions import AppException, ErrorCode


class ImageError(AppException):
    """Base class for rejected images (422)."""

    status_code = HTTPStatus.UNPROCESSABLE_ENTITY
    default_error_code = ErrorCode.INVALID_IMAGE


class InvalidImageError(ImageError):
    """Empty, corrupted or undecodable image content (422)."""


class UnsupportedImageFormatError(ImageError):
    """Decodable content that is not JPEG or PNG (415)."""

    status_code = HTTPStatus.UNSUPPORTED_MEDIA_TYPE
    default_error_code = ErrorCode.UNSUPPORTED_IMAGE_FORMAT


class ImageTooLargeError(ImageError):
    """File size, width, height or total pixels above the limits (413)."""

    status_code = HTTPStatus.REQUEST_ENTITY_TOO_LARGE
    default_error_code = ErrorCode.IMAGE_TOO_LARGE


class InferenceError(AppException):
    """Base class for inference engine failures (500)."""

    status_code = HTTPStatus.INTERNAL_SERVER_ERROR
    default_error_code = ErrorCode.INFERENCE_FAILED


class ModelNotFoundError(InferenceError):
    """The configured checkpoint file does not exist (500: deployment problem)."""

    default_error_code = ErrorCode.MODEL_NOT_FOUND


class ModelIntegrityError(InferenceError):
    """Checkpoint SHA-256 differs from the approved value: never loaded (500)."""

    default_error_code = ErrorCode.MODEL_INTEGRITY_ERROR


class ModelLoadError(InferenceError):
    """Checkpoint could not be loaded safely or is not the expected model (500)."""

    default_error_code = ErrorCode.MODEL_LOAD_FAILED


class UnsupportedDeviceError(InferenceError):
    """Configured device (cuda/mps) is not available on this host (500)."""

    default_error_code = ErrorCode.UNSUPPORTED_DEVICE


class ModelNotReadyError(InferenceError):
    """Engine not initialized, still loading or failed to load (503)."""

    status_code = HTTPStatus.SERVICE_UNAVAILABLE
    default_error_code = ErrorCode.MODEL_NOT_READY
    default_headers = {"Retry-After": "5"}


class InferenceEngineClosedError(InferenceError):
    """Engine is closing or closed (503)."""

    status_code = HTTPStatus.SERVICE_UNAVAILABLE
    default_error_code = ErrorCode.INFERENCE_ENGINE_CLOSED


class InferenceBusyError(InferenceError):
    """Too many requests already waiting for the model: fail fast (503)."""

    status_code = HTTPStatus.SERVICE_UNAVAILABLE
    default_error_code = ErrorCode.INFERENCE_BUSY
    default_headers = {"Retry-After": "5"}


class InferenceTimeoutError(InferenceError):
    """The caller waited longer than the inference timeout (503)."""

    status_code = HTTPStatus.SERVICE_UNAVAILABLE
    default_error_code = ErrorCode.INFERENCE_TIMEOUT
    default_headers = {"Retry-After": "5"}


class InferenceExecutionError(InferenceError):
    """The model raised while running (500)."""


class InvalidModelOutputError(InferenceExecutionError):
    """The model returned values that fail validation (500)."""

    default_error_code = ErrorCode.INFERENCE_INVALID_OUTPUT
