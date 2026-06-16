"""Drive a resident Ontolog server to reduce Marv commands and run Actions.

Ontolog is a Scala project run via scala-cli (see ../ontolog/src/Main.scala). To
avoid a fresh JVM cold-start on every command, we launch it **once** in
`--serve` mode (an http4s server, see ../ontolog/src/Server.scala) with the
rewrites loaded, and then talk to it over HTTP:

  - reduce(code):  POST /reduce  -> the reduced `(MarvActionList ...)` s-expr
  - do_action(t):  POST /do      -> whatever the action's container printed

The server stays warm for the life of Marv, so each command is just the request
+ the reduction/container work — no JVM startup. The server runs the containers
via podman, so the XDG_DATA_HOME override is passed into its environment.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field


@dataclass
class OntologRunner:
    ontolog_dir: str                 # path to the ../ontolog checkout
    rewrite_files: list[str]         # .rw files the server loads once at startup
    timeout: float = 600.0
    podman_storage: str | None = None  # XDG_DATA_HOME override for podman
    db_path: str | None = None         # unused in server mode (rewrites live in RAM)
    main_class: str = "Main"           # `Main` on the main branch; `ontolog.Main` on dragon
    port: int = 8765

    _server: subprocess.Popen | None = field(default=None, init=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    @property
    def src(self) -> str:
        return os.path.join(self.ontolog_dir, "src")

    @property
    def _base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def available(self) -> bool:
        return shutil.which("scala-cli") is not None and os.path.isdir(self.src)

    def _env(self) -> dict:
        env = os.environ.copy()
        if self.podman_storage:
            env["XDG_DATA_HOME"] = self.podman_storage
        return env

    # --- HTTP ---------------------------------------------------------------
    def _post(self, path: str, body: str) -> str | None:
        req = urllib.request.Request(
            self._base_url + path, data=body.encode("utf-8"), method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.read().decode("utf-8")
        except (urllib.error.URLError, OSError):
            return None

    def _healthy(self) -> bool:
        try:
            with urllib.request.urlopen(self._base_url + "/health", timeout=2) as resp:
                return resp.read().decode("utf-8").strip() == "ok"
        except (urllib.error.URLError, OSError):
            return False

    # --- server lifecycle ---------------------------------------------------
    def warmup(self) -> None:
        """Start the resident Ontolog server (rewrites loaded once) and wait for
        it to be ready. Idempotent."""
        if not self.available():
            return
        self._ensure_server()

    def _ensure_server(self) -> bool:
        with self._lock:
            if self._healthy():
                return True
            self._start_server()
            return self._wait_healthy()

    def _start_server(self) -> None:
        cmd = ["scala-cli", "run", self.src, "--main-class", self.main_class,
               "--suppress-outdated-dependency-warning", "--",
               "--serve", "--port", str(self.port)]
        for rw in self.rewrite_files:
            cmd += ["-r", os.path.abspath(rw)]
        log = open(os.path.join(self.ontolog_dir, "marv-server.log"), "w")
        self._server = subprocess.Popen(
            cmd, cwd=self.ontolog_dir, env=self._env(),
            stdout=log, stderr=subprocess.STDOUT)

    def _wait_healthy(self, deadline: float = 180.0) -> bool:
        end = time.time() + deadline
        while time.time() < end:
            if self._server is not None and self._server.poll() is not None:
                return False  # server process died during startup
            if self._healthy():
                return True
            time.sleep(0.5)
        return False

    def stop(self) -> None:
        if self._server is not None and self._server.poll() is None:
            self._server.terminate()
            try:
                self._server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._server.kill()

    # --- operations ---------------------------------------------------------
    def reduce(self, code: str) -> str | None:
        """Reduce a command s-expression to its `(MarvActionList ...)` normal
        form (the server wraps it as a transform). Returns the substitution line
        or None if unavailable / no schedulable result."""
        if not self.available() or not self._ensure_server():
            return None
        out = self._post("/reduce", code)
        if not out:
            return None
        out = out.strip()
        return out if "MarvActionList" in out else None

    def do_action(self, action_sexpr: str) -> tuple[bool, str]:
        """Execute an Action (or a verb that reduces to one) via the server's
        /do. Returns (ok, text) where text is whatever the container printed."""
        if not self.available() or not self._ensure_server():
            return False, "ontolog unavailable"
        out = self._post("/do", action_sexpr)
        if out is None:
            return False, "server request failed"
        out = out.strip()
        return (not out.startswith("Error:")), out
