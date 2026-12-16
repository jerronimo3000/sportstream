import subprocess
from pathlib import Path

DEFAULT_EPG_FILE = Path(__file__).resolve().parent / "data/epg.xml"
DEFAULT_SSH_TARGET = "jmbraun@192.168.50.112"
DEFAULT_SOCKET_PATH = "/var/lib/tvheadend/epggrab/xmltv.sock"


class Tvheadend_epg_pusher:
    """Delivers the generated EPG to TVHeadEnd's external XMLTV socket.

    TVHeadEnd's "External: XMLTV" grabber reads listings from a Unix domain
    socket. The schedule updater runs on a different machine than TVHeadEnd, so
    the EPG XML cannot be written to the socket directly. Instead it is handed to
    ``ssh <target> 'nc -N -U <socket>'`` on stdin, which writes it into the
    socket on the TVHeadEnd host.

    The ``-N`` flag makes netcat shut the socket down after stdin is exhausted;
    without it, OpenBSD netcat keeps the connection open after EOF and the push
    would hang until the timeout even though the EPG was delivered.

    This requires passwordless SSH to ``ssh_target`` and a netcat that supports
    Unix sockets (``-U``) on the remote host.
    """

    PUSH_TIMEOUT_SECONDS = 60
    SSH_CONNECT_TIMEOUT_SECONDS = 10

    def __init__(
        self,
        epg_file: Path = DEFAULT_EPG_FILE,
        ssh_target: str = DEFAULT_SSH_TARGET,
        socket_path: str = DEFAULT_SOCKET_PATH,
    ):
        self.epg_file = epg_file
        self.ssh_target = ssh_target
        self.socket_path = socket_path

    def push(self) -> None:
        """Write the EPG XML into TVHeadEnd's XMLTV socket; raises on failure."""
        epg_xml = self.epg_file.read_bytes()
        subprocess.run(
            self._build_ssh_command(),
            input=epg_xml,
            check=True,
            timeout=self.PUSH_TIMEOUT_SECONDS,
        )

    def _build_ssh_command(self) -> list[str]:
        """The ssh invocation that pipes stdin into TVHeadEnd's socket."""
        return [
            "ssh",
            "-o", "BatchMode=yes",
            "-o", f"ConnectTimeout={self.SSH_CONNECT_TIMEOUT_SECONDS}",
            self.ssh_target,
            f"nc -N -U {self.socket_path}",
        ]