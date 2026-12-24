import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import local_stack  # noqa: E402


class LocalStackTests(unittest.TestCase):
    def test_render_mac_uses_docker_host_for_audiosocket(self):
        stack = {
            "SIP_REGISTRATION_PASSWORD": "s" * 24,
            "HTTPPHONE_SIM_SIP_ARI_PASSWORD": "a" * 32,
            "HTTPPHONE_SIM_SIP_AUDIO_PORT": "9094",
            "HTTPPHONE_SIM_SIP_PBX_HOST": "192.168.1.10",
            "PBX_BIND_IP": "0.0.0.0",
        }
        with tempfile.TemporaryDirectory() as directory:
            original = local_stack.VOICE_ENGINE_RENDERED
            local_stack.VOICE_ENGINE_RENDERED = Path(directory)
            try:
                local_stack.render_voice_engine_configs(stack, host_network=False)
                extensions = (Path(directory) / "httpphone-sim-extensions.conf").read_text()
                pjsip = (Path(directory) / "httpphone-sim-pjsip.conf").read_text()
                http = (Path(directory) / "httpphone-http.conf").read_text()
            finally:
                local_stack.VOICE_ENGINE_RENDERED = original
        self.assertIn("host.docker.internal:9094", extensions)
        self.assertIn("external_media_address=192.168.1.10", pjsip)
        self.assertIn("bindaddr=0.0.0.0", http)

    def test_render_linux_uses_loopback_audiosocket(self):
        stack = {
            "SIP_REGISTRATION_PASSWORD": "s" * 24,
            "HTTPPHONE_SIM_SIP_ARI_PASSWORD": "a" * 32,
            "HTTPPHONE_SIM_SIP_AUDIO_PORT": "9094",
            "PBX_BIND_IP": "0.0.0.0",
        }
        with tempfile.TemporaryDirectory() as directory:
            original = local_stack.VOICE_ENGINE_RENDERED
            local_stack.VOICE_ENGINE_RENDERED = Path(directory)
            try:
                local_stack.render_voice_engine_configs(stack, host_network=True)
                extensions = (Path(directory) / "httpphone-sim-extensions.conf").read_text()
                http = (Path(directory) / "httpphone-http.conf").read_text()
            finally:
                local_stack.VOICE_ENGINE_RENDERED = original
        self.assertIn("127.0.0.1:9094", extensions)
        self.assertIn("bindaddr=127.0.0.1", http)


if __name__ == "__main__":
    unittest.main()