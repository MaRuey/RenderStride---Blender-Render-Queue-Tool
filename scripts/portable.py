"""Windows portable entry point. The build runs the check in a fresh directory."""
import os
from pathlib import Path
import sys
import tempfile
import traceback


def smoke_test():
    with tempfile.TemporaryDirectory() as work:
        os.environ["LOCALAPPDATA"] = work
        import render_queue as rq
        import network_ui
        from peer import certificate
        from sequence_view import Image

        if not rq.NETWORK or Image is None:
            raise RuntimeError("Missing network or Pillow support")
        certificate()
        if rq.worker_script().read_bytes() != rq.WORKER_SOURCE:
            raise RuntimeError("Blender worker mismatch")

        class TestApp(rq.App):
            def create_tray(self):
                return None

            def setup_blender(self):
                pass

            def report_callback_exception(self, kind, value, tb):
                self.failure = value

        app = TestApp()
        try:
            app.update_idletasks()
            app.show_network()
            app.network.open_settings()
            app.update_idletasks()
            if app.__dict__.get("failure"):
                raise app.failure
            for name in ("mark.png", "mark-dark.png"):
                with Image.open(rq.BASE.parent / "image" / name) as image:
                    image.verify()
        finally:
            app.close()
        return rq.APP_VERSION


if __name__ == "__main__":
    if sys.argv[1:] == ["--smoke-test"]:
        try:
            version = smoke_test()
            Path("smoke.ok").write_text(version, encoding="utf8")
        except Exception:
            Path("smoke.error").write_text(traceback.format_exc(), encoding="utf8")
            sys.exit(1)
    else:
        from render_queue import main
        main()
