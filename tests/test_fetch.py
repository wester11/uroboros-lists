"""One download from a real server that runs in the test itself: what is cut off on the way is not a list."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import threading
import unittest
from unittest import mock
import urllib.request

from helper import B, SourceProblem, lines

LIST = lines(*(f"n{i}.example" for i in range(50)))


def whole(body):
    return {"Content-Length": len(body)}, body


def cut(body, share=0.6):
    """The length of the whole file is announced, a part comes, the connection closes."""
    return {"Content-Length": len(body)}, body[:int(len(body) * share)]


def chunked(body, end=b"0\r\n\r\n"):
    return {"Transfer-Encoding": "chunked"}, b"%x\r\n%s\r\n" % (len(body), body) + end


class Download(unittest.TestCase):
    def setUp(self):
        self.answers, self.asked = [], 0
        case = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                headers, body = case.answers[min(case.asked, len(case.answers) - 1)]
                case.asked += 1
                self.send_response(200)
                for name, value in headers.items():
                    self.send_header(name, str(value))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)
                self.close_connection = True

            def log_message(self, *args):
                pass

        server = HTTPServer(("localhost", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), thread.join(), server.server_close()))
        self.url = "http://%s:%d/list" % server.server_address
        straight = urllib.request.build_opener(urllib.request.ProxyHandler({}), B.HttpsOnly).open       # a proxy of the machine has no say here
        for name, value in (("open_url", straight), ("FETCH_TRIES", (0, 0, 0))):
            patch = mock.patch.object(B, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def get(self, *answers):
        self.answers = answers
        return B.get_url(self.url)

    def test_a_whole_file(self):
        self.assertEqual(self.get(whole(LIST)), LIST)
        self.assertEqual(self.asked, 1)

    def test_a_file_that_was_cut_off_is_asked_for_again(self):
        self.assertEqual(self.get(cut(LIST), cut(LIST, 0.99), whole(LIST)), LIST)
        self.assertEqual(self.asked, 3)

    def test_a_file_that_is_cut_off_every_time_is_a_broken_source(self):
        with self.assertRaisesRegex(SourceProblem, "network"):
            self.get(cut(LIST))
        self.assertEqual(self.asked, 3)

    def test_a_file_that_comes_in_parts(self):
        self.assertEqual(self.get(chunked(LIST)), LIST)
        with self.assertRaisesRegex(SourceProblem, "network"):
            self.get(chunked(LIST, end=b""))

    def test_a_file_that_is_too_big_is_not_called_cut_off(self):
        with mock.patch.object(B, "MAX_SOURCE_BYTES", 100), self.assertRaisesRegex(SourceProblem, "too-big"):
            self.get(whole(LIST))


if __name__ == "__main__":
    unittest.main()
