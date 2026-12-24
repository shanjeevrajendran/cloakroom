"""The HTTP server behind the background service and the proxy: on this computer only, by number."""
from __future__ import annotations

import os
import socketserver
from http.server import ThreadingHTTPServer


class LocalServer(ThreadingHTTPServer):
    """Python's own looks up a name for 127.0.0.1 after it takes the port and before it listens. On a Mac whose name
    lookup hangs that is 35 seconds: longer than a first check waits, and until then the port looks free.

    Python's own also asks to use the address again. A Mac or Linux needs that to start soon after a stop, and still
    refuses a port that is held; Windows needs it not, and would let two servers share one port."""
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)  # not HTTPServer's, which does the lookup
        self.server_name, self.server_port = self.server_address[:2]
