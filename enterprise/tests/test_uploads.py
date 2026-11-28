from django.core.files.uploadhandler import StopUpload
from django.http import HttpRequest
from django.test import SimpleTestCase

from enterprise.uploads import MAX_GOLDEN_SET_BYTES, MaxGoldenSetUploadHandler


class MaxGoldenSetUploadHandlerTests(SimpleTestCase):
    def test_accepts_limit_and_stops_before_forwarding_the_next_chunk(self) -> None:
        request = HttpRequest()
        handler = MaxGoldenSetUploadHandler(request)
        chunk = b"x" * MAX_GOLDEN_SET_BYTES

        self.assertIs(handler.receive_data_chunk(chunk, 0), chunk)
        with self.assertRaises(StopUpload):
            handler.receive_data_chunk(b"x", MAX_GOLDEN_SET_BYTES)

        self.assertTrue(request.golden_set_upload_too_large)
