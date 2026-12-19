"""Object storage (MinIO, S3-compatible) adapter.

Only this package talks to the MinIO SDK. Services depend on ``MinioStorage``
methods and on the exceptions/schemas defined here, never on ``minio`` itself.
"""
