from django.core.files.uploadhandler import FileUploadHandler, StopUpload
from django.http import HttpRequest


MAX_GOLDEN_SET_BYTES = 2 * 1024 * 1024


class MaxGoldenSetUploadHandler(FileUploadHandler):
    """Stops oversized uploads before Django writes them to temporary storage."""

    def __init__(self, request: HttpRequest) -> None:
        super().__init__(request)
        self._received_bytes = 0

    def receive_data_chunk(self, raw_data: bytes, start: int) -> bytes | None:
        self._received_bytes += len(raw_data)
        if self._received_bytes > MAX_GOLDEN_SET_BYTES:
            setattr(self.request, "golden_set_upload_too_large", True)
            raise StopUpload(connection_reset=False)
        return raw_data

    def file_complete(self, file_size: int) -> None:
        return None
